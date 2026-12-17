"""Routes: health, accounts, CSRF, conversations, the SSE reply, usage and admin."""

import json
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import httpx
import pytest

from chatlpt.contracts import JobFailure, Money, ReplyChunk, ToolCall, WholesaleCost
from chatlpt.runtime import Application
from chatlpt.testing import MemoryStore, ScriptedBackend
from tests.http.conftest import drawing, drawing_behind, signup


async def test_health_without_engine_is_honest(client: httpx.AsyncClient) -> None:
    assert (await client.get("/healthz")).json() == {"status": "ok"}
    ready = await client.get("/readyz")
    assert ready.status_code == 200
    body = ready.json()
    assert body["ready"] and body["engine_configured"] and body["chat_available"]


async def test_signup_login_me_logout(client: httpx.AsyncClient) -> None:
    me = await signup(client, "alice@example.com")
    assert (await client.get("/api/auth/me")).json()["id"] == me["id"]
    assert (await client.post("/api/auth/logout")).status_code == 204
    assert (await client.get("/api/auth/me")).status_code == 401
    login = await client.post(
        "/api/auth/login", json={"email": "alice@example.com", "password": "correct horse"}
    )
    assert login.status_code == 200 and login.json()["email"] == "alice@example.com"
    bad = await client.post("/api/auth/login", json={"email": "alice@example.com", "password": "nope"})
    assert bad.status_code == 401 and bad.json()["error"]


async def test_state_changes_need_the_csrf_header(client: httpx.AsyncClient) -> None:
    await signup(client, "alice@example.com")
    response = await client.post("/api/conversations", headers={"x-chatlpt": ""})
    assert response.status_code == 401
    assert (await client.get("/api/conversations", headers={"x-chatlpt": ""})).status_code == 200


async def test_conversation_lifecycle_and_sse_reply(
    client: httpx.AsyncClient, backend: ScriptedBackend
) -> None:
    await signup(client, "alice@example.com")
    created = await client.post("/api/conversations")
    assert created.status_code == 201
    conversation_id = created.json()["id"]
    async with client.stream(
        "POST", f"/api/conversations/{conversation_id}/messages", json={"content": "Hello"}
    ) as stream:
        assert stream.status_code == 200 and stream.headers["content-type"].startswith("text/event-stream")
        frames = (await stream.aread()).decode().strip().split("\n\n")
    events = [json.loads(frame.split("\ndata: ", 1)[1]) for frame in frames]
    assert [e["type"] for e in events] == ["start", "content", "done"]
    # 12 prompt * $0.50/M + 6 completion * $3.00/M = $0.000024
    assert events[-1]["message"]["retail"]["amount"] == "0.000024"
    detail = await client.get(f"/api/conversations/{conversation_id}")
    assert detail.status_code == 200
    assert [m["role"] for m in detail.json()["messages"]] == ["user", "assistant"]
    assert detail.json()["conversation"]["title"] == "Hello" and detail.json()["totals"]["replies"] == 1
    renamed = await client.patch(f"/api/conversations/{conversation_id}", json={"title": "Greeting"})
    assert renamed.json()["title"] == "Greeting"
    usage = await client.get("/api/usage/me")
    assert usage.json()["replies"] == 1
    assert (await client.delete(f"/api/conversations/{conversation_id}")).status_code == 204
    assert (await client.get(f"/api/conversations/{conversation_id}")).status_code == 404
    assert len(backend.calls) == 1


def told_by_the_engine(message: str) -> list[JobFailure]:
    recoveries = ("retry", "resume", "check", "fix_request", "admin", "final")
    return [JobFailure(category="payment", recovery=recovery, message=message) for recovery in recoveries]


@pytest.mark.parametrize("admin", [False, True])
async def test_what_the_network_charges_is_on_the_admin_page_and_nowhere_else(
    client: httpx.AsyncClient,
    application: Application,
    backend: ScriptedBackend,
    store: MemoryStore,
    tmp_path: Path,
    admin: bool,
) -> None:
    """D42: a user sees only what they pay. Read from the bodies whole, so a field added later is caught."""
    me = await signup(client, "alice@example.com")
    await store.set_admin(UUID(me["id"]), admin)
    conversation_id = (await client.post("/api/conversations")).json()["id"]
    reply = await client.post(f"/api/conversations/{conversation_id}/messages", json={"content": "Hello"})
    charged = Money(amount=Decimal("0.0777"), currency="USD")
    backend.costs[backend.job_ids[0]] = WholesaleCost(status="delivered", amount=charged)
    bodies = [reply.text]
    paths = [
        f"/api/conversations/{conversation_id}",
        "/api/conversations",
        "/api/usage/me",
        "/api/model",
        "/api/jobs",
        "/api/jobs/pictures",
    ]
    engine = drawing_behind(application, tmp_path)
    for failure in (None, *told_by_the_engine("a price of 0.0777 is above the allowance")):
        asked = await client.post("/api/jobs/pictures", json={"prompt": "a fox"})
        assert asked.status_code == 202
        bodies.append(asked.text)
        if failure is None:
            engine.draw()
        else:
            engine.move("failed", failure=failure)
        await application.background.settle()
    paths += [f"/api/jobs/{job['id']}" for job in (await client.get("/api/jobs")).json()["jobs"]]
    assert len(paths) == 6 + 1 + 1 + 6  # the reply, the picture, and a failure of each recovery
    for path in paths:
        answer = await client.get(path)
        assert answer.status_code == 200
        bodies.append(answer.text)
    for body in bodies:
        assert "0.0777" not in body and "wholesale" not in body and "network_" not in body
        assert "allowance" not in body
    everyone = await client.get("/api/admin/users")
    if admin:
        assert everyone.json()[0]["totals"]["wholesale"]["amount"] == "0.0777"
    else:
        assert everyone.status_code == 403 and "0.0777" not in everyone.text


async def test_users_cannot_see_each_others_conversations(client: httpx.AsyncClient) -> None:
    await signup(client, "alice@example.com")
    conversation_id = (await client.post("/api/conversations")).json()["id"]
    await client.post("/api/auth/logout")
    await signup(client, "bob@example.com")
    assert (await client.get(f"/api/conversations/{conversation_id}")).status_code == 404
    assert (
        await client.post(f"/api/conversations/{conversation_id}/messages", json={"content": "x"})
    ).status_code == 404


async def test_model_endpoint_reports_availability_and_prices(
    client: httpx.AsyncClient, backend: ScriptedBackend
) -> None:
    await signup(client, "alice@example.com")
    model = await client.get("/api/model")
    assert model.json()["chat_available"] and model.json()["prices"]["input_per_m"] == "0.50"
    backend.available = (False, "stale discovery")
    assert (await client.get("/api/model")).json()["reason"] == "stale discovery"


async def test_admin_routes_require_an_admin(client: httpx.AsyncClient, application: Application) -> None:
    await signup(client, "alice@example.com")
    assert (await client.get("/api/admin/users")).status_code == 403
    await client.post("/api/auth/logout")
    admin = await signup(client, "admin@example.com")
    assert (await client.get("/api/admin/users")).status_code == 403  # signing up never makes an admin
    await application.auth.set_admin("admin@example.com", True, allow_unverified=True)  # `chatlpt make-admin`
    rows = await client.get("/api/admin/users")
    assert rows.status_code == 200 and {r["user"]["email"] for r in rows.json()} == {
        "alice@example.com",
        "admin@example.com",
    }
    alice_id = next(r["user"]["id"] for r in rows.json() if r["user"]["email"] == "alice@example.com")
    disabled = await client.post(f"/api/admin/users/{alice_id}/disabled", json={"disabled": True})
    assert disabled.json()["disabled"] is True
    assert (
        await client.post(f"/api/admin/users/{admin['id']}/disabled", json={"disabled": True})
    ).status_code == 403


async def test_providers_lists_nothing_when_unconfigured(client: httpx.AsyncClient) -> None:
    ways = (await client.get("/api/auth/providers")).json()
    assert (ways["providers"], ways["allow_signup"]) == ([], True)
    assert (await client.get("/api/auth/oauth/google/start")).status_code == 404


async def test_patch_thinking_and_continue_route(client: httpx.AsyncClient, backend: ScriptedBackend) -> None:
    from chatlpt.contracts import ReplyChunk, TokenUsage

    await signup(client, "alice@example.com")
    conversation_id = (await client.post("/api/conversations")).json()["id"]
    assert (await client.patch(f"/api/conversations/{conversation_id}", json={})).status_code == 400
    updated = await client.patch(
        f"/api/conversations/{conversation_id}", json={"thinking": "high", "title": "Deep"}
    )
    assert updated.json()["thinking"] == "high" and updated.json()["title"] == "Deep"
    assert (
        await client.patch(f"/api/conversations/{conversation_id}", json={"thinking": "huge"})
    ).status_code == 422

    backend.script = [
        ReplyChunk(kind="content", text="half"),
        ReplyChunk(kind="usage", usage=TokenUsage(prompt_tokens=1, completion_tokens=2)),
        ReplyChunk(kind="done", finish_reason="length"),
    ]
    async with client.stream(
        "POST", f"/api/conversations/{conversation_id}/messages", json={"content": "go"}
    ) as stream:
        frames = (await stream.aread()).decode().strip().split("\n\n")
    first_id = json.loads(frames[-1].split("\ndata: ", 1)[1])["message"]["id"]
    backend.script = [
        ReplyChunk(kind="content", text=" and rest"),
        ReplyChunk(kind="done", finish_reason="stop"),
    ]
    async with client.stream(
        "POST", f"/api/conversations/{conversation_id}/messages/{first_id}/continue"
    ) as stream:
        assert stream.status_code == 200
        frames = (await stream.aread()).decode().strip().split("\n\n")
    events = [json.loads(f.split("\ndata: ", 1)[1]) for f in frames]
    assert [e["type"] for e in events] == ["start", "content", "done"]
    assert events[-1]["message"]["continues_message_id"] == first_id
    detail = await client.get(f"/api/conversations/{conversation_id}")
    assert [m["role"] for m in detail.json()["messages"]] == ["user", "assistant", "assistant"]


async def test_image_route_serves_the_owner_only(
    client: httpx.AsyncClient, application, backend: ScriptedBackend, tmp_path
) -> None:  # type: ignore[no-untyped-def]
    drawing(application, tmp_path)
    await signup(client, "alice@example.com")
    conversation_id = (await client.post("/api/conversations")).json()["id"]
    model = (await client.get("/api/model")).json()
    assert model["images_available"] is True and model["thinking_available"] is True
    backend.scripts = [
        [
            ReplyChunk(
                kind="tool_call", tool_call=ToolCall(id="c", name="generate_image", arguments={"prompt": "p"})
            ),
            ReplyChunk(kind="done", finish_reason="tool_calls"),
        ],
        [ReplyChunk(kind="content", text="caption"), ReplyChunk(kind="done", finish_reason="stop")],
    ]
    async with client.stream(
        "POST", f"/api/conversations/{conversation_id}/messages", json={"content": "draw"}
    ) as stream:
        frames = (await stream.aread()).decode().strip().split("\n\n")
    events = [json.loads(f.split("\ndata: ", 1)[1]) for f in frames]
    assert [e["type"] for e in events] == ["start", "tool_call", "image", "done", "start", "content", "done"]
    image_id = events[2]["image"]["id"]
    served = await client.get(f"/api/images/{image_id}")
    assert (
        served.status_code == 200
        and served.content.startswith(b"\xff\xd8")
        and served.headers["content-type"] == "image/jpeg"
        and served.headers["x-content-type-options"] == "nosniff"
    )
    # a row kept before only image types were taken is served as bytes, never as a page
    image, path = application.store.images[UUID(image_id)]
    application.store.images[UUID(image_id)] = (image.model_copy(update={"content_type": "text/html"}), path)
    old = await client.get(f"/api/images/{image_id}")
    assert old.headers["content-type"] == "application/octet-stream"
    detail = await client.get(f"/api/conversations/{conversation_id}")
    kinds = [(m["kind"], len(m["images"])) for m in detail.json()["messages"]]
    assert kinds == [("text", 0), ("tool_call", 1), ("text", 0)]
    await client.post("/api/auth/logout")
    await signup(client, "bob@example.com")
    assert (await client.get(f"/api/images/{image_id}")).status_code == 404


async def test_clearing_history_by_age_or_all(client: httpx.AsyncClient, application: Application) -> None:
    await signup(client, "hist@example.com")
    ids = [(await client.post("/api/conversations")).json()["id"] for _ in range(3)]
    assert (await client.delete("/api/conversations")).status_code == 400  # say which
    assert (
        await client.delete("/api/conversations", params={"older_than_days": 30, "all": True})
    ).status_code == 400
    application.clock.advance(days=45)  # type: ignore[attr-defined]
    fresh = (await client.post("/api/conversations")).json()["id"]
    old = await client.delete("/api/conversations", params={"older_than_days": 30})
    assert old.json() == {"deleted": 3}
    remaining = [c["id"] for c in (await client.get("/api/conversations")).json()]
    assert remaining == [fresh] and not set(ids) & set(remaining)
    assert (await client.delete("/api/conversations", params={"all": True})).json() == {"deleted": 1}
    assert (await client.get("/api/conversations")).json() == []
