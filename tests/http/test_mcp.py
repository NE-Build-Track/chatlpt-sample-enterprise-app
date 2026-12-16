"""ChatLPT over MCP (D39): whose token it is, what it may do, and what a tool call leaves behind.

The token check, the gate and the tools are the engine's own, driven with the MCP SDK's client. Only the
company's sign-in (``StubIssuer``) and the chat model (``ScriptedBackend``) are stand-ins.
"""

import asyncio
import functools
import json
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import httpx
import httpx2
import pytest
from livepeer_builder import AccessDenied, ActorContext, AuthProvenance, AuthRequest, EngineSettings
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from pydantic import SecretStr

from chatlpt.adapters.engine_auth import LinkedUserAuthenticator
from chatlpt.adapters.oauth import IssuerAccounts, TenantClaim
from chatlpt.config import Settings
from chatlpt.contracts import (
    IssuerIdentity,
    Money,
    NewUser,
    ReplyChunk,
    TokenUsage,
    ToolCall,
    User,
    WholesaleCost,
)
from chatlpt.errors import ReplyFailed
from chatlpt.http import create_app
from chatlpt.http.mcp import ENGINE_TOOLS
from chatlpt.runtime import Application, McpHost
from chatlpt.runtime.engine import build_engine
from chatlpt.services.company import CompanySignIn
from chatlpt.testing import FixedClock, MemoryStore, PlainHasher, ScriptedBackend, StaticPrices
from tests.http.conftest import HEADERS, drawing, signup
from tests.issuer import StubIssuer

BASE = "http://localhost:3050"
MCP_URL = BASE + "/mcp"
TENANT = "chatlpt"


@pytest.fixture(scope="module")
def idp() -> Iterator[StubIssuer]:
    issuer = StubIssuer()
    yield issuer
    issuer.close()


class Served:
    """One running ChatLPT: the website's client, and an MCP client for any token."""

    def __init__(self, app: Application, api: Any, store: MemoryStore, idp: StubIssuer) -> None:
        self.app, self.api, self.store, self.idp = app, api, store, idp

    def web(self) -> httpx.AsyncClient:
        transport = httpx.ASGITransport(app=self.api)
        return httpx.AsyncClient(transport=transport, base_url=BASE, headers=HEADERS)

    async def post(self, token: str | None) -> httpx.Response:
        """One bare MCP request, to read the gate's refusal."""
        headers = {} if token is None else {"Authorization": f"Bearer {token}"}
        async with self.web() as http:
            return await http.post(
                "/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "ping"}
            )

    @asynccontextmanager
    async def mcp(self, token: str) -> AsyncIterator[Client]:
        transport = httpx2.ASGITransport(app=self.api)
        headers = {"Authorization": f"Bearer {token}"}
        async with (
            httpx2.AsyncClient(transport=transport, base_url=BASE, headers=headers) as http,
            Client(streamable_http_client(MCP_URL, http_client=http)) as client,
        ):
            yield client

    async def person(self, email: str, subject: str) -> User:
        """A ChatLPT user with this company account connected."""
        user = await self.app.auth.signup(NewUser(email=email, password="correct horse"))
        await self.store.link_issuer(user.id, IssuerIdentity(issuer=self.idp.url, subject=subject))
        return user

    def token(self, subject: str, **claims: Any) -> str:
        return self.idp.token(subject, claims.pop("audience", MCP_URL), **claims)


@asynccontextmanager
async def lifespan(api: Any) -> AsyncIterator[None]:
    """In a task of its own, as a server does: the MCP session manager must be left where it was entered."""
    started, stop = asyncio.Event(), asyncio.Event()

    async def hold() -> None:
        async with api.router.lifespan_context(api):
            started.set()
            await stop.wait()

    task = asyncio.create_task(hold())
    await started.wait()
    try:
        yield
    finally:
        stop.set()
        await task


@pytest.fixture
async def served(
    tmp_path: Path, idp: StubIssuer, store: MemoryStore, backend: ScriptedBackend, clock: FixedClock
) -> AsyncIterator[Served]:
    (tmp_path / "index.html").write_text("<html>app</html>")  # the web app's catch-all route is there too
    engine_settings = EngineSettings.model_validate(
        {
            "database_url": f"sqlite+aiosqlite:///{tmp_path}/engine.db",
            "log_json": False,
            "signer_url": "http://signer.test:8937",
            "discovery_url": "http://discovery.test:8939/discovery",
            "auth": ("jwt",),
            "jwt_issuer": idp.url,
            "jwt_audience": ("chatlpt-rest",),
            "jwt_tenant_id": TENANT,
            "jwt_allow_http": True,
            "mcp_resource": MCP_URL,
        }
    )
    built = await build_engine(
        engine_settings,
        apps=frozenset({"a"}),
        approved_hosts=frozenset(),
        clock=clock,
        resolve=functools.partial(LinkedUserAuthenticator, links=store, tenant_id=TENANT),
    )
    assert built is not None
    engine, _ = built
    app = Application(
        Settings(
            session_secret=SecretStr("test-secret"), static_dir=str(tmp_path), public_base_url=BASE + "/"
        ),
        store=store,
        backend=backend,
        clock=clock,
        hasher=PlainHasher(),
        prices=StaticPrices(),
        oauth={},
        mcp=McpHost(engine, engine_settings),
        issuer=IssuerAccounts(idp.url, "chatlpt", "its-secret", allow_http=True),
    )
    api = create_app(app, manage_lifecycle=False)
    async with lifespan(api):
        yield Served(app, api, store, idp)
    await engine.stop()


def structured(result: Any) -> dict[str, Any]:
    assert not result.is_error, result.content
    return dict(result.structured_content)


def refusal(result: Any) -> str:
    assert result.is_error, result.structured_content
    return str(result.content[0].text)


# -- the gate ---------------------------------------------------------------------------------------


async def test_a_request_with_no_token_is_told_where_to_sign_in(served: Served) -> None:
    refused = await served.post(None)
    assert refused.status_code == 401
    document_url = f"{BASE}/.well-known/oauth-protected-resource/mcp"
    assert f'resource_metadata="{document_url}"' in refused.headers["www-authenticate"]
    async with served.web() as http:  # and the web app's catch-all does not answer for that document
        document = (await http.get(document_url)).json()
        assert document["resource"] == MCP_URL and document["authorization_servers"] == [served.idp.url]
        other = await http.get("/.well-known/oauth-authorization-server")
        assert other.status_code == 404 and other.headers["content-type"] == "application/json"
        assert (await http.get("/connect")).text == "<html>app</html>"


@pytest.mark.parametrize(
    "claims", [{"audience": "chatlpt-rest"}, {"exp": 1}, {"iss": "https://other.example"}]
)
async def test_a_token_for_another_service_or_time_is_refused(served: Served, claims: dict[str, Any]) -> None:
    await served.person("ann@example.com", "ann")
    assert (await served.post(served.token("ann", **claims))).status_code == 401


async def test_an_account_that_is_not_connected_may_do_nothing_and_is_told_where_to_connect(
    served: Served, backend: ScriptedBackend
) -> None:
    """By a tool, not by the gate: MCP apps answer a refused sign-in by asking for another one."""
    await served.person("ann@example.com", "ann")
    stranger = served.token("stranger", email="ann@example.com")  # an email proves nothing
    async with served.mcp(stranger) as mcp:
        for tool, arguments in (
            ("chatlpt_ask", {"prompt": "Hi"}),
            ("chatlpt_conversations", {}),
            ("chatlpt_usage", {}),
        ):
            assert f"{BASE}/connect" in refusal(await mcp.call_tool(tool, arguments))
    assert backend.calls == []


async def test_a_disabled_user_and_a_token_that_may_not_spend_are_refused(served: Served) -> None:
    ann = await served.person("ann@example.com", "ann")
    read_only = await served.post(served.token("ann", scope="discover jobs.read"))
    assert read_only.status_code == 403 and "jobs.run" in read_only.json()["detail"]
    await served.store.set_disabled(ann.id, True)
    disabled = await served.post(served.token("ann"))
    assert disabled.status_code == 403 and "disabled" in disabled.json()["detail"]


async def test_another_tenants_token_is_refused_even_for_a_connected_account(store: MemoryStore) -> None:
    """As when the operator starts naming tenants by a claim after accounts were connected (D43)."""
    ann = ActorContext(
        actor_id="ann", tenant_id="rival", permissions=frozenset({"jobs.run"}),
        auth=AuthProvenance(method="jwt", issuer="https://login.example"),
    )  # fmt: skip

    class Verified:
        async def authenticate(self, request: AuthRequest) -> ActorContext:
            return ann

        def challenge(self) -> str | None:
            return None

    user = User(
        id=UUID(int=1), email="ann@example.com", display_name="Ann", is_admin=False, disabled=False,
        created_at=FixedClock().now(),
    )  # fmt: skip
    await store.create_user(user, None)
    await store.link_issuer(user.id, IssuerIdentity(issuer="https://login.example", subject="ann"))
    request = AuthRequest(method="POST", path="/mcp", headers={}, endpoint="mcp")
    with pytest.raises(AccessDenied, match="another tenant"):
        await LinkedUserAuthenticator(Verified(), store, tenant_id=TENANT).authenticate(request)
    actor = await LinkedUserAuthenticator(Verified(), store, tenant_id="rival").authenticate(request)
    assert actor is not None and actor.actor_id == str(user.id)


# -- the tools --------------------------------------------------------------------------------------


async def test_the_tools_are_only_ours(served: Served) -> None:
    """The engine's own show what the network charges, and ``run_job`` would spend with no charge in our
    books (D39). A new one in a later builder-core fails here: add it to ``ENGINE_TOOLS``."""
    ann = await served.person("ann@example.com", "ann")
    await served.store.set_admin(ann.id, True)  # an admin's are the same
    async with served.mcp(served.token("ann")) as mcp:
        names = {tool.name for tool in (await mcp.list_tools()).tools}
        assert names == {"chatlpt_ask", "chatlpt_conversations", "chatlpt_usage"}
        for gone in ENGINE_TOOLS:
            assert "Unknown tool" in refusal(await mcp.call_tool(gone, {}))
        said = mcp.instructions or ""
    assert "chatlpt_ask" in said and not any(gone in said for gone in ENGINE_TOOLS)


async def test_the_engine_sees_the_website_user_with_no_permission(served: Served) -> None:
    """One actor for both, so one allocation. Our tools need nothing of the engine, so an engine tool left
    on the server by mistake could show or spend nothing."""
    ann = await served.person("ann@example.com", "ann")
    gate = served.app.mcp.engine.authenticator  # type: ignore[union-attr]
    actor = await gate.authenticate(
        AuthRequest(
            method="POST",
            path="/mcp",
            headers={"authorization": f"Bearer {served.token('ann')}"},
            endpoint="mcp",
        )
    )
    assert (actor.actor_id, actor.tenant_id, actor.permissions) == (str(ann.id), TENANT, frozenset())


async def test_usage_is_retail_for_a_user_and_both_books_for_an_admin(
    served: Served, backend: ScriptedBackend
) -> None:
    ann = await served.person("ann@example.com", "ann")
    async with served.mcp(served.token("ann")) as mcp:
        asked = structured(await mcp.call_tool("chatlpt_ask", {"prompt": "Hello?"}))
        await mcp.call_tool("chatlpt_ask", {"prompt": "And again?"})  # its network cost is not known yet
        charged = Money(amount=Decimal("0.0021"), currency="USD")
        backend.costs[backend.job_ids[0]] = WholesaleCost(status="delivered", amount=charged)
        answer = await mcp.call_tool("chatlpt_usage", {})
        assert "0.0021" not in str(answer)  # in no form, not only in the field
        usage = structured(answer)
        assert (usage["replies"], Decimal(usage["cost_usd"])) == (2, 2 * Decimal(asked["cost_usd"]))
        assert usage["network"] is None

        await served.store.set_admin(ann.id, True)
        both = structured(await mcp.call_tool("chatlpt_usage", {}))
    assert both == usage | {"network": {"delivered_usd": "0.0021", "failed_usd": "0", "pending": 1}}


async def test_usage_is_the_persons_own(served: Served) -> None:
    """An admin's too: everybody's is on the admin page."""
    await served.person("bob@example.com", "bob")
    ann = await served.person("ann@example.com", "ann")
    await served.store.set_admin(ann.id, True)
    async with served.mcp(served.token("bob")) as mcp:
        await mcp.call_tool("chatlpt_ask", {"prompt": "Hello?"})
    async with served.mcp(served.token("ann")) as mcp:
        usage = structured(await mcp.call_tool("chatlpt_usage", {}))
    assert (usage["replies"], Decimal(usage["cost_usd"])) == (0, 0)


async def test_ask_is_a_normal_reply_of_that_user(
    served: Served, backend: ScriptedBackend, clock: FixedClock, caplog: pytest.LogCaptureFixture
) -> None:
    ann = await served.person("ann@example.com", "ann")
    async with served.mcp(served.token("ann")) as mcp:
        with caplog.at_level("INFO"):
            first = structured(await mcp.call_tool("chatlpt_ask", {"prompt": "Hello?"}))
        clock.advance(minutes=1)
        again = structured(
            await mcp.call_tool(
                "chatlpt_ask", {"prompt": "And again?", "conversation_id": first["conversation_id"]}
            )
        )
        listed = structured(await mcp.call_tool("chatlpt_conversations", {}))["conversations"]
    assert first["text"] == "Hello from the network." and not first["cut_off"] and first["problem"] is None
    assert first["conversation_url"] == f"{BASE}/c/{first['conversation_id']}"
    assert again["conversation_id"] == first["conversation_id"]
    assert [(row["conversation_id"], row["title"]) for row in listed] == [
        (first["conversation_id"], "Hello?")
    ]

    messages = await served.store.list_messages(UUID(first["conversation_id"]))
    assert [m.role for m in messages] == ["user", "assistant", "user", "assistant"]
    charged = messages[1].retail
    assert charged is not None and Decimal(first["cost_usd"]) == charged.amount > 0
    assert [call[0] for call in backend.calls] == [ann.id, ann.id]  # the same payer as on the website
    line = next(r for r in caplog.records if getattr(r, "event", "") == "mcp.tool_call")
    assert (line.user_id, line.tool, line.cost_usd) == (str(ann.id), "chatlpt_ask", first["cost_usd"])  # type: ignore[attr-defined]
    assert line.jobs == [str(backend.job_ids[0])]  # type: ignore[attr-defined]


async def test_another_users_conversation_is_not_found(served: Served, backend: ScriptedBackend) -> None:
    await served.person("ann@example.com", "ann")
    bob = await served.person("bob@example.com", "bob")
    his = await served.app.conversations.create(bob)
    async with served.mcp(served.token("ann")) as mcp:
        refused = await mcp.call_tool("chatlpt_ask", {"prompt": "Hi", "conversation_id": str(his.id)})
        assert "not found" in refusal(refused).lower()
        assert structured(await mcp.call_tool("chatlpt_conversations", {})) == {"conversations": []}
    assert backend.calls == [] and await served.store.list_messages(his.id) == []


async def test_a_reply_that_fails_is_a_tool_error_and_a_cut_one_says_so(
    served: Served, backend: ScriptedBackend
) -> None:
    await served.person("ann@example.com", "ann")
    async with served.mcp(served.token("ann")) as mcp:
        backend.fail_with = ReplyFailed("the network refused it", payment_sent=False)
        assert "the network refused it" in refusal(await mcp.call_tool("chatlpt_ask", {"prompt": "Hi"}))
        backend.fail_with = None
        backend.script = [
            ReplyChunk(kind="content", text="Half an ans"),
            ReplyChunk(kind="done", finish_reason="length"),
        ]
        assert structured(await mcp.call_tool("chatlpt_ask", {"prompt": "Hi"}))["cut_off"]


@pytest.mark.parametrize("second_fails", [False, True])
async def test_pictures_come_back_as_links_and_every_charge_is_in_the_cost(
    served: Served, backend: ScriptedBackend, tmp_path: Path, second_fails: bool
) -> None:
    """A picture drawn before the reply failed was charged, so it is in the answer and in its cost."""
    await served.person("ann@example.com", "ann")
    pictures = drawing(served.app, tmp_path)
    draw = pictures.generate

    async def generate(*args: Any, **kwargs: Any) -> Any:
        result = await draw(*args, **kwargs)
        if second_fails:
            pictures.fail_with = ReplyFailed("the second was refused", payment_sent=False)
        return result

    pictures.generate = generate  # type: ignore[method-assign]
    tokens = ReplyChunk(kind="usage", usage=TokenUsage(prompt_tokens=12, completion_tokens=6))
    calls = [ToolCall(id=str(n), name="generate_image", arguments={"prompt": f"p{n}"}) for n in (1, 2)]
    backend.scripts = [
        [*(ReplyChunk(kind="tool_call", tool_call=c) for c in calls), tokens, ReplyChunk(kind="done")],
        [ReplyChunk(kind="content", text="Two cats."), tokens, ReplyChunk(kind="done", finish_reason="stop")],
    ]
    async with served.mcp(served.token("ann")) as mcp:
        answer = structured(await mcp.call_tool("chatlpt_ask", {"prompt": "Draw two cats"}))
    assert len(answer["images"]) == (1 if second_fails else 2)
    assert all(link.startswith(BASE + "/api/images/") for link in answer["images"])
    assert answer["text"] == ("" if second_fails else "Two cats.")
    assert answer["problem"] == ("the second was refused" if second_fails else None)
    booked = sum(record.retail.amount for record in served.store.records.values())
    assert Decimal(answer["cost_usd"]) == booked > 0


# -- connecting -------------------------------------------------------------------------------------


async def connect(served: Served, web: httpx.AsyncClient, account: dict[str, Any]) -> httpx.Response:
    """The round trip of the Connect page, with the company account the person signs in with there."""
    started = await web.post("/api/connect/start")
    assert started.status_code == 200, started.text
    asked = urlsplit(started.json()["url"])
    query = parse_qs(asked.query)
    assert asked.geturl().startswith(served.idp.url + "/authorize?")
    assert query["redirect_uri"] == [BASE + "/api/connect/callback"] and query["code_challenge_method"] == [
        "S256"
    ]
    return await web.get("/api/connect/callback", params=served.idp.sign_in(asked.geturl(), account))


async def test_a_person_connects_uses_and_disconnects_their_account(served: Served) -> None:
    async with served.web() as web:
        me = await signup(web, "ann@example.com")
        assert (await web.get("/api/connect")).json() == {"mcp_url": MCP_URL, "account": None}
        back = await connect(served, web, {"sub": "ann-7", "email": "ann@corp.example"})
        assert (back.status_code, back.headers["location"]) == (302, "/connect")
        account = {"email": "ann@corp.example", "can_disconnect": True}
        assert (await web.get("/api/connect")).json()["account"] == account
        sent = served.idp.exchanges[-1]
        assert sent["code_verifier"] and sent["redirect_uri"] == BASE + "/api/connect/callback"
        async with served.mcp(served.token("ann-7")) as mcp:
            asked = structured(await mcp.call_tool("chatlpt_ask", {"prompt": "Hi"}))
        mine = (await web.get(f"/api/conversations/{asked['conversation_id']}")).json()
        assert mine["conversation"]["user_id"] == me["id"]  # on the website, as theirs
        assert (await web.delete("/api/connect")).status_code == 204
        assert (await web.get("/api/connect")).json()["account"] is None
    async with served.mcp(served.token("ann-7")) as mcp:  # at once, with the token it already holds
        assert "/connect" in refusal(await mcp.call_tool("chatlpt_conversations", {}))


async def test_the_newest_proof_of_an_account_wins(served: Served, caplog: pytest.LogCaptureFixture) -> None:
    async with served.web() as first, served.web() as second:
        ann = await signup(first, "ann@example.com")
        await signup(second, "ann.b@example.com")
        await connect(served, first, {"sub": "ann-7"})
        with caplog.at_level("INFO"):
            await connect(served, second, {"sub": "ann-7"})
        assert (await first.get("/api/connect")).json()["account"] is None
        assert (await second.get("/api/connect")).json()["account"]["email"] is None
    line = next(r for r in caplog.records if getattr(r, "event", "") == "auth.issuer_linked")
    assert line.moved_from == ann["id"]  # type: ignore[attr-defined]


async def test_an_account_that_signs_in_here_itself_is_not_connected_to_another(served: Served) -> None:
    mine = IssuerIdentity(issuer=served.idp.url, subject="ann-7", email="ann@corp.example")
    ann = await CompanySignIn(served.store, FixedClock()).sign_in(mine)
    async with served.web() as web:
        await signup(web, "eve@example.com")
        back = await connect(served, web, {"sub": "ann-7"})
        assert back.headers["location"] == "/connect?error=taken"
    assert await served.store.user_by_issuer(served.idp.url, "ann-7") == ann


async def test_an_account_made_by_company_sign_in_is_closed_while_that_sign_in_is_off(served: Served) -> None:
    """This ChatLPT signs people in with its own accounts (the default): one company sign-in made before it
    was turned off has no way in, over MCP either, until it is turned on again (D43)."""
    mine = IssuerIdentity(issuer=served.idp.url, subject="ann-7", email="ann@corp.example")
    await CompanySignIn(served.store, FixedClock()).sign_in(mine)
    assert served.app.company is None
    async with served.mcp(served.token("ann-7")) as mcp:
        assert "not offered here now" in refusal(await mcp.call_tool("chatlpt_conversations", {}))


async def test_another_tenants_account_is_not_connected(served: Served) -> None:
    served.app.issuer = IssuerAccounts(
        served.idp.url, "chatlpt", "its-secret", tenant=TenantClaim("org", "corp"), allow_http=True
    )
    async with served.web() as web:
        await signup(web, "ann@example.com")
        back = await connect(served, web, {"sub": "dave-1", "org": "rival"})
        assert back.headers["location"] == "/connect?error=failed"
        assert (await web.get("/api/connect")).json()["account"] is None
        await connect(served, web, {"sub": "ann-7", "org": "corp"})
        assert (await web.get("/api/connect")).json()["account"] is not None
    assert await served.store.user_by_issuer(served.idp.url, "dave-1") is None


async def test_only_the_person_who_began_can_finish(served: Served) -> None:
    async with served.web() as web, served.web() as other:
        await signup(web, "ann@example.com")
        await signup(other, "eve@example.com")
        assert (await other.post("/api/connect/start", headers={"x-chatlpt": "0"})).status_code == 401
        started = await other.post("/api/connect/start")
        eves = served.idp.sign_in(started.json()["url"], {"sub": "eve-1"})
        # Eve's round trip, cookie and all, finished in Ann's browser, would make Eve's tokens act as Ann
        web.cookies.set("chatlpt_oauth", other.cookies["chatlpt_oauth"], domain="localhost.local", path="/")
        back = await web.get("/api/connect/callback", params=eves)
        assert back.headers["location"] == "/connect?error=failed"
        assert (await web.get("/api/connect")).json()["account"] is None


@pytest.mark.parametrize(
    "answer", [{"code": "never-issued"}, {"error": "access_denied"}, {"code": "x", "state": "y"}]
)
async def test_a_sign_in_that_fails_comes_back_with_a_plain_error(
    served: Served, answer: dict[str, str]
) -> None:
    async with served.web() as web:
        assert (await web.get("/api/connect/callback", params=answer)).headers["location"] == (
            "/connect?error=failed"  # nobody is signed in here
        )
        await signup(web, "ann@example.com")
        started = await web.post("/api/connect/start")
        state = parse_qs(urlsplit(started.json()["url"]).query)["state"][0]
        back = await web.get("/api/connect/callback", params={"state": state, **answer})
        assert back.headers["location"] == "/connect?error=failed"


async def test_without_mcp_there_is_nothing_to_connect(client: httpx.AsyncClient) -> None:
    await signup(client, "ann@example.com")
    assert (await client.get("/api/connect")).json() == {"mcp_url": None, "account": None}
    assert (await client.post("/api/connect/start")).status_code == 404
    assert (await client.get("/api/connect/callback")).status_code == 404
    assert (await client.delete("/api/connect")).status_code == 204
    assert json.loads((await client.post("/mcp")).text)["detail"] == "Not Found"
