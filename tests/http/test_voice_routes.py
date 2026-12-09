"""Voice routes (plan 09, D32): the upgrade is bound to the session cookie, the app's origin and the owner."""

from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import SecretStr
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from chatlpt.config import Settings
from chatlpt.http import create_app
from chatlpt.runtime import Application
from chatlpt.testing import (
    FakeVoiceBackend,
    FakeVoiceLink,
    FixedClock,
    MemoryStore,
    PlainHasher,
    ScriptedBackend,
    StaticPrices,
    StaticVoicePrices,
)

ORIGIN = {"origin": "http://testserver"}
CSRF = {"x-chatlpt": "1"}


@pytest.fixture
def voice_backend() -> FakeVoiceBackend:
    return FakeVoiceBackend()


@pytest.fixture
def http(voice_backend: FakeVoiceBackend) -> Iterator[TestClient]:
    settings = Settings(
        session_secret=SecretStr("test-secret"),
        static_dir="/nonexistent",
        public_base_url="http://localhost:3050",
        voice_enabled=True,
    )
    app = Application(
        settings,
        store=MemoryStore(),
        backend=ScriptedBackend(),
        clock=FixedClock(),
        hasher=PlainHasher(),
        prices=StaticPrices(),
        oauth={},
        voice_backend=voice_backend,
        voice_prices=StaticVoicePrices(),
    )
    with TestClient(create_app(app)) as client:
        yield client


def sign_up_and_start(http: TestClient, email: str = "caller@example.com") -> dict[str, Any]:
    body = {"email": email, "password": "correct horse", "display_name": ""}
    assert http.post("/api/auth/signup", json=body, headers=CSRF).status_code == 201
    conversation = http.post("/api/conversations", headers=CSRF).json()
    started = http.post(f"/api/conversations/{conversation['id']}/voice", headers=CSRF)
    assert started.status_code == 200, started.text
    return dict(started.json())


def test_availability_and_a_start_that_needs_the_csrf_header(http: TestClient) -> None:
    body = {"email": "caller@example.com", "password": "correct horse", "display_name": ""}
    http.post("/api/auth/signup", json=body, headers=CSRF)
    available = http.get("/api/voice").json()
    assert available["available"] is True and available["voice"] == "af_heart"
    assert available["price"]["per_minute"] == "0.06"
    conversation = http.post("/api/conversations", headers=CSRF).json()
    assert http.post(f"/api/conversations/{conversation['id']}/voice").status_code == 401


def test_a_call_over_the_socket_from_start_to_hangup(
    http: TestClient, voice_backend: FakeVoiceBackend
) -> None:
    def runner_says(link: FakeVoiceLink) -> None:
        link.emit(
            {
                "type": "conversation.item.input_audio_transcription.completed",
                "item_id": "u1",
                "transcript": "Hello there.",
            }
        )

    voice_backend.on_open = runner_says
    started = sign_up_and_start(http)
    with http.websocket_connect(started["socket_path"], headers=ORIGIN) as socket:
        assert socket.receive_json()["type"] == "chatlpt.live"
        seen = [socket.receive_json()["type"] for _ in range(2)]
        assert set(seen) == {"chatlpt.message", "conversation.item.input_audio_transcription.completed"}
        socket.send_json({"type": "chatlpt.hangup"})
        ended = socket.receive_json()
        assert ended["type"] == "chatlpt.ended" and ended["call"]["ending"] == "hangup"
    conversation = http.get(f"/api/conversations/{started['call']['conversation_id']}").json()
    [spoken] = conversation["messages"]
    assert spoken["content"] == "Hello there." and spoken["voice_call_id"] == started["call"]["id"]
    assert conversation["totals"]["voice_calls"] == 1


def test_an_upgrade_from_another_site_is_refused_before_anything_is_paid(
    http: TestClient, voice_backend: FakeVoiceBackend
) -> None:
    started = sign_up_and_start(http)
    for headers in ({"origin": "https://evil.example"}, {}):
        with (
            pytest.raises(WebSocketDisconnect) as refused,
            http.websocket_connect(started["socket_path"], headers=headers),
        ):
            pass
        assert refused.value.code == 1008
    assert voice_backend.opened == []


def test_an_upgrade_without_a_session_or_by_another_user_is_refused(
    http: TestClient, voice_backend: FakeVoiceBackend
) -> None:
    started = sign_up_and_start(http)
    http.post("/api/auth/logout", headers=CSRF)
    with pytest.raises(WebSocketDisconnect), http.websocket_connect(started["socket_path"], headers=ORIGIN):
        pass
    body = {"email": "other@example.com", "password": "correct horse", "display_name": ""}
    http.post("/api/auth/signup", json=body, headers=CSRF)
    with http.websocket_connect(started["socket_path"], headers=ORIGIN) as socket:
        with pytest.raises(WebSocketDisconnect) as refused:
            socket.receive_json()
        assert refused.value.code == 1008
    assert http.post(f"/api/voice/calls/{started['call']['id']}/end", headers=CSRF).status_code == 404
    assert voice_backend.opened == []


def test_hanging_up_a_started_call(http: TestClient) -> None:
    started = sign_up_and_start(http)
    ended = http.post(f"/api/voice/calls/{started['call']['id']}/end", headers=CSRF)
    assert ended.status_code == 200 and ended.json()["ending"] == "hangup"
    assert http.get(f"/api/voice/calls/{started['call']['id']}").json()["state"] == "ended"


def test_a_refused_open_reaches_the_browser_with_its_reason(
    http: TestClient, voice_backend: FakeVoiceBackend
) -> None:
    from chatlpt.errors import VoiceRefused

    voice_backend.refuse = VoiceRefused("allowance_exhausted", "Your network allowance is used up.")
    started = sign_up_and_start(http)
    with http.websocket_connect(started["socket_path"], headers=ORIGIN) as socket:
        ended = socket.receive_json()
        assert ended["type"] == "chatlpt.ended" and ended["call"]["ending"] == "allowance_exhausted"
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_json()
        assert closed.value.code == 4003
