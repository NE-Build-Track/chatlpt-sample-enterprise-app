"""The voice adapter over the engine's persistent sessions (plan 09, D32; builder-core ISS-27).

The outbound check: a call's network traffic is the engine's own session traffic (open, forward, connect,
close) and nothing else. The fake engine refuses every other attribute, so a call that reached for jobs,
payments or anything outside the session service would fail here.
"""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from livepeer_builder import Job, JobFailed, NoCapacity, ProxiedRequest, SessionRequest

from chatlpt.adapters.engine_voice import EngineVoice
from chatlpt.contracts import VoiceSetup
from chatlpt.errors import VoiceRefused
from tests.unit.engine_payments import FakeAllotments, engine_actors

CALL = UUID(int=42)
SETUP = VoiceSetup(instructions="Be brief.", voice="af_heart", max_duration_s=120)


class FakeReply:
    def __init__(self, status: int, body: bytes) -> None:
        self.status_code = status
        self._body = body
        self.closed = False

    async def chunks(self) -> AsyncIterator[bytes]:
        yield self._body

    async def aclose(self) -> None:
        self.closed = True


class FakeSocket:
    def __init__(self) -> None:
        self.ending: str | None = None
        self.frames: list[str | bytes | None] = []

    async def receive(self) -> str | bytes | None:
        return self.frames.pop(0) if self.frames else None

    async def send(self, data: str) -> None:
        return None


class FakeSessions:
    def __init__(self, *, mint: tuple[int, bytes] | None = None, open_error: Exception | None = None) -> None:
        self.traffic: list[tuple[str, Any]] = []
        self.session_id = uuid4()
        self.socket = FakeSocket()
        self._mint = mint or (200, json.dumps({"client_secret": {"value": "ek_secret"}}).encode())
        self._open_error = open_error

    async def open(self, actor: Any, request: SessionRequest) -> Any:
        self.traffic.append(("open", request))
        if self._open_error is not None:
            raise self._open_error
        return SimpleNamespace(id=self.session_id)

    async def forward(self, actor: Any, session_id: UUID, request: ProxiedRequest) -> FakeReply:
        self.traffic.append(("forward", request))
        return FakeReply(*self._mint)

    async def connect(self, actor: Any, session_id: UUID, request: ProxiedRequest) -> FakeSocket:
        self.traffic.append(("connect", request))
        return self.socket

    async def close(self, actor: Any, session_id: UUID) -> None:
        self.traffic.append(("close", session_id))


class SessionsOnlyEngine:
    """An engine whose only surface is ``sessions``: reaching for anything else fails the test."""

    def __init__(self, sessions: FakeSessions) -> None:
        self.sessions = sessions

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"a voice call reached engine.{name}: only engine.sessions may carry it")


def voice(sessions: FakeSessions, allotments: FakeAllotments | None = None) -> EngineVoice:
    engine: Any = SessionsOnlyEngine(sessions)
    return EngineVoice(engine, engine_actors(allotments), app="live/voice-agent")


def failed(kind: str, reason: str | None = None, *, payment_sent: bool = False) -> JobFailed:
    """A real engine job, so its ``category`` and ``recovery`` are the engine's own (builder-core D71)."""
    now = datetime.now(UTC)
    failure: Any = {"kind": kind, "message": kind, "payment_sent": payment_sent, "reason": reason}
    job = Job(
        id=uuid4(),
        actor_id="u",
        tenant_id="grant-1",
        operation_ref=None,
        mode="session",
        app="live/voice-agent",
        capability=None,
        model=None,
        state="failed",
        attempts=(),
        failure=failure,
        result=None,
        usage=None,
        created_at=now,
        completed_at=now,
    )
    return JobFailed(job)


async def test_a_call_is_the_engines_session_traffic_and_nothing_else() -> None:
    sessions = FakeSessions()
    allotments = FakeAllotments()
    link = await voice(sessions, allotments).open(UUID(int=7), CALL, SETUP)
    await link.close()
    await link.close()  # idempotent
    assert [kind for kind, _ in sessions.traffic] == ["open", "forward", "connect", "close"]
    opened: SessionRequest = sessions.traffic[0][1]
    assert opened.app == "live/voice-agent"
    assert opened.operation_ref == f"chatlpt-voice-{CALL}"  # a repeated start names the same session
    assert opened.max_duration_s == 150 and opened.idle_timeout_s == 30  # ChatLPT's cap, the engine's behind
    assert opened.keepalive_path == "/healthz" and opened.relay == "verbatim"
    mint: ProxiedRequest = sessions.traffic[1][1]
    assert (mint.method, mint.path) == ("POST", "/session")
    body = json.loads(mint.body or b"{}")
    assert body["voice"] == "af_heart" and body["turn_detection"] == {"type": "server_vad"}
    upgrade: ProxiedRequest = sessions.traffic[2][1]
    assert (upgrade.method, upgrade.path) == ("GET", "/realtime")
    assert dict(upgrade.headers)["sec-websocket-protocol"] == "realtime, openai-insecure-api-key.ek_secret"
    assert link.session_id == sessions.session_id
    assert [r.actor_id for r in allotments.requests] == ["00000000-0000-0000-0000-000000000007"]


async def test_the_link_passes_the_engines_ending_through() -> None:
    sessions = FakeSessions()
    link = await voice(sessions).open(UUID(int=7), CALL, SETUP)
    sessions.socket.frames = [b"\x00binary", '{"type": "response.done"}']
    assert await link.receive() == '{"type": "response.done"}'  # a binary frame is not an event
    assert (await link.receive(), link.ending) == (None, "closed")  # the runner hung up its socket
    sessions.socket.ending = "funding_stopped"
    assert (link.ending,) == ("funding_stopped",)
    sessions.socket.ending = "something_new"
    assert link.ending == "interrupted"


@pytest.mark.parametrize(
    ("error", "ending"),
    [
        (failed("no_offering"), "unavailable"),
        (failed("no_capacity"), "busy"),
        (failed("refused"), "busy"),
        # Refused after paying is not safe to ask again (the engine's recovery is not ``retry``).
        (failed("refused", payment_sent=True), "setup_failed"),
        (failed("payment", "allowance_exhausted"), "allowance_exhausted"),
        (failed("runner_error"), "setup_failed"),
        (NoCapacity("full"), "busy"),
    ],
)
async def test_a_refused_open_says_why_and_leaves_nothing_open(error: Exception, ending: str) -> None:
    sessions = FakeSessions(open_error=error)
    with pytest.raises(VoiceRefused) as refused:
        await voice(sessions).open(UUID(int=7), CALL, SETUP)
    assert refused.value.ending == ending
    assert [kind for kind, _ in sessions.traffic] == ["open"]


@pytest.mark.parametrize(
    ("mint", "ending"),
    [((503, b"busy"), "busy"), ((500, b"oops"), "setup_failed"), ((200, b"{}"), "setup_failed")],
)
async def test_a_failed_mint_closes_the_session_it_opened(mint: tuple[int, bytes], ending: str) -> None:
    sessions = FakeSessions(mint=mint)
    with pytest.raises(VoiceRefused) as refused:
        await voice(sessions).open(UUID(int=7), CALL, SETUP)
    assert refused.value.ending == ending
    assert [kind for kind, _ in sessions.traffic] == ["open", "forward", "close"]


async def test_a_refused_mint_logs_the_runners_reason_cut_short(caplog: pytest.LogCaptureFixture) -> None:
    reason = b'{"error": "unknown voice af_heart"}' + b"x" * 1000
    with caplog.at_level("WARNING"), pytest.raises(VoiceRefused):
        await voice(FakeSessions(mint=(400, reason))).open(UUID(int=7), CALL, SETUP)
    [record] = [r for r in caplog.records if getattr(r, "event", None) == "voice.mint_refused"]
    assert getattr(record, "status", None) == 400
    logged = getattr(record, "reason", "")
    assert logged.startswith('{"error": "unknown voice af_heart"}') and len(logged) == 200
