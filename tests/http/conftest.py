"""An HTTP client over the wired Application (no engine, scripted backend)."""

from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from chatlpt.adapters.images import LocalImageFiles
from chatlpt.http import create_app
from chatlpt.runtime import Application
from chatlpt.services.background import BackgroundPictures
from chatlpt.services.images import ImageService
from chatlpt.testing import ScriptedImageBackend, ScriptedPictureJobs, StaticImagePrices

HEADERS = {"x-chatlpt": "1"}


@pytest.fixture
async def client(application: Application) -> AsyncIterator[httpx.AsyncClient]:
    api = create_app(application, manage_lifecycle=False)
    transport = httpx.ASGITransport(app=api)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", headers=HEADERS) as http:
        yield http


async def signup(client: httpx.AsyncClient, email: str) -> dict[str, object]:
    response = await client.post(
        "/api/auth/signup", json={"email": email, "password": "correct horse", "display_name": ""}
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


class FetchedPicture(LocalImageFiles):
    """The real files on disk, with the download replaced: no network in tests."""

    async def fetch(self, url: str) -> bytes:
        return b"\xff\xd8\xffJPEG"


def drawing(app: Application, folder: Path) -> ScriptedImageBackend:
    """Let the assistant draw, with a scripted picture app."""
    backend = ScriptedImageBackend()
    app.images = ImageService(
        backend,
        FetchedPicture(folder / "images"),
        app.store,
        app.store,
        StaticImagePrices(),
        app.clock,
        retention=timedelta(days=30),
    )
    app.chat._images = app.images
    return backend


def drawing_behind(app: Application, folder: Path) -> ScriptedPictureJobs:
    """Let pictures be asked for in the background, with a scripted engine. The test settles them itself."""
    engine = ScriptedPictureJobs()
    app.background = BackgroundPictures(
        engine,
        app.store,
        FetchedPicture(folder / "images"),
        StaticImagePrices(),
        app.clock,
        retention=timedelta(days=30),
    )
    return engine
