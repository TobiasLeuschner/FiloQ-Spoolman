"""Request bodies have an upper bound, checked before any route reads them."""

import httpx
import pytest
from fastapi import FastAPI, Request

from spoolman.body_limit import BodyLimitMiddleware

LIMIT = 1024


def _app() -> FastAPI:
    app = FastAPI()

    @app.post("/echo")
    async def echo(request: Request) -> dict:
        return {"size": len(await request.body())}

    @app.post("/backups/upload")
    async def upload(request: Request) -> dict:
        return {"size": len(await request.body())}

    app.add_middleware(BodyLimitMiddleware, limit=LIMIT)
    return app


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=_app()), base_url="http://test")


@pytest.mark.asyncio
async def test_small_bodies_pass():
    async with _client() as client:
        response = await client.post("/echo", content=b"x" * LIMIT)
    assert response.status_code == 200
    assert response.json() == {"size": LIMIT}


@pytest.mark.asyncio
async def test_a_declared_length_above_the_limit_is_refused_unread():
    async with _client() as client:
        response = await client.post("/echo", content=b"x" * (LIMIT + 1))
    assert response.status_code == 413
    assert "larger than" in response.json()["message"]


@pytest.mark.asyncio
async def test_a_streamed_body_without_length_is_counted():
    async def chunks():  # noqa: ANN202
        for _ in range(4):
            yield b"x" * 400

    async with _client() as client:
        response = await client.post("/echo", content=chunks())
    assert response.status_code == 413


@pytest.mark.asyncio
async def test_backup_uploads_have_their_own_limit():
    async with _client() as client:
        response = await client.post("/backups/upload", content=b"x" * (LIMIT * 3))
    assert response.status_code == 200
