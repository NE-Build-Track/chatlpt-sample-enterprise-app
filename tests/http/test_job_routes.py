"""The jobs pages over HTTP (D44): asking and leaving, one history, one page a job, and whose it is."""

from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest

from chatlpt.contracts import (
    JobFailure,
    Message,
    ReplyChunk,
    TokenUsage,
    ToolCall,
    VoiceCall,
)
from chatlpt.errors import ReplyFailed
from chatlpt.runtime import Application
from chatlpt.testing import MemoryStore, ScriptedBackend, ScriptedPictureJobs
from tests.http.conftest import drawing, drawing_behind, signup


@pytest.fixture
def engine(application: Application, tmp_path: Path) -> ScriptedPictureJobs:
    return drawing_behind(application, tmp_path)


async def ask(client: httpx.AsyncClient, prompt: str = "a fox") -> dict[str, object]:
    answer = await client.post("/api/jobs/pictures", json={"prompt": prompt})
    assert answer.status_code == 202, answer.text
    return dict(answer.json())


async def say(client: httpx.AsyncClient, text: str = "Hello") -> str:
    chat = (await client.post("/api/conversations")).json()["id"]
    await client.post(f"/api/conversations/{chat}/messages", json={"content": text})
    return str(chat)


async def test_a_picture_is_asked_for_left_alone_and_read_back(
    client: httpx.AsyncClient, application: Application, engine: ScriptedPictureJobs
) -> None:
    await signup(client, "alice@example.com")
    assert (await client.get("/api/jobs/pictures")).json() == {
        "available": True,
        "reason": None,
        "price": {"amount": "0.0075", "currency": "USD"},
    }
    asked = await ask(client)
    assert (asked["mode"], asked["state"], asked["title"]) == ("async", "queued", "a fox")
    assert asked["price"] == {"amount": "0.0075", "currency": "USD"} and asked["retail"] is None
    assert asked["can_cancel"] is True and asked["picture"] is None
    page = f"/api/jobs/{asked['id']}"
    assert (await client.get(f"{page}/picture")).status_code == 404

    engine.move("running", at=application.clock.now())
    await application.background.settle()
    running = (await client.get(page)).json()
    assert (running["state"], running["can_cancel"]) == ("running", False) and running["started_at"]
    assert (await client.post(f"{page}/cancel")).status_code == 409

    engine.draw()
    await application.background.settle()
    done = (await client.get(page)).json()
    assert done["state"] == "succeeded" and done["retail"]["amount"] == "0.0075" and done["price"] is None
    assert done["problem"] is None and done["unavailable"] is None and done["ended_at"]
    served = await client.get(done["picture"])
    assert served.status_code == 200 and served.content == b"\x89PNG the picture"
    assert served.headers["content-type"] == "image/png"
    assert (await client.get("/api/usage/me")).json()["images"] == 1

    application.clock.advance(days=31)  # type: ignore[attr-defined]
    await application.background.expire_old()
    late = (await client.get(page)).json()
    assert late["picture"] is None and "deleted" in late["unavailable"] and late["retail"] is not None
    assert (await client.get(done["picture"])).status_code == 404


async def test_a_waiting_picture_is_cancelled_for_nothing(
    client: httpx.AsyncClient, engine: ScriptedPictureJobs
) -> None:
    await signup(client, "alice@example.com")
    asked = await ask(client)
    cancelled = await client.post(f"/api/jobs/{asked['id']}/cancel")
    assert cancelled.status_code == 200
    body = cancelled.json()
    assert (body["state"], body["retail"], body["problem"], body["can_cancel"]) == (
        "cancelled",
        None,
        None,
        False,
    )


async def test_what_went_wrong_is_in_the_users_words(
    client: httpx.AsyncClient, application: Application, engine: ScriptedPictureJobs
) -> None:
    await signup(client, "alice@example.com")
    asked = await ask(client)
    said = JobFailure(category="capacity", recovery="retry", message="no runner advertises app 'x'")
    engine.move("failed", failure=said)
    await application.background.settle()
    failed = (await client.get(f"/api/jobs/{asked['id']}")).json()
    assert failed["problem"] == {
        "title": "Nothing was free to run it",
        "what": "Nothing ran.",
        "next_step": "Ask again in a few minutes.",
    }
    assert failed["retail"] is None


@pytest.mark.parametrize("prompt", ["", "   ", "x" * 4001])
async def test_a_prompt_must_say_something(
    client: httpx.AsyncClient, engine: ScriptedPictureJobs, prompt: str
) -> None:
    await signup(client, "alice@example.com")
    assert (await client.post("/api/jobs/pictures", json={"prompt": prompt})).status_code == 422
    assert engine.submitted == []


async def test_without_a_picture_app_nothing_is_asked_or_kept(client: httpx.AsyncClient) -> None:
    await signup(client, "alice@example.com")
    assert (await client.get("/api/jobs/pictures")).json()["available"] is False
    refused = await client.post("/api/jobs/pictures", json={"prompt": "a fox"})
    assert refused.status_code == 503 and refused.headers["retry-after"]
    assert (await client.get("/api/jobs")).json() == {"jobs": [], "next": None}


async def test_a_job_is_its_owners_and_writes_need_the_header(
    client: httpx.AsyncClient, engine: ScriptedPictureJobs, application: Application
) -> None:
    assert (await client.get("/api/jobs")).status_code == 401
    assert (await client.post("/api/jobs/pictures", json={"prompt": "a fox"})).status_code == 401
    await signup(client, "alice@example.com")
    picture = await ask(client)
    await say(client)
    mine = [job["id"] for job in (await client.get("/api/jobs")).json()["jobs"]]
    assert len(mine) == 2
    engine.draw()
    await application.background.settle()
    for path in ("/api/jobs/pictures", f"/api/jobs/{picture['id']}/cancel"):
        bare = await client.post(path, json={"prompt": "a fox"}, headers={"x-chatlpt": ""})
        assert bare.status_code == 401
    await client.post("/api/auth/logout")

    await signup(client, "bob@example.com")
    assert (await client.get("/api/jobs")).json()["jobs"] == []
    for job in [*mine, str(uuid4())]:
        assert (await client.get(f"/api/jobs/{job}")).status_code == 404
        assert (await client.get(f"/api/jobs/{job}/picture")).status_code == 404
        assert (await client.post(f"/api/jobs/{job}/cancel")).status_code == 404
        assert (await client.get("/api/jobs", params={"before": job})).status_code == 404


async def test_the_list_is_paged(
    client: httpx.AsyncClient, application: Application, engine: ScriptedPictureJobs
) -> None:
    await signup(client, "alice@example.com")
    asked = []
    for number in range(31):
        application.clock.advance(seconds=1)  # type: ignore[attr-defined]
        asked.append((await ask(client, f"fox {number}"))["id"])
    first = (await client.get("/api/jobs")).json()
    rest = (await client.get("/api/jobs", params={"before": first["next"]})).json()
    assert [job["id"] for job in first["jobs"] + rest["jobs"]] == asked[::-1]
    assert len(rest["jobs"]) == 1 and rest["next"] is None


async def test_a_reply_and_the_picture_it_drew_are_two_jobs(
    client: httpx.AsyncClient, application: Application, backend: ScriptedBackend, tmp_path: Path
) -> None:
    drawing(application, tmp_path)
    await signup(client, "alice@example.com")
    draw = ToolCall(id="c", name="generate_image", arguments={"prompt": "a red fox"})
    backend.scripts = [
        [ReplyChunk(kind="tool_call", tool_call=draw), ReplyChunk(kind="done", finish_reason="tool_calls")],
        [
            ReplyChunk(kind="content", text="A fox."),
            ReplyChunk(kind="usage", usage=TokenUsage(prompt_tokens=10, completion_tokens=2)),
            ReplyChunk(kind="done", finish_reason="stop"),
        ],
    ]
    chat = await say(client, "draw a fox")
    jobs = (await client.get("/api/jobs")).json()["jobs"]
    by_kind = {}
    for job in jobs:
        assert job["mode"] == "immediate" and job["conversation_id"] == chat and job["job_id"]
        by_kind.setdefault(job["kind"], []).append((await client.get(f"/api/jobs/{job['id']}")).json())
    [drawn] = by_kind["image"]
    assert drawn["title"] == "a red fox" and (await client.get(drawn["picture"])).status_code == 200
    asking = next(j for j in by_kind["chat"] if j["text"] is None)
    assert "job of its own" in asking["unavailable"] and asking["usage"] is None  # none was reported
    caption = next(j for j in by_kind["chat"] if j["text"])
    assert caption["text"] == "A fox." and caption["usage"]["prompt_tokens"] == 10

    application.clock.advance(days=31)  # type: ignore[attr-defined]
    await application.images.expire_old()
    late = (await client.get(f"/api/jobs/{drawn['id']}")).json()
    assert late["picture"] is None and "deleted" in late["unavailable"]

    await client.delete(f"/api/conversations/{chat}")
    left = (await client.get("/api/jobs")).json()["jobs"]
    assert {job["title"] for job in left} == {"A deleted chat"}  # what was paid for stays
    for job in left:
        detail = (await client.get(f"/api/jobs/{job['id']}")).json()
        assert detail["retail"] is not None and detail["text"] is None
        if job["kind"] == "chat":
            assert "chat was deleted" in detail["unavailable"]


async def test_a_reply_that_failed_says_why_by_category_and_recovery(
    client: httpx.AsyncClient, backend: ScriptedBackend
) -> None:
    await signup(client, "alice@example.com")
    backend.fail_with = ReplyFailed("HTTP 500 from https://runner.test", payment_sent=True, job_id=uuid4())
    backend.fail_with.failure = JobFailure(category="execution", recovery="final")
    await say(client)
    [job] = (await client.get("/api/jobs")).json()["jobs"]
    failed = await client.get(f"/api/jobs/{job['id']}")
    assert failed.json()["problem"]["title"] == "It did not finish" and "runner.test" not in failed.text
    assert failed.json()["retail"] is None and failed.json()["job_id"]


async def test_a_reply_with_no_text_says_so(client: httpx.AsyncClient, backend: ScriptedBackend) -> None:
    await signup(client, "alice@example.com")
    backend.script = [ReplyChunk(kind="done", finish_reason="stop")]
    await say(client)
    [job] = (await client.get("/api/jobs")).json()["jobs"]
    detail = (await client.get(f"/api/jobs/{job['id']}")).json()
    assert detail["unavailable"] == "The model answered with no text." and detail["problem"] is None


async def test_a_calls_page_reads_back_what_was_said(
    client: httpx.AsyncClient, application: Application, store: MemoryStore
) -> None:
    me = UUID(str((await signup(client, "alice@example.com"))["id"]))
    chat = UUID((await client.post("/api/conversations")).json()["id"])
    now = application.clock.now()
    call = VoiceCall(
        id=uuid4(),
        user_id=me,
        conversation_id=chat,
        state="live",
        max_duration_s=60,
        voice="v",
        created_at=now,
        live_at=now,
    )
    await store.add_call(call)
    page = f"/api/jobs/{call.id}"
    live = (await client.get(page)).json()
    assert (live["mode"], live["state"], live["seconds"], live["ending"]) == (
        "session",
        "running",
        None,
        None,
    )
    ended = {"state": "ended", "ending": "hangup", "ended_at": now + timedelta(seconds=42)}
    await store.update_call(call.model_copy(update=ended))
    silent = (await client.get(page)).json()
    assert silent["seconds"] == 42 and silent["unavailable"] == "Nothing was said in this call."
    for role, text in (("user", "Hi"), ("assistant", "Hello")):
        now += timedelta(seconds=1)
        message = Message(
            id=uuid4(), conversation_id=chat, role=role, content=text, voice_call_id=call.id, created_at=now
        )
        await store.add_message(message)
    spoken = (await client.get(page)).json()
    assert (spoken["state"], spoken["ending"], spoken["text"]) == (
        "succeeded",
        "hangup",
        "You: Hi\nChatLPT: Hello",
    )
    assert [job["mode"] for job in (await client.get("/api/jobs")).json()["jobs"]] == ["session"]
    await client.delete(f"/api/conversations/{chat}")
    assert "chat was deleted" in (await client.get(page)).json()["unavailable"]
