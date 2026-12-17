"""Wiring: the engine builder's degraded path, Application.from_settings, the wholesale loop and health."""

import asyncio
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from livepeer_builder import ActorApi, EngineSettings
from livepeer_builder.testing import FakeEngine
from pydantic import SecretStr, ValidationError

from chatlpt.adapters.engine import BufferedEngineChat
from chatlpt.adapters.oauth import TenantClaim
from chatlpt.adapters.pricing import FilePriceSource
from chatlpt.config import Settings
from chatlpt.contracts import UNKNOWN_MODEL, ModelInfo
from chatlpt.runtime import Application, package_version
from chatlpt.runtime.engine import build_engine
from chatlpt.runtime.price_check import ChatPriceCheck
from chatlpt.testing import FixedClock, MemoryStore, PlainHasher, StaticPrices
from tests.unit.engine_payments import engine_actors
from tests.unit.test_engine_backend import APP, engine_with

ROOT = Path(__file__).resolve().parents[2]


SIGNER = "http://signer.test:8937"
DISCOVERY = "http://discovery.test:8939/discovery"


def engine_settings(tmp_path: Path, **values: object) -> EngineSettings:
    """The embedded engine's settings as a value; no ``LPB_*`` variable is read or set."""
    return EngineSettings.model_validate(
        {"database_url": f"sqlite+aiosqlite:///{tmp_path}/engine.db", "log_json": False, **values}
    )


async def test_build_engine_is_none_without_engine_settings() -> None:
    """No LPB_DISCOVERY_URL means no EngineSettings at all (builder-core D63 requires the URL), signer or not."""
    built = await build_engine(
        None,
        apps=frozenset({"a"}),
        approved_hosts=frozenset(),
        clock=FixedClock(),
    )
    assert built is None


async def test_build_engine_is_none_without_a_signer(tmp_path: Path) -> None:
    # the signer pays and livepeer/node's discovery lists runners (builder-core D63); chat needs both
    built = await build_engine(
        engine_settings(tmp_path, discovery_url=DISCOVERY),
        apps=frozenset({"a"}),
        approved_hosts=frozenset(),
        clock=FixedClock(),
    )
    assert built is None


def test_engine_settings_from_env_is_none_only_when_the_discovery_url_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from chatlpt.runtime.engine import engine_settings_from_env

    for name in ("LPB_DISCOVERY_URL", "LPB_SIGNER_URL", "LPB_DISCOVERY_INTERVAL_S"):
        monkeypatch.delenv(name, raising=False)
    assert engine_settings_from_env() is None
    monkeypatch.setenv("LPB_DISCOVERY_URL", "")  # empty is unset, as EngineSettings.from_env reads it
    assert engine_settings_from_env() is None
    monkeypatch.setenv("LPB_DISCOVERY_INTERVAL_S", "0")  # another invalid setting is never hidden
    with pytest.raises(ValidationError):
        engine_settings_from_env()
    monkeypatch.delenv("LPB_DISCOVERY_INTERVAL_S")
    monkeypatch.setenv("LPB_DISCOVERY_URL", "discovery:8939")  # a bad URL is an error, not "not configured"
    with pytest.raises(ValidationError):
        engine_settings_from_env()
    monkeypatch.setenv("LPB_DISCOVERY_URL", DISCOVERY)
    settings = engine_settings_from_env()
    assert settings is not None and settings.discovery_url == DISCOVERY


async def test_build_engine_with_a_signer_and_discovery_wires_the_filtered_discovery(tmp_path: Path) -> None:
    built = await build_engine(
        engine_settings(tmp_path, signer_url=SIGNER, discovery_url=DISCOVERY),
        apps=frozenset({"a"}),
        approved_hosts=frozenset({"h"}),
        clock=FixedClock(),
    )
    assert built is not None
    engine, source = built
    assert source.model_from_discovery("a") is None
    await engine.stop()


async def test_from_settings_boots_without_an_engine_and_configures_providers(tmp_path: Path) -> None:
    settings = Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path}/app.db",
        session_secret=SecretStr("s"),
        pricing_file=str(ROOT / "config" / "pricing" / "qwen3.8-27b.json"),
        google_client_id="g",
        google_client_secret=SecretStr("gs"),
        github_client_id="h",
        github_client_secret=SecretStr("hs"),
    )
    app = await Application.from_settings(settings, None)  # no LPB_DISCOVERY_URL: no engine settings
    try:
        assert set(app.oauth) == {"google", "github"} and app.backend is None
        await app.start()
        health = await app.health()
        assert health.ready and not health.engine_configured and health.version == package_version()
        assert app.billing_prices().input_per_m == Decimal("0.5")
    finally:
        await app.stop()


async def test_health_reports_a_broken_database() -> None:
    class Broken(MemoryStore):
        async def list_users(self):  # type: ignore[no-untyped-def]
            raise RuntimeError("disk gone")

    app = Application(
        Settings(session_secret=SecretStr("s")),
        store=Broken(),
        backend=None,
        clock=FixedClock(),
        hasher=PlainHasher(),
        prices=StaticPrices(),
        oauth={},
    )
    health = await app.health()
    assert not health.ready and health.checks[0].detail == "disk gone"


async def test_without_a_tenant_the_app_runs_without_the_engine(tmp_path: Path) -> None:
    """D31: every paid call is a user's, allotted from the tenant's grant; no tenant, nothing can pay."""
    settings = Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path}/app.db",
        session_secret=SecretStr("s"),
        pricing_file=str(ROOT / "config" / "pricing" / "qwen3.8-27b.json"),
    )
    app = await Application.from_settings(
        settings, engine_settings(tmp_path, signer_url=SIGNER, discovery_url=DISCOVERY)
    )
    try:
        assert app.backend is None
    finally:
        await app.stop()


def work_role(tenant_id: str = "grant-1") -> dict[str, object]:
    """An enterprise worker's settings: it pays through a remote clearinghouse, as that tenant's admin."""
    return {
        "role": "work",
        "clearinghouse_url": "https://clearinghouse.test",
        "clearinghouse_token": SecretStr("lpb_key"),
        "clearinghouse_tenant_id": tenant_id,
        "secret_key": SecretStr("A" * 43 + "="),  # 32 bytes: it keeps each user's payment key
        "signer_url": SIGNER,
    }


def test_a_worker_reads_its_runners_from_the_clearinghouse(tmp_path: Path) -> None:
    settings = engine_settings(tmp_path, **work_role())
    assert settings.discovery_url == "https://clearinghouse.test/v1/clearinghouse/discovery"


async def test_a_worker_whose_tenant_is_not_chatlpts_does_not_start(tmp_path: Path) -> None:
    """Every allotment would be refused, one user at a time; the settings are wrong, so say so at once."""
    settings = Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path}/app.db",
        session_secret=SecretStr("s"),
        pricing_file=str(ROOT / "config" / "pricing" / "qwen3.8-27b.json"),
        tenant_id="grant-1",
    )
    with pytest.raises(ValueError, match=r"CHATLPT_TENANT_ID.*LPB_CLEARINGHOUSE_TENANT_ID"):
        await Application.from_settings(settings, engine_settings(tmp_path, **work_role("grant-2")))
    assert not (tmp_path / "app.db").exists()  # refused before anything is opened

    app = await Application.from_settings(settings, engine_settings(tmp_path, **work_role("grant-1")))
    try:
        assert app.backend is not None
    finally:
        await app.stop()


async def test_the_picture_app_its_format_and_its_price_file_must_agree(tmp_path: Path) -> None:
    """An ``.env`` older than D37 names the fal app and leaves the price file at what is now another app's."""
    old = {
        "database_url": f"sqlite+aiosqlite:///{tmp_path}/app.db",
        "session_secret": SecretStr("s"),
        "pricing_file": str(ROOT / "config" / "pricing" / "qwen3.8-27b.json"),
        "image_app": "comfystream/fal-flux-schnell",
        "image_api": "fal",
    }
    klein = str(ROOT / "config" / "pricing" / "flux-2-klein-4b.json")
    fal = str(ROOT / "config" / "pricing" / "fal-flux-schnell.json")
    with pytest.raises(ValueError, match=r"text-to-image.*comfystream/fal-flux-schnell.*IMAGE_PRICING_FILE"):
        await Application.from_settings(Settings(**old, image_pricing_file=klein), None)
    older = old | {"image_api": Settings().image_api}  # older than D30: it names no format either
    with pytest.raises(ValueError, match=r"speaks fal.*CHATLPT_IMAGE_API is openai"):
        await Application.from_settings(Settings(**older, image_pricing_file=fal), None)
    assert not (tmp_path / "app.db").exists()  # refused before anything is opened

    for agreed in ({"image_pricing_file": fal}, {"image_pricing_file": klein, "tools_enabled": False}):
        app = await Application.from_settings(Settings(**old, **agreed), None)
        await app.stop()


class Advertised:
    """Discovery's answer about the chat app's model, as it changes."""

    def __init__(self, name: str | None = None) -> None:
        self.name = name

    def model_from_discovery(self, app: str) -> ModelInfo | None:
        if self.name is None:
            return None
        return ModelInfo(app=app, model_id=self.name, max_model_len=16384, observed_at=FixedClock().now())

    def thinks(self, app: str) -> bool:
        return True


def price_check(source: Advertised | None) -> ChatPriceCheck:
    settings = Settings(pricing_file=str(ROOT / "config" / "pricing" / "qwen3.8-27b.json"))
    return ChatPriceCheck(settings, FilePriceSource(Path(settings.pricing_file)).table(), source)


def test_the_chat_price_file_must_price_the_model_the_chat_app_is_served_by() -> None:
    """D41: the price file and the chat app are two settings about one model."""
    assert price_check(None).fault() is None  # no engine: nothing to compare
    assert price_check(Advertised()).fault() is None  # discovery has not answered
    assert price_check(Advertised("Qwen3.8-27B")).fault() is None
    fault = price_check(Advertised("qwen2.5-7b-instruct")).fault()
    assert fault is not None and "prices qwen3.8-27b" in fault and "served by qwen2.5-7b-instruct" in fault


def test_a_runner_that_does_not_name_its_model_is_no_mismatch() -> None:
    assert price_check(Advertised(UNKNOWN_MODEL)).fault() is None


def test_the_check_is_made_when_discovery_first_names_a_model(caplog: pytest.LogCaptureFixture) -> None:
    source = Advertised()
    check = price_check(source)
    assert check.refusal() is None
    source.name = "qwen2.5-7b-instruct"  # its first answer came after the start
    refusal = check.refusal()
    assert refusal is not None and "CHATLPT" not in refusal  # a user reads it: no settings in it
    assert check.refusal() == refusal
    assert [getattr(r, "event", None) for r in caplog.records] == [
        "billing.price_model_mismatch"
    ]  # said once
    source.name = "Qwen3.8-27B"
    assert check.refusal() is None
    source.name = "another"  # judged once: a runner that changes later is the warnings' to tell (D41)
    assert check.refusal() is None


async def test_a_known_mismatch_refuses_the_start_and_a_late_one_turns_chat_off(tmp_path: Path) -> None:
    app = Application(
        Settings(session_secret=SecretStr("s")),
        store=MemoryStore(),
        backend=None,
        clock=FixedClock(),
        hasher=PlainHasher(),
        prices=StaticPrices(),
        oauth={},
        price_check=price_check(Advertised("qwen2.5-7b-instruct")),
    )
    with pytest.raises(ValueError, match=r"served by qwen2\.5-7b-instruct"):
        await app.start()
    await app.stop()

    source = Advertised()
    chat = BufferedEngineChat(
        engine_with(),
        engine_actors(),
        FixedClock(),
        app=APP,
        refuses=price_check(source).refusal,
    )
    assert chat.ready() == (True, None)
    source.name = "qwen2.5-7b-instruct"
    available, reason = chat.ready()
    assert not available and reason is not None


async def test_the_price_check_is_wired_to_discovery_and_to_the_chat_backend(tmp_path: Path) -> None:
    app = await Application.from_settings(
        Settings(
            database_url=f"sqlite+aiosqlite:///{tmp_path}/app.db",
            images_dir=str(tmp_path / "images"),
            session_secret=SecretStr("s"),
            pricing_file=str(ROOT / "config" / "pricing" / "qwen3.8-27b.json"),
            tenant_id="grant-1",
        ),
        engine_settings(tmp_path, signer_url=SIGNER, discovery_url=DISCOVERY),
    )
    try:
        assert app._price_check.fault() is None  # discovery has not answered
        named = Advertised("qwen2.5-7b-instruct").model_from_discovery(app.settings.chat_app)
        discovered: Any = app.context._metadata
        discovered._models = {app.settings.chat_app: named}
        assert "served by qwen2.5-7b-instruct" in (app._price_check.fault() or "")
        backend: Any = app.backend
        assert backend._refuses() is not None
    finally:
        await app.stop()


async def test_runtime_picks_the_streaming_adapter_when_the_engine_streams(tmp_path: Path) -> None:
    from chatlpt.adapters.engine import StreamingEngineChat

    settings = Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path}/app.db",
        session_secret=SecretStr("s"),
        pricing_file=str(ROOT / "config" / "pricing" / "qwen3.8-27b.json"),
        tenant_id="grant-1",
    )
    app = await Application.from_settings(
        settings, engine_settings(tmp_path, signer_url=SIGNER, discovery_url=DISCOVERY)
    )
    try:
        assert isinstance(app.backend, StreamingEngineChat)
    finally:
        await app.stop()


async def test_a_failure_while_building_closes_what_was_opened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from chatlpt.errors import InvalidRequest
    from chatlpt.runtime import app as app_module
    from chatlpt.store import SqlStore

    closed: list[SqlStore] = []
    close = SqlStore.close

    async def recording_close(self: SqlStore) -> None:
        closed.append(self)
        await close(self)

    built: list[ActorApi] = []
    build = app_module.build_engine

    async def recording_build(*args: Any, **kwargs: Any) -> Any:
        result = await build(*args, **kwargs)
        if result is not None:
            built.append(result[0])
        return result

    monkeypatch.setattr(SqlStore, "close", recording_close)

    def no_images_dir(root: Path) -> None:  # fails after the store and the engine are open
        raise InvalidRequest("images directory")

    monkeypatch.setattr(app_module, "build_engine", recording_build)
    monkeypatch.setattr(app_module, "LocalImageFiles", no_images_dir)
    settings = Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path}/app.db",
        session_secret=SecretStr("s"),
        tenant_id="grant-1",
    )
    with pytest.raises(InvalidRequest, match="images directory"):
        await Application.from_settings(
            settings, engine_settings(tmp_path, signer_url=SIGNER, discovery_url=DISCOVERY)
        )
    assert len(closed) == 1
    with pytest.raises(RuntimeError, match="engine is stopped"):
        await built[0].start()


async def test_stop_runs_every_step_when_one_fails(caplog: pytest.LogCaptureFixture) -> None:
    class StuckEngine(FakeEngine):
        async def stop(self) -> None:
            raise RuntimeError("stuck")

    class Recording(MemoryStore):
        closed = False

        async def close(self) -> None:
            self.closed = True

    store = Recording()
    app = Application(
        Settings(session_secret=SecretStr("s")),
        store=store,
        backend=None,
        clock=FixedClock(),
        hasher=PlainHasher(),
        prices=StaticPrices(),
        oauth={},
        engine=StuckEngine(),
    )
    await app.stop()
    assert store.closed
    assert [r.event for r in caplog.records if r.levelname == "ERROR"] == ["app.stop_failed"]  # type: ignore[attr-defined]


async def test_stopping_twice_is_harmless(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    settings = Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path}/app.db",
        session_secret=SecretStr("s"),
        pricing_file=str(ROOT / "config" / "pricing" / "qwen3.8-27b.json"),
    )
    app = await Application.from_settings(
        settings,
        engine_settings(tmp_path, signer_url=SIGNER, discovery_url=DISCOVERY),  # an engine to stop twice
    )
    await app.start()
    await app.stop()  # the HTTP lifespan's stop
    await app.stop()  # then the CLI's finally
    assert not [r for r in caplog.records if r.levelname == "ERROR"]


@pytest.mark.parametrize("tools", [True, False])
async def test_background_pictures_are_collected_even_with_the_picture_tool_turned_off(
    tmp_path: Path, tools: bool
) -> None:
    settings = Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path}/app.db",
        session_secret=SecretStr("s"),
        pricing_file=str(ROOT / "config" / "pricing" / "qwen3.8-27b.json"),
        images_dir=str(tmp_path / "images"),
        tenant_id="grant-1",
        tools_enabled=tools,
    )
    app = await Application.from_settings(
        settings, engine_settings(tmp_path, signer_url=SIGNER, discovery_url=DISCOVERY)
    )
    try:
        offer = app.background.offer()
        assert not offer.available and "no runner advertises text-to-image" in (offer.reason or "")
        assert offer.price.amount == Decimal("0.005")  # the configured picture app's (D41)
    finally:
        await app.stop()


async def test_the_app_settles_background_pictures_by_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    from chatlpt.contracts import NewPicture, NewUser
    from chatlpt.services import background
    from chatlpt.testing import MemoryImageFiles, ScriptedPictureJobs, StaticImagePrices

    monkeypatch.setattr(background, "POLL_S", 0.01)
    store, engine = MemoryStore(), ScriptedPictureJobs()
    app = Application(
        Settings(session_secret=SecretStr("s")),
        store=store,
        backend=None,
        clock=FixedClock(),
        hasher=PlainHasher(),
        prices=StaticPrices(),
        oauth={},
        image_files=MemoryImageFiles(),
        image_prices=StaticImagePrices(),
        picture_jobs=engine,
    )
    await app.start()
    try:
        user = await app.auth.signup(NewUser(email="a@example.com", password="correct horse"))
        await app.background.ask(user, NewPicture(prompt="a fox"))
        engine.draw()
        for _ in range(200):
            if store.records:
                break
            await asyncio.sleep(0.01)
    finally:
        await app.stop()
    assert [r.kind for r in store.records.values()] == ["image"]


# -- MCP (D39) --------------------------------------------------------------------------------------


def mcp_settings(tmp_path: Path, **changes: object) -> Settings:
    values: dict[str, object] = {
        "database_url": f"sqlite+aiosqlite:///{tmp_path}/app.db",
        "session_secret": "s",
        "pricing_file": str(ROOT / "config" / "pricing" / "qwen3.8-27b.json"),
        "public_base_url": "https://chat.example",
        "tenant_id": "grant-1",
        "mcp_enabled": True,
        "issuer_client_id": "chatlpt",
        "issuer_client_secret": "its-secret",
    }
    return Settings.model_validate({**values, **changes})


def mcp_engine_settings(tmp_path: Path, **changes: object) -> EngineSettings:
    values: dict[str, object] = {
        "signer_url": SIGNER,
        "discovery_url": DISCOVERY,
        "auth": ("jwt",),
        "jwt_issuer": "https://login.example",
        "jwt_audience": ("chatlpt-rest",),
        "jwt_tenant_id": "grant-1",
        "mcp_resource": "https://chat.example/mcp",
    }
    return engine_settings(tmp_path, **{**values, **changes})


async def test_mcp_is_wired_over_the_same_engine_with_the_tokens_issuer(tmp_path: Path) -> None:
    app = await Application.from_settings(mcp_settings(tmp_path), mcp_engine_settings(tmp_path))
    try:
        assert app.mcp is not None and app.issuer is not None and app.links is not None
        assert app.issuer.issuer == "https://login.example"
        assert app.oauth == {}  # it proves a company account to a signed-in person; it is no way to sign in
        assert app.mcp.engine is app._engine
        assert (app.mcp.engine.authenticator.challenge() or "").startswith("Bearer")
    finally:
        await app.stop()


async def test_mcp_is_off_unless_asked_for(tmp_path: Path) -> None:
    app = await Application.from_settings(
        mcp_settings(tmp_path, mcp_enabled=False), mcp_engine_settings(tmp_path)
    )
    try:
        assert app.mcp is None and app.issuer is None and app.links is None
    finally:
        await app.stop()


@pytest.mark.parametrize(
    ("ours", "engines", "named"),
    [
        ({}, {"auth": ("jwt", "api_keys")}, "LPB_AUTH must be jwt alone"),
        ({}, {"jwt_actor_claim": "email"}, "LPB_JWT_ACTOR_CLAIM"),
        ({}, {"jwt_tenant_id": "grant-2"}, "LPB_JWT_TENANT_ID"),
        (
            {},
            {"mcp_resource": "https://old.example/mcp"},
            "LPB_MCP_RESOURCE must be https://chat.example/mcp",
        ),
        ({"issuer_client_secret": None}, {}, "CHATLPT_ISSUER_CLIENT_SECRET"),
        ({"tenant_id": None}, {}, "CHATLPT_TENANT_ID"),
        ({}, {"signer_url": None}, "LPB_SIGNER_URL"),
    ],
)
async def test_half_configured_mcp_does_not_start(
    tmp_path: Path, ours: dict[str, object], engines: dict[str, object], named: str
) -> None:
    with pytest.raises(ValueError, match=named):
        await Application.from_settings(
            mcp_settings(tmp_path, **ours), mcp_engine_settings(tmp_path, **engines)
        )
    assert not (tmp_path / "app.db").exists()  # refused before anything is opened


async def test_a_claim_may_name_each_tokens_tenant(tmp_path: Path) -> None:
    by_claim = mcp_engine_settings(tmp_path, jwt_tenant_id=None, jwt_tenant_claim="org", jwt_leeway_s=5)
    app = await Application.from_settings(mcp_settings(tmp_path), by_claim)
    try:
        assert app.issuer._tenant == TenantClaim("org", "grant-1")  # type: ignore[union-attr]
        assert app.issuer._leeway_s == 5  # type: ignore[union-attr]  # ID tokens as the engine's own
    finally:
        await app.stop()


# -- company sign-in (D43) ---------------------------------------------------------------------------


async def test_company_sign_in_needs_neither_mcp_nor_a_signer(tmp_path: Path) -> None:
    settings = mcp_settings(tmp_path, mcp_enabled=False, sign_in="company", google_client_id="g",
                            google_client_secret="g")  # fmt: skip
    app = await Application.from_settings(
        settings, mcp_engine_settings(tmp_path, mcp_resource=None, signer_url=None)
    )
    try:
        assert app.company is not None and app.issuer is not None and app.mcp is None and app.backend is None
        assert app.oauth == {}  # Google is configured, and still no way in
    finally:
        await app.stop()


@pytest.mark.parametrize(
    ("ours", "engines", "named"),
    [
        ({}, None, "LPB_DISCOVERY_URL"),
        ({"tenant_id": None}, {}, "CHATLPT_TENANT_ID"),
        ({"issuer_client_id": None}, {}, "CHATLPT_ISSUER_CLIENT_ID"),
        ({}, {"auth": ("api_keys",)}, "LPB_AUTH must be jwt alone"),
        ({}, {"jwt_tenant_id": "grant-2"}, "LPB_JWT_TENANT_CLAIM"),
        ({}, {"jwt_actor_claim": "email"}, "LPB_JWT_ACTOR_CLAIM"),
    ],
)
async def test_half_configured_company_sign_in_does_not_start(
    tmp_path: Path, ours: dict[str, object], engines: dict[str, object] | None, named: str
) -> None:
    settings = mcp_settings(tmp_path, mcp_enabled=False, sign_in="both", **ours)
    engine = None if engines is None else mcp_engine_settings(tmp_path, **engines)
    with pytest.raises(ValueError, match=f"CHATLPT_SIGN_IN=both.*{named}"):
        await Application.from_settings(settings, engine)
    assert not (tmp_path / "app.db").exists()


async def test_mcp_without_an_engine_does_not_start(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="LPB_DISCOVERY_URL"):
        await Application.from_settings(mcp_settings(tmp_path), None)
