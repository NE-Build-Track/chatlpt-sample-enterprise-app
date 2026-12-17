"""Generated images on disk: fetched once from the runner's temporary URL, kept under ``images_dir`` (D25).

The only module besides ``oauth.py`` that imports httpx. Files are named by image id; the directory
is the app's volume in Docker and ``.local/images`` in development.
"""

from pathlib import Path
from uuid import UUID

import httpx

from chatlpt.errors import ReplyFailed

IMAGE_TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
_MAX_BYTES = 25 * 1024 * 1024
_MAX_REDIRECTS = 3


def _failed(why: str) -> ReplyFailed:
    return ReplyFailed(why, payment_sent=True)  # the job that drew it was paid


def _origin(url: httpx.URL) -> tuple[str, str, int | None]:
    return url.scheme, url.host, url.port


async def _body(response: httpx.Response) -> bytes:
    if response.status_code != 200:
        raise _failed(f"the image could not be fetched (HTTP {response.status_code})")
    data = bytearray()
    async for chunk in response.aiter_bytes():
        data += chunk
        if len(data) > _MAX_BYTES:
            raise _failed("the image is larger than the 25 MB limit")
    return bytes(data)


class LocalImageFiles:
    def __init__(self, root: Path, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._root = root
        self._transport = transport  # tests inject httpx.MockTransport
        root.mkdir(parents=True, exist_ok=True)

    async def fetch(self, url: str) -> bytes:
        """The picture at the URL the runner gave. The runner chooses what answers there, so a redirect may
        not lead to another host, such as one only this server can reach, and only the limit is read."""
        target = httpx.URL(url)
        try:
            async with httpx.AsyncClient(timeout=60, transport=self._transport) as http:
                for _ in range(_MAX_REDIRECTS + 1):
                    async with http.stream("GET", target) as response:
                        if response.next_request is None:
                            return await _body(response)
                        onward = response.next_request.url
                    if _origin(onward) != _origin(target):
                        break
                    target = onward
        except httpx.HTTPError as exc:
            raise _failed(f"the image could not be fetched ({type(exc).__name__})") from exc
        raise _failed("the image could not be fetched: its address redirects elsewhere, or without end")

    def save(self, image_id: UUID, content_type: str, data: bytes) -> str:
        relative = f"{image_id}.{IMAGE_TYPES.get(content_type, 'bin')}"
        target = self._root / relative
        target.write_bytes(data)
        return relative

    def path(self, relative: str) -> str:
        target = (self._root / relative).resolve()
        if self._root.resolve() not in target.parents:
            raise ReplyFailed("image path outside the images directory", payment_sent=False)
        return str(target)

    def delete(self, relative: str) -> None:
        (self._root / relative).unlink(missing_ok=True)
