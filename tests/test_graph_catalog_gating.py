"""Catalog tools are shipped switched off: hidden and refused unless the explicit-tools header is sent."""

import json

import pytest
from starlette.testclient import TestClient

from graph_mcp import explicit
from graph_mcp.__main__ import _build_http_app
from graph_mcp.catalog import get as get_catalog
from graph_mcp.config import Settings
from graph_mcp.server import create_mcp_server

OLD_COUNT = 57
OPEN = {explicit.HEADER: "1"}
AUTH = {"X-Ms-Graph-Token": "e30.e30.sig", "Accept": "application/json, text/event-stream"}

OLD_NAMES_SAMPLE = {
    "graph_list_users", "graph_get_user", "graph_create_user", "graph_update_user", "graph_send_mail",
    "graph_reset_password", "graph_list_groups", "graph_assign_license", "graph_revoke_sessions",
    "graph_list_teams", "graph_create_tap", "graph_delete_message", "graph_write_file_text",
}
OLD_TOOLS = frozenset(
    ['graph_add_group_owner', 'graph_assign_groups', 'graph_assign_license', 'graph_assign_manager', 'graph_cancel_calendar_event', 'graph_check_license_stock', 'graph_check_user_exists', 'graph_create_calendar_event', 'graph_create_file_text', 'graph_create_invitation', 'graph_create_tap', 'graph_create_user', 'graph_delete_auth_method', 'graph_delete_file', 'graph_delete_message', 'graph_get_channel', 'graph_get_file', 'graph_get_group', 'graph_get_message', 'graph_get_security_defaults_policy', 'graph_get_user', 'graph_get_user_availability', 'graph_list_applications', 'graph_list_auth_methods', 'graph_list_calendar_events', 'graph_list_channels', 'graph_list_conditional_access_policies', 'graph_list_domains', 'graph_list_drive_items', 'graph_list_gdap_roles', 'graph_list_group_members', 'graph_list_groups', 'graph_list_managed_devices', 'graph_list_messages', 'graph_list_named_locations', 'graph_list_owned_groups', 'graph_list_teams', 'graph_list_user_groups', 'graph_list_user_roles', 'graph_list_users', 'graph_read_file_text', 'graph_read_mail_attachment', 'graph_read_site_file_text', 'graph_remove_group_member', 'graph_remove_managed_device', 'graph_remove_manager', 'graph_reprocess_license', 'graph_reset_password', 'graph_revoke_sessions', 'graph_search_sites', 'graph_send_channel_message', 'graph_send_mail', 'graph_service_principal_create_and_add_password', 'graph_start_cloud_sync', 'graph_transfer_onedrive', 'graph_update_user', 'graph_write_file_text']
)


def _expected_new() -> set[str]:
    cat = get_catalog()
    names = {"graph_search_operations", "graph_describe_operation", "graph_read_next"}
    for d, cats in cat.domains().items():
        names |= {f"graph_{d}_{c}" for c, n in cats.items() if n}
    return names


@pytest.fixture(scope="module")
def app():
    settings = Settings()
    with TestClient(_build_http_app(create_mcp_server(settings), settings)) as client:
        yield client


def rpc(app, method, params=None, headers=None):
    r = app.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
                 headers={**AUTH, **(headers or {})})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def listed(app, headers=None):
    return {t["name"]: t for t in rpc(app, "tools/list", headers=headers)["tools"]}


def test_expected_tool_count():
    assert len(_expected_new()) == 113


def test_hidden_without_the_header(app):
    plain = listed(app)
    assert len(plain) == OLD_COUNT
    assert set(plain) == OLD_TOOLS
    assert not set(plain) & _expected_new()


def test_listed_with_the_header_and_marked(app):
    open_ = listed(app, OPEN)
    new = set(open_) - OLD_TOOLS
    assert new == _expected_new()
    assert len(open_) == OLD_COUNT + 113
    assert all(open_[n]["_meta"][explicit.MARK] is True for n in new)
    assert all(explicit.MARK not in (open_[n].get("_meta") or {}) for n in OLD_TOOLS)


def test_old_tools_unchanged_by_the_header(app):
    plain, open_ = listed(app), listed(app, OPEN)
    assert {n: open_[n] for n in plain} == plain


def test_unknown_tool_answer_is_identical(app):
    gated = rpc(app, "tools/call", {"name": "graph_users_read", "arguments": {"operation_id": "x"}})
    nothing = rpc(app, "tools/call", {"name": "graph_users_readx", "arguments": {"operation_id": "x"}})
    assert gated["isError"] and nothing["isError"]
    assert gated["content"][0]["text"].replace("graph_users_read", "N") == nothing["content"][0]["text"].replace("graph_users_readx", "N")
    assert "Unknown tool" in gated["content"][0]["text"]
    for name in ("graph_search_operations", "graph_read_next", "graph_teams_write", "graph_security_delete"):
        r = rpc(app, "tools/call", {"name": name, "arguments": {}})
        assert r["isError"] and r["content"][0]["text"] == f"Unknown tool: {name}"


def test_only_other_headers_do_not_open(app):
    for h in ({explicit.HEADER: "true"}, {explicit.HEADER: "0"}, {"x-mspbots-explicit-tool": "1"}):
        assert set(listed(app, h)) == OLD_TOOLS


def test_annotations_and_descriptions(app):
    tools = listed(app, OPEN)
    cat = get_catalog()
    for d, cats in cat.domains().items():
        for c, n in cats.items():
            t = tools[f"graph_{d}_{c}"]
            ann, desc = t["annotations"], t["description"]
            ops = cat.by_tool(d, c)
            assert "[not yet tested with a live account]" in desc
            secret = any(o.secret for o in ops)
            assert desc.startswith("Returns a password / secret in plain text") == secret
            props = set(t["inputSchema"]["properties"])
            assert {"operation_id", "path_params", "select", "filter", "max_items"} <= props
            if c == "read":
                assert ann["readOnlyHint"] is True and ann["destructiveHint"] is False
                assert ("body" in props) == any(o.body_schema or o.request_kind for o in ops)
            elif c == "read_restricted":
                assert ann["readOnlyHint"] is (not any(o.method != "GET" for o in ops))
            elif c == "write":
                assert ann["readOnlyHint"] is False
            else:
                assert ann["readOnlyHint"] is False and ann["destructiveHint"] is True and "recoverable" in desc.lower()
    for n in ("graph_search_operations", "graph_describe_operation", "graph_read_next"):
        assert tools[n]["annotations"]["readOnlyHint"] is True


def test_no_second_switch():
    import inspect
    from graph_mcp.tools import graph_catalog
    src = inspect.getsource(graph_catalog)
    assert "environ" not in src and "getenv" not in src and "confirm" not in src.lower().replace("confirmed", "")
