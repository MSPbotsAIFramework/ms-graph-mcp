"""Old hand-written tools keep the 8f11cd1 behaviour: a 429 is retried.
New catalog tools never retry a write."""

import httpx
import pytest

from graph_mcp import api_client
from graph_mcp.api_client import GraphClient
from graph_mcp.catalog.executor import Sender

BASE = "https://graph.test/v1.0"


@pytest.mark.asyncio
async def test_old_client_retries_429_on_post(monkeypatch):
    seen = []

    def handler(request):
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(200, json={"id": "1"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True)
    monkeypatch.setattr(api_client, "_http_client", client)

    async def no_sleep(_):
        return None

    monkeypatch.setattr(api_client.asyncio, "sleep", no_sleep)
    out = await GraphClient("tok", base_url=BASE).post("/users", {"a": 1})
    assert out == {"id": "1"}
    assert len(seen) == 2


@pytest.mark.asyncio
async def test_new_sender_does_not_retry_429_on_post():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(429, headers={"Retry-After": "0"})

    async with Sender("tok", BASE, transport=httpx.MockTransport(handler)) as s:
        o = await s.send("POST", "/users", json_body={"a": 1})
    assert o.kind == "not_carried_out"
    assert len(seen) == 1
