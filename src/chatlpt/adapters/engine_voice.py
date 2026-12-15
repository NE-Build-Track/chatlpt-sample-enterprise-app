"""The VoiceBackend over the embedded engine's persistent sessions (plan 09, D32; builder-core ISS-27, D70).

One call is one engine session of the voice app (``live/voice-agent``), opened for the user's own actor and
paid from their allocation (D31). Discovery is ChatLPT's filtered source, so only an approved orchestrator
is reserved; the signer refuses a price over the advertised ceiling before it signs. The engine keeps the
session funded and alive and stops it on close; ChatLPT never sees the runner's address.

Setting a call up is three steps, back to back, because the engine ends a session its caller has not
used within 10 s and the runner's client secret is single-use and lasts 60 s:

1. ``sessions.open``: reserve and fund (``operation_ref`` is the call's id, so a repeat opens nothing).
2. ``POST /session`` through the proxy: the runner mints a client secret for this session's settings.
3. ``GET /realtime`` through the WebSocket relay, the secret in OpenAI's browser subprotocol (the proxy
   drops ``Authorization``). The secret stays in this process.

A step that fails closes what was opened, so nothing stays funded.
"""

import json
import logging
from typing import cast, get_args
from uuid import UUID

from livepeer_builder import (
    ActorApi,
    ActorContext,
    EngineError,
    JobFailed,
    NoCapacity,
    NotProvisioned,
    ProxiedRequest,
    SessionAppUnavailable,
    SessionRequest,
)
from livepeer_builder.protocols import SessionSocket

from chatlpt.adapters.engine_actors import EngineActors
from chatlpt.contracts import EngineEnding, VoiceEnding, VoiceSetup
from chatlpt.errors import ChatUnavailable, VoiceRefused

_LOG = logging.getLogger(__name__)
MINT_LIMIT = 64 * 1024  # a minted session is a small JSON object
REASON_LIMIT = 200  # characters of a refusal's body kept in the log
KEEPALIVE_PATH = "/healthz"  # the runner declares it too; given explicitly so a WebRTC call would hold
IDLE_TIMEOUT_S = 30
DURATION_GRACE_S = 30  # the engine's own cap sits behind ChatLPT's, as the backstop for a lost process
ALLOWANCE_SPENT = "Your network allowance is used up. An admin needs to top it up."
# The engine's endings ChatLPT passes through to the user (contracts.EngineEnding). "open_failed" never
# reaches a link: a failed open is refused with its own reason (busy, allowance_exhausted, unavailable).
_ENGINE_ENDINGS: frozenset[str] = frozenset(get_args(EngineEnding))


class EngineVoiceLink:
    def __init__(
        self, engine: ActorApi, actor: ActorContext, session_id: UUID, socket: SessionSocket
    ) -> None:
        self._engine = engine
        self._actor = actor
        self._session_id = session_id
        self._socket = socket
        self._closed = False

    @property
    def session_id(self) -> UUID:
        return self._session_id

    @property
    def ending(self) -> VoiceEnding | None:
        engine_ending = self._socket.ending
        if engine_ending is None:
            return None if self._closed else "closed"  # the runner closed its socket itself
        return cast(EngineEnding, engine_ending) if engine_ending in _ENGINE_ENDINGS else "interrupted"

    async def receive(self) -> str | None:
        while (frame := await self._socket.receive()) is not None:
            if isinstance(frame, str):
                return frame
            # the runner speaks JSON text only; a binary frame is not an event
        return None

    async def send(self, event: str) -> None:
        await self._socket.send(event)

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        await _close(self._engine, self._actor, self._session_id)


class EngineVoice:
    def __init__(self, engine: ActorApi, actors: EngineActors, *, app: str) -> None:
        self._engine = engine
        self._actors = actors
        self.app = app

    def ready(self) -> tuple[bool, str | None]:
        if not self._engine.health().ready:
            return False, "the engine is not ready"
        if not self._engine.discovery.candidates(self.app):
            return False, f"no runner offers {self.app} on the approved orchestrators"
        return True, None

    async def open(self, user_id: UUID, call_id: UUID, setup: VoiceSetup) -> EngineVoiceLink:
        try:
            actor = await self._actors.payer(user_id)
        except ChatUnavailable as exc:
            raise VoiceRefused("setup_failed", str(exc)) from exc
        request = SessionRequest(
            app=self.app,
            operation_ref=f"chatlpt-voice-{call_id}",
            max_duration_s=setup.max_duration_s + DURATION_GRACE_S,
            idle_timeout_s=IDLE_TIMEOUT_S,
            keepalive_path=KEEPALIVE_PATH,
            relay="verbatim",  # no engine start/end frames: the runner's events only, its ending in the close
        )
        try:
            session = await self._engine.sessions.open(actor, request)
        except JobFailed as exc:
            raise _refusal(exc) from exc
        except NoCapacity as exc:
            raise VoiceRefused("busy", "Voice is busy right now. Try again in a minute.") from exc
        except NotProvisioned as exc:
            raise VoiceRefused("allowance_exhausted", "Your network allowance is not set up.") from exc
        except EngineError as exc:
            raise VoiceRefused("setup_failed", "The voice service could not be reserved.") from exc
        try:
            secret = await self._mint(actor, session.id, setup)
            socket = await self._engine.sessions.connect(
                actor,
                session.id,
                ProxiedRequest(
                    method="GET",
                    path="/realtime",
                    headers=(("sec-websocket-protocol", f"realtime, openai-insecure-api-key.{secret}"),),
                ),
            )
        except BaseException:
            await _close(self._engine, actor, session.id)
            raise
        return EngineVoiceLink(self._engine, actor, session.id, socket)

    async def close(self, user_id: UUID, session_id: UUID) -> None:
        await _close(self._engine, self._actors.reader(user_id), session_id)

    async def _mint(self, actor: ActorContext, session_id: UUID, setup: VoiceSetup) -> str:
        body = {
            "instructions": setup.instructions,
            "voice": setup.voice,
            "tools": list(setup.tools),
            "tool_choice": "auto" if setup.tools else "none",
            "turn_detection": {"type": "server_vad"},
            "input_audio_transcription": {"language": "en"},
        }
        try:
            reply = await self._engine.sessions.forward(
                actor,
                session_id,
                ProxiedRequest(
                    method="POST",
                    path="/session",
                    headers=(("content-type", "application/json"),),
                    body=json.dumps(body).encode(),
                ),
            )
        except SessionAppUnavailable as exc:
            raise VoiceRefused("setup_failed", "The voice runner did not answer.") from exc
        raw = b""
        try:
            async for chunk in reply.chunks():
                raw += chunk
                if len(raw) > MINT_LIMIT:
                    break
        finally:
            await reply.aclose()
        if reply.status_code == 503:
            raise VoiceRefused("busy", "Voice is busy right now. Try again in a minute.")
        if reply.status_code != 200:
            _LOG.warning(
                "voice session refused",
                extra={
                    "event": "voice.mint_refused",
                    "status": reply.status_code,
                    "reason": raw.decode("utf-8", "replace")[:REASON_LIMIT],  # the runner's own words
                },
            )
            raise VoiceRefused("setup_failed", f"The voice runner refused the call ({reply.status_code}).")
        try:
            secret = json.loads(raw)["client_secret"]["value"]
        except (ValueError, KeyError, TypeError) as exc:
            raise VoiceRefused("setup_failed", "The voice runner's answer had no client secret.") from exc
        if not isinstance(secret, str) or not secret:
            raise VoiceRefused("setup_failed", "The voice runner's answer had no client secret.")
        return secret


def _refusal(exc: JobFailed) -> VoiceRefused:
    failure = exc.job.failure
    kind = failure.kind if failure else None
    reason = failure.reason if failure else None
    if kind == "no_offering":
        return VoiceRefused("unavailable", "No voice runner is available on the approved orchestrators.", 60)
    # Busy is a capacity failure the engine says is safe to ask again (``Job.recovery``, builder-core D71).
    if exc.job.category == "capacity" and exc.job.recovery == "retry":
        return VoiceRefused("busy", "Voice is busy right now. Try again in a minute.", 30)
    if kind == "payment" and reason == "allowance_exhausted":
        return VoiceRefused("allowance_exhausted", ALLOWANCE_SPENT)
    return VoiceRefused("setup_failed", "The voice service could not be reserved.")


async def _close(engine: ActorApi, actor: ActorContext, session_id: UUID) -> None:
    """End the session: funding stops and the orchestrator is told. Never raises."""
    try:
        await engine.sessions.close(actor, session_id)
    except EngineError as exc:
        _LOG.warning(
            "voice session close failed",
            extra={"event": "voice.close_failed", "session_id": str(session_id), "error": type(exc).__name__},
        )
