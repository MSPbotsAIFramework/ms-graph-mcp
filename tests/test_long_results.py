"""PRD-22886: a list result that does not fit the 20,000-char budget must say so
and be continuable with next_page_token, with no gap and no duplicate."""

import json
from urllib.parse import parse_qs, urlsplit

import pytest
from mcp.server.fastmcp import FastMCP

from graph_mcp._json import decode_cursor, dump_json_capped, encode_cursor, paged_json
from graph_mcp.tools import applications, groups, teams, users

LONG = "x" * 200


class _PagerClient:
    """Graph stand-in: honours $top/$skiptoken and returns the whole page asked for."""

    def __init__(self, rows: list[dict]):
        self.rows = rows
        self.calls: list[dict] = []

    async def get(self, path, params=None, extra_headers=None):
        params = params or {}
        self.calls.append(params)
        start = int(params.get("$skiptoken", 0))
        top = int(params.get("$top", 100_000))
        page = [dict(r) for r in self.rows[start : start + top]]
        out: dict = {"value": page}
        if start + top < len(self.rows):
            out["@odata.nextLink"] = f"https://graph.microsoft.com/v1.0{path}?$skiptoken={start + top}"
        return out


def _setup(module, rows):
    mcp = FastMCP(name="test")
    client = _PagerClient(rows)
    module.register(mcp, lambda: client)
    return mcp, client


async def _call(mcp, tool, args):
    return json.loads((await mcp.call_tool(tool, args))[0][0].text)


async def _walk(mcp, tool, key, args):
    seen, token, pages = [], None, 0
    while True:
        a = dict(args, **({"page_token": token} if token else {}))
        r = await _call(mcp, tool, a)
        assert "error" not in r, r
        assert r["count"] == len(r[key])
        assert len(json.dumps(r, separators=(",", ":"), ensure_ascii=False)) <= 20_000
        seen += [x["id"] for x in r[key]]
        pages += 1
        if not r["has_more"]:
            assert r["next_page_token"] is None
            return seen, pages
        token = r["next_page_token"]
        assert pages < 100


def _groups(n):
    return [{"id": f"g{i:04d}", "displayName": f"{LONG}{i}"} for i in range(n)]


def _users(n):
    return [{"id": f"u{i:04d}", "displayName": f"{LONG}{i}"} for i in range(n)]


@pytest.mark.asyncio
async def test_groups_cut_result_is_marked_and_continuable():
    mcp, _ = _setup(groups, _groups(136))
    first = await _call(mcp, "graph_list_groups", {"max_results": 200})
    assert first["truncated"] is True and first["original_count"] == 136
    assert first["count"] == len(first["groups"]) < 136
    assert first["has_more"] is True and first["next_page_token"].startswith("mbcut1:")
    assert "next_page_token" in first["note"]
    seen, _ = await _walk(mcp, "graph_list_groups", "groups", {"max_results": 200})
    assert seen == [f"g{i:04d}" for i in range(136)]


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [50, 100, 200])
async def test_users_walk_has_no_gap_or_duplicate(size):
    mcp, _ = _setup(users, _users(250))
    seen, _ = await _walk(mcp, "graph_list_users", "users", {"max_results": size})
    assert seen == [f"u{i:04d}" for i in range(250)]


@pytest.mark.asyncio
async def test_changing_max_results_mid_walk_keeps_order():
    mcp, _ = _setup(groups, _groups(136))
    first = await _call(mcp, "graph_list_groups", {"max_results": 200})
    seen = [g["id"] for g in first["groups"]]
    token = first["next_page_token"]
    while token:
        r = await _call(mcp, "graph_list_groups", {"max_results": 50, "page_token": token})
        seen += [g["id"] for g in r["groups"]]
        token = r["next_page_token"]
    assert seen == [f"g{i:04d}" for i in range(136)]


@pytest.mark.asyncio
async def test_page_that_fits_is_unchanged():
    mcp, _ = _setup(groups, [{"id": f"g{i}", "displayName": "n"} for i in range(120)])
    r = await _call(mcp, "graph_list_groups", {"max_results": 50})
    assert "truncated" not in r and "note" not in r
    assert r["count"] == 50 and r["has_more"] is True and r["next_page_token"] == "50"
    last = await _call(mcp, "graph_list_groups", {"max_results": 50, "page_token": "100"})
    assert last["count"] == 20 and last["has_more"] is False and last["next_page_token"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "token",
    [
        "mbcut1:!!!",
        "mbcut1:" + "e30=",  # {}
        encode_cursor(None, 0, 50),
        encode_cursor(None, 100_000, 50),
        encode_cursor(None, 5, 0),
    ],
)
async def test_damaged_cursor_is_rejected(token):
    mcp, client = _setup(groups, _groups(10))
    r = await _call(mcp, "graph_list_groups", {"page_token": token})
    assert r["error"]["code"] == "invalid_page_token"
    assert client.calls == []


@pytest.mark.asyncio
async def test_oversized_single_row_is_returned_alone():
    rows = [{"id": "big", "displayName": "y" * 30_000}, {"id": "small", "displayName": "s"}]
    mcp, _ = _setup(groups, rows)
    r = await _call(mcp, "graph_list_groups", {})
    assert [g["id"] for g in r["groups"]] == ["big"]
    assert r["has_more"] is True and r["count"] == 1


@pytest.mark.asyncio
async def test_applications_walk():
    rows = [{"appId": f"a{i:04d}", "displayName": LONG, "passwordCredentials": []} for i in range(180)]
    mcp, _ = _setup(applications, rows)
    seen, token = [], None
    while True:
        r = await _call(mcp, "graph_list_applications", {"max_results": 200, **({"page_token": token} if token else {})})
        assert r["count"] == len(r["applications"])
        seen += [a["app_id"] for a in r["applications"]]
        token = r["next_page_token"]
        if not r["has_more"]:
            break
    assert seen == [f"a{i:04d}" for i in range(180)]


@pytest.mark.asyncio
async def test_teams_walk_graph_branch_and_user_branch():
    rows = [{"id": f"t{i:04d}", "displayName": LONG} for i in range(150)]
    mcp, client = _setup(teams, rows)
    seen, _ = await _walk(mcp, "graph_list_teams", "teams", {"page_size": 200})
    assert seen == [f"t{i:04d}" for i in range(150)]
    seen, _ = await _walk(mcp, "graph_list_teams", "teams", {"page_size": 200, "user_id": "u1"})
    assert seen == [f"t{i:04d}" for i in range(150)]


def test_cursor_roundtrip_and_plain_token():
    assert decode_cursor(encode_cursor("abc", 7, 200), 50) == ("abc", 7, 200)
    assert decode_cursor(encode_cursor(None, 7, 200), 50) == (None, 7, 200)
    assert decode_cursor("plain", 50) == ("plain", 0, 50)
    assert decode_cursor(None, 50) == (None, 0, 50)


def test_dump_json_capped_marks_cut_without_token():
    data = {"count": 300, "domains": [{"id": LONG}] * 300}
    r = json.loads(dump_json_capped(data))
    assert r["truncated"] is True and r["original_count"] == 300
    assert r["count"] == len(r["domains"]) < 300
    assert "narrow" in r["note"]


def test_dump_json_capped_never_cuts_a_result_that_has_a_token():
    data = {"count": 300, "items": [{"id": LONG}] * 300, "has_more": False, "next_page_token": None}
    r = json.loads(dump_json_capped(data))
    assert r["error"]["code"] == "result_too_large"


def test_paged_json_passes_source_token_when_nothing_is_cut():
    r = json.loads(paged_json("x", [{"a": 1}], next_token="src", cursor_for=str))
    assert r == {"count": 1, "x": [{"a": 1}], "has_more": True, "next_page_token": "src"}
