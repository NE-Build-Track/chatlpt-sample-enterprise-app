"""``Application``: wires settings, store, the embedded engine and the services; owns the lifecycle."""

import asyncio
import contextlib
import functools
import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from livepeer_builder import ActorApi, EngineSettings
from livepeer_builder.protocols import Authenticator

from chatlpt.adapters.clock import SystemClock
from chatlpt.adapters.images import LocalImageFiles
from chatlpt.adapters.oauth import GitHubProvider, GoogleProvider
from chatlpt.adapters.oauth import IssuerAccounts as IssuerClient
from chatlpt.adapters.passwords import Argon2Hasher
from chatlpt.adapters.pricing import FilePriceSource
from chatlpt.adapters.pricing_images import FileImagePriceSource
from chatlpt.adapters.pricing_voice import FileVoicePriceSource
from chatlpt.config import Settings
from chatlpt.contracts import AppHealth, ChatParams, Check, ImagePriceTable, PriceTable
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
    PriceSource,
    VoiceBackend,
    VoicePriceSource,
)
from chatlpt.runtime.engine import build_engine
from chatlpt.runtime.mcp import McpHost, check_mcp
from chatlpt.services.admin import AdminService
from chatlpt.services.auth import AuthService
from chatlpt.services.billing import BillingService
from chatlpt.services.chat import ChatService
from chatlpt.services.context import ContextService
from chatlpt.services.conversations import ConversationService
from chatlpt.services.images import ImageService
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


def _issuer_client(settings: Settings, engine_settings: EngineSettings) -> IssuerClient:
    issuer, client_id, secret = (
        engine_settings.jwt_issuer,
        settings.issuer_client_id,
        settings.issuer_client_secret,
    )
    if not (issuer and client_id and secret):  # check_mcp and the engine's own settings refuse it first
        raise ValueError("CHATLPT_MCP_ENABLED needs LPB_JWT_ISSUER and ChatLPT's client at it")
    return IssuerClient(
        issuer, client_id, secret.get_secret_value(), allow_http=engine_settings.jwt_allow_http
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
        image_backend: ImageBackend | None = None,
        image_files: ImageFiles | None = None,
        image_prices: ImagePriceSource | None = None,
        voice_backend: VoiceBackend | None = None,
        voice_prices: VoicePriceSource | None = None,
        mcp: McpHost | None = None,
        issuer: IssuerAccounts | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.backend = backend
        self.clock = clock
        self.oauth = oauth
        self._engine = engine
        self.mcp = mcp
        self.issuer = issuer
        self.links = None if issuer is None else LinkService(store, issuer.issuer)
        params = ChatParams(
            system_prompt=settings.system_prompt,
            temperature=settings.temperature,
            max_output_tokens=settings.max_output_tokens,
            timeout_s=settings.reply_timeout_s,
        )
        self.auth = AuthService(store, hasher, clock, allow_signup=settings.allow_signup)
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
        self.images = ImageService(
            image_backend,
            image_files,
            store,
            store,
            image_prices,
            clock,
            retention=timedelta(days=settings.image_retention_days),
        )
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
        check_mcp(settings, engine_settings)
        image_prices = FileImagePriceSource(Path(settings.image_pricing_file))
        _check_picture_app(settings, image_prices.table())
        clock = SystemClock()
        store = await SqlStore.connect(settings.database_url, migrate=settings.auto_migrate)
        opened.push_async_callback(store.close)
        prices = FilePriceSource(Path(settings.pricing_file))
        voice_prices = FileVoicePriceSource(Path(settings.voice_pricing_file))
        apps = {settings.chat_app: prices.table().least_charge}  # a runner is bought only below these (D38)
        if settings.tools_enabled:
            apps[settings.image_app] = image_prices.table().least_charge
        if settings.voice_enabled:
            apps[settings.voice_app] = voice_prices.table().least_charge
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
        )
        if built is not None:
            opened.push_async_callback(built[0].stop)
        backend: ChatBackend | None = None
        engine: ActorApi | None = None
        metadata: ModelMetadataSource | None = None
        image_backend: ImageBackend | None = None
        voice_backend: VoiceBackend | None = None
        mcp: McpHost | None = None
        issuer: IssuerAccounts | None = None
        if built is not None and settings.tenant_id is not None:  # no tenant, no engine (above)
            from chatlpt.adapters.engine import BufferedEngineChat, StreamingEngineChat
            from chatlpt.adapters.engine_actors import EngineActors
            from chatlpt.adapters.engine_images import EngineImages, EngineOpenAIImages
            from chatlpt.adapters.engine_voice import EngineVoice

            built_engine, metadata = built
            engine = built_engine
            actors = EngineActors(
                built_engine.payments, tenant_id=settings.tenant_id, allotment_usd=settings.user_allotment_usd
            )
            if settings.tools_enabled:
                images = EngineOpenAIImages if settings.image_api == "openai" else EngineImages
                image_backend = images(engine, actors, app=settings.image_app)
            if settings.voice_enabled:
                voice_backend = EngineVoice(engine, actors, app=settings.voice_app)
            adapter = StreamingEngineChat if engine.jobs.streaming is not None else BufferedEngineChat
            backend = adapter(
                engine, actors, clock, app=settings.chat_app, idle_timeout_s=settings.reply_idle_timeout_s
            )
            if settings.mcp_enabled and engine_settings is not None:
                mcp = McpHost(built_engine, engine_settings)
                issuer = _issuer_client(settings, engine_settings)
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
            image_backend=image_backend,
            image_files=LocalImageFiles(Path(settings.images_dir)),
            image_prices=image_prices,
            voice_backend=voice_backend,
            voice_prices=voice_prices,
            mcp=mcp,
            issuer=issuer,
        )

    async def start(self) -> None:
        if self._engine is not None:
            await self._engine.start()
        try:
            await self.voice.reconcile()  # calls a previous process left: closed and ended as abandoned
        except Exception:
            _LOG.exception("voice reconcile failed", extra={"event": "voice.reconcile_failed"})
        self._stop.clear()
        self._tasks = [
            asyncio.create_task(self._retention_loop(), name="image-retention"),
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
            except Exception:
                _LOG.exception("image retention failed", extra={"event": "images.retention_crashed"})
            with contextlib.suppress(asyncio.TimeoutError, TimeoutError):
                await asyncio.wait_for(self._stop.wait(), timeout=3600)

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
