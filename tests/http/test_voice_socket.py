from typing import Any

from chatlpt.http.voice_socket import SERVICE_RESTART, BrowserSocket


class Inbox:
    """A Starlette WebSocket's receive side, scripted."""

    def __init__(self, *messages: dict[str, Any]) -> None:
        self._messages = list(messages)

    async def receive(self) -> dict[str, Any]:
        return self._messages.pop(0)


async def test_a_socket_closed_by_the_servers_shutdown_reads_as_restarting() -> None:
    socket = BrowserSocket(Inbox({"type": "websocket.disconnect", "code": SERVICE_RESTART}))  # type: ignore[arg-type]
    assert await socket.receive() is None and socket.restarting


async def test_a_browser_that_left_is_not_a_restart_and_binary_frames_are_skipped() -> None:
    socket = BrowserSocket(
        Inbox(  # type: ignore[arg-type]
            {"type": "websocket.receive", "bytes": b"\x00"},
            {"type": "websocket.receive", "text": "{}"},
            {"type": "websocket.disconnect", "code": 1001},
        )
    )
    assert await socket.receive() == "{}"
    assert await socket.receive() is None and not socket.restarting
