import json
from unittest.mock import AsyncMock

import pytest

from graph_mcp.config import Settings
from graph_mcp.server import create_mcp_server
from graph_mcp.tools.directory import COLLECTIONS


@pytest.mark.asyncio
@pytest.mark.parametrize("name,path", [(k, v[0]) for k, v in COLLECTIONS.items()])
async def test_fixed_reads(monkeypatch, name, path):
    client = AsyncMock()
    client.get.return_value = {
        "value": [{"id": "123"}],
        "@odata.nextLink": "https://untrusted.invalid/?$skiptoken=abc",
    }
    monkeypatch.setattr("graph_mcp.server.get_client_from_context", lambda _: client)
    server = create_mcp_server(Settings())
    tools = {t.name: t for t in await server.list_tools()}
    assert all(t.annotations.readOnlyHint is not None and t.meta["category"] for t in tools.values())
    assert tools["graph_delete_file"].annotations.readOnlyHint is False
    assert tools[name].annotations.readOnlyHint is True
    assert tools[name].annotations.destructiveHint is False
    assert tools[name].meta["category"] == "directory"
    result = await server.call_tool(name, {})
    assert json.loads(result[0][0].text)["next_page_token"] == "abc"
    await server.call_tool(name, {"page_token": "https://untrusted.invalid/"})
    client.get.assert_awaited_with(path, params={
        "$select": "id,displayName", "$skiptoken": "https://untrusted.invalid/",
    })
