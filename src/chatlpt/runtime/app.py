"""``Application``: wires settings, store, the embedded engine and the services; owns the lifecycle."""

import asyncio
import contextlib
import functools
import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from decimal import Decimal
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from livepeer_builder import ActorApi, EngineSettings
from livepeer_builder.protocols import Authenticator

from chatlpt.adapters.clock import SystemClock
from chatlpt.adapters.images import LocalImageFiles
from chatlpt.adapters.oauth import GitHubProvider, GoogleProvider
from chatlpt.adapters.passwords import Argon2Hasher
from chatlpt.adapters.pricing import FilePriceSource
from chatlpt.adapters.pricing_images import FileImagePriceSource
from chatlpt.adapters.pricing_voice import FileVoicePriceSource
from chatlpt.config import Settings
from chatlpt.contracts import AppHealth, ChatParams, Check, ImagePriceTable, ModelInfo, PriceTable
from chatlpt.protocols import (
    AppStore,
    ChatBackend,
    Clock,
    ImageBackend,
    ImageFiles,
    ImagePriceSource,
    IssuerAccounts,
    IssuerLinkStore,
    ModelMetadataSource,
    OAuthProvider,
    PasswordHasher,
    PictureJobs,
    PriceSource,
    VoiceBackend,
    VoicePriceSource,
)
from chatlpt.runtime.company import check_sign_in, issuer_client
from chatlpt.runtime.engine import build_engine
from chatlpt.runtime.mcp import McpHost, check_mcp
from chatlpt.services.admin import AdminService
from chatlpt.services.auth import AuthService
from chatlpt.services.background import BackgroundPictures
from chatlpt.services.billing import BillingService
from chatlpt.services.chat import ChatService
from chatlpt.services.company import CompanySignIn
from chatlpt.services.context import ContextService
from chatlpt.services.conversations import ConversationService
from chatlpt.services.images import ImageService
from chatlpt.services.jobs import JobService
from chatlpt.services.limits import AttemptLimiter
from chatlpt.services.links import LinkService
from chatlpt.services.network import NetworkCostService
from chatlpt.services.voice import VoicePolicy, VoiceService
from chatlpt.store import SqlStore

_LOG = logging.getLogger(__name__)


def package_version() -> str:
    try:
        return version("chatlpt")
    except PackageNotFoundError:
        return "0.0.0"


def _check_tenant(settings: Settings, engine_settings: EngineSettings | None) -> None:
    """A worker pays as one tenant of its clearinghouse, and ChatLPT allots its users as one tenant: the
    same one, or the clearinghouse refuses every allotment."""
    if engine_settings is None or engine_settings.role != "work" or settings.tenant_id is None:
        return
    if settings.tenant_id != engine_settings.clearinghouse_tenant_id:
        raise ValueError(
            f"CHATLPT_TENANT_ID ({settings.tenant_id}) and LPB_CLEARINGHOUSE_TENANT_ID "
            f"({engine_settings.clearinghouse_tenant_id}) must be the same tenant when LPB_ROLE=work"
        )


def _linked_users(
    settings: Settings, links: IssuerLinkStore
) -> Callable[[Authenticator], Authenticator] | None:
    if not settings.mcp_enabled or settings.tenant_id is None:
        return None
    from chatlpt.adapters.engine_auth import LinkedUserAuthenticator

    return functools.partial(
        LinkedUserAuthenticator,
        links=links,
        tenant_id=settings.tenant_id,
    )


def _check_picture_app(settings: Settings, priced: ImagePriceTable) -> None:
    """The picture app, the format it speaks and its price are three settings about one app. An ``.env`` that
    names an app and leaves another of them at its default would charge another app's price, or pay for
    requests the app refuses, unnoticed."""
    if settings.tools_enabled and (settings.image_app, settings.image_api) != (priced.app, priced.api):
        raise ValueError(
            f"the picture price file {settings.image_pricing_file} is for {priced.app}, which speaks "
            f"{priced.api}; CHATLPT_IMAGE_APP is {settings.image_app} and CHATLPT_IMAGE_API is "
            f"{settings.image_api}: set CHATLPT_IMAGE_APP, CHATLPT_IMAGE_API and CHATLPT_IMAGE_PRICING_FILE "
            "for the same app"
        )


def _check_chat_model(settings: Settings, priced: PriceTable, discovered: ModelInfo | None) -> None:
    """The chat price file prices one model; the chat app must be served by that model. A price file left
    at the old default while CHATLPT_CHAT_APP names another model would charge one model's price for
    another's replies. With no runner discovered yet (no engine, or discovery not answered) there is
    nothing to compare, so only a mismatch with a discovered model is refused (D41)."""
    if discovered is None or discovered.model_id.lower() == priced.model.lower():
        return
    raise ValueError(
        f"the chat price file {settings.pricing_file} prices {priced.model}, but the chat app "
        f"{settings.chat_app} is served by {discovered.model_id}: set CHATLPT_PRICING_FILE for the model "
        "the runner advertises, or CHATLPT_CHAT_APP for the priced one"
    )


def _retail_per_request(settings: Settings, image_priced: ImagePriceTable) -> dict[str, Decimal]:
    """What one request of each app's work is sold for, for the apps discovery can judge (D41): a picture
    is one price whatever its size. Chat is sold per token, so its retail depends on the reply and is
    left out; the warning for a chat runner comes from the sale itself instead."""
    if not settings.tools_enabled:
        return {}
    return {settings.image_app: image_priced.price_per_unit}


class Application:
    def __init__(
        self,
        settings: Settings,
        *,
        store: AppStore,
        backend: ChatBackend | None,
        clock: Clock,
        hasher: PasswordHasher,
        prices: PriceSource,
        oauth: dict[str, OAuthProvider],
        engine: ActorApi | None = None,
        metadata: ModelMetadataSource | None = None,
        chat_model_source: ModelMetadataSource | None = None,
        image_backend: ImageBackend | None = None,
        image_files: ImageFiles | None = None,
        image_prices: ImagePriceSource | None = None,
        picture_jobs: PictureJobs | None = None,
        voice_backend: VoiceBackend | None = None,
        voice_prices: VoicePriceSource | None = None,
        mcp: McpHost | None = None,
        issuer: IssuerAccounts | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.backend = backend
        self.clock = clock
        self.oauth = oauth if settings.local_sign_in else {}
        self._engine = engine
        self.mcp = mcp
        self.issuer = issuer
        self.links = (
            None
            if issuer is None
            else LinkService(store, issuer.issuer, only_way_in=not settings.local_sign_in)
        )
        self.company = CompanySignIn(store, clock) if settings.company_sign_in else None
        # the chat price file is checked against it once discovery answers (D41)
        self._chat_model_source = chat_model_source
        params = ChatParams(
            system_prompt=settings.system_prompt,
            temperature=settings.temperature,
            max_output_tokens=settings.max_output_tokens,
            timeout_s=settings.reply_timeout_s,
        )
        if settings.company_sign_in and self.links is None:
            raise ValueError("company sign-in needs ChatLPT's client at the issuer")
        self.auth = AuthService(
            store,
            hasher,
            clock,
            allow_signup=settings.allow_signup,
            company=self.links if settings.company_sign_in else None,
            company_only=not settings.local_sign_in,
        )
        self.attempts = AttemptLimiter(clock)
        self.conversations = ConversationService(store, clock, default_thinking=settings.default_thinking)
        self.context = ContextService(
            backend,
            store,
            clock,
            ttl=timedelta(hours=settings.model_info_ttl_hours),
            override=settings.context_window_override,
            metadata=metadata,
        )
        self.billing = BillingService(prices)
        # production passes both; tests may rely on the defaults (local images dir, committed price table)
        image_files = image_files or LocalImageFiles(Path(settings.images_dir))
        image_prices = image_prices or FileImagePriceSource(Path(settings.image_pricing_file))
        retention = timedelta(days=settings.image_retention_days)
        self.images = ImageService(
            image_backend, image_files, store, store, image_prices, clock, retention=retention
        )
        self.background = BackgroundPictures(
            picture_jobs, store, image_files, image_prices, clock, retention=retention
        )
        self.jobs = JobService(store)
        self.chat = ChatService(
            store,
            store,
            self.conversations,
            backend,
            self.context,
            self.billing,
            clock,
            images=self.images,
            params=params,
            thinking_budgets={
                "off": 0,
                "low": settings.thinking_budget_low,
                "medium": settings.thinking_budget_medium,
                "high": settings.thinking_budget_high,
            },
            history_turn_limit=settings.history_turn_limit,
        )
        self.voice = VoiceService(
            voice_backend,
            store,
            self.conversations,
            store,
            voice_prices or FileVoicePriceSource(Path(settings.voice_pricing_file)),
            self.images,
            clock,
            policy=VoicePolicy(
                enabled=settings.voice_enabled,
                users=settings.voice_user_emails,
                voice=settings.voice_name,
                max_call_s=settings.voice_max_call_s,
                daily_seconds=settings.voice_daily_seconds,
            ),
        )
        self.network = NetworkCostService(store, backend)  # read from the engine, never copied (D29)
        self.admin = AdminService(store, self.network)
        self._prices = prices
        self._tasks: list[asyncio.Task[None]] = []
        self._stop = asyncio.Event()

    @classmethod
    async def from_settings(cls, settings: Settings, engine_settings: EngineSettings | None) -> "Application":
        """The composition root: ChatLPT's settings and the embedded engine's, both as values.

        ``engine_settings`` is None when there is no ``LPB_DISCOVERY_URL``: the app runs without an engine.
        What opens goes on an exit stack at once, so a failure part-way closes it (the engine is stopped,
        the store closed). On success the application owns both and ``stop()`` releases them.
        """
        async with contextlib.AsyncExitStack() as opened:
            app = await cls._build(settings, engine_settings, opened)
            opened.pop_all()
            return app

    @classmethod
    async def _build(
        cls, settings: Settings, engine_settings: EngineSettings | None, opened: contextlib.AsyncExitStack
    ) -> "Application":
        _check_tenant(settings, engine_settings)
        check_sign_in(settings, engine_settings)
        check_mcp(settings, engine_settings)
        issuer = issuer_client(settings, engine_settings)
        image_prices = FileImagePriceSource(Path(settings.image_pricing_file))
        _check_picture_app(settings, image_prices.table())
        clock = SystemClock()
        store = await SqlStore.connect(settings.database_url, migrate=settings.auto_migrate)
        opened.push_async_callback(store.close)
        prices = FilePriceSource(Path(settings.pricing_file))
        voice_prices = FileVoicePriceSource(Path(settings.voice_pricing_file))
        apps: frozenset[str] = frozenset({settings.chat_app})
        if settings.tools_enabled:
            apps = apps | frozenset({settings.image_app})
        if settings.voice_enabled:
            apps = apps | frozenset({settings.voice_app})
        if engine_settings is not None and settings.tenant_id is None:
            # D31: every paid call is a user's, allotted from the tenant's grant; with no tenant nothing pays
            _LOG.warning(
                "CHATLPT_TENANT_ID is not set; running without the engine",
                extra={"event": "engine.no_tenant"},
            )
            engine_settings = None
        built = await build_engine(
            engine_settings,
            apps=apps,
            approved_hosts=settings.approved_orchestrator_hosts,
            clock=clock,
            resolve=_linked_users(settings, store),
            retail=_retail_per_request(settings, image_prices.table()),
        )
        if built is not None:
            opened.push_async_callback(built[0].stop)
        backend: ChatBackend | None = None
        engine: ActorApi | None = None
        metadata: ModelMetadataSource | None = None
        chat_model_source: ModelMetadataSource | None = None
        image_backend: ImageBackend | None = None
        picture_jobs: PictureJobs | None = None
        voice_backend: VoiceBackend | None = None
        mcp: McpHost | None = None
        if built is not None and settings.tenant_id is not None:  # no tenant, no engine (above)
            from chatlpt.adapters.engine import BufferedEngineChat, StreamingEngineChat
            from chatlpt.adapters.engine_actors import EngineActors
            from chatlpt.adapters.engine_images import EngineImages, EngineOpenAIImages
            from chatlpt.adapters.engine_jobs import EnginePictureJobs
            from chatlpt.adapters.engine_voice import EngineVoice

            built_engine, metadata = built
            # the chat price file is checked against it once discovery answers (D41)
            chat_model_source = metadata
            engine = built_engine
            actors = EngineActors(
                built_engine.payments, tenant_id=settings.tenant_id, allotment_usd=settings.user_allotment_usd
            )
            image_class = EngineOpenAIImages if settings.image_api == "openai" else EngineImages
            images = image_class(engine, actors, app=settings.image_app)
            # with tools off no picture is offered; one asked for before that is still collected
            picture_jobs = EnginePictureJobs(engine, actors, images)
            if settings.tools_enabled:
                image_backend = images
            if settings.voice_enabled:
                voice_backend = EngineVoice(engine, actors, app=settings.voice_app)
            adapter = StreamingEngineChat if engine.jobs.streaming is not None else BufferedEngineChat
            backend = adapter(
                engine, actors, clock, app=settings.chat_app, idle_timeout_s=settings.reply_idle_timeout_s
            )
            if settings.mcp_enabled and engine_settings is not None:
                mcp = McpHost(built_engine, engine_settings)
        oauth: dict[str, OAuthProvider] = {}
        if settings.google_client_id and settings.google_client_secret:
            oauth["google"] = GoogleProvider(
                settings.google_client_id, settings.google_client_secret.get_secret_value()
            )
        if settings.github_client_id and settings.github_client_secret:
            oauth["github"] = GitHubProvider(
                settings.github_client_id, settings.github_client_secret.get_secret_value()
            )
        return cls(
            settings,
            store=store,
            backend=backend,
            clock=clock,
            hasher=Argon2Hasher(),
            prices=prices,
            oauth=oauth,
            engine=engine,
            metadata=metadata,
            chat_model_source=chat_model_source,
            image_backend=image_backend,
            image_files=LocalImageFiles(Path(settings.images_dir)),
            image_prices=image_prices,
            picture_jobs=picture_jobs,
            voice_backend=voice_backend,
            voice_prices=voice_prices,
            mcp=mcp,
            issuer=issuer,
        )

    async def start(self) -> None:
        if self._engine is not None:
            # discovery's first answer is in, so the price file can be checked (D41)
            await self._engine.start()
        _check_chat_model(
            self.settings,
            self._prices.table(),
            self._chat_model_source.model_from_discovery(self.settings.chat_app)
            if self._chat_model_source is not None
            else None,
        )
        try:
            await self.voice.reconcile()  # calls a previous process left: closed and ended as abandoned
        except Exception:
            _LOG.exception("voice reconcile failed", extra={"event": "voice.reconcile_failed"})
        try:
            await self.chat.reconcile()  # replies a previous process was writing
        except Exception:
            _LOG.exception("chat reconcile failed", extra={"event": "chat.reconcile_failed"})
        self._stop.clear()
        self._tasks = [
            asyncio.create_task(self.background.run(), name="background-pictures"),
            asyncio.create_task(self._retention_loop(), name="image-retention"),
            asyncio.create_task(self._above_retail_loop(), name="above-retail"),
        ]
        _LOG.info(
            "application started",
            extra={"event": "app.started", "version": package_version(), "engine": self._engine is not None},
        )

    async def stop(self) -> None:
        self._stop.set()
        for task in self._tasks:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._tasks = []
        steps: list[tuple[str, Callable[[], Awaitable[None]]]] = [
            ("voice", self.voice.drain),  # before the engine: each call's session is closed, its row ended
            ("chat", self.chat.drain),
        ]
        if self._engine is not None:
            steps.append(("engine", self._engine.stop))
        steps.append(("store", self.store.close))
        for name, step in steps:  # every step runs: a stuck engine must not keep the database open
            try:
                await step()
            except Exception:
                _LOG.exception("shutdown step failed", extra={"event": "app.stop_failed", "step": name})
        _LOG.info("application stopped", extra={"event": "app.stopped"})

    def billing_prices(self) -> PriceTable:
        return self._prices.table()

    async def _retention_loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self.images.expire_old()
                await self.background.expire_old()
            except Exception:
                _LOG.exception("image retention failed", extra={"event": "images.retention_crashed"})
            with contextlib.suppress(asyncio.TimeoutError, TimeoutError):
                await asyncio.wait_for(self._stop.wait(), timeout=3600)

    async def _above_retail_loop(self) -> None:
        """Hold the last hour's replies against what the network charged for them (D41). The engine has a cost
        within a minute or so; the hour is for a clearinghouse that was away."""
        while not self._stop.is_set():
            try:
                now = self.clock.now()
                await self.network.warn_above_retail(now - timedelta(hours=1), now)
            except Exception:
                _LOG.exception("cost check failed", extra={"event": "billing.cost_check_crashed"})
            with contextlib.suppress(asyncio.TimeoutError, TimeoutError):
                await asyncio.wait_for(self._stop.wait(), timeout=300)

    async def health(self) -> AppHealth:
        checks: list[Check] = []
        try:
            await self.store.list_users()
            checks.append(Check(name="database", ok=True))
        except Exception as error:
            checks.append(Check(name="database", ok=False, detail=str(error)))
        chat_available: bool = False
        reason: str | None = "engine not configured (LPB_SIGNER_URL and LPB_DISCOVERY_URL)"
        if self.backend is not None:
            chat_available, reason = self.backend.ready()
        checks.append(Check(name="chat", ok=chat_available, detail=reason))
        images_ok, images_reason = self.images.ready()
        checks.append(Check(name="images", ok=images_ok, detail=images_reason))
        if self.settings.voice_enabled:
            voice_ok, voice_reason = self.voice.ready()
            checks.append(Check(name="voice", ok=voice_ok, detail=voice_reason))
        info = await self.context.model(self.settings.chat_app)
        return AppHealth(
            ready=all(c.ok for c in checks if c.name == "database"),
            version=package_version(),
            checks=tuple(checks),
            engine_configured=self.backend is not None,
            chat_available=chat_available,
            model=info.model_id if info else None,
            observed_at=self.clock.now(),
        )
