"""The browser's voice socket as the service's ``ClientSocket``, and the upgrade's same-origin check."""

import contextlib
from urllib.parse import urlsplit

from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState

# The close code the ASGI server sends every open socket as it shuts down (RFC 6455 "Service Restart"):
# it closes them before the application's own shutdown runs, so this is how a call learns of the stop.
SERVICE_RESTART = 1012


class BrowserSocket:
    """A Starlette WebSocket that never raises to the relay: a browser that left reads as None."""

    def __init__(self, socket: WebSocket) -> None:
        self._socket = socket
        self._gone = False
        self._code: int | None = None

    async def receive(self) -> str | None:
        while not self._gone:
            try:
                message = await self._socket.receive()
            except WebSocketDisconnect as left:
                self._code = left.code
                break
            except RuntimeError:
                break
            if message["type"] == "websocket.disconnect":
                self._code = message.get("code")
                break
            text = message.get("text")
            if text is not None:
                return str(text)
            # the protocol is JSON text; a binary frame is ignored (the server caps any frame's size)
        self._gone = True
        return None

    @property
    def restarting(self) -> bool:
        return self._code == SERVICE_RESTART

    async def send(self, event: str) -> None:
        if self._gone or self._socket.application_state != WebSocketState.CONNECTED:
            return
        try:
            await self._socket.send_text(event)
        except (WebSocketDisconnect, RuntimeError, OSError):
            self._gone = True

    async def close(self, code: int, reason: str) -> None:
        if self._socket.application_state == WebSocketState.DISCONNECTED:
            return
        with contextlib.suppress(WebSocketDisconnect, RuntimeError, OSError):
            await self._socket.close(code=code, reason=reason[:120])
        self._gone = True


def same_origin(socket: WebSocket, public_base_url: str) -> bool:
    """The upgrade's Origin is the app's own: its public URL, or the host the browser addressed.

    Browsers always send Origin on a WebSocket upgrade and a page cannot forge it, so a page on another
    site cannot open a call with the user's cookie (cross-site WebSocket hijacking).
    """
    origin = socket.headers.get("origin")
    if not origin:
        return False
    parts = urlsplit(origin)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return False
    public = urlsplit(public_base_url)
    if (parts.scheme, parts.netloc) == (public.scheme, public.netloc):
        return True
    return parts.netloc == socket.headers.get("host")
