"""tools/list snapshot + error-envelope mapping tests.

No network calls: tool enumeration goes through FastMCP's in-process
list_tools(), and the error-code mapping is tested directly against
GraphError, independent of any real HTTP request.
"""

import base64
import json

import pytest

from graph_mcp.api_client import GraphError
from graph_mcp.config import Settings
from graph_mcp.server import create_mcp_server

EXPECTED_TOOLS = {
    "graph_check_user_exists": set(),
    "graph_list_users": set(),
    "graph_create_user": {
        "display_name",
        "user_principal_name",
        "mail_nickname",
        "password",
        "usage_location",
    },
    "graph_reset_password": {"user_id", "new_password"},
    "graph_get_user": {"user_id"},
    "graph_update_user": {"user_id"},
    "graph_assign_manager": {"user_id", "manager_id"},
    "graph_remove_manager": {"user_id"},
    "graph_list_auth_methods": {"user_id"},
    "graph_delete_auth_method": {"user_id", "method_type", "method_id"},
    "graph_create_tap": {"user_id"},
    "graph_revoke_sessions": {"user_id"},
    "graph_assign_groups": {"user_id", "group_ids"},
    "graph_add_group_owner": {"group_id", "user_id"},
    "graph_list_user_groups": {"user_id"},
    "graph_list_user_roles": {"user_id"},
    "graph_list_groups": set(),
    "graph_remove_group_member": {"user_id", "group_ids"},
    "graph_list_owned_groups": {"user_id"},
    "graph_get_group": {"group_id"},
    "graph_list_group_members": {"group_id"},
    "graph_check_license_stock": set(),
    "graph_assign_license": {"user_id"},
    "graph_reprocess_license": {"user_id"},
    "graph_list_domains": set(),
    "graph_list_devices": set(),
    "graph_list_organizations": set(),
    "graph_list_directory_roles": set(),
    "graph_list_directory_role_templates": set(),
    "graph_list_service_principals": set(),
    "graph_list_organization_contacts": set(),
    "graph_list_administrative_units": set(),
    "graph_list_applications": set(),
    "graph_send_mail": {"to_recipients", "subject", "body"},
    "graph_list_messages": set(),
    "graph_get_message": {"message_id"},
    "graph_read_mail_attachment": {"message_id", "attachment_id"},
    "graph_delete_message": {"message_id"},
    "graph_search_sites": {"query"},
    "graph_list_drive_items": {"drive_id"},
    "graph_get_file": {"drive_id", "item_id"},
    "graph_read_file_text": {"drive_id", "item_id"},
    "graph_read_site_file_text": {"site_query", "file_name"},
    "graph_write_file_text": {"drive_id", "item_id", "content"},
    "graph_create_file_text": {"drive_id", "path", "content"},
    "graph_delete_file": {"drive_id", "item_id"},
    "graph_list_managed_devices": {"user_id"},
    "graph_remove_managed_device": {"device_id"},
    "graph_list_calendar_events": {"start_datetime", "end_datetime"},
    "graph_get_user_availability": {"user_ids", "start_datetime", "end_datetime"},
    "graph_create_calendar_event": {"subject", "start_datetime", "end_datetime"},
    "graph_cancel_calendar_event": {"event_id"},
    "graph_transfer_onedrive": {"source_user_id", "recipient_user_id"},
    "graph_start_cloud_sync": {"user_id"},
    "graph_list_gdap_roles": set(),
    "graph_list_conditional_access_policies": set(),
    "graph_list_named_locations": set(),
    "graph_service_principal_create_and_add_password": {"app_id"},
    "graph_get_security_defaults_policy": set(),
    "graph_create_invitation": {"invited_user_email_address", "invite_redirect_url"},
    "graph_list_teams": set(),
    "graph_list_channels": {"team_id"},
    "graph_get_channel": {"team_id", "channel_id"},
    "graph_send_channel_message": {"team_id", "channel_id", "body"},
}

# Tools that are not plain read-only queries (writes / mutations).
_NON_READ_ONLY = {
    "graph_create_user",
    "graph_reset_password",
    "graph_update_user",
    "graph_assign_manager",
    "graph_remove_manager",
    "graph_revoke_sessions",
    "graph_assign_groups",
    "graph_add_group_owner",
    "graph_delete_auth_method",
    "graph_create_tap",
    "graph_remove_group_member",
    "graph_assign_license",
    "graph_reprocess_license",
    "graph_send_mail",
    "graph_write_file_text",
    "graph_create_file_text",
    "graph_delete_file",
    "graph_delete_message",
    "graph_remove_managed_device",
    "graph_create_calendar_event",
    "graph_cancel_calendar_event",
    "graph_transfer_onedrive",
    "graph_start_cloud_sync",
    "graph_service_principal_create_and_add_password",
    "graph_create_invitation",
    "graph_send_channel_message",
}


@pytest.mark.asyncio
async def test_tools_list_snapshot():
    mcp = create_mcp_server(Settings())
    tools = await mcp.list_tools()
    names = {t.name for t in tools}
    assert names == set(EXPECTED_TOOLS), f"unexpected tool set: {names}"
    # 29: original <=20 guideline, +2 for SharePoint create/delete (PRD-17756),
    # +3 for graph_list_owned_groups/graph_list_managed_devices/
    # graph_remove_managed_device (PRD-17403 offboarding tool-gap audit),
    # +4 for the calendar domain (PRD-18631): listing events, free/busy across
    # mailboxes, creating and cancelling an event are four distinct Graph
    # endpoints with disjoint arguments — merging any pair would mean one tool
    # whose required params depend on a mode flag, which reads worse to an agent.
    # +1 for graph_list_users (PRD-19290): the user tools could all only act on
    # a user you had already identified exactly — no way to enumerate or
    # prefix-search the directory, which is a different question from
    # graph_check_user_exists's "does this exact UPN exist".
    # +2 for the mail read pair (PRD-19103): the mail domain could only SEND.
    # Listing and opening stay separate because a list must not carry bodies —
    # that is the whole point of the split — and folding them into one tool
    # whose return shape flips on whether message_id was passed is exactly the
    # mode-flag shape the calendar note above rejects.
    # +1 for graph_read_mail_attachment: the mail flow listed attachments but
    # could not open one, so a spreadsheet emailed in was a dead end. It stays
    # separate from graph_get_message because it returns file content, not a
    # message, and pages by row.
    # +3 for the W2 onboarding gap list (PRD-20219): graph_list_domains (pick
    # the UPN domain), graph_get_group (verify a template user's group id
    # before assigning it) and graph_reprocess_license (unstick a failed
    # group-based license). Each is a distinct endpoint none of the existing
    # tools can reach without a mode flag.
    # +1 for graph_list_group_members (PRD-20223, Ginko parity): the group
    # tools only walked membership from the user side; nothing listed who is
    # in a given group. proxyAddresses lookup was added as a parameter on
    # graph_check_user_exists, not a new tool — same question, another key.
    # +1 for graph_remove_manager (PRD-20393): offboarding needed to clear a
    # manager without assigning a replacement; graph_assign_manager's
    # manager_id stays required rather than becoming an optional "mode flag"
    # (see the calendar/mail notes above).
    # +1 for graph_read_site_file_text (PRD-20413): collapses the three-call
    # site -> drive -> file chain into one call so the model never has to
    # copy a driveId between calls — the id-copying is what caused the
    # reopened PRD-20211 intermittent "malformed drive id" failure.
    # +2 for the offboarding transfer/sync pair (PRD-20422):
    # graph_transfer_onedrive and graph_start_cloud_sync are disjoint Graph
    # operations (drive copy vs. synchronization-job start) with no shared
    # mode flag; deferred from PRD-20393 items 7-8 pending Ginko
    # confirmation of production behavior.
    # +2 for PRD-20480 (M365 onboarding tool-gap list): graph_create_tap
    # (no existing tool touches /authentication/temporaryAccessPassMethods)
    # and graph_add_group_owner (owners/$ref is a distinct endpoint from
    # members/$ref, same as the existing member-vs-owner split already
    # reflected by graph_list_owned_groups). preferred_language is a new
    # optional parameter on graph_create_user/graph_update_user, not a
    # new tool, so it does not add to this count.
    # +1 for graph_list_gdap_roles (PRD-21193): serves docs/gdap-role-map.yaml
    # as structured JSON so the Agent Platform can read "which GDAP role does
    # this tool need" without parsing the README; it is a read-only, static
    # lookup, not a Graph-calling tool, so it does not fold into any existing one.
    # +1 for graph_list_user_roles (PRD-21391): an offboarding guard needs to
    # know whether a departing user is a directory administrator before a
    # password reset / sign-in block; no existing tool reads directory role
    # assignments (graph_list_user_groups deliberately excludes them, see its
    # own /memberOf comment), so this is a distinct endpoint, not a mode flag
    # on an existing tool.
    # +1 for graph_delete_auth_method (PRD-21583): graph_list_auth_methods was
    # read-only, so the delete half of the Rewst "Reset Microsoft MFA" runbook
    # had no equivalent on the platform. method_type is a required Literal
    # (not an optional mode flag) so the MCP schema rejects an out-of-enum
    # value before any Graph call is attempted.
    # +1 for graph_list_named_locations (PRD-21580, Rewst gap register item
    # 12): no existing tool reads identity/conditionalAccess/namedLocations,
    # so resolving a CA policy's location id to its IP ranges/countries is a
    # distinct endpoint; the by-id and no-id-list cases are collapsed into
    # one optional-parameter tool rather than split (see graph_list_domains,
    # which has no id parameter for the same "small, bounded resource" reason).
    # +1 for graph_delete_message (PRD-21578): Ginko IT's malicious-email-removal
    # Rewst flow needs to delete one already-identified message by id; the
    # mail domain's three existing tools are read/send only, and this follows
    # the same idempotent-delete pattern as graph_delete_file/
    # graph_remove_managed_device rather than overloading graph_get_message
    # with a destructive mode flag.
    # +1 for graph_list_applications (PRD-21582, Rewst gap register item 14):
    # replaces a Rewst flow that alerts on expiring Entra app-registration
    # client secrets; no existing tool reads /applications, and computing
    # days_until_expiry is additive data on a new resource family, not a
    # mode flag on an existing tool.
    # +1 for graph_service_principal_create_and_add_password (PRD-21618, Rewst
    # gap register item 54): minting an app-identity credential for an
    # MFA-push flow needs a service principal's /addPassword, a distinct
    # endpoint none of the existing user/group/license/mail/site/device/
    # domain/calendar/conditional-access/offboarding tools can reach; the
    # find-or-create half is folded into this one tool rather than split
    # (see the calendar/mail notes above on rejecting mode-flag splits),
    # since a service principal with no password credential is never
    # independently useful for this use case.
    # +1 for graph_get_security_defaults_policy (PRD-21581, Rewst-to-MSPbots
    # migration gap item 13): no existing tool reads the tenant's Security
    # Defaults policy (all 49 prior tools and the GDAP role map were checked,
    # see docs/tickets/PRD-21581.md Current state); this is a distinct,
    # zero-argument read of its own Graph resource (/policies/*), not a mode
    # flag on an existing tool.
    # +1 for graph_list_conditional_access_policies (PRD-21579): no existing
    # tool reads /identity/conditionalAccess/policies; Rewst's cited flows
    # (change-notification + MFA reporting) need the raw policy list, a
    # distinct endpoint from every other domain, not a mode flag. Distinct
    # from graph_list_named_locations (PRD-21580) above, which resolves a
    # location id referenced by a policy's conditions, not the policy itself.
    # +1 for graph_create_invitation (PRD-21584, Rewst gap-register item 16):
    # inviting an external email as a B2B guest has nothing to do with an
    # existing user id (there is no user yet) and no tool here reaches
    # POST /invitations; it is a distinct Graph resource family, not a mode
    # flag on graph_create_user or graph_assign_groups.
    # +3 for the Teams discovery set (PRD-22034): no existing tool reads
    # /teams, /users/{id}/joinedTeams or /teams/{id}/channels[/{id}]. The
    # three are kept as separate tools rather than one multiplexed
    # "team_or_channel" tool because each wraps a single Graph endpoint
    # with its own filter/paging shape (graph_list_teams paginates,
    # graph_list_channels takes a membership_type enum filter,
    # graph_get_channel takes no filter) -- collapsing them would need an
    # internal mode flag the calling agent can't see, the same rejection
    # reasoning as the calendar/mail notes above.
    # +1 for graph_send_channel_message (PRD-22035): the only write against
    # /teams/{id}/channels/{id}/messages; graph_send_mail cannot reach a
    # channel without per-channel email setup.
    assert len(names) == 64  # Seven additional fixed directory reads.

    by_name = {t.name: t for t in tools}
    # Collect every violation instead of asserting per-tool inside the loop
    # (PRD-21618): a bare `assert` here stops at the FIRST failing tool in
    # dict order, so a pre-existing failure on an earlier entry silently
    # hides a new failure on a later one -- exactly what masked this
    # ticket's own description-length regression through two review rounds.
    failures: list[str] = []
    for name, expected_required in EXPECTED_TOOLS.items():
        tool = by_name[name]
        required = set(tool.inputSchema.get("required", []))
        if required != expected_required:
            failures.append(f"{name}: required={required}")
        if tool.annotations is None:
            failures.append(f"{name}: annotations is None")
        elif name not in _NON_READ_ONLY and tool.annotations.readOnlyHint is not True:
            failures.append(f"{name}: expected readOnlyHint=True")
        description = tool.description or ""
        if len(description) > 500:
            failures.append(f"{name}: description too long ({len(description)} > 500)")
        first_line = description.strip().splitlines()[0]
        if len(first_line) > 100:
            failures.append(f"{name}: first line too long: {first_line!r}")
        # No leaked implementation-detail lines like "API: GET /xxx".
        if "API:" in description:
            failures.append(f"{name}: leaked API detail in description")
    assert not failures, "\n".join(failures)


@pytest.mark.asyncio
async def test_service_instructions_present_and_bounded():
    mcp = create_mcp_server(Settings())
    assert mcp.instructions
    assert len(mcp.instructions) <= 1500


@pytest.mark.parametrize(
    "status_code,expected_code,expected_retryable",
    [
        (0, "upstream_error", True),
        (400, "invalid_argument", False),
        (401, "unauthorized", False),
        (403, "unauthorized", False),
        (404, "not_found", False),
        (422, "invalid_argument", False),
        (429, "rate_limited", True),
        (500, "upstream_error", True),
        (503, "upstream_error", True),
    ],
)
def test_error_envelope_mapping(status_code, expected_code, expected_retryable):
    err = GraphError(status_code, "boom")
    envelope = json.loads(err.to_envelope())
    assert envelope["error"]["code"] == expected_code
    assert envelope["error"]["retryable"] is expected_retryable
    assert envelope["error"]["message"] == "boom"


class _CapturingClient:
    """Minimal GraphClient stand-in that records the request instead of making it."""

    def __init__(self, result: dict | None = None, get_result: dict | None = None):
        self.calls: list[tuple[str, dict]] = []
        self.headers: list[dict] = []
        self.bodies: list[dict] = []
        self.methods: list[str] = []
        self._result = result if result is not None else {"value": []}
        # Separate GET result so a tool that resolves an id via GET before
        # writing (graph_add_group_owner, PRD-20480 D5) doesn't have the
        # write-path result bleed into the GET it depends on. None means
        # "track self._result" (existing tests mutate client._result after
        # construction and expect GET to see the update).
        self._get_result = get_result

    async def get(
        self,
        path: str,
        params: dict | None = None,
        extra_headers: dict | None = None,
    ) -> dict:
        self.methods.append("GET")
        self.calls.append((path, params or {}))
        self.headers.append(extra_headers or {})
        return self._get_result if self._get_result is not None else self._result

    async def post(
        self, path: str, body: dict | None = None, extra_headers: dict | None = None
    ) -> dict:
        self.methods.append("POST")
        self.calls.append((path, {}))
        self.bodies.append(body or {})
        self.headers.append(extra_headers or {})
        return self._result

    async def patch(self, path: str, body: dict | None = None) -> dict:
        self.methods.append("PATCH")
        self.calls.append((path, {}))
        self.bodies.append(body or {})
        return self._result

    async def delete(self, path: str) -> dict:
        self.methods.append("DELETE")
        self.calls.append((path, {}))
        return self._result


def _register(
    module, result: dict | None = None, get_result: dict | None = None
) -> tuple[object, _CapturingClient]:
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP(name="test")
    client = _CapturingClient(result=result, get_result=get_result)
    module.register(mcp, lambda: client)
    return mcp, client


@pytest.mark.asyncio
async def test_user_lookup_escapes_apostrophe():
    """An apostrophe in a UPN must be doubled, not left to close the OData literal
    early — o'brien@contoso.com is a real name shape, and unescaped it turns the
    whole $filter into a 400."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    await mcp.call_tool("graph_check_user_exists", {"user_principal_name": "o'brien@contoso.com"})
    assert client.calls[0][1]["$filter"] == "userPrincipalName eq 'o''brien@contoso.com'"

    client.calls.clear()
    await mcp.call_tool("graph_check_user_exists", {"mail": "o'brien@contoso.com"})
    assert client.calls[0][1]["$filter"] == "mail eq 'o''brien@contoso.com'"


@pytest.mark.asyncio
async def test_list_users_builds_filter_and_caps_results():
    """display_name and account_enabled must combine into one `and` filter, the
    apostrophe must be escaped like every other OData literal, and max_results
    must be clamped to the 200 hard cap rather than passed through to $top."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    await mcp.call_tool("graph_list_users", {"display_name": "O'Brien"})
    assert client.calls[0][0] == "/users"
    assert client.calls[0][1]["$filter"] == "startswith(displayName,'O''Brien')"

    client.calls.clear()
    await mcp.call_tool("graph_list_users", {"display_name": "Alice", "exact": True})
    assert client.calls[0][1]["$filter"] == "displayName eq 'Alice'"

    client.calls.clear()
    await mcp.call_tool("graph_list_users", {"display_name": "Alice", "account_enabled": False})
    assert (
        client.calls[0][1]["$filter"]
        == "startswith(displayName,'Alice') and accountEnabled eq false"
    )

    # No arguments at all => plain listing, no $filter key.
    client.calls.clear()
    await mcp.call_tool("graph_list_users", {})
    assert "$filter" not in client.calls[0][1]

    # Over the hard cap: $top must reflect the clamped 200, not the 5000 asked for.
    client.calls.clear()
    await mcp.call_tool("graph_list_users", {"max_results": 5000})
    assert client.calls[0][1]["$top"] == "200"


@pytest.mark.asyncio
async def test_list_users_stops_paginating_at_max_results():
    """A tenant with more users than max_results must come back truncated with
    has_more=true, not walk every page of the directory."""
    from graph_mcp.tools import users

    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP(name="test")
    client = _QueuedClient(
        [
            {
                "value": [{"id": f"u{i}"} for i in range(50)],
                "@odata.nextLink": "https://graph.microsoft.com/v1.0/users?$skiptoken=page2",
            },
            {"value": [{"id": f"v{i}"} for i in range(50)]},
        ]
    )
    users.register(mcp, lambda: client)

    _, structured = await mcp.call_tool("graph_list_users", {"max_results": 10})
    payload = json.loads(structured["result"])

    assert payload["count"] == 10
    assert payload["has_more"] is True
    # Only the first page was fetched — pagination stopped once the cap was hit.
    assert len(client.calls) == 1


@pytest.mark.asyncio
async def test_group_search_escapes_apostrophe():
    from graph_mcp.tools import groups

    mcp, client = _register(groups)
    await mcp.call_tool("graph_list_groups", {"display_name": "Bob's Team", "exact": True})
    assert client.calls[0][1]["$filter"] == "displayName eq 'Bob''s Team'"

    client.calls.clear()
    await mcp.call_tool("graph_list_groups", {"display_name": "Bob's Team"})
    assert client.calls[0][1]["$filter"] == "startswith(displayName,'Bob''s Team')"


class _QueuedClient:
    """GraphClient stand-in returning pre-set results in call order — used
    where a tool makes more than one distinct request (e.g. a user-id
    lookup, a paginated /groups scan, then a per-group /owners check), so
    a single fixed result like _CapturingClient's isn't enough."""

    def __init__(self, results: list):
        self._results = list(results)
        self.calls: list[tuple[str, dict]] = []

    async def get(self, path: str, params: dict | None = None) -> dict:
        self.calls.append((path, params or {}))
        return self._results.pop(0)


@pytest.mark.asyncio
async def test_list_owned_groups_enumerates_groups_and_checks_owners():
    """graph_list_owned_groups has no app-only-safe, correctly-paginating
    query for "groups owned by user X" (see groups.py's comment — Graph's
    /groups/delta was tried and found to have a real pagination bug against
    a live tenant: it re-returns the same page instead of advancing). So it
    falls back to enumerating all of /groups (paginating via
    @odata.nextLink) and checking each group's /owners. This verifies that
    enumeration follows nextLink across pages, checks every group's
    owners, and correctly keeps only the ones owned by the target user
    with the right owner_count."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import groups

    mcp = FastMCP(name="test")
    client = _QueuedClient(
        [
            {"id": "user-123"},  # /users/{id} resolution
            {
                "value": [
                    {"id": "g1", "displayName": "Owned Solo"},
                    {"id": "g2", "displayName": "Not Owned"},
                ],
                "@odata.nextLink": "https://graph.microsoft.com/v1.0/groups?$skiptoken=page2",
            },
            {"value": [{"id": "g3", "displayName": "Owned Shared"}]},  # page 2, no nextLink
            {"value": [{"id": "user-123"}]},  # /groups/g1/owners
            {"value": [{"id": "someone-else"}]},  # /groups/g2/owners
            {"value": [{"id": "user-123"}, {"id": "other"}]},  # /groups/g3/owners
        ]
    )
    groups.register(mcp, lambda: client)

    _, structured = await mcp.call_tool("graph_list_owned_groups", {"user_id": "carl@contoso.com"})
    payload = json.loads(structured["result"])

    assert payload["count"] == 2
    assert {g["id"] for g in payload["groups"]} == {"g1", "g3"}
    owner_counts = {g["id"]: g["owner_count"] for g in payload["groups"]}
    assert owner_counts == {"g1": 1, "g3": 2}
    # not present in output — "Not Owned" (g2) was correctly excluded
    assert "g2" not in {g["id"] for g in payload["groups"]}

    # 6 calls: resolve user_id, 2 pages of /groups, then one /owners
    # check per group found (3 groups total across both pages).
    assert [c[0] for c in client.calls] == [
        "/users/carl@contoso.com",
        "/groups",
        "https://graph.microsoft.com/v1.0/groups?$skiptoken=page2",
        "/groups/g1/owners",
        "/groups/g2/owners",
        "/groups/g3/owners",
    ]


class _FailingPostClient:
    """Stand-in whose POST fails with a given status, so the cancel tool's
    fallback path can be exercised. DELETE succeeds."""

    def __init__(self, post_status: int):
        self._post_status = post_status
        self.calls: list[tuple[str, str]] = []

    async def post(self, path: str, body: dict | None = None, extra_headers: dict | None = None):
        self.calls.append(("POST", path))
        raise GraphError(self._post_status, "boom")

    async def delete(self, path: str):
        self.calls.append(("DELETE", path))
        return None


def _calendar_mcp(client) -> object:
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import calendar

    mcp = FastMCP(name="test")
    calendar.register(mcp, lambda: client)
    return mcp


@pytest.mark.asyncio
async def test_list_calendar_events_targets_user_and_sets_timezone_preference():
    """user_id must switch the path off /me (an app-only token has no /me), and
    the requested time zone has to ride along as a Prefer header, otherwise Graph
    answers in UTC no matter what the agent asked for."""
    client = _CapturingClient()
    mcp = _calendar_mcp(client)

    await mcp.call_tool(
        "graph_list_calendar_events",
        {
            "start_datetime": "2026-09-15T09:00:00",
            "end_datetime": "2026-09-15T18:00:00",
            "user_id": "alice@contoso.com",
            "timezone": "China Standard Time",
        },
    )
    path, params = client.calls[0]
    assert path == "/users/alice@contoso.com/calendarView"
    assert params["startDateTime"] == "2026-09-15T09:00:00"
    assert params["endDateTime"] == "2026-09-15T18:00:00"
    assert params["$top"] == 25
    assert params["$orderby"] == "start/dateTime"
    assert client.headers[0] == {"Prefer": 'outlook.timezone="China Standard Time"'}

    client.calls.clear()
    await mcp.call_tool(
        "graph_list_calendar_events",
        {"start_datetime": "2026-09-15T09:00:00", "end_datetime": "2026-09-15T18:00:00"},
    )
    assert client.calls[0][0] == "/me/calendarView"


@pytest.mark.asyncio
async def test_list_calendar_events_caps_limit_in_schema():
    mcp = create_mcp_server(Settings())
    tool = {t.name: t for t in await mcp.list_tools()}["graph_list_calendar_events"]
    assert tool.inputSchema["properties"]["limit"]["maximum"] == 200


@pytest.mark.asyncio
async def test_get_user_availability_splits_datetime_and_timezone():
    """getSchedule takes dateTimeTimeZone objects, not ISO strings — a flat
    string here is a 400 from Graph."""
    client = _CapturingClient()
    mcp = _calendar_mcp(client)

    await mcp.call_tool(
        "graph_get_user_availability",
        {
            "user_ids": ["alice@contoso.com", "bob@contoso.com"],
            "start_datetime": "2026-09-15T09:00:00",
            "end_datetime": "2026-09-15T18:00:00",
            "interval_minutes": 60,
            "caller_user_id": "alice@contoso.com",
        },
    )
    assert client.calls[0][0] == "/users/alice@contoso.com/calendar/getSchedule"
    assert client.bodies[0] == {
        "schedules": ["alice@contoso.com", "bob@contoso.com"],
        "startTime": {"dateTime": "2026-09-15T09:00:00", "timeZone": "UTC"},
        "endTime": {"dateTime": "2026-09-15T18:00:00", "timeZone": "UTC"},
        "availabilityViewInterval": 60,
    }


@pytest.mark.asyncio
async def test_get_user_availability_rejects_too_many_mailboxes():
    client = _CapturingClient()
    mcp = _calendar_mcp(client)

    _, structured = await mcp.call_tool(
        "graph_get_user_availability",
        {
            "user_ids": [f"u{i}@contoso.com" for i in range(21)],
            "start_datetime": "2026-09-15T09:00:00",
            "end_datetime": "2026-09-15T18:00:00",
        },
    )
    payload = json.loads(structured["result"])
    assert payload["error"]["code"] == "invalid_argument"
    assert client.calls == []  # rejected before any request went out


@pytest.mark.asyncio
async def test_create_calendar_event_builds_attendees_and_teams_meeting():
    client = _CapturingClient(result={"id": "evt-1", "webLink": "https://x", "onlineMeeting": {"joinUrl": "https://teams/x"}})
    mcp = _calendar_mcp(client)

    _, structured = await mcp.call_tool(
        "graph_create_calendar_event",
        {
            "subject": "Quarterly review",
            "start_datetime": "2026-09-15T14:00:00",
            "end_datetime": "2026-09-15T15:00:00",
            "attendees": ["alice@contoso.com"],
            "optional_attendees": ["bob@contoso.com"],
            "user_id": "carl@contoso.com",
            "is_online_meeting": True,
            "location": "Room 3",
        },
    )
    assert client.calls[0][0] == "/users/carl@contoso.com/events"
    body = client.bodies[0]
    assert body["attendees"] == [
        {"emailAddress": {"address": "alice@contoso.com"}, "type": "required"},
        {"emailAddress": {"address": "bob@contoso.com"}, "type": "optional"},
    ]
    assert body["start"] == {"dateTime": "2026-09-15T14:00:00", "timeZone": "UTC"}
    assert body["isOnlineMeeting"] is True
    assert body["onlineMeetingProvider"] == "teamsForBusiness"
    assert body["location"] == {"displayName": "Room 3"}
    # An event with no body/reminder must not send empty keys Graph would reject.
    assert "body" not in body and "reminderMinutesBeforeStart" not in body

    payload = json.loads(structured["result"])
    assert payload["event_id"] == "evt-1"
    assert payload["join_url"] == "https://teams/x"
    assert payload["attendees_invited"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("post_status", [400, 403])
async def test_cancel_calendar_event_falls_back_to_delete(post_status):
    """/cancel is organizer-only and rejects appointments with no attendees;
    the user still meant "get this off the calendar", so a rejected cancel
    must fall through to a delete rather than surfacing the 400."""
    client = _FailingPostClient(post_status)
    mcp = _calendar_mcp(client)

    _, structured = await mcp.call_tool(
        "graph_cancel_calendar_event", {"event_id": "evt-1", "user_id": "carl@contoso.com"}
    )
    payload = json.loads(structured["result"])
    assert payload == {"event_id": "evt-1", "cancelled": True, "method": "deleted"}
    assert client.calls == [
        ("POST", "/users/carl@contoso.com/events/evt-1/cancel"),
        ("DELETE", "/users/carl@contoso.com/events/evt-1"),
    ]


@pytest.mark.asyncio
async def test_cancel_calendar_event_is_idempotent_on_missing_event():
    client = _FailingPostClient(404)
    mcp = _calendar_mcp(client)

    _, structured = await mcp.call_tool("graph_cancel_calendar_event", {"event_id": "gone"})
    payload = json.loads(structured["result"])
    assert payload["cancelled"] is True and payload["method"] == "already_absent"
    assert client.calls == [("POST", "/me/events/gone/cancel")]  # no pointless delete


@pytest.mark.asyncio
async def test_cancel_calendar_event_surfaces_other_errors():
    client = _FailingPostClient(429)
    mcp = _calendar_mcp(client)

    _, structured = await mcp.call_tool("graph_cancel_calendar_event", {"event_id": "evt-1"})
    payload = json.loads(structured["result"])
    assert payload["error"]["code"] == "rate_limited"
    assert len(client.calls) == 1  # did not fall through to a delete


def _mail_mcp(result: dict | None = None):
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import mail

    mcp = FastMCP(name="test")
    client = _CapturingClient(result)
    mail.register(mcp, lambda: client)
    return mcp, client


@pytest.mark.asyncio
async def test_list_messages_builds_filter_and_defaults_to_inbox():
    mcp, client = _mail_mcp()

    await mcp.call_tool(
        "graph_list_messages",
        {
            "from_address": "o'brien@contoso.com",
            "received_after": "2026-09-01T00:00:00Z",
            "unread_only": True,
            "limit": 5,
        },
    )
    path, params = client.calls[0]
    assert path == "/me/mailFolders/inbox/messages"
    assert params["$filter"] == (
        "from/emailAddress/address eq 'o''brien@contoso.com' and "
        "receivedDateTime ge 2026-09-01T00:00:00Z and isRead eq false"
    )
    assert params["$orderby"] == "receivedDateTime desc"
    assert params["$top"] == 5
    # A list must never carry bodies — that is what graph_get_message is for.
    assert "body" not in params["$select"].split(",")


@pytest.mark.asyncio
async def test_list_messages_across_all_folders_for_a_thread():
    mcp, client = _mail_mcp()

    await mcp.call_tool(
        "graph_list_messages", {"folder": None, "conversation_id": "AAQk=", "user_id": "glenn@x.ai"}
    )
    path, params = client.calls[0]
    assert path == "/users/glenn@x.ai/messages"
    assert params["$filter"] == "conversationId eq 'AAQk='"


@pytest.mark.asyncio
async def test_list_messages_rejects_search_combined_with_filters():
    """Graph rejects $search alongside $filter on messages with a 400 whose text
    explains nothing. Catching it here costs one round trip less and tells the
    agent what to do instead."""
    mcp, client = _mail_mcp()

    _, structured = await mcp.call_tool(
        "graph_list_messages", {"search": "renewal", "unread_only": True}
    )
    payload = json.loads(structured["result"])
    assert payload["error"]["code"] == "invalid_argument"
    assert "unread_only" in payload["error"]["message"]
    assert client.calls == []  # never reached Graph


@pytest.mark.asyncio
async def test_list_messages_search_quotes_term_and_drops_orderby():
    mcp, client = _mail_mcp()

    await mcp.call_tool("graph_list_messages", {"search": 'say "hi" to contoso'})
    _, params = client.calls[0]
    # An embedded quote would close the search literal early.
    assert params["$search"] == '"say  hi  to contoso"'
    assert "$orderby" not in params  # not accepted alongside $search


@pytest.mark.asyncio
async def test_list_messages_rejects_malformed_datetime():
    mcp, client = _mail_mcp()

    _, structured = await mcp.call_tool("graph_list_messages", {"received_after": "last Tuesday"})
    payload = json.loads(structured["result"])
    assert payload["error"]["code"] == "invalid_argument"
    assert client.calls == []


@pytest.mark.asyncio
async def test_get_message_truncates_a_huge_body():
    """A single message has no list field for dump_json_capped to trim, so an
    untruncated 400KB thread would be discarded wholesale and replaced by a
    'too large' notice. The head of the message is what the agent actually
    needs."""
    from graph_mcp.tools.mail import _MAX_BODY_CHARS

    long_body = "x" * (_MAX_BODY_CHARS + 5_000)
    mcp, client = _mail_mcp(
        {"id": "m1", "subject": "Re: renewal", "body": {"contentType": "text", "content": long_body}}
    )

    _, structured = await mcp.call_tool("graph_get_message", {"message_id": "m1"})
    payload = json.loads(structured["result"])
    body = payload["message"]["body"]
    assert body["truncated"] is True
    assert body["original_length"] == len(long_body)
    assert len(body["content"]) == _MAX_BODY_CHARS
    assert payload["message"]["subject"] == "Re: renewal"
    # Plain text by default: HTML costs several times the tokens for the same words.
    assert client.headers[0]["Prefer"] == 'outlook.body-content-type="text"'


@pytest.mark.asyncio
async def test_get_message_attachments_never_pull_content_bytes():
    mcp, client = _mail_mcp({"id": "m1", "value": [{"id": "a1", "name": "quote.pdf"}]})

    await mcp.call_tool(
        "graph_get_message", {"message_id": "m1", "include_attachments": True, "body_format": "html"}
    )
    assert client.calls[1][0] == "/me/messages/m1/attachments"
    select = client.calls[1][1]["$select"]
    assert "contentBytes" not in select
    assert client.headers[0]["Prefer"] == 'outlook.body-content-type="html"'


def _b64(n: int, fill: bytes = b"a") -> str:
    import base64

    return base64.b64encode(fill * n).decode()


async def _send(mcp, **extra):
    args = {"to_recipients": ["bob@contoso.com"], "subject": "s", "body": "b", **extra}
    _, structured = await mcp.call_tool("graph_send_mail", args)
    return json.loads(structured["result"])


@pytest.mark.asyncio
async def test_send_mail_attaches_one_file_correctly():
    mcp, client = _mail_mcp({})
    content = _b64(10)
    result = await _send(
        mcp,
        attachments=[{"filename": "quote.pdf", "content_type": "application/pdf", "content_base64": content}],
    )
    assert result == {"status": "sent"}
    assert client.calls[0][0] == "/me/sendMail"
    assert client.bodies[0]["message"]["attachments"] == [
        {
            "@odata.type": "#microsoft.graph.fileAttachment",
            "name": "quote.pdf",
            "contentType": "application/pdf",
            "contentBytes": content,
        }
    ]


@pytest.mark.asyncio
async def test_send_mail_attaches_multiple_files_up_to_limit():
    mcp, client = _mail_mcp({})
    atts = [{"filename": f"f{i}.txt", "content_base64": _b64(100, bytes([65 + i]))} for i in range(5)]
    await _send(mcp, attachments=atts)
    sent = client.bodies[0]["message"]["attachments"]
    assert [a["name"] for a in sent] == [a["filename"] for a in atts]
    assert [a["contentBytes"] for a in sent] == [a["content_base64"] for a in atts]
    # No content_type given -> guessed from the extension.
    assert all(a["contentType"] == "text/plain" for a in sent)


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [None, []])
async def test_send_mail_without_attachments_matches_prior_payload_shape(value):
    mcp, client = _mail_mcp({})
    await _send(mcp)
    await _send(mcp, attachments=value)
    expected = {
        "message": {
            "subject": "s",
            "body": {"contentType": "Text", "content": "b"},
            "toRecipients": [{"emailAddress": {"address": "bob@contoso.com"}}],
        },
        "saveToSentItems": True,
    }
    assert client.bodies == [expected, expected]


@pytest.mark.asyncio
async def test_send_mail_rejects_invalid_base64_attachment():
    mcp, client = _mail_mcp({})
    result = await _send(mcp, attachments=[{"filename": "bad.bin", "content_base64": "not base64!!"}])
    assert result["error"]["code"] == "invalid_argument"
    assert "bad.bin" in result["error"]["message"]
    assert client.calls == []


@pytest.mark.asyncio
async def test_send_mail_rejects_attachment_over_500kb():
    mcp, client = _mail_mcp({})
    result = await _send(mcp, attachments=[{"filename": "big.pdf", "content_base64": _b64(500_001)}])
    assert result["error"]["code"] == "invalid_argument"
    assert "per-file" in result["error"]["message"]
    assert client.calls == []


@pytest.mark.asyncio
async def test_send_mail_rejects_more_than_5_attachments():
    mcp, client = _mail_mcp({})
    atts = [{"filename": f"f{i}.txt", "content_base64": _b64(1)} for i in range(6)]
    result = await _send(mcp, attachments=atts)
    assert result["error"]["code"] == "invalid_argument"
    assert "5 attachments max" in result["error"]["message"]
    assert client.calls == []


@pytest.mark.asyncio
async def test_send_mail_allows_attachment_at_exactly_500kb_boundary():
    mcp, client = _mail_mcp({})
    result = await _send(mcp, attachments=[{"filename": "edge.bin", "content_base64": _b64(500_000)}])
    assert result == {"status": "sent"}
    assert len(client.calls) == 1


@pytest.mark.asyncio
async def test_send_mail_rejects_attachment_missing_filename():
    mcp, client = _mail_mcp({})
    result = await _send(mcp, attachments=[{"content_base64": _b64(1)}])
    assert result["error"]["code"] == "invalid_argument"
    assert "'filename'" in result["error"]["message"]
    assert client.calls == []


@pytest.mark.asyncio
async def test_send_mail_attachments_do_not_leak_across_calls():
    mcp1, client1 = _mail_mcp({})
    mcp2, client2 = _mail_mcp({})
    first = _b64(10, b"x")
    await _send(mcp1, attachments=[{"filename": "one.txt", "content_base64": first}])
    await _send(mcp2, attachments=[{"filename": "two.txt", "content_base64": _b64(10, b"y")}])
    assert first not in json.dumps(client2.bodies)
    assert [a["name"] for a in client2.bodies[0]["message"]["attachments"]] == ["two.txt"]


@pytest.mark.asyncio
async def test_send_mail_rejects_attachments_over_700kb_total():
    mcp, client = _mail_mcp({})
    atts = [{"filename": f"p{i}.bin", "content_base64": _b64(350_001)} for i in range(2)]
    result = await _send(mcp, attachments=atts)
    assert result["error"]["code"] == "invalid_argument"
    assert "combined" in result["error"]["message"]
    assert client.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "variant",
    [
        "mime_wrapped",
        "data_uri",
        "url_safe",
        "no_padding",
        "surrounding_whitespace",
    ],
)
async def test_send_mail_accepts_common_base64_variants(variant):
    # PRD-20416: agents hand over base64 from `base64` CLI (76-col wrapped),
    # data: URIs, the URL-safe alphabet or with padding dropped. All decode to
    # the same bytes, so the mail must go out with standard base64.
    import base64

    raw = bytes(range(256)) * 40 + b"<html>\xe6\x8a\xa5\xe5\x91\x8a</html>?>"
    std = base64.b64encode(raw).decode()
    value = {
        "mime_wrapped": base64.encodebytes(raw).decode(),
        "data_uri": "data:text/html;base64," + std,
        "url_safe": base64.urlsafe_b64encode(raw).decode(),
        "no_padding": std.rstrip("="),
        "surrounding_whitespace": f"\n  {std}  \r\n",
    }[variant]
    assert value != std
    mcp, client = _mail_mcp({})
    result = await _send(mcp, attachments=[{"filename": "r.html", "content_base64": value}])
    assert result == {"status": "sent"}
    sent = client.bodies[0]["message"]["attachments"][0]
    assert sent["contentBytes"] == std
    assert sent["contentType"] == "text/html"


@pytest.mark.asyncio
async def test_send_mail_encodes_content_text_attachment():
    import base64

    html = "<html><body><h1>Monthly Report</h1></body></html>"
    mcp, client = _mail_mcp({})
    result = await _send(mcp, attachments=[{"filename": "report.html", "content_text": html}])
    assert result == {"status": "sent"}
    sent = client.bodies[0]["message"]["attachments"][0]
    assert base64.b64decode(sent["contentBytes"], validate=True).decode("utf-8") == html
    assert sent["contentType"] == "text/html"
    assert sent["name"] == "report.html"


@pytest.mark.asyncio
async def test_send_mail_content_text_counts_utf8_bytes_against_limit():
    mcp, client = _mail_mcp({})
    # 166,667 three-byte chars = 500,001 bytes > 500 KB, though under 500k chars.
    result = await _send(mcp, attachments=[{"filename": "big.txt", "content_text": "€" * 166_667}])
    assert result["error"]["code"] == "invalid_argument"
    assert "per-file" in result["error"]["message"]
    assert client.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "att",
    [
        {"filename": "x.txt"},
        {"filename": "x.txt", "content_text": "a", "content_base64": "YQ=="},
        {"filename": "x.txt", "content_text": ""},
    ],
)
async def test_send_mail_requires_exactly_one_content_field(att):
    mcp, client = _mail_mcp({})
    result = await _send(mcp, attachments=[att])
    assert result["error"]["code"] == "invalid_argument"
    assert "exactly one of 'content_url', 'content_base64' or 'content_text'" in result["error"]["message"]
    assert client.calls == []


@pytest.mark.asyncio
async def test_send_mail_invalid_base64_points_to_content_text():
    mcp, client = _mail_mcp({})
    result = await _send(
        mcp, attachments=[{"filename": "r.html", "content_base64": "<html>raw</html>"}]
    )
    assert result["error"]["code"] == "invalid_argument"
    assert "content_text" in result["error"]["message"]
    assert client.calls == []


class _AttachmentClient(_CapturingClient):
    def __init__(self, meta: dict, data: bytes = b""):
        super().__init__(meta)
        self.data = data
        self.content_paths: list[str] = []

    async def get_content(self, path: str) -> bytes:
        self.content_paths.append(path)
        return self.data


def _xlsx(sheets: dict[str, list[list]]) -> bytes:
    import io

    from openpyxl import Workbook

    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        for row in rows:
            ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


async def _read_attachment(meta: dict, data: bytes = b"", **args):
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import mail

    mcp = FastMCP(name="test")
    client = _AttachmentClient(meta, data)
    mail.register(mcp, lambda: client)
    _, structured = await mcp.call_tool(
        "graph_read_mail_attachment", {"message_id": "m1", "attachment_id": "a1", **args}
    )
    return json.loads(structured["result"]), client


def _file_meta(name: str, size: int = 1000) -> dict:
    return {"@odata.type": "#microsoft.graph.fileAttachment", "name": name, "size": size}


@pytest.mark.asyncio
async def test_read_attachment_parses_xlsx_rows():
    import datetime as dt

    data = _xlsx(
        {
            "Summary": [["Client", "Hours", "Date"], ["Contoso", 12.5, dt.date(2026, 10, 1)]],
            "Raw": [["x"]],
        }
    )
    payload, client = await _read_attachment(_file_meta("report.xlsx", len(data)), data)
    assert payload["sheets"] == ["Summary", "Raw"]
    assert payload["sheet"] == "Summary"
    assert payload["rows"][0] == ["Client", "Hours", "Date"]
    assert payload["rows"][1][:2] == ["Contoso", 12.5]
    assert payload["rows"][1][2].startswith("2026-10-01")
    assert payload["total_rows"] == 2 and payload["has_more"] is False
    # Metadata first without contentBytes, then the raw $value stream.
    assert "contentBytes" not in client.calls[0][1]["$select"]
    assert client.content_paths == ["/me/messages/m1/attachments/a1/$value"]


@pytest.mark.asyncio
async def test_read_attachment_picks_sheet_and_pages():
    data = _xlsx({"A": [["h"]], "B": [["h"]] + [[i] for i in range(1, 11)]})
    payload, _ = await _read_attachment(
        _file_meta("r.xlsx"), data, sheet="B", start_row=4, max_rows=3, user_id="u@x.ai"
    )
    assert payload["sheet"] == "B"
    assert payload["rows"] == [[3], [4], [5]]
    assert payload["total_rows"] == 11 and payload["has_more"] is True

    payload, _ = await _read_attachment(_file_meta("r.xlsx"), data, sheet="Nope")
    assert payload["error"]["code"] == "invalid_argument"
    assert "A" in payload["error"]["message"] and "B" in payload["error"]["message"]


@pytest.mark.asyncio
async def test_read_attachment_shrinks_page_to_fit_and_keeps_counters_true():
    from graph_mcp._json import MAX_CHARS

    wide = [["y" * 250] * 4 for _ in range(200)]
    data = _xlsx({"S": wide})
    payload, _ = await _read_attachment(_file_meta("big.xlsx"), data)
    n = payload["returned_rows"]
    assert 0 < n < 200
    assert len(payload["rows"]) == n
    assert payload["has_more"] is True
    assert len(json.dumps(payload, separators=(",", ":"), ensure_ascii=False)) <= MAX_CHARS


@pytest.mark.asyncio
async def test_read_attachment_csv_and_text():
    payload, _ = await _read_attachment(
        _file_meta("t.csv"), "\ufeffname,qty\n\nwidget,3\n".encode()
    )
    assert payload["rows"] == [["name", "qty"], ["widget", "3"]]

    payload, _ = await _read_attachment(_file_meta("notes.txt"), "hello wörld".encode())
    assert payload["content"] == "hello wörld"


@pytest.mark.asyncio
async def test_read_attachment_rejects_unsupported_before_downloading():
    for meta in (
        _file_meta("contract.pdf"),
        _file_meta("huge.xlsx", 50 * 1024 * 1024),
        {"@odata.type": "#microsoft.graph.itemAttachment", "name": "Fwd: hi", "size": 10},
    ):
        payload, client = await _read_attachment(meta, b"")
        assert payload["error"]["code"] == "invalid_argument", meta
        assert client.content_paths == []


@pytest.mark.asyncio
async def test_read_attachment_reports_corrupt_xlsx():
    payload, _ = await _read_attachment(_file_meta("bad.xlsx"), b"PK\x03\x04 truncated zip")
    assert payload["error"]["code"] == "invalid_argument"


def _xls(rows: list[list]) -> bytes:
    import io

    import xlwt

    book = xlwt.Workbook()
    ws = book.add_sheet("Data")
    date_style = xlwt.easyxf(num_format_str="YYYY-MM-DD")
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            if hasattr(value, "year"):
                ws.write(r, c, value, date_style)
            else:
                ws.write(r, c, value)
    buf = io.BytesIO()
    book.save(buf)
    return buf.getvalue()


@pytest.mark.asyncio
async def test_read_attachment_parses_legacy_xls():
    import datetime as dt

    data = _xls([["Client", "Qty", "Date"], ["Contoso", 3, dt.datetime(2026, 10, 1)]])
    payload, _ = await _read_attachment(_file_meta("old.xls"), data)
    assert payload["format"] == "xls"
    assert payload["sheets"] == ["Data"]
    assert payload["rows"][0] == ["Client", "Qty", "Date"]
    # Whole numbers stay ints (xlrd hands back 3.0) and dates are not raw serials.
    assert payload["rows"][1] == ["Contoso", 3, "2026-10-01T00:00:00"]


@pytest.mark.asyncio
async def test_read_attachment_detects_format_from_content_not_name():
    # An .xlsx renamed .xls, and one with no extension at all.
    data = _xlsx({"S": [["a", "b"]]})
    for name in ("renamed.xls", "export"):
        payload, _ = await _read_attachment(_file_meta(name), data)
        assert payload["format"] == "xlsx" and payload["rows"] == [["a", "b"]], name

    # A real .xls named .xlsx.
    payload, _ = await _read_attachment(_file_meta("wrong.xlsx"), _xls([["x", 1]]))
    assert payload["format"] == "xls" and payload["rows"] == [["x", 1]]

    # Reporting systems often export tab-separated text as .xls.
    payload, _ = await _read_attachment(_file_meta("report.xls"), b"name\tqty\nwidget\t3\n")
    assert payload["format"] == "csv"
    assert payload["rows"] == [["name", "qty"], ["widget", "3"]]

    # ...or an HTML table; returned as text rather than mangled into rows.
    payload, _ = await _read_attachment(_file_meta("report.xls"), b"<html><table></table></html>")
    assert payload["format"] == "text"


@pytest.mark.asyncio
async def test_read_attachment_rejects_ole_file_that_is_not_xls():
    ole_garbage = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600
    payload, _ = await _read_attachment(_file_meta("x.xls"), ole_garbage)
    assert payload["error"]["code"] == "invalid_argument"


class _DeleteMessageClient:
    """GraphClient stand-in for graph_delete_message (PRD-21578): DELETE can
    succeed, 404 (already gone -- must still report success), or raise any
    other GraphError (must surface as the structured envelope, not success)."""

    def __init__(self, delete_error: GraphError | None = None):
        self._delete_error = delete_error
        self.calls: list[str] = []

    async def delete(self, path: str):
        self.calls.append(path)
        if self._delete_error is not None:
            raise self._delete_error
        return None


def _delete_message_mcp(delete_error: GraphError | None = None):
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import mail

    mcp = FastMCP(name="test")
    client = _DeleteMessageClient(delete_error)
    mail.register(mcp, lambda: client)
    return mcp, client


@pytest.mark.asyncio
async def test_delete_message_with_explicit_user_id():
    """TC1/AC1: an explicit user_id routes through /users/{id}, the app-only
    / "someone else's mailbox" shape."""
    mcp, client = _delete_message_mcp()

    _, structured = await mcp.call_tool(
        "graph_delete_message", {"message_id": "m1", "user_id": "u1"}
    )
    payload = json.loads(structured["result"])

    assert client.calls == ["/users/u1/messages/m1"]
    assert payload == {"user_id": "u1", "message_id": "m1", "deleted": True}


@pytest.mark.asyncio
async def test_delete_message_defaults_to_me():
    """TC2/AC2: omitting user_id routes through /me, same convention as
    graph_get_message."""
    mcp, client = _delete_message_mcp()

    _, structured = await mcp.call_tool("graph_delete_message", {"message_id": "m1"})
    payload = json.loads(structured["result"])

    assert client.calls == ["/me/messages/m1"]
    assert payload == {"user_id": "me", "message_id": "m1", "deleted": True}


@pytest.mark.asyncio
async def test_delete_message_is_idempotent_on_404():
    """TC3/AC3: deleting an already-gone message_id is success, not an
    error -- matches graph_delete_file/graph_remove_managed_device."""
    mcp, client = _delete_message_mcp(delete_error=GraphError(404, "not found"))

    _, structured = await mcp.call_tool("graph_delete_message", {"message_id": "gone"})
    payload = json.loads(structured["result"])

    assert payload == {"user_id": "me", "message_id": "gone", "deleted": True}


@pytest.mark.asyncio
async def test_delete_message_surfaces_non_404_error():
    """TC4/AC4: a non-404 Graph error (e.g. 403 when the token lacks
    Mail.ReadWrite) must come back as the structured envelope, with no
    "deleted": true anywhere in the response."""
    mcp, client = _delete_message_mcp(delete_error=GraphError(403, "forbidden"))

    _, structured = await mcp.call_tool("graph_delete_message", {"message_id": "m1"})
    payload = json.loads(structured["result"])

    assert "deleted" not in payload
    assert payload["error"]["code"] == "unauthorized"


@pytest.mark.asyncio
async def test_delete_message_annotations():
    """TC5/AC5: mirrors the three existing delete tools' annotation shape --
    not read-only, destructive, idempotent."""
    mcp = create_mcp_server(Settings())
    tools = {t.name: t for t in await mcp.list_tools()}
    annotations = tools["graph_delete_message"].annotations

    assert annotations.readOnlyHint is False
    assert annotations.destructiveHint is True
    assert annotations.idempotentHint is True


# --- PRD-20219: W2 onboarding gaps -------------------------------------------

_PROFILE_ARGS = {
    "office_location": "HQ 3F",
    "business_phones": ["+1 555 0100"],
    "mobile_phone": "+1 555 0199",
    "street_address": "1 Main St",
    "city": "Springfield",
    "state": "IL",
    "postal_code": "62701",
    "company_name": "Acme",
    "employee_hire_date": "2026-10-20",
}

_BASE_CREATE_ARGS = {
    "display_name": "Alice Smith",
    "user_principal_name": "alice@contoso.com",
    "mail_nickname": "alice",
    "password": "Tmp-Pa55word!",
    "usage_location": "US",
}


@pytest.mark.asyncio
async def test_create_user_sends_address_phone_company_and_hire_date():
    from graph_mcp.tools import users

    mcp, client = _register(users)
    await mcp.call_tool("graph_create_user", {**_BASE_CREATE_ARGS, **_PROFILE_ARGS})

    assert client.calls[0][0] == "/users"
    body = client.bodies[0]
    assert body["officeLocation"] == "HQ 3F"
    assert body["businessPhones"] == ["+1 555 0100"]
    assert body["mobilePhone"] == "+1 555 0199"
    assert body["streetAddress"] == "1 Main St"
    assert body["city"] == "Springfield"
    assert body["state"] == "IL"
    assert body["postalCode"] == "62701"
    assert body["companyName"] == "Acme"
    # Graph rejects a bare date for this DateTimeOffset field.
    assert body["employeeHireDate"] == "2026-10-20T00:00:00Z"


@pytest.mark.asyncio
async def test_create_user_without_new_fields_keeps_prior_body_shape():
    from graph_mcp.tools import users

    mcp, client = _register(users)
    await mcp.call_tool("graph_create_user", _BASE_CREATE_ARGS)

    assert set(client.bodies[0]) == {
        "displayName",
        "userPrincipalName",
        "mailNickname",
        "accountEnabled",
        "usageLocation",
        "passwordProfile",
    }


@pytest.mark.asyncio
async def test_create_user_rejects_malformed_hire_date_without_calling_graph():
    from graph_mcp.tools import users

    mcp, client = _register(users)
    result = await mcp.call_tool(
        "graph_create_user", {**_BASE_CREATE_ARGS, "employee_hire_date": "20/10/2026"}
    )

    assert client.calls == []
    assert json.loads(result[0][0].text)["error"]["code"] == "invalid_argument"


# --- PRD-20412: confirm forced password-change at first sign-in -------------


@pytest.mark.asyncio
async def test_create_user_response_confirms_forced_password_change():
    """AC1: Graph's own 201 response never includes passwordProfile (its
    documented default property set omits it), so without an explicit
    confirmation field the caller has no way to tell the account was
    created with a forced password change — even though the body we sent
    already requested it."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    result = await mcp.call_tool("graph_create_user", _BASE_CREATE_ARGS)
    payload = json.loads(result[0][0].text)

    assert payload["passwordChangeRequiredAtNextSignIn"] is True


@pytest.mark.asyncio
async def test_create_user_description_documents_forced_password_change():
    """AC2: a caller that only reads the tool definition (no source access)
    must be able to tell every created account requires a password change
    at next sign-in, and that this cannot be turned off per call."""
    mcp = create_mcp_server(Settings())
    tools = {t.name: t for t in await mcp.list_tools()}
    description = " ".join((tools["graph_create_user"].description or "").lower().split())

    assert "password" in description
    assert "next sign-in" in description
    assert "not configurable" in description


@pytest.mark.asyncio
async def test_create_user_error_envelope_has_no_password_confirmation():
    """AC3: an account that was never created cannot have had any setting
    take effect on it — the confirmation field must not leak into the
    error path."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import users

    client = _FailingPostClient(400)
    mcp = FastMCP(name="test")
    users.register(mcp, lambda: client)

    result = await mcp.call_tool("graph_create_user", _BASE_CREATE_ARGS)
    payload = json.loads(result[0][0].text)

    assert "error" in payload
    assert "passwordChangeRequiredAtNextSignIn" not in payload


@pytest.mark.asyncio
async def test_create_user_response_is_additive_only():
    """AC4: every field present in today's response must still be present,
    unchanged — the confirmation field is additive only, nothing is
    renamed or removed."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import users

    original_result = {
        "id": "87d349ed-44d7-43e1-9a83-5f2406dee5bd",
        "displayName": "Alice Smith",
        "userPrincipalName": "alice@contoso.com",
        "mail": "alice@contoso.com",
    }
    client = _CapturingClient(result=original_result)
    mcp = FastMCP(name="test")
    users.register(mcp, lambda: client)

    result = await mcp.call_tool("graph_create_user", _BASE_CREATE_ARGS)
    payload = json.loads(result[0][0].text)

    for key, value in original_result.items():
        assert payload[key] == value
    assert payload["passwordChangeRequiredAtNextSignIn"] is True
    assert set(payload) == set(original_result) | {"passwordChangeRequiredAtNextSignIn"}


@pytest.mark.asyncio
async def test_create_user_confirmation_is_per_call_not_shared_state():
    """AC5: two consecutive calls with different tokens/passwords/names must
    not leak into each other's response — the merge must build a fresh dict
    per call, never touch shared/module-level state."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import users

    client_a = _CapturingClient(result={"id": "user-a", "displayName": "Alice Smith"})
    mcp_a = FastMCP(name="test-a")
    users.register(mcp_a, lambda: client_a)

    client_b = _CapturingClient(result={"id": "user-b", "displayName": "Bob Jones"})
    mcp_b = FastMCP(name="test-b")
    users.register(mcp_b, lambda: client_b)

    result_a = await mcp_a.call_tool(
        "graph_create_user", {**_BASE_CREATE_ARGS, "display_name": "Alice Smith"}
    )
    result_b = await mcp_b.call_tool(
        "graph_create_user",
        {
            **_BASE_CREATE_ARGS,
            "display_name": "Bob Jones",
            "user_principal_name": "bob@contoso.com",
            "mail_nickname": "bob",
            "password": "Other-Pa55word!",
        },
    )

    payload_a = json.loads(result_a[0][0].text)
    payload_b = json.loads(result_b[0][0].text)

    assert payload_a == {
        "id": "user-a",
        "displayName": "Alice Smith",
        "passwordChangeRequiredAtNextSignIn": True,
    }
    assert payload_b == {
        "id": "user-b",
        "displayName": "Bob Jones",
        "passwordChangeRequiredAtNextSignIn": True,
    }
    # each call's own body stayed its own, too.
    assert client_a.bodies[0]["userPrincipalName"] == "alice@contoso.com"
    assert client_b.bodies[0]["userPrincipalName"] == "bob@contoso.com"


@pytest.mark.asyncio
async def test_update_user_patches_only_the_given_profile_field():
    from graph_mcp.tools import users

    mcp, client = _register(users)
    await mcp.call_tool("graph_update_user", {"user_id": "u1", "street_address": "2 Elm St"})

    assert client.methods == ["PATCH", "GET"]  # PRD-20393 r2: re-read after PATCH
    assert client.calls[0][0] == "/users/u1"
    assert client.bodies[0] == {"streetAddress": "2 Elm St"}


@pytest.mark.asyncio
async def test_update_user_keeps_full_iso_hire_date():
    from graph_mcp.tools import users

    mcp, client = _register(users)
    await mcp.call_tool(
        "graph_update_user",
        {"user_id": "u1", "employee_hire_date": "2026-10-20T09:00:00+08:00", "company_name": "Acme"},
    )

    assert client.bodies[0] == {
        "employeeHireDate": "2026-10-20T09:00:00+08:00",
        "companyName": "Acme",
    }


@pytest.mark.asyncio
async def test_update_user_writes_employee_id():
    """PRD-20321 / AC1: graph_update_user(employee_id=...) must PATCH employeeId."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    await mcp.call_tool("graph_update_user", {"user_id": "u1", "employee_id": "E12345"})

    assert client.methods == ["PATCH", "GET"]  # PRD-20393 r2: re-read after PATCH
    assert client.bodies[0] == {"employeeId": "E12345"}


@pytest.mark.asyncio
async def test_update_user_clears_employee_id():
    """PRD-20321 / AC2: clear_employee_id=True must PATCH employeeId to null,
    not merely omit it (omitting it would leave the existing value untouched)."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    await mcp.call_tool("graph_update_user", {"user_id": "u1", "clear_employee_id": True})

    assert client.methods == ["PATCH", "GET"]  # PRD-20393 r2: re-read after PATCH
    assert client.bodies[0] == {"employeeId": None}


@pytest.mark.asyncio
async def test_update_user_rejects_employee_id_and_clear_together():
    """PRD-20321 / AC3: passing both is ambiguous -- must error before calling Graph."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    result = await mcp.call_tool(
        "graph_update_user",
        {"user_id": "u1", "employee_id": "E12345", "clear_employee_id": True},
    )

    assert client.calls == []
    assert json.loads(result[0][0].text)["error"]["code"] == "invalid_argument"


@pytest.mark.asyncio
async def test_get_user_returns_given_name_and_surname():
    """PRD-20321 / AC4: givenName/surname (and employeeId, AC1/AC2's read side)
    must be requested from Graph and passed through, confirming the gap was
    connector-side ($select never asked for them), not account-data-side."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    client._result = {
        "id": "u1",
        "givenName": "Alice",
        "surname": "Smith",
        "employeeId": "E12345",
    }
    result = json.loads((await mcp.call_tool("graph_get_user", {"user_id": "u1"}))[0][0].text)

    assert result["givenName"] == "Alice"
    assert result["surname"] == "Smith"
    assert result["employeeId"] == "E12345"
    select = client.calls[0][1]["$select"]
    assert "givenName" in select
    assert "surname" in select
    assert "employeeId" in select


# --- PRD-20393: offboarding Graph interface changes -------------------------


@pytest.mark.asyncio
async def test_list_user_groups_paginates_with_skiptoken():
    """AC1/TC1 (PRD-20393 round 2, Defect 1 fix): chaining next_page_token
    across calls must return every group exactly once and terminate with
    has_more=false, next_page_token=null -- for a user who also has
    non-group `memberOf` entries (e.g. a directory role).

    Round 1's version of this test only ever fed the fake client
    already-pure-group pages, so it never exercised the mixed-type
    `/memberOf` response that caused Defect 1 in production (a raw page
    whose items were all filtered out client-side still carried a valid
    $skiptoken, so the walk could show runs of empty pages and, in the
    worst case, never converge). The round-2 fix moves the group-only
    filter from client-side Python into the Graph request itself (the
    OData cast `/memberOf/microsoft.graph.group`), so the fake client here
    never needs to model a non-group item in `value` at all -- Graph's own
    endpoint contract is that every item it returns already is a group.
    The regression guard for Defect 1 is therefore the request path
    assertion below plus "pagination terminates with the right set and no
    duplicates", not a client-side type filter (there isn't one anymore).
    """
    from graph_mcp.tools import groups

    mcp, client = _register(groups)
    client._result = {
        "value": [{"id": "g1", "groupTypes": [], "mailEnabled": False}],
        "@odata.nextLink": (
            "https://graph.microsoft.com/v1.0/users/u1/"
            "memberOf/microsoft.graph.group?$skiptoken=P1"
        ),
    }
    first = json.loads(
        (await mcp.call_tool("graph_list_user_groups", {"user_id": "u1", "max_results": 1}))[
            0
        ][0].text
    )
    assert first["has_more"] is True
    assert first["next_page_token"] == "P1"
    assert [g["id"] for g in first["groups"]] == ["g1"]
    assert client.calls[0][0] == "/users/u1/memberOf/microsoft.graph.group"

    client._result = {
        "value": [{"id": "g2", "groupTypes": [], "mailEnabled": False}],
        "@odata.nextLink": (
            "https://graph.microsoft.com/v1.0/users/u1/"
            "memberOf/microsoft.graph.group?$skiptoken=P2"
        ),
    }
    second = json.loads(
        (
            await mcp.call_tool(
                "graph_list_user_groups", {"user_id": "u1", "max_results": 1, "page_token": "P1"}
            )
        )[0][0].text
    )
    assert second["has_more"] is True
    assert second["next_page_token"] == "P2"
    assert [g["id"] for g in second["groups"]] == ["g2"]
    assert client.calls[1][1]["$skiptoken"] == "P1"

    client._result = {"value": [{"id": "g3", "groupTypes": [], "mailEnabled": False}]}
    third = json.loads(
        (
            await mcp.call_tool(
                "graph_list_user_groups", {"user_id": "u1", "max_results": 1, "page_token": "P2"}
            )
        )[0][0].text
    )
    assert third["has_more"] is False
    assert third["next_page_token"] is None
    assert [g["id"] for g in third["groups"]] == ["g3"]
    assert client.calls[2][1]["$skiptoken"] == "P2"

    # Every group across all three one-at-a-time pages, no duplicates,
    # same set a single max_results=200 call would return.
    all_ids = [g["id"] for page in (first, second, third) for g in page["groups"]]
    assert all_ids == ["g1", "g2", "g3"]
    assert len(set(all_ids)) == len(all_ids)


@pytest.mark.asyncio
async def test_list_user_groups_returns_group_type_mail_enabled_and_sync_source():
    """AC2/TC2: every group entry must report groupTypes, mailEnabled and a
    sync_source derived from onPremisesSyncEnabled."""
    from graph_mcp.tools import groups

    mcp, client = _register(groups)
    client._result = {
        "value": [
            {
                "id": "g1",
                "groupTypes": ["Unified"],
                "mailEnabled": True,
                "onPremisesSyncEnabled": True,
            },
            {"id": "g2", "groupTypes": [], "mailEnabled": False, "onPremisesSyncEnabled": None},
        ]
    }
    result = json.loads(
        (await mcp.call_tool("graph_list_user_groups", {"user_id": "u1"}))[0][0].text
    )

    by_id = {g["id"]: g for g in result["groups"]}
    assert by_id["g1"]["sync_source"] == "on-premises"
    assert by_id["g1"]["mailEnabled"] is True
    assert by_id["g1"]["groupTypes"] == ["Unified"]
    assert by_id["g2"]["sync_source"] == "cloud"
    assert "onPremisesSyncEnabled" in client.calls[0][1]["$select"]


@pytest.mark.asyncio
async def test_list_groups_paginates_with_skiptoken():
    """AC3/TC3: graph_list_groups must follow the same one-page-per-call
    pagination contract as graph_list_user_groups/graph_list_group_members."""
    from graph_mcp.tools import groups

    mcp, client = _register(groups)
    client._result = {
        "value": [{"id": "g1"}],
        "@odata.nextLink": "https://graph.microsoft.com/v1.0/groups?$skiptoken=P1",
    }
    first = json.loads((await mcp.call_tool("graph_list_groups", {}))[0][0].text)
    assert first["has_more"] is True
    assert first["next_page_token"] == "P1"

    client._result = {"value": [{"id": "g2"}]}
    second = json.loads(
        (await mcp.call_tool("graph_list_groups", {"page_token": "P1"}))[0][0].text
    )
    assert second["has_more"] is False
    assert second["next_page_token"] is None
    assert client.calls[1][1]["$skiptoken"] == "P1"


@pytest.mark.asyncio
async def test_list_groups_returns_is_assignable_to_role():
    """AC1/AC2/TC1/TC2: every graph_list_groups entry must report
    isAssignableToRole exactly as Graph returns it -- true, false or null --
    and the field must be requested via $select (PRD-21804)."""
    from graph_mcp.tools import groups

    mcp, client = _register(groups)
    client._result = {
        "value": [
            {"id": "g1", "displayName": "test two", "isAssignableToRole": True},
            {"id": "g2", "displayName": "ordinary false", "isAssignableToRole": False},
            {"id": "g3", "displayName": "ordinary null", "isAssignableToRole": None},
        ]
    }
    result = json.loads((await mcp.call_tool("graph_list_groups", {}))[0][0].text)

    by_id = {g["id"]: g for g in result["groups"]}
    assert by_id["g1"]["isAssignableToRole"] is True
    assert by_id["g2"]["isAssignableToRole"] is False
    assert by_id["g3"]["isAssignableToRole"] is None
    assert by_id["g3"]["isAssignableToRole"] is not False
    assert "isAssignableToRole" in client.calls[0][1]["$select"]


@pytest.mark.asyncio
async def test_list_groups_derives_sync_source_and_returns_on_premises_sync_enabled():
    """AC3/TC3: graph_list_groups must derive sync_source from
    onPremisesSyncEnabled with the same rule graph_get_group uses, and must
    request onPremisesSyncEnabled via $select (PRD-21804)."""
    from graph_mcp.tools import groups

    mcp, client = _register(groups)
    client._result = {
        "value": [
            {"id": "g1", "onPremisesSyncEnabled": True},
            {"id": "g2", "onPremisesSyncEnabled": False},
            {"id": "g3", "onPremisesSyncEnabled": None},
        ]
    }
    result = json.loads((await mcp.call_tool("graph_list_groups", {}))[0][0].text)

    by_id = {g["id"]: g for g in result["groups"]}
    assert by_id["g1"]["sync_source"] == "on-premises"
    assert by_id["g1"]["onPremisesSyncEnabled"] is True
    assert by_id["g2"]["sync_source"] == "cloud"
    assert by_id["g3"]["sync_source"] == "cloud"
    assert by_id["g3"]["onPremisesSyncEnabled"] is None
    assert "onPremisesSyncEnabled" in client.calls[0][1]["$select"]


@pytest.mark.asyncio
async def test_list_groups_description_documents_is_assignable_to_role():
    """AC6/TC6: graph_list_groups's description must document
    isAssignableToRole with the same "null means an ordinary group" wording
    as graph_get_group (PRD-21804)."""
    mcp = create_mcp_server(Settings())
    tools = {t.name: t for t in await mcp.list_tools()}
    description = " ".join((tools["graph_list_groups"].description or "").lower().split())

    assert "isassignabletorole" in description
    assert "null" in description
    assert "ordinary group" in description


@pytest.mark.asyncio
async def test_list_users_paginates_with_skiptoken():
    """AC4/TC4: graph_list_users must follow the one-page-per-call contract,
    chaining next_page_token rather than walking pages internally."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    client._result = {
        "value": [{"id": "u1"}],
        "@odata.nextLink": "https://graph.microsoft.com/v1.0/users?$skiptoken=P1",
    }
    first = json.loads((await mcp.call_tool("graph_list_users", {}))[0][0].text)
    assert first["has_more"] is True
    assert first["next_page_token"] == "P1"

    client._result = {"value": [{"id": "u2"}]}
    second = json.loads(
        (await mcp.call_tool("graph_list_users", {"page_token": "P1"}))[0][0].text
    )
    assert second["has_more"] is False
    assert second["next_page_token"] is None
    assert client.calls[1][1]["$skiptoken"] == "P1"


@pytest.mark.asyncio
async def test_update_user_omitted_new_fields_are_not_sent():
    """AC5/TC5: omitting the five new fields must not add any of their keys
    to the PATCH body -- only whatever else was actually passed."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    await mcp.call_tool("graph_update_user", {"user_id": "u1", "job_title": "Engineer"})

    assert client.methods == ["PATCH", "GET"]  # PRD-20393 r2: re-read after PATCH
    assert client.bodies[0] == {"jobTitle": "Engineer"}
    for key in ("employeeId", "userPrincipalName", "displayName", "givenName", "surname"):
        assert key not in client.bodies[0]


@pytest.mark.asyncio
async def test_update_user_explicit_null_clears_field():
    """AC6/TC6: clearing one of the five fields sends that key as null and no
    other new key.

    Implemented via clear_given_name (a boolean flag mirroring employee_id's
    already-shipped clear_employee_id, PRD-20321) rather than a literal JSON
    null on given_name. Deviation from AC6's literal "explicit null" wording
    is deliberate and documented in docs/tickets/PRD-20393.md Self-test: it
    keeps graph_update_user internally consistent (employee_id already uses
    this shape) and matches docs/modules/users.md's explicit guidance to
    reuse it for future tri-state fields, discovered only after this ticket's
    design was written (PRD-20321 merged into master the day before/same day
    as this design). user_principal_name/display_name intentionally have no
    clear_* flag at all -- see test_update_user_allows_verified_upn_domain's
    module and the Self-test note -- because Graph documents both as
    not-nullable; a null PATCH for either would always be rejected by a real
    tenant regardless of what this fake client would accept.
    """
    from graph_mcp.tools import users

    mcp, client = _register(users)
    await mcp.call_tool("graph_update_user", {"user_id": "u1", "clear_given_name": True})

    assert client.methods == ["PATCH", "GET"]  # PRD-20393 r2: re-read after PATCH
    assert client.bodies[0] == {"givenName": None}


@pytest.mark.asyncio
async def test_update_user_rejects_given_name_and_clear_together():
    """Dev-added (source: dev, not in the groomed AC set): given_name and
    clear_given_name are mutually exclusive, mirroring employee_id's existing
    validation -- flagging here rather than silently assuming it."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    result = await mcp.call_tool(
        "graph_update_user",
        {"user_id": "u1", "given_name": "Alice", "clear_given_name": True},
    )

    assert client.calls == []
    assert json.loads(result[0][0].text)["error"]["code"] == "invalid_argument"


@pytest.mark.asyncio
async def test_update_user_rejects_unverified_upn_domain():
    """AC7/TC7: a UPN on a domain that is not verified for this tenant must
    be rejected before any PATCH call is made to Graph."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    client._result = {"value": [{"id": "contoso.com", "isVerified": True}]}
    result = await mcp.call_tool(
        "graph_update_user", {"user_id": "u1", "user_principal_name": "alice@evil.example"}
    )

    assert client.methods == ["GET"]
    assert json.loads(result[0][0].text)["error"]["code"] == "invalid_argument"


@pytest.mark.asyncio
async def test_update_user_allows_verified_upn_domain():
    """AC8/TC8: a UPN on a verified tenant domain must be sent through to
    the PATCH call."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    client._result = {"value": [{"id": "contoso.com", "isVerified": True}]}
    await mcp.call_tool(
        "graph_update_user", {"user_id": "u1", "user_principal_name": "alice@contoso.com"}
    )

    assert client.methods == ["GET", "PATCH", "GET"]  # PRD-20393 r2: re-read after PATCH
    assert client.calls[0][0] == "/domains"
    assert client.bodies[0] == {"userPrincipalName": "alice@contoso.com"}


@pytest.mark.asyncio
async def test_update_user_returns_rereads_changed_values():
    """AC2/TC2 (PRD-20393 round 2, Defect 2 fix): a successful update must
    return `updated` as an object mapping each changed field to the value
    read back from a follow-up GET, not just the list of field names that
    were sent -- acceptance's own literal ask ("re-read the user and return
    each changed field with its new value"), and the follow-up GET must be
    $select-limited to exactly the changed keys."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    # The fake client returns this same body for both the PATCH (ignored)
    # and the one GET this call makes -- it stands in for "what Graph says
    # is now stored", which is the whole point of re-reading instead of
    # echoing the request back.
    client._result = {"jobTitle": "Interface Test"}

    result = json.loads(
        (
            await mcp.call_tool(
                "graph_update_user", {"user_id": "u1", "job_title": "Interface Test"}
            )
        )[0][0].text
    )

    assert client.methods == ["PATCH", "GET"]
    assert client.calls[1][0] == "/users/u1"
    assert client.calls[1][1]["$select"] == "jobTitle"
    assert result == {
        "status": "success",
        "user_id": "u1",
        "updated": {"jobTitle": "Interface Test"},
    }


class _UpdateUserReadbackClient:
    """GraphClient stand-in for graph_update_user's full write sequence
    (PRD-20393 round 3): an optional verified-domains GET (only issued when
    user_principal_name is being changed), then PATCH, then a read-back
    GET. GET outcomes are consumed from `get_queue` in call order -- each
    item is either a dict (returned) or a GraphError (raised) -- so a test
    can make the read-back call fail independently of the domains check or
    the PATCH itself. PATCH always succeeds."""

    def __init__(self, get_queue: list):
        self._get_queue = list(get_queue)
        self.methods: list[str] = []
        self.calls: list[tuple[str, dict]] = []
        self.bodies: list[dict] = []

    async def get(self, path: str, params: dict | None = None, extra_headers: dict | None = None):
        self.methods.append("GET")
        self.calls.append((path, params or {}))
        item = self._get_queue.pop(0)
        if isinstance(item, GraphError):
            raise item
        return item

    async def patch(self, path: str, body: dict | None = None):
        self.methods.append("PATCH")
        self.calls.append((path, {}))
        self.bodies.append(body or {})
        return None


@pytest.mark.asyncio
async def test_update_user_rereads_with_new_upn_after_rename():
    """Fix 2a (PRD-20393 round 3, high risk found in code review): once the
    PATCH renames userPrincipalName, the OLD UPN -- when user_id was passed
    as that old UPN string rather than a GUID -- no longer resolves. The
    follow-up read-back must target the NEW UPN, not user_id, or a
    workflow-08-style UPN rename would report an error for a write that
    had already succeeded."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import users

    mcp = FastMCP(name="test")
    client = _UpdateUserReadbackClient(
        get_queue=[
            {"value": [{"id": "newdomain.com", "isVerified": True}]},  # /domains check
            {"userPrincipalName": "alice@newdomain.com"},  # read-back, by the NEW upn
        ]
    )
    users.register(mcp, lambda: client)

    result = json.loads(
        (
            await mcp.call_tool(
                "graph_update_user",
                {"user_id": "alice@contoso.com", "user_principal_name": "alice@newdomain.com"},
            )
        )[0][0].text
    )

    assert client.methods == ["GET", "PATCH", "GET"]
    # The read-back (3rd call) must use the new UPN, never the old user_id
    # the caller passed in -- that old UPN stopped resolving once the
    # PATCH took effect.
    assert client.calls[2][0] == "/users/alice@newdomain.com"
    assert result == {
        "status": "success",
        "user_id": "alice@contoso.com",
        "updated": {"userPrincipalName": "alice@newdomain.com"},
    }


@pytest.mark.asyncio
async def test_update_user_readback_failure_after_patch_still_reports_success():
    """Fix 2b (PRD-20393 round 3, high risk found in code review, could not
    be exercised on INT): if the PATCH succeeds but the follow-up read-back
    fails (replication lag, or an id/UPN that stopped resolving), the call
    must not come back as an error envelope -- the write already went
    through. Echo back the values that were sent and surface the read-back
    failure separately via `readback_error`."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import users

    mcp = FastMCP(name="test")
    client = _UpdateUserReadbackClient(get_queue=[GraphError(404, "Resource not found")])
    users.register(mcp, lambda: client)

    result = json.loads(
        (
            await mcp.call_tool(
                "graph_update_user", {"user_id": "u1", "job_title": "Interface Test"}
            )
        )[0][0].text
    )

    assert client.methods == ["PATCH", "GET"]
    assert result == {
        "status": "success",
        "user_id": "u1",
        "updated": {"jobTitle": "Interface Test"},
        "readback_error": {"status_code": 404, "message": "Resource not found"},
    }


@pytest.mark.asyncio
async def test_remove_manager_returns_previous_manager_when_present():
    """AC3/TC3 (PRD-20393 round 2, Defect 3 fix): removing a user's manager
    issues GET .../manager then DELETE .../manager/$ref, and returns
    removed=true with previous_manager populated from the GET -- replacing
    round 1's status="removed" shape, which never reported who the manager
    was and (per the no-manager test below) could not tell a real removal
    from a no-op."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    client._result = {
        "id": "mgr-1",
        "displayName": "Mandy Manager",
        "userPrincipalName": "mandy@contoso.com",
    }

    result = json.loads(
        (await mcp.call_tool("graph_remove_manager", {"user_id": "u1"}))[0][0].text
    )

    assert client.methods == ["GET", "DELETE"]
    assert client.calls[0][0] == "/users/u1/manager"
    assert client.calls[0][1]["$select"] == "id,displayName,userPrincipalName"
    assert client.calls[1][0] == "/users/u1/manager/$ref"
    assert result == {
        "user_id": "u1",
        "removed": True,
        "previous_manager": {
            "id": "mgr-1",
            "display_name": "Mandy Manager",
            "user_principal_name": "mandy@contoso.com",
        },
        "reason": None,
    }


class _ManagerRemovalClient:
    """GraphClient stand-in for graph_remove_manager's read-then-maybe-delete
    sequence (PRD-20393 round 2): the GET can return a manager or raise a
    GraphError, and the DELETE (only reached when the GET found a manager)
    can succeed or itself raise (the AC7 concurrent-removal race).

    Round 3 (Fix 1) added a second, distinct GET: when the manager GET
    404s, the tool issues a plain /users/{id} existence check before
    deciding between no_manager and not_found. `exists_error`/`exists_result`
    control that second call independently of `get_error`/`get_result`,
    keyed off the request path (".../manager" vs plain ".../{id}")."""

    def __init__(
        self,
        get_result: dict | None = None,
        get_error: GraphError | None = None,
        delete_error: GraphError | None = None,
        exists_result: dict | None = None,
        exists_error: GraphError | None = None,
    ):
        self._get_result = get_result
        self._get_error = get_error
        self._delete_error = delete_error
        self._exists_result = exists_result if exists_result is not None else {"id": "u1"}
        self._exists_error = exists_error
        self.methods: list[str] = []
        self.calls: list[tuple[str, dict]] = []

    async def get(self, path: str, params: dict | None = None, extra_headers: dict | None = None):
        self.methods.append("GET")
        self.calls.append((path, params or {}))
        if path.endswith("/manager"):
            if self._get_error is not None:
                raise self._get_error
            return self._get_result
        # The round-3 existence check (plain /users/{id}, no /manager suffix).
        if self._exists_error is not None:
            raise self._exists_error
        return self._exists_result

    async def delete(self, path: str):
        self.methods.append("DELETE")
        self.calls.append((path, {}))
        if self._delete_error is not None:
            raise self._delete_error
        return None


@pytest.mark.asyncio
async def test_remove_manager_returns_no_manager_without_calling_delete():
    """AC4/TC4 (PRD-20393 round 2, Defect 4 fix): when GET .../manager 404s
    (no manager set), the tool must return removed=false/reason=no_manager
    and must NOT issue a DELETE at all -- round 1's version always issued
    DELETE and relied on a second-404-means-no-manager assumption that
    acceptance proved does not hold against a real tenant (a repeat DELETE
    on an already-managerless user does not 404). Calling it twice is
    equally successful -- idempotent without ever touching DELETE.

    Round 3 (Fix 1) added a plain /users/{id} existence check on this same
    path (the user does exist here, so it succeeds and the result is still
    no_manager) -- see test_remove_manager_nonexistent_user_returns_not_found
    for the case where that existence check itself 404s."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import users

    mcp = FastMCP(name="test")
    client = _ManagerRemovalClient(get_error=GraphError(404, "no manager"))
    users.register(mcp, lambda: client)

    expected = {
        "user_id": "u1",
        "removed": False,
        "previous_manager": None,
        "reason": "no_manager",
    }
    result = json.loads(
        (await mcp.call_tool("graph_remove_manager", {"user_id": "u1"}))[0][0].text
    )
    assert result == expected
    assert client.methods == ["GET", "GET"]
    assert client.calls[0][0] == "/users/u1/manager"
    assert client.calls[1][0] == "/users/u1"

    # Calling again is equally successful, and still never reaches DELETE.
    result2 = json.loads(
        (await mcp.call_tool("graph_remove_manager", {"user_id": "u1"}))[0][0].text
    )
    assert result2 == expected
    assert client.methods == ["GET", "GET", "GET", "GET"]


@pytest.mark.asyncio
async def test_remove_manager_no_manager_shape_is_not_group_removal_shape():
    """AC2/TC4 (PRD-20393 round 4, regression-confirmation guard): the
    2026-11-02 retest reported graph_remove_manager returning a bare
    {"status": "removed"} for a no-manager user. That shape belongs to
    graph_remove_group_member (groups.py), which returns {"group_id",
    "status"} per group -- graph_remove_manager has no code path that
    produces either key (see expected below). This test names that fact
    explicitly so a future retest has a concrete, citable answer instead of
    a fresh code read."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import users

    mcp = FastMCP(name="test")
    client = _ManagerRemovalClient(get_error=GraphError(404, "no manager"))
    users.register(mcp, lambda: client)

    result = json.loads(
        (await mcp.call_tool("graph_remove_manager", {"user_id": "u1"}))[0][0].text
    )
    assert result == {
        "user_id": "u1",
        "removed": False,
        "previous_manager": None,
        "reason": "no_manager",
    }
    assert "status" not in result
    assert "group_id" not in result


@pytest.mark.asyncio
async def test_remove_manager_nonexistent_user_returns_not_found():
    """Fix 1 (PRD-20393 round 3, defect confirmed on INT): Graph 404s
    GET .../manager both when the user has no manager and when user_id
    does not resolve to any user at all. Round 1/2's code treated every
    404 there as no_manager, so a mistyped/stale user_id silently
    "succeeded" and reported no_manager instead of erroring -- workflow 08
    could record a wrong-but-successful-looking outcome for a typo.

    Repro (from comment 90170263295399): graph_remove_manager with
    user_id="nonexistent.qa20393@mspbots.ai" must return a not_found error
    envelope, never {"removed": false, "reason": "no_manager"}."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import users

    mcp = FastMCP(name="test")
    client = _ManagerRemovalClient(
        get_error=GraphError(404, "no manager"),
        exists_error=GraphError(404, "Request_ResourceNotFound"),
    )
    users.register(mcp, lambda: client)

    result = json.loads(
        (
            await mcp.call_tool(
                "graph_remove_manager", {"user_id": "nonexistent.qa20393@mspbots.ai"}
            )
        )[0][0].text
    )

    assert client.methods == ["GET", "GET"]
    assert client.calls[0][0] == "/users/nonexistent.qa20393@mspbots.ai/manager"
    assert client.calls[1][0] == "/users/nonexistent.qa20393@mspbots.ai"
    assert result["error"]["code"] == "not_found"
    assert "removed" not in result
    assert "reason" not in result


@pytest.mark.asyncio
async def test_remove_manager_handles_concurrent_delete_404_as_removed():
    """AC7 (PRD-20393 round 2, added by this design, not literally asked by
    acceptance -- see docs/tickets/PRD-20393-r2.md Product design Open
    Questions): if GET .../manager finds a manager but another caller
    removes it before this call's own DELETE executes, Graph's DELETE
    itself 404s. That race must still come back as removed=true with the
    previous_manager captured at read time, not an error envelope -- the
    removal this call initiated is the one that (or already did) take
    effect."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import users

    mcp = FastMCP(name="test")
    client = _ManagerRemovalClient(
        get_result={
            "id": "mgr-1",
            "displayName": "Mandy Manager",
            "userPrincipalName": "mandy@contoso.com",
        },
        delete_error=GraphError(404, "already removed"),
    )
    users.register(mcp, lambda: client)

    result = json.loads(
        (await mcp.call_tool("graph_remove_manager", {"user_id": "u1"}))[0][0].text
    )
    assert client.methods == ["GET", "DELETE"]
    assert result == {
        "user_id": "u1",
        "removed": True,
        "previous_manager": {
            "id": "mgr-1",
            "display_name": "Mandy Manager",
            "user_principal_name": "mandy@contoso.com",
        },
        "reason": None,
    }


@pytest.mark.asyncio
async def test_remove_manager_surfaces_non_404_get_error():
    """Regression guard: a genuine Graph error on the new GET .../manager
    step (not a 404) must still come back as the structured error envelope,
    not be swallowed or misread as no_manager."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import users

    mcp = FastMCP(name="test")
    client = _ManagerRemovalClient(get_error=GraphError(503, "boom"))
    users.register(mcp, lambda: client)

    result = json.loads(
        (await mcp.call_tool("graph_remove_manager", {"user_id": "u1"}))[0][0].text
    )
    assert client.methods == ["GET"]
    assert result["error"]["code"] == "upstream_error"


@pytest.mark.asyncio
async def test_get_user_default_select_includes_onprem_and_audit_fields():
    """AC5/TC5 (PRD-20393 round 2, Defect 4a fix): with no select param, the
    default $select must include proxyAddresses, identities, the
    on-premises sync fields (round 1), AND the four on-premises/audit
    fields acceptance found missing in round 1's release
    (onPremisesImmutableId, onPremisesSamAccountName, createdDateTime,
    lastPasswordChangeDateTime) -- alongside the $expand=manager it already
    carried."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    await mcp.call_tool("graph_get_user", {"user_id": "u1"})

    select = client.calls[0][1]["$select"]
    for field in (
        "proxyAddresses",
        "identities",
        "onPremisesSyncEnabled",
        "onPremisesLastSyncDateTime",
        "onPremisesDistinguishedName",
        "onPremisesImmutableId",
        "onPremisesSamAccountName",
        "createdDateTime",
        "lastPasswordChangeDateTime",
    ):
        assert field in select, f"{field} missing from default $select"
    assert "$expand" in client.calls[0][1]


@pytest.mark.asyncio
async def test_get_user_default_select_includes_all_four_audit_fields_r4():
    """AC3/TC5 (PRD-20393 round 4, regression-confirmation guard): the
    2026-11-02 retest reported onPremisesImmutableId,
    onPremisesSamAccountName, createdDateTime and lastPasswordChangeDateTime
    missing from the default graph_get_user response. They have been in
    _USER_PROFILE_SELECT since round 2 (see
    test_get_user_default_select_includes_onprem_and_audit_fields above)
    and are unchanged; this test names that fact under round 4's own
    acceptance criterion so the next retest has a directly-citable answer
    rather than a fresh code read."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    await mcp.call_tool("graph_get_user", {"user_id": "u1"})

    select = client.calls[0][1]["$select"]
    for field in (
        "onPremisesImmutableId",
        "onPremisesSamAccountName",
        "createdDateTime",
        "lastPasswordChangeDateTime",
    ):
        assert field in select, f"{field} missing from default $select"


@pytest.mark.asyncio
async def test_get_user_custom_select_narrows_fields():
    """AC6/TC6 (unaffected by round 2): a select param without "manager"
    must produce a $select of exactly those fields plus id, and no
    $expand=manager must be added."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    await mcp.call_tool("graph_get_user", {"user_id": "u1", "select": ["displayName", "mail"]})

    assert client.calls[0][1]["$select"] == "id,displayName,mail"
    assert "$expand" not in client.calls[0][1]


@pytest.mark.asyncio
async def test_get_user_select_with_manager_adds_expand():
    """AC6/TC6 (PRD-20393 round 2, Defect 4b fix): a select param that
    includes "manager" must route it to $expand instead of $select -- round
    1's version concatenated every requested name straight into $select,
    where "manager" (a navigation property, not a flat property) is
    silently dropped by Graph instead of erroring, so acceptance's exact
    repro (select=["manager"]) returned nothing for that key despite the
    tool's own docstring promising it would work."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    await mcp.call_tool(
        "graph_get_user", {"user_id": "u1", "select": ["proxyAddresses", "manager"]}
    )

    assert client.calls[0][1]["$select"] == "id,proxyAddresses"
    assert client.calls[0][1]["$expand"] == "manager($select=id,displayName,userPrincipalName)"


@pytest.mark.asyncio
async def test_get_user_manager_requested_but_absent_returns_null():
    """AC1/TC1 (PRD-20393 round 4, Issue A): the default call always
    requests manager via $expand. When Graph's response has no manager key
    (the user has no manager), the tool must inject manager: null instead
    of returning a response that omits the key entirely -- the 2026-11-02
    retest could not tell "no manager" from "manager not returned" from an
    omitted key."""
    from graph_mcp.tools import users

    mcp, client = _register(users, get_result={"id": "u1", "displayName": "No Manager"})
    result = json.loads(
        (await mcp.call_tool("graph_get_user", {"user_id": "u1"}))[0][0].text
    )
    assert result["manager"] is None


@pytest.mark.asyncio
async def test_get_user_select_with_manager_absent_returns_null():
    """AC1/TC2 (PRD-20393 round 4, Issue A): same null-injection as TC1, but
    through the select=[..., "manager"] path (round 2's Defect 4b route),
    not just the default call."""
    from graph_mcp.tools import users

    mcp, client = _register(
        users, get_result={"id": "u1", "proxyAddresses": ["a@contoso.com"]}
    )
    result = json.loads(
        (
            await mcp.call_tool(
                "graph_get_user", {"user_id": "u1", "select": ["proxyAddresses", "manager"]}
            )
        )[0][0].text
    )
    assert result == {"id": "u1", "proxyAddresses": ["a@contoso.com"], "manager": None}


@pytest.mark.asyncio
async def test_get_user_manager_present_unaffected_by_null_injection():
    """AC1/TC3 (PRD-20393 round 4, regression guard): when Graph's response
    already has a populated manager object, the new null-injection must
    never overwrite it -- round 4 only fills in a key that is MISSING, it
    never looks at whether an existing value is truthy."""
    from graph_mcp.tools import users

    manager = {"id": "m1", "displayName": "Boss", "userPrincipalName": "boss@contoso.com"}
    mcp, client = _register(users, get_result={"id": "u1", "manager": manager})
    result = json.loads(
        (await mcp.call_tool("graph_get_user", {"user_id": "u1"}))[0][0].text
    )
    assert result["manager"] == manager


class _RaisingGetClient:
    """GraphClient stand-in whose GET always raises, to confirm the three
    list tools return the structured error envelope instead of propagating
    an exception when Graph fails mid-pagination (AC13)."""

    def __init__(self, status_code: int = 503):
        self._status_code = status_code

    async def get(self, path: str, params: dict | None = None, extra_headers: dict | None = None):
        raise GraphError(self._status_code, "boom")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool_name,args",
    [
        ("graph_list_user_groups", {"user_id": "u1"}),
        ("graph_list_groups", {}),
        ("graph_list_users", {}),
    ],
)
async def test_list_tools_surface_graph_error_instead_of_raising(tool_name, args):
    """AC13/TC13: a GraphError from the single-page fetch must come back as
    the existing error envelope, not propagate as an exception, for all
    three list tools touched by this ticket."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import groups, users

    mcp = FastMCP(name="test")
    client = _RaisingGetClient(503)
    groups.register(mcp, lambda: client)
    users.register(mcp, lambda: client)

    result = await mcp.call_tool(tool_name, args)
    payload = json.loads(result[0][0].text)
    assert payload["error"]["code"] == "upstream_error"


@pytest.mark.asyncio
async def test_update_user_still_rejects_when_nothing_to_update():
    """AC14/TC14 (regression): with none of the old or new fields set, the
    existing "nothing to update" rejection must still fire -- the five new
    fields and their clear_* companions must not count as always-present."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    result = await mcp.call_tool("graph_update_user", {"user_id": "u1"})

    assert client.calls == []
    assert json.loads(result[0][0].text)["error"]["code"] == "invalid_argument"


@pytest.mark.asyncio
async def test_update_user_description_mentions_replication_lag():
    """Minor fix (PRD-20393 round 3, optional): a read-back right after the
    PATCH can show a stale value because of Graph replication lag. Chosen
    fix is documenting this in the tool description (a retry was the other
    option offered, see docs/tickets/PRD-20393-r3.md Tech design, Option
    analysis) -- this test makes that documentation a checked fact instead
    of an eyeballed one, since the docstring itself has no other test
    coverage."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import users

    mcp = FastMCP(name="test")
    users.register(mcp, lambda: None)
    tools = await mcp.list_tools()
    by_name = {t.name: t for t in tools}

    description = " ".join((by_name["graph_update_user"].description or "").split())
    assert "replication lag" in description


@pytest.mark.asyncio
async def test_list_domains_filters_unverified_by_default():
    from graph_mcp.tools import domains

    mcp, client = _register(domains)
    client._result = {
        "value": [
            {"id": "contoso.com", "isDefault": True, "isVerified": True},
            {"id": "pending.example", "isDefault": False, "isVerified": False},
        ]
    }
    result = json.loads((await mcp.call_tool("graph_list_domains", {}))[0][0].text)
    assert client.calls[0][0] == "/domains"
    assert [d["id"] for d in result["domains"]] == ["contoso.com"]

    result = json.loads(
        (await mcp.call_tool("graph_list_domains", {"verified_only": False}))[0][0].text
    )
    assert result["count"] == 2


@pytest.mark.asyncio
async def test_graph_list_conditional_access_policies_returns_all_fields():
    """TC-GRAPH-001/AC1."""
    from graph_mcp.tools import policies

    mcp, client = _register(policies)
    policy = {
        "id": "a1b2c3d4-0000-0000-0000-000000000001",
        "displayName": "Require MFA for all users",
        "state": "enabled",
        "createdDateTime": "2025-01-10T12:00:00Z",
        "modifiedDateTime": "2026-09-01T08:30:00Z",
        "conditions": {"users": {"includeUsers": ["All"]}},
        "grantControls": {"operator": "OR", "builtInControls": ["mfa"]},
        "sessionControls": None,
    }
    client._result = {"value": [policy, {**policy, "id": "a1b2c3d4-0000-0000-0000-000000000002"}]}

    result = json.loads(
        (await mcp.call_tool("graph_list_conditional_access_policies", {}))[0][0].text
    )
    assert client.calls[0][0] == "/identity/conditionalAccess/policies"
    assert result["count"] == 2
    for key in (
        "id",
        "displayName",
        "state",
        "createdDateTime",
        "modifiedDateTime",
        "conditions",
        "grantControls",
        "sessionControls",
    ):
        assert key in result["policies"][0]


@pytest.mark.asyncio
async def test_graph_list_conditional_access_policies_empty_tenant():
    """TC-GRAPH-002/AC2."""
    from graph_mcp.tools import policies

    mcp, client = _register(policies)
    client._result = {"value": []}

    result = json.loads(
        (await mcp.call_tool("graph_list_conditional_access_policies", {}))[0][0].text
    )
    assert result == {"count": 0, "policies": []}


@pytest.mark.asyncio
async def test_graph_list_conditional_access_policies_state_filter():
    """TC-GRAPH-003/AC3."""
    from graph_mcp.tools import policies

    mcp, client = _register(policies)
    client._result = {
        "value": [
            {"id": "1", "state": "enabled"},
            {"id": "2", "state": "disabled"},
            {"id": "3", "state": "enabledForReportingButNotEnforced"},
        ]
    }

    result = json.loads(
        (
            await mcp.call_tool("graph_list_conditional_access_policies", {"state": "enabled"})
        )[0][0].text
    )
    assert result["count"] == 1
    assert result["policies"][0]["id"] == "1"


@pytest.mark.asyncio
async def test_graph_list_conditional_access_policies_missing_scope_403():
    """TC-GRAPH-004/AC4."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import policies

    mcp = FastMCP(name="test")
    client = _RaisingGetClient(403)
    policies.register(mcp, lambda: client)

    result = await mcp.call_tool("graph_list_conditional_access_policies", {})
    payload = json.loads(result[0][0].text)
    assert payload["error"]["code"] == "unauthorized"


@pytest.mark.asyncio
async def test_get_group_reads_by_id():
    from graph_mcp.tools import groups

    mcp, client = _register(groups)
    await mcp.call_tool("graph_get_group", {"group_id": "00000000-0000-0000-0000-000000000000"})

    assert client.methods == ["GET"]
    assert client.calls[0][0] == "/groups/00000000-0000-0000-0000-000000000000"


@pytest.mark.asyncio
async def test_reprocess_license_posts_without_body():
    from graph_mcp.tools import licenses

    mcp, client = _register(licenses)
    result = json.loads(
        (await mcp.call_tool("graph_reprocess_license", {"user_id": "u1"}))[0][0].text
    )

    assert client.methods == ["POST"]
    assert client.calls[0][0] == "/users/u1/reprocessLicenseAssignment"
    assert client.bodies[0] == {}
    assert result == {"status": "success", "user_id": "u1"}


# --- PRD-20223: Ginko parity -------------------------------------------------


@pytest.mark.asyncio
async def test_check_user_exists_by_proxy_address_uses_advanced_query():
    from graph_mcp.tools import users

    mcp, client = _register(users)
    await mcp.call_tool("graph_check_user_exists", {"proxy_address": "o'brien@contoso.com"})

    path, params = client.calls[0]
    assert path == "/users"
    # Bare address is matched as smtp:, apostrophe doubled for OData.
    assert params["$filter"] == "proxyAddresses/any(x:x eq 'smtp:o''brien@contoso.com')"
    assert params["$count"] == "true"
    assert client.headers[0] == {"ConsistencyLevel": "eventual"}


@pytest.mark.asyncio
async def test_check_user_exists_keeps_explicit_proxy_prefix():
    from graph_mcp.tools import users

    mcp, client = _register(users)
    await mcp.call_tool("graph_check_user_exists", {"proxy_address": "SIP:alice@contoso.com"})

    assert client.calls[0][1]["$filter"] == "proxyAddresses/any(x:x eq 'SIP:alice@contoso.com')"


@pytest.mark.asyncio
async def test_check_user_exists_rejects_more_than_one_key():
    from graph_mcp.tools import users

    mcp, client = _register(users)
    result = await mcp.call_tool(
        "graph_check_user_exists", {"mail": "a@contoso.com", "proxy_address": "a@contoso.com"}
    )

    assert client.calls == []
    assert json.loads(result[0][0].text)["error"]["code"] == "invalid_argument"


@pytest.mark.asyncio
async def test_check_user_exists_by_upn_has_no_advanced_query_header():
    from graph_mcp.tools import users

    mcp, client = _register(users)
    await mcp.call_tool("graph_check_user_exists", {"user_principal_name": "a@contoso.com"})

    assert client.headers[0] == {}
    assert "$count" not in client.calls[0][1]


@pytest.mark.asyncio
async def test_get_group_derives_sync_source():
    from graph_mcp.tools import groups

    mcp, client = _register(groups)
    client._result = {"id": "g1", "mailEnabled": True, "onPremisesSyncEnabled": True}
    result = json.loads((await mcp.call_tool("graph_get_group", {"group_id": "g1"}))[0][0].text)
    assert result["sync_source"] == "on-premises"
    assert "onPremisesLastSyncDateTime" in client.calls[0][1]["$select"]

    client._result = {"id": "g2", "mailEnabled": False, "onPremisesSyncEnabled": None}
    result = json.loads((await mcp.call_tool("graph_get_group", {"group_id": "g2"}))[0][0].text)
    assert result["sync_source"] == "cloud"


@pytest.mark.asyncio
async def test_list_group_members_returns_only_the_skiptoken():
    from graph_mcp.tools import groups

    mcp, client = _register(groups)
    client._result = {
        "value": [
            {"@odata.type": "#microsoft.graph.user", "id": "u1", "displayName": "Alice"},
            {"@odata.type": "#microsoft.graph.group", "id": "g9", "displayName": "Nested"},
        ],
        "@odata.nextLink": "https://graph.microsoft.com/v1.0/groups/g1/members?$top=2&$skiptoken=ABC%2B1",
    }
    result = json.loads(
        (await mcp.call_tool("graph_list_group_members", {"group_id": "g1", "max_results": 2}))[0][0].text
    )

    assert client.calls[0][0] == "/groups/g1/members"
    assert client.calls[0][1]["$top"] == "2"
    assert [m["member_type"] for m in result["members"]] == ["user", "group"]
    assert result["has_more"] is True
    assert result["next_page_token"] == "ABC+1"


@pytest.mark.asyncio
async def test_list_group_members_next_page_passes_skiptoken_and_caps_page():
    from graph_mcp.tools import groups

    mcp, client = _register(groups)
    client._result = {"value": []}
    result = json.loads(
        (
            await mcp.call_tool(
                "graph_list_group_members",
                {"group_id": "g1", "max_results": 5000, "page_token": "ABC+1"},
            )
        )[0][0].text
    )

    params = client.calls[0][1]
    assert params["$skiptoken"] == "ABC+1"
    assert params["$top"] == "200"
    assert result == {
        "group_id": "g1",
        "count": 0,
        "members": [],
        "has_more": False,
        "next_page_token": None,
    }


# ---------------------------------------------------------------------------
# graph_read_site_file_text (PRD-20413)
# ---------------------------------------------------------------------------


class _SiteFileClient:
    """GraphClient stand-in for graph_read_site_file_text's multi-step
    resolution chain. `get` returns queued responses in call order — a dict
    to return, or a GraphError instance to raise; `get_content` always
    returns the fixed byte string passed at construction."""

    def __init__(self, steps: list, content: bytes = b""):
        self._steps = list(steps)
        self.calls: list[tuple[str, dict]] = []
        self.methods: list[str] = []
        self.content_calls: list[str] = []
        self._content = content

    async def get(self, path: str, params: dict | None = None, extra_headers: dict | None = None):
        self.methods.append("GET")
        self.calls.append((path, params or {}))
        step = self._steps.pop(0)
        if isinstance(step, GraphError):
            raise step
        return step

    async def get_content(self, path: str) -> bytes:
        self.methods.append("GET")
        self.content_calls.append(path)
        return self._content


def _sites_mcp(client):
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import sites

    mcp = FastMCP(name="test")
    sites.register(mcp, lambda: client)
    return mcp


async def _read_site_file(client, **args):
    mcp = _sites_mcp(client)
    full_args = {"site_query": "permission matrix", "file_name": "Permission Matrix.csv", **args}
    _, structured = await mcp.call_tool("graph_read_site_file_text", full_args)
    return json.loads(structured["result"])


@pytest.mark.asyncio
async def test_read_site_file_text_happy_path_exact_site_match():
    site_hit = {
        "id": "site1",
        "name": "pm",
        "displayName": "Permission Matrix",
        "webUrl": "https://x/sites/pm",
    }
    drive = {"id": "drive1", "name": "Documents"}
    file_item = {
        "id": "item1",
        "name": "Permission Matrix.csv",
        "size": 38,
        "file": {"mimeType": "text/csv"},
        "lastModifiedDateTime": "2026-10-01T00:00:00Z",
    }
    client = _SiteFileClient(
        steps=[{"value": [site_hit]}, drive, file_item],
        content=b"Job Title,Collaboration\nEngineer,Full",
    )
    payload = await _read_site_file(client)

    assert payload["content"] == "Job Title,Collaboration\nEngineer,Full"
    assert payload["site"] == {
        "id": "site1",
        "displayName": "Permission Matrix",
        "webUrl": "https://x/sites/pm",
    }
    assert payload["drive"] == {"id": "drive1", "name": "Documents"}
    assert payload["file"]["id"] == "item1"
    assert payload["file"]["size"] == 38
    # The only request args the caller supplied are site_query/file_name —
    # no driveId/item id ever appears in what produced this result.
    assert client.calls[0][0] == "/sites"
    assert client.calls[0][1]["search"] == "permission matrix"


@pytest.mark.asyncio
async def test_read_site_file_text_falls_back_to_single_keyword_hit():
    site_hit = {
        "id": "site1",
        "name": "pm-hub",
        "displayName": "PM Hub",
        "webUrl": "https://x/sites/pmhub",
    }
    drive = {"id": "drive1", "name": "Documents"}
    file_item = {
        "id": "item1",
        "name": "Permission Matrix.csv",
        "size": 7,
        "lastModifiedDateTime": "2026-10-01T00:00:00Z",
    }
    client = _SiteFileClient(steps=[{"value": [site_hit]}, drive, file_item], content=b"a,b\n1,2")
    payload = await _read_site_file(client)

    assert "error" not in payload
    assert payload["site"]["id"] == "site1"
    assert payload["content"] == "a,b\n1,2"


@pytest.mark.asyncio
async def test_read_site_file_text_site_not_found_no_further_calls():
    client = _SiteFileClient(steps=[{"value": []}])
    payload = await _read_site_file(client)

    assert payload["error"]["code"] == "site_not_found"
    assert payload["error"]["searched_for"] == "permission matrix"
    assert len(client.calls) == 1
    assert client.content_calls == []


@pytest.mark.asyncio
async def test_read_site_file_text_site_ambiguous_lists_candidates():
    hits = [
        {"id": "s1", "displayName": "PM Alpha", "webUrl": "https://x/a"},
        {"id": "s2", "displayName": "PM Beta", "webUrl": "https://x/b"},
    ]
    client = _SiteFileClient(steps=[{"value": hits}])
    payload = await _read_site_file(client)

    assert payload["error"]["code"] == "site_ambiguous"
    assert payload["error"]["candidates"] == hits
    assert len(client.calls) == 1


@pytest.mark.asyncio
async def test_read_site_file_text_site_id_skips_search():
    site = {"id": "site1", "displayName": "Permission Matrix", "webUrl": "https://x/pm"}
    drive = {"id": "drive1", "name": "Documents"}
    file_item = {
        "id": "item1",
        "name": "Permission Matrix.csv",
        "size": 7,
        "lastModifiedDateTime": "2026-10-01T00:00:00Z",
    }
    client = _SiteFileClient(steps=[site, drive, file_item], content=b"a,b\n1,2")
    payload = await _read_site_file(client, site_id="site1")

    assert payload["site"]["id"] == "site1"
    assert client.calls[0][0] == "/sites/site1"
    assert all("search" not in params for _, params in client.calls)


@pytest.mark.asyncio
async def test_read_site_file_text_file_not_found_lists_folder_contents():
    site_hit = {"id": "site1", "displayName": "Permission Matrix", "webUrl": "https://x/pm"}
    drive = {"id": "drive1", "name": "Documents"}
    client = _SiteFileClient(
        steps=[
            {"value": [site_hit]},
            drive,
            GraphError(404, "not found"),
            {"value": [{"name": "a.csv"}, {"name": "b.csv"}]},
        ]
    )
    payload = await _read_site_file(client)

    assert payload["error"]["code"] == "file_not_found"
    assert payload["error"]["files_in_folder"] == ["a.csv", "b.csv"]
    assert client.content_calls == []


@pytest.mark.asyncio
async def test_read_site_file_text_path_is_folder_not_file():
    site_hit = {"id": "site1", "displayName": "Permission Matrix", "webUrl": "https://x/pm"}
    drive = {"id": "drive1", "name": "Documents"}
    folder_item = {"id": "folder1", "name": "Permission Matrix.csv", "folder": {"childCount": 2}}
    client = _SiteFileClient(steps=[{"value": [site_hit]}, drive, folder_item])
    payload = await _read_site_file(client)

    assert payload["error"]["code"] == "file_not_found"
    assert payload["error"]["reason"] == "path is a folder, not a file"
    assert client.content_calls == []


@pytest.mark.asyncio
async def test_read_site_file_text_no_document_library():
    site_hit = {"id": "site1", "displayName": "Permission Matrix", "webUrl": "https://x/pm"}
    client = _SiteFileClient(steps=[{"value": [site_hit]}, GraphError(404, "no drive")])
    payload = await _read_site_file(client)

    assert payload["error"]["code"] == "file_not_found"
    assert payload["error"]["reason"] == "site has no default document library"
    assert len(client.calls) == 2


@pytest.mark.asyncio
async def test_read_site_file_text_empty_file_no_content_fetch():
    site_hit = {"id": "site1", "displayName": "Permission Matrix", "webUrl": "https://x/pm"}
    drive = {"id": "drive1", "name": "Documents"}
    file_item = {
        "id": "item1",
        "name": "Permission Matrix.csv",
        "size": 0,
        "lastModifiedDateTime": "2026-10-01T00:00:00Z",
    }
    client = _SiteFileClient(steps=[{"value": [site_hit]}, drive, file_item])
    payload = await _read_site_file(client)

    assert payload["error"]["code"] == "file_empty"
    assert payload["error"]["file"] == {
        "name": "Permission Matrix.csv",
        "lastModifiedDateTime": "2026-10-01T00:00:00Z",
    }
    assert client.content_calls == []


@pytest.mark.asyncio
async def test_read_site_file_text_rejects_file_over_200kb():
    site_hit = {"id": "site1", "displayName": "Permission Matrix", "webUrl": "https://x/pm"}
    drive = {"id": "drive1", "name": "Documents"}
    file_item = {"id": "item1", "name": "big.csv", "size": 200_001}
    client = _SiteFileClient(steps=[{"value": [site_hit]}, drive, file_item])
    payload = await _read_site_file(client, file_name="big.csv")

    assert payload["error"]["code"] == "file_too_large"
    assert payload["error"]["size"] == 200_001
    assert payload["error"]["limit"] == 200_000
    assert client.content_calls == []


@pytest.mark.asyncio
async def test_read_site_file_text_allows_file_at_exactly_200kb_boundary():
    site_hit = {"id": "site1", "displayName": "Permission Matrix", "webUrl": "https://x/pm"}
    drive = {"id": "drive1", "name": "Documents"}
    file_item = {"id": "item1", "name": "exact.csv", "size": 200_000}
    client = _SiteFileClient(steps=[{"value": [site_hit]}, drive, file_item], content=b"ok")
    payload = await _read_site_file(client, file_name="exact.csv")

    assert "error" not in payload
    assert payload["content"] == "ok"
    assert client.content_calls == ["/drives/drive1/items/item1/content"]


@pytest.mark.asyncio
async def test_read_site_file_text_binary_content_returns_not_text():
    site_hit = {"id": "site1", "displayName": "Permission Matrix", "webUrl": "https://x/pm"}
    drive = {"id": "drive1", "name": "Documents"}
    file_item = {
        "id": "item1",
        "name": "report.xlsx",
        "size": 10,
        "file": {"mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"},
    }
    client = _SiteFileClient(
        steps=[{"value": [site_hit]}, drive, file_item], content=b"\xff\xfe\x00\x01"
    )
    payload = await _read_site_file(client, file_name="report.xlsx")

    assert payload["error"]["code"] == "not_text"
    assert (
        payload["error"]["file_type"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )


@pytest.mark.asyncio
async def test_read_site_file_text_no_cross_call_state_leak():
    site_a = {"id": "site-a", "displayName": "Tenant A Site", "webUrl": "https://a/x"}
    site_b = {"id": "site-b", "displayName": "Tenant B Site", "webUrl": "https://b/x"}
    client_a = _SiteFileClient(
        steps=[
            {"value": [site_a]},
            {"id": "drive-a", "name": "Documents"},
            {"id": "item-a", "name": "a.csv", "size": 3},
        ],
        content=b"aaa",
    )
    client_b = _SiteFileClient(
        steps=[
            {"value": [site_b]},
            {"id": "drive-b", "name": "Documents"},
            {"id": "item-b", "name": "b.csv", "size": 3},
        ],
        content=b"bbb",
    )

    payload_a = await _read_site_file(client_a, site_query="Tenant A Site", file_name="a.csv")
    payload_b = await _read_site_file(client_b, site_query="Tenant B Site", file_name="b.csv")

    assert payload_a["content"] == "aaa"
    assert payload_b["content"] == "bbb"
    # Each tenant's own client independently issued its own full resolution
    # chain — the second call's site-search call was actually made, not
    # skipped by anything cached from the first call.
    assert client_a.calls[0][0] == "/sites"
    assert client_b.calls[0][0] == "/sites"
    assert len(client_a.calls) == 3
    assert len(client_b.calls) == 3


@pytest.mark.asyncio
async def test_read_site_file_text_only_issues_get_requests():
    site_hit = {"id": "site1", "displayName": "Permission Matrix", "webUrl": "https://x/pm"}
    drive = {"id": "drive1", "name": "Documents"}
    file_item = {"id": "item1", "name": "Permission Matrix.csv", "size": 5}
    client = _SiteFileClient(steps=[{"value": [site_hit]}, drive, file_item], content=b"hello")

    await _read_site_file(client)

    assert client.methods and all(m == "GET" for m in client.methods)


# --- PRD-20422: graph_transfer_onedrive / graph_start_cloud_sync ---------


class _RoutedClient:
    """GraphClient stand-in for offboarding.py's multi-endpoint resolve/
    list/act flows: GET responses are keyed by exact path (a dict to
    return, or a GraphError to raise); POST and PATCH responses are keyed by
    exact path too, defaulting to {} when the test doesn't care about the body.
    Every call is recorded for assertions on call order/count.
    """

    def __init__(
        self,
        get_responses: dict,
        post_responses: dict | None = None,
        patch_responses: dict | None = None,
    ):
        self._get_responses = dict(get_responses)
        self._post_responses = dict(post_responses or {})
        self._patch_responses = dict(patch_responses or {})
        self.get_calls: list[tuple[str, dict]] = []
        self.get_headers: list[dict] = []
        self.post_calls: list[tuple[str, dict]] = []
        self.patch_calls: list[tuple[str, dict]] = []

    async def get(self, path, params=None, extra_headers=None):
        self.get_calls.append((path, params or {}))
        self.get_headers.append(extra_headers or {})
        resp = self._get_responses[path]
        if isinstance(resp, GraphError):
            raise resp
        return resp

    async def post(self, path, body=None, extra_headers=None):
        self.post_calls.append((path, body or {}))
        resp = self._post_responses.get(path, {})
        if isinstance(resp, GraphError):
            raise resp
        return resp

    async def patch(self, path, body=None):
        self.patch_calls.append((path, body or {}))
        resp = self._patch_responses.get(path, {})
        if isinstance(resp, GraphError):
            raise resp
        return resp


def _offboarding_mcp(client):
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import offboarding

    mcp = FastMCP(name="test")
    offboarding.register(mcp, lambda: client)
    return mcp


async def _call_offboarding(client, tool_name, **args):
    mcp = _offboarding_mcp(client)
    result = await mcp.call_tool(tool_name, args)
    return json.loads(result[0][0].text)


_SRC = {"id": "u-src", "mail": "src@contoso.com", "userPrincipalName": "src@contoso.com"}
_RCPT = {"id": "u-rcpt", "mail": "boss@contoso.com", "userPrincipalName": "boss@contoso.com"}
_FOLDER_PATH = "/drives/d1/root:/Offboarding_Transfer:"


def _transfer_routes(**overrides):
    routes = {
        "/users/u-src": _SRC,
        "/users/u-rcpt": _RCPT,
        "/users/u-src/drive": {"id": "d1"},
        _FOLDER_PATH: GraphError(404, "not found"),
        "/drives/d1/root/children": {
            "value": [{"id": "i1", "name": "a.txt"}, {"id": "i2", "name": "Docs"}]
        },
        "/drives/d1/items/f1/permissions": {"value": []},
    }
    routes.update(overrides)
    return routes


async def _transfer(client, **args):
    return await _call_offboarding(
        client,
        "graph_transfer_onedrive",
        source_user_id="u-src",
        recipient_user_id="u-rcpt",
        **args,
    )


@pytest.mark.asyncio
async def test_transfer_onedrive_archives_root_and_shares_folder():
    """Rewst flow: create the archive folder in the SOURCE drive, move every
    root item into it, then invite the recipient with write access."""
    client = _RoutedClient(
        get_responses=_transfer_routes(),
        post_responses={"/drives/d1/root/children": {"id": "f1", "name": "Offboarding_Transfer"}},
    )
    payload = await _transfer(client)

    assert payload["status"] == "completed"
    assert payload["folder"] == {"id": "f1", "name": "Offboarding_Transfer"}
    assert payload["moved"] == ["a.txt", "Docs"]
    assert payload["failed"] == []
    assert payload["share"] == {"status": "shared", "email": "boss@contoso.com"}
    assert client.patch_calls == [
        ("/drives/d1/items/i1", {"parentReference": {"id": "f1"}}),
        ("/drives/d1/items/i2", {"parentReference": {"id": "f1"}}),
    ]
    invite_path, invite = client.post_calls[-1]
    assert invite_path == "/drives/d1/items/f1/invite"
    assert invite["recipients"] == [{"email": "boss@contoso.com"}]
    assert invite["roles"] == ["write"]
    assert invite["requireSignIn"] is True and invite["sendInvitation"] is True
    # Nothing touches the recipient's drive.
    assert not any("/users/u-rcpt/drive" in p for p, _ in client.get_calls)


@pytest.mark.asyncio
async def test_transfer_onedrive_reports_access_denied_on_403():
    """Tom's INT case: delegated admin without site collection admin gets 403
    on the drive. Must be access_denied with the hint, not 'no OneDrive'."""
    client = _RoutedClient(
        get_responses=_transfer_routes(
            **{"/users/u-src/drive": GraphError(403, "Access denied")}
        )
    )
    payload = await _transfer(client)

    assert payload["error"]["code"] == "access_denied"
    assert payload["error"]["graph_status"] == 403
    assert payload["error"]["step"] == "open_drive"
    assert "site collection admin" in payload["error"]["message"]
    assert "ms-graph-app" in payload["error"]["message"]
    assert client.post_calls == [] and client.patch_calls == []


@pytest.mark.asyncio
async def test_transfer_onedrive_reports_no_onedrive_on_404():
    """A real 404 on the drive (user exists) is a skip, not an error."""
    client = _RoutedClient(
        get_responses=_transfer_routes(**{"/users/u-src/drive": GraphError(404, "not found")})
    )
    payload = await _transfer(client)

    assert payload["status"] == "no_onedrive"
    assert "error" not in payload
    assert client.post_calls == [] and client.patch_calls == []


@pytest.mark.asyncio
async def test_transfer_onedrive_reports_user_not_found_separately():
    """A missing user must not look like a missing OneDrive."""
    client = _RoutedClient(
        get_responses=_transfer_routes(**{"/users/u-rcpt": GraphError(404, "not found")})
    )
    payload = await _transfer(client)

    assert payload["error"]["code"] == "user_not_found"
    assert payload["error"]["role"] == "recipient"
    assert not any(p.endswith("/drive") for p, _ in client.get_calls)


@pytest.mark.asyncio
async def test_transfer_onedrive_does_not_swallow_other_errors():
    client = _RoutedClient(
        get_responses=_transfer_routes(**{"/users/u-src/drive": GraphError(503, "busy")})
    )
    payload = await _transfer(client)

    assert payload["error"]["code"] == "upstream_error"
    assert payload["error"]["retryable"] is True


@pytest.mark.asyncio
async def test_transfer_onedrive_partial_when_a_move_fails():
    client = _RoutedClient(
        get_responses=_transfer_routes(),
        post_responses={"/drives/d1/root/children": {"id": "f1", "name": "Offboarding_Transfer"}},
        patch_responses={"/drives/d1/items/i2": GraphError(409, "nameAlreadyExists")},
    )
    payload = await _transfer(client)

    assert payload["status"] == "partial"
    assert payload["moved"] == ["a.txt"]
    assert payload["failed"] == [
        {"name": "Docs", "graph_status": 409, "error": "nameAlreadyExists"}
    ]
    # The share still goes out so the recipient gets what did move.
    assert payload["share"]["status"] == "shared"


@pytest.mark.asyncio
async def test_transfer_onedrive_retry_reuses_folder_and_skips_existing_share():
    """Second call after a partial run: the folder is found by name (no new
    folder, no rename), only what is still in the root moves, and the
    recipient who already has write access is not invited again."""
    client = _RoutedClient(
        get_responses=_transfer_routes(
            **{
                _FOLDER_PATH: {"id": "f1", "name": "Offboarding_Transfer", "folder": {}},
                "/drives/d1/root/children": {
                    "value": [
                        {"id": "f1", "name": "Offboarding_Transfer"},
                        {"id": "i2", "name": "Docs"},
                    ]
                },
                "/drives/d1/items/f1/permissions": {
                    "value": [
                        {
                            "roles": ["write"],
                            "grantedToV2": {"user": {"id": "u-rcpt", "email": "x@y"}},
                        }
                    ]
                },
            }
        )
    )
    payload = await _transfer(client)

    assert payload["status"] == "completed"
    assert payload["moved"] == ["Docs"]
    assert payload["share"] == {"status": "already_shared"}
    assert client.post_calls == []
    assert [p for p, _ in client.patch_calls] == ["/drives/d1/items/i2"]


@pytest.mark.asyncio
async def test_transfer_onedrive_no_content_for_empty_drive():
    client = _RoutedClient(
        get_responses=_transfer_routes(**{"/drives/d1/root/children": {"value": []}})
    )
    payload = await _transfer(client)

    assert payload["status"] == "no_content"
    assert client.post_calls == [] and client.patch_calls == []


@pytest.mark.asyncio
async def test_transfer_onedrive_share_failure_is_partial():
    client = _RoutedClient(
        get_responses=_transfer_routes(),
        post_responses={
            "/drives/d1/root/children": {"id": "f1", "name": "Offboarding_Transfer"},
            "/drives/d1/items/f1/invite": GraphError(400, "invalid recipient"),
        },
    )
    payload = await _transfer(client)

    assert payload["status"] == "partial"
    assert payload["moved"] == ["a.txt", "Docs"]
    assert payload["share"] == {
        "status": "failed",
        "graph_status": 400,
        "error": "invalid recipient",
    }


@pytest.mark.asyncio
async def test_transfer_onedrive_rejects_file_with_folder_name():
    client = _RoutedClient(
        get_responses=_transfer_routes(
            **{_FOLDER_PATH: {"id": "x", "name": "Offboarding_Transfer"}}
        )
    )
    payload = await _transfer(client)

    assert payload["error"]["code"] == "invalid_argument"
    assert client.patch_calls == []


@pytest.mark.asyncio
async def test_start_cloud_sync_starts_job_for_synced_user():
    """AC8/TC8: a synced user with exactly one discoverable cloud-sync job
    returns status=started with the resolved job_id/service_principal_id."""
    client = _RoutedClient(
        get_responses={
            "/users/u1": {"onPremisesSyncEnabled": True},
            "/servicePrincipals": {
                "value": [
                    {"id": "sp1", "homepage": "https://x/AD2AADProvisioningAgent"},
                ]
            },
            "/servicePrincipals/sp1/synchronization/jobs": {
                "value": [
                    {
                        "id": "job1",
                        "templateId": "AD2AADProvisioning",
                        "schedule": {"state": "Active"},
                    }
                ]
            },
        },
    )
    payload = await _call_offboarding(client, "graph_start_cloud_sync", user_id="u1")

    assert payload["status"] == "started"
    assert payload["service_principal_id"] == "sp1"
    assert payload["job_id"] == "job1"
    assert client.post_calls == [
        ("/servicePrincipals/sp1/synchronization/jobs/job1/start", {})
    ]


@pytest.mark.asyncio
async def test_start_cloud_sync_is_not_applicable_for_cloud_only_user():
    """AC9/TC9: a cloud-only user (onPremisesSyncEnabled=false) returns
    status=not_applicable and issues no further calls."""
    client = _RoutedClient(get_responses={"/users/u1": {"onPremisesSyncEnabled": False}})
    payload = await _call_offboarding(client, "graph_start_cloud_sync", user_id="u1")

    assert payload["status"] == "not_applicable"
    assert "reason" in payload
    assert client.get_calls == [("/users/u1", {"$select": "onPremisesSyncEnabled"})]
    assert client.post_calls == []


@pytest.mark.asyncio
async def test_start_cloud_sync_reports_no_sync_job_configured():
    """AC10/TC10: zero discoverable cloud-sync service principals returns
    no_sync_job_configured naming the on-prem Start-ADSyncSyncCycle
    alternative."""
    client = _RoutedClient(
        get_responses={
            "/users/u1": {"onPremisesSyncEnabled": True},
            "/servicePrincipals": {"value": []},
        },
    )
    payload = await _call_offboarding(client, "graph_start_cloud_sync", user_id="u1")

    assert payload["error"]["code"] == "no_sync_job_configured"
    assert "Start-ADSyncSyncCycle" in payload["error"]["message"]
    assert client.post_calls == []


@pytest.mark.asyncio
async def test_start_cloud_sync_reports_ambiguous_when_multiple_jobs():
    """AC11/TC11: two discoverable cloud-sync jobs on the same service
    principal returns sync_job_ambiguous listing both candidate ids."""
    client = _RoutedClient(
        get_responses={
            "/users/u1": {"onPremisesSyncEnabled": True},
            "/servicePrincipals": {
                "value": [{"id": "sp1", "homepage": "https://x/AD2AADProvisioningAgent"}]
            },
            "/servicePrincipals/sp1/synchronization/jobs": {
                "value": [
                    {
                        "id": "job1",
                        "templateId": "AD2AADProvisioning",
                        "schedule": {"state": "Active"},
                    },
                    {
                        "id": "job2",
                        "templateId": "AD2AADProvisioning",
                        "schedule": {"state": "Active"},
                    },
                ]
            },
        },
    )
    payload = await _call_offboarding(client, "graph_start_cloud_sync", user_id="u1")

    assert payload["error"]["code"] == "sync_job_ambiguous"
    assert payload["error"]["candidates"] == ["job1", "job2"]
    assert client.post_calls == []


@pytest.mark.asyncio
async def test_start_cloud_sync_discovery_is_not_cached_across_tenants():
    """AC12/TC12: two calls against two different fake clients (standing in
    for two tenants' tokens) each resolve their own ids -- neither call's
    sp/job id leaks into the other's request trace, since nothing is cached
    at module/process scope."""
    client_a = _RoutedClient(
        get_responses={
            "/users/u1": {"onPremisesSyncEnabled": True},
            "/servicePrincipals": {
                "value": [{"id": "spA", "homepage": "https://x/AD2AADProvisioningAgent"}]
            },
            "/servicePrincipals/spA/synchronization/jobs": {
                "value": [
                    {
                        "id": "jobA",
                        "templateId": "AD2AADProvisioning",
                        "schedule": {"state": "Active"},
                    }
                ]
            },
        },
    )
    client_b = _RoutedClient(
        get_responses={
            "/users/u1": {"onPremisesSyncEnabled": True},
            "/servicePrincipals": {
                "value": [{"id": "spB", "homepage": "https://x/AD2AADProvisioningAgent"}]
            },
            "/servicePrincipals/spB/synchronization/jobs": {
                "value": [
                    {
                        "id": "jobB",
                        "templateId": "AD2AADProvisioning",
                        "schedule": {"state": "Active"},
                    }
                ]
            },
        },
    )

    payload_a = await _call_offboarding(client_a, "graph_start_cloud_sync", user_id="u1")
    payload_b = await _call_offboarding(client_b, "graph_start_cloud_sync", user_id="u1")

    assert payload_a["service_principal_id"] == "spA"
    assert payload_a["job_id"] == "jobA"
    assert payload_b["service_principal_id"] == "spB"
    assert payload_b["job_id"] == "jobB"
    assert not any("spB" in p or "jobB" in p for p, _ in client_a.get_calls + client_a.post_calls)
    assert not any("spA" in p or "jobA" in p for p, _ in client_b.get_calls + client_b.post_calls)


@pytest.mark.asyncio
async def test_start_cloud_sync_filters_service_principals_server_side():
    """The cloud-sync principal is found by a server-side applicationTemplateId
    filter, not by listing every principal in the tenant (page 1 only missed
    it; walking every page took 90s+). A nextLink, if any, is still followed."""
    next_link = "https://graph.microsoft.com/v1.0/servicePrincipals?$skiptoken=p2"
    client = _RoutedClient(
        get_responses={
            "/users/u1": {"onPremisesSyncEnabled": True},
            "/servicePrincipals": {"value": [], "@odata.nextLink": next_link},
            next_link: {"value": [{"id": "sp1", "displayName": "contoso.com"}]},
            "/servicePrincipals/sp1/synchronization/jobs": {
                "value": [
                    {
                        "id": "job1",
                        "templateId": "AD2AADProvisioning",
                        "schedule": {"state": "Active"},
                    }
                ]
            },
        },
    )
    payload = await _call_offboarding(client, "graph_start_cloud_sync", user_id="u1")

    assert payload["status"] == "started"
    assert payload["service_principal_id"] == "sp1"
    sp_path, sp_params = client.get_calls[1]
    assert sp_path == "/servicePrincipals"
    assert (
        "applicationTemplateId eq '1a4721b3-e57f-4451-ae87-ef078703ec94'"
        in sp_params["$filter"]
    )
    assert client.get_headers[1] == {"ConsistencyLevel": "eventual"}
    assert (next_link, {}) in client.get_calls


# ---------------------------------------------------------------------------
# PRD-21583: graph_delete_auth_method
# ---------------------------------------------------------------------------


class _RaisingDeleteClient:
    """GraphClient stand-in whose DELETE always raises, to confirm a non-404
    GraphError comes back as the structured envelope instead of being
    swallowed (TC3) or propagating as an exception."""

    def __init__(self, status_code: int = 500, message: str = "boom"):
        self._status_code = status_code
        self._message = message
        self.calls: list[str] = []

    async def delete(self, path: str):
        self.calls.append(path)
        raise GraphError(self._status_code, self._message)


@pytest.mark.asyncio
async def test_delete_auth_method_success_returns_deleted_true():
    """TC1/AC1: a 204 from Graph (no exception) reports deleted=true with
    the echoed params."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    result = json.loads(
        (
            await mcp.call_tool(
                "graph_delete_auth_method",
                {"user_id": "u1", "method_type": "phoneMethods", "method_id": "m1"},
            )
        )[0][0].text
    )

    assert client.methods == ["DELETE"]
    assert client.calls[0][0] == "/users/u1/authentication/phoneMethods/m1"
    assert result == {
        "user_id": "u1",
        "method_type": "phoneMethods",
        "method_id": "m1",
        "deleted": True,
    }


@pytest.mark.asyncio
async def test_delete_auth_method_404_is_idempotent_success():
    """TC2/AC2: deleting an already-gone method_id still reports
    deleted=true -- same idempotent-delete convention as
    graph_remove_managed_device/graph_remove_manager."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import users

    mcp = FastMCP(name="test")
    client = _RaisingDeleteClient(404, "Resource not found")
    users.register(mcp, lambda: client)

    result = json.loads(
        (
            await mcp.call_tool(
                "graph_delete_auth_method",
                {
                    "user_id": "u1",
                    "method_type": "microsoftAuthenticatorMethods",
                    "method_id": "stale-id",
                },
            )
        )[0][0].text
    )

    assert client.calls == ["/users/u1/authentication/microsoftAuthenticatorMethods/stale-id"]
    assert result == {
        "user_id": "u1",
        "method_type": "microsoftAuthenticatorMethods",
        "method_id": "stale-id",
        "deleted": True,
    }


@pytest.mark.asyncio
async def test_delete_auth_method_non_404_error_is_not_swallowed():
    """TC3/AC2: a non-404 GraphError (e.g. a transient 500) must come back
    as the standard error envelope, not as deleted=true."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import users

    mcp = FastMCP(name="test")
    client = _RaisingDeleteClient(500, "boom")
    users.register(mcp, lambda: client)

    result = json.loads(
        (
            await mcp.call_tool(
                "graph_delete_auth_method",
                {"user_id": "u1", "method_type": "phoneMethods", "method_id": "m1"},
            )
        )[0][0].text
    )

    assert client.calls == ["/users/u1/authentication/phoneMethods/m1"]
    assert result["error"]["code"] == "upstream_error"
    assert "deleted" not in result


@pytest.mark.asyncio
async def test_delete_auth_method_rejects_invalid_method_type():
    """TC4/AC3: an out-of-enum method_type is rejected by the MCP tool
    schema before any Graph call is attempted -- method_type is a required
    Literal, not a free-form string."""
    from mcp.server.fastmcp import FastMCP
    from mcp.server.fastmcp.exceptions import ToolError

    from graph_mcp.tools import users

    mcp = FastMCP(name="test")
    client = _RaisingDeleteClient()
    users.register(mcp, lambda: client)

    with pytest.raises(ToolError, match="method_type"):
        await mcp.call_tool(
            "graph_delete_auth_method",
            {"user_id": "u1", "method_type": "not_a_real_method_type", "method_id": "m1"},
        )

    assert client.calls == [], "schema validation must reject before any Graph call"


@pytest.mark.asyncio
async def test_delete_auth_method_403_returns_unauthorized_envelope():
    """TC5/AC4: a tenant that has not re-consented for
    UserAuthenticationMethod.ReadWrite.All gets a 403 from Graph, which must
    surface as the standard unauthorized envelope -- the same pre-existing
    rollout condition already documented for graph_create_tap, not a new
    failure mode introduced by this tool."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import users

    mcp = FastMCP(name="test")
    client = _RaisingDeleteClient(403, "Insufficient privileges to complete the operation.")
    users.register(mcp, lambda: client)

    result = json.loads(
        (
            await mcp.call_tool(
                "graph_delete_auth_method",
                {"user_id": "u1", "method_type": "emailMethods", "method_id": "m1"},
            )
        )[0][0].text
    )

    assert result["error"]["code"] == "unauthorized"


@pytest.mark.asyncio
async def test_delete_auth_method_without_token_returns_no_token_envelope():
    """TC7/AC6: a missing/invalid X-Ms-Graph-Token header (client_factory
    returns None) must return the connector's standard not_configured
    envelope, same as every other tool -- never reach the Graph client at
    all."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import users

    mcp = FastMCP(name="test")
    users.register(mcp, lambda: None)

    result = json.loads(
        (
            await mcp.call_tool(
                "graph_delete_auth_method",
                {"user_id": "u1", "method_type": "phoneMethods", "method_id": "m1"},
            )
        )[0][0].text
    )

    assert result["error"]["code"] == "not_configured"


# ---------------------------------------------------------------------------
# PRD-20480: graph_create_tap, graph_add_group_owner, preferred_language
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_user_sets_preferred_language():
    """TC-MSG-006/AC7: preferred_language on graph_create_user must land in
    the Graph body as preferredLanguage, alongside the other optional fields."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    await mcp.call_tool(
        "graph_create_user", {**_BASE_CREATE_ARGS, "preferred_language": "fr-CA"}
    )

    assert client.bodies[0]["preferredLanguage"] == "fr-CA"


@pytest.mark.asyncio
async def test_update_user_sets_preferred_language():
    """TC-MSG-007/AC7: preferred_language on graph_update_user must PATCH
    preferredLanguage, and omitting it must not touch the field at all."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    await mcp.call_tool(
        "graph_update_user", {"user_id": "u1", "preferred_language": "en-CA"}
    )

    assert client.bodies[0] == {"preferredLanguage": "en-CA"}


@pytest.mark.asyncio
async def test_graph_create_tap_default_is_usable_once():
    """TC-MSG-001/AC1: with no optional params, the request must default to
    isUsableOnce=true, and the response must echo Graph's TAP fields back."""
    from graph_mcp.tools import users

    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP(name="test")
    client = _CapturingClient(
        result={
            "temporaryAccessPass": "abcd1234",
            "lifetimeInMinutes": 60,
            "isUsableOnce": True,
            "isUsable": False,
            "methodUsabilityReason": "NotYetValid",
        }
    )
    users.register(mcp, lambda: client)

    result = json.loads(
        (await mcp.call_tool("graph_create_tap", {"user_id": "u1"}))[0][0].text
    )

    assert client.methods == ["POST"]
    assert client.calls[0][0] == "/users/u1/authentication/temporaryAccessPassMethods"
    assert client.bodies[0] == {"isUsableOnce": True}
    assert result["temporary_access_pass"] == "abcd1234"
    assert result["is_usable_once"] is True
    assert result["method_usability_reason"] == "NotYetValid"


@pytest.mark.asyncio
async def test_graph_create_tap_honors_explicit_settings():
    """TC-MSG-002/AC1: explicit is_usable_once=False + lifetime_minutes must
    be sent through to Graph as-is, and start_date_time included when given."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    await mcp.call_tool(
        "graph_create_tap",
        {
            "user_id": "u1",
            "start_date_time": "2026-10-15T00:00:00Z",
            "lifetime_minutes": 120,
            "is_usable_once": False,
        },
    )

    assert client.bodies[0] == {
        "isUsableOnce": False,
        "startDateTime": "2026-10-15T00:00:00Z",
        "lifetimeInMinutes": 120,
    }


@pytest.mark.asyncio
async def test_graph_create_tap_user_not_found_returns_envelope():
    """TC-MSG-003/AC2: a 404 from Graph must come back as a structured
    not_found error envelope, not a raw exception."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import users

    class _NotFoundClient:
        async def post(self, path: str, body=None, extra_headers=None):
            raise GraphError(404, "Resource 'bad-user' does not exist.")

    mcp = FastMCP(name="test")
    users.register(mcp, lambda: _NotFoundClient())

    result = json.loads(
        (await mcp.call_tool("graph_create_tap", {"user_id": "bad-user"}))[0][0].text
    )

    assert result["error"]["code"] == "not_found"
    assert result["error"]["retryable"] is False


@pytest.mark.asyncio
async def test_graph_add_group_owner_adds_new_owner():
    """TC-MSG-004/AC6: adding a non-owner must resolve the id (GET
    /users/{id}?$select=id), then POST .../owners/$ref and report
    status=added."""
    from graph_mcp.tools import groups

    mcp, client = _register(groups, get_result={"id": "u1", "value": []})
    result = json.loads(
        (
            await mcp.call_tool(
                "graph_add_group_owner", {"group_id": "g1", "user_id": "u1"}
            )
        )[0][0].text
    )

    assert client.methods == ["GET", "POST"]
    assert client.calls[0] == ("/users/u1", {"$select": "id"})
    assert client.calls[1][0] == "/groups/g1/owners/$ref"
    assert client.bodies[0] == {
        "@odata.id": "https://graph.microsoft.com/v1.0/directoryObjects/u1"
    }
    assert result == {"group_id": "g1", "user_id": "u1", "status": "added"}


@pytest.mark.asyncio
async def test_graph_add_group_owner_resolves_upn_before_posting():
    """D5/TC-MSG-004b: a UPN user_id must be resolved to its object id
    before owners/$ref is called — passed through verbatim, Graph rejects
    a UPN there with "Invalid object identifier"."""
    from graph_mcp.tools import groups

    mcp, client = _register(
        groups, get_result={"id": "11111111-2222-3333-4444-555555555555"}
    )
    result = json.loads(
        (
            await mcp.call_tool(
                "graph_add_group_owner", {"group_id": "g1", "user_id": "alice@contoso.com"}
            )
        )[0][0].text
    )

    assert client.calls[0] == ("/users/alice@contoso.com", {"$select": "id"})
    assert client.bodies[0] == {
        "@odata.id": "https://graph.microsoft.com/v1.0/directoryObjects/"
        "11111111-2222-3333-4444-555555555555"
    }
    assert result == {
        "group_id": "g1",
        "user_id": "11111111-2222-3333-4444-555555555555",
        "status": "added",
    }


@pytest.mark.asyncio
async def test_graph_add_group_owner_unresolvable_user_returns_not_found_without_posting():
    """D5: an empty id-lookup result must not fall through to owners/$ref
    with an empty/garbage id — it must stop and report not_found."""
    from graph_mcp.tools import groups

    mcp, client = _register(groups, get_result={"value": []})
    result = json.loads(
        (
            await mcp.call_tool(
                "graph_add_group_owner", {"group_id": "g1", "user_id": "ghost@contoso.com"}
            )
        )[0][0].text
    )

    assert client.methods == ["GET"]
    assert result["error"]["code"] == "not_found"
    assert result["error"]["retryable"] is False


@pytest.mark.asyncio
async def test_graph_add_group_owner_user_lookup_error_returns_standard_envelope():
    """D5: a Graph-side failure resolving the user must surface the
    standard error envelope, not a raw exception or ad hoc shape."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import groups

    class _UserLookupFailsClient:
        async def get(self, path: str, params=None, extra_headers=None):
            raise GraphError(404, "Resource 'bad-user' does not exist.")

        async def post(self, path: str, body=None, extra_headers=None):
            raise AssertionError("must not POST when the user id cannot be resolved")

    mcp = FastMCP(name="test")
    groups.register(mcp, lambda: _UserLookupFailsClient())

    result = json.loads(
        (
            await mcp.call_tool(
                "graph_add_group_owner", {"group_id": "g1", "user_id": "bad-user"}
            )
        )[0][0].text
    )

    assert result["error"]["code"] == "not_found"
    assert result["error"]["retryable"] is False


@pytest.mark.asyncio
async def test_graph_add_group_owner_is_idempotent_for_existing_owner():
    """TC-MSG-005/AC6: a 400 "already exist" from Graph must report
    already_owner, not an error, mirroring graph_assign_groups."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import groups

    class _AlreadyOwnerClient:
        async def get(self, path: str, params=None, extra_headers=None):
            return {"id": "u1"}

        async def post(self, path: str, body=None, extra_headers=None):
            raise GraphError(400, "One or more added object references already exist.")

    mcp = FastMCP(name="test")
    groups.register(mcp, lambda: _AlreadyOwnerClient())

    result = json.loads(
        (
            await mcp.call_tool(
                "graph_add_group_owner", {"group_id": "g1", "user_id": "u1"}
            )
        )[0][0].text
    )

    assert result == {"group_id": "g1", "user_id": "u1", "status": "already_owner"}

    # Calling again is equally successful — idempotent.
    result2 = json.loads(
        (
            await mcp.call_tool(
                "graph_add_group_owner", {"group_id": "g1", "user_id": "u1"}
            )
        )[0][0].text
    )
    assert result2 == {"group_id": "g1", "user_id": "u1", "status": "already_owner"}


@pytest.mark.asyncio
async def test_graph_add_group_owner_other_post_failure_uses_standard_envelope():
    """D5: a non-"already exist" POST failure (e.g. insufficient
    privileges) must come back as the standard error envelope, not the
    old ad hoc {"status": "error", "detail": ...} shape."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import groups

    class _ForbiddenClient:
        async def get(self, path: str, params=None, extra_headers=None):
            return {"id": "u1"}

        async def post(self, path: str, body=None, extra_headers=None):
            raise GraphError(403, "Insufficient privileges to complete the operation.")

    mcp = FastMCP(name="test")
    groups.register(mcp, lambda: _ForbiddenClient())

    result = json.loads(
        (
            await mcp.call_tool(
                "graph_add_group_owner", {"group_id": "g1", "user_id": "u1"}
            )
        )[0][0].text
    )

    assert result["error"]["code"] == "unauthorized"
    assert result["error"]["retryable"] is False
    assert "Insufficient privileges" in result["error"]["message"]


# --- content_url attachments (PRD-20707) ---------------------------------

_PUBLIC_FILE = "https://agent.mspbots.ai/apps/mb-platform-agent/api/public/files/.abc?v=1"


@pytest.fixture
def fetch(monkeypatch):
    """Route content_url fetches to a MockTransport; returns the request log."""
    import httpx

    from graph_mcp import api_client

    routes: dict[str, httpx.Response] = {}
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if str(request.url) in routes:
            return routes[str(request.url)]
        raise httpx.ConnectError("boom", request=request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(api_client, "_http_client", client)
    return routes, seen


@pytest.mark.asyncio
async def test_send_mail_content_url_attaches_exact_fetched_bytes(fetch):
    import httpx

    routes, seen = fetch
    report = b"<html>" + b"x" * 57_000 + b"</html>"
    routes[_PUBLIC_FILE] = httpx.Response(
        200,
        content=report,
        headers={
            "content-type": "text/html",
            "content-disposition": "inline; filename*=UTF-8''monthly%20report.html",
        },
    )
    mcp, client = _mail_mcp({})
    result = await _send(mcp, attachments=[{"content_url": _PUBLIC_FILE}])
    assert result == {"status": "sent"}
    assert seen == [_PUBLIC_FILE]
    assert client.bodies[0]["message"]["attachments"] == [
        {
            "@odata.type": "#microsoft.graph.fileAttachment",
            "name": "monthly report.html",
            "contentType": "text/html",
            "contentBytes": base64.b64encode(report).decode(),
        }
    ]


@pytest.mark.asyncio
async def test_send_mail_content_url_explicit_filename_wins(fetch):
    import httpx

    routes, _ = fetch
    routes[_PUBLIC_FILE] = httpx.Response(
        200, content=b"a,b", headers={"content-disposition": 'attachment; filename="x.bin"'}
    )
    mcp, client = _mail_mcp({})
    await _send(mcp, attachments=[{"content_url": _PUBLIC_FILE, "filename": "data.csv"}])
    att = client.bodies[0]["message"]["attachments"][0]
    assert att["name"] == "data.csv"
    assert att["contentType"] == "text/csv"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example.com/report.html",
        "http://agent.mspbots.ai/apps/x/report.html",
        "https://agent.mspbots.ai.evil.com/report.html",
        "file:///etc/passwd",
    ],
)
async def test_send_mail_content_url_rejects_disallowed_urls_without_fetching(fetch, url):
    _, seen = fetch
    mcp, client = _mail_mcp({})
    result = await _send(mcp, attachments=[{"content_url": url, "filename": "r.html"}])
    assert result["error"]["code"] == "invalid_argument"
    assert seen == []
    assert client.calls == []


@pytest.mark.asyncio
async def test_send_mail_content_url_disabled_when_allow_list_empty(fetch, monkeypatch):
    monkeypatch.setenv("ATTACHMENT_FETCH_ALLOWED_HOSTS", "")
    _, seen = fetch
    mcp, client = _mail_mcp({})
    result = await _send(mcp, attachments=[{"content_url": _PUBLIC_FILE}])
    assert result["error"]["code"] == "invalid_argument"
    assert "disabled" in result["error"]["message"]
    assert seen == [] and client.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,code,retryable", [(404, "not_found", False), (503, "upstream_error", True), (302, "invalid_argument", False)]
)
async def test_send_mail_content_url_fetch_failure_sends_nothing(fetch, status, code, retryable):
    import httpx

    routes, _ = fetch
    routes[_PUBLIC_FILE] = httpx.Response(status, headers={"location": "https://evil.example.com/"})
    mcp, client = _mail_mcp({})
    result = await _send(mcp, attachments=[{"content_url": _PUBLIC_FILE}])
    assert result["error"]["code"] == code
    assert result["error"]["retryable"] is retryable
    assert client.calls == []


@pytest.mark.asyncio
async def test_send_mail_content_url_network_error_sends_nothing(fetch):
    mcp, client = _mail_mcp({})
    result = await _send(mcp, attachments=[{"content_url": _PUBLIC_FILE}])
    assert result["error"]["code"] == "upstream_error"
    assert result["error"]["retryable"] is True
    assert client.calls == []


@pytest.mark.asyncio
async def test_send_mail_content_url_over_per_file_limit(fetch):
    import httpx

    routes, _ = fetch
    routes[_PUBLIC_FILE] = httpx.Response(200, content=b"x" * 2_500_001)
    mcp, client = _mail_mcp({})
    result = await _send(mcp, attachments=[{"content_url": _PUBLIC_FILE, "filename": "r.html"}])
    assert result["error"]["code"] == "invalid_argument"
    assert "2.5 MB" in result["error"]["message"]
    assert client.calls == []


@pytest.mark.asyncio
async def test_send_mail_content_url_not_counted_against_inline_700kb(fetch):
    import httpx

    routes, _ = fetch
    routes[_PUBLIC_FILE] = httpx.Response(200, content=b"x" * 2_000_000)
    mcp, client = _mail_mcp({})
    result = await _send(
        mcp,
        attachments=[
            {"content_url": _PUBLIC_FILE, "filename": "big.html"},
            {"filename": "small.txt", "content_text": "hi"},
        ],
    )
    assert result == {"status": "sent"}
    assert len(client.bodies[0]["message"]["attachments"]) == 2


@pytest.mark.asyncio
async def test_send_mail_logs_attachment_metadata(fetch, caplog):
    import hashlib
    import logging

    import httpx

    routes, _ = fetch
    routes[_PUBLIC_FILE] = httpx.Response(200, content=b"report")
    mcp, _ = _mail_mcp({})
    with caplog.at_level(logging.INFO, logger="graph_mcp.tools.mail"):
        await _send(mcp, attachments=[{"content_url": _PUBLIC_FILE, "filename": "r.html"}])
    assert hashlib.sha256(b"report").hexdigest() in caplog.text
    assert "source=url" in caplog.text


# --- PRD-21676: isAssignableToRole on graph_get_group / graph_list_user_groups ---


@pytest.mark.asyncio
async def test_get_group_returns_is_assignable_to_role_true_for_role_assignable_group():
    """AC1/TC1: a role-assignable group's graph_get_group response must
    include isAssignableToRole: true, and the field must be requested via
    $select."""
    from graph_mcp.tools import groups

    mcp, client = _register(groups)
    client._result = {"id": "g1", "mailEnabled": False, "isAssignableToRole": True}
    result = json.loads(
        (await mcp.call_tool("graph_get_group", {"group_id": "g1"}))[0][0].text
    )

    assert result["isAssignableToRole"] is True
    assert "isAssignableToRole" in client.calls[0][1]["$select"]


@pytest.mark.asyncio
async def test_get_group_passes_through_null_is_assignable_to_role_for_ordinary_group():
    """AC2/TC2: Graph returns null (not false) for a group that was never
    provisioned as role-assignable; the tool must pass that raw value
    through unchanged rather than coercing it to false."""
    from graph_mcp.tools import groups

    mcp, client = _register(groups)
    client._result = {"id": "g2", "mailEnabled": False, "isAssignableToRole": None}
    result = json.loads(
        (await mcp.call_tool("graph_get_group", {"group_id": "g2"}))[0][0].text
    )

    assert result["isAssignableToRole"] is None
    assert result["isAssignableToRole"] is not True


@pytest.mark.asyncio
async def test_get_group_keeps_existing_classification_fields_unchanged():
    """AC4/TC5: adding isAssignableToRole must not disturb the other
    classification fields graph_get_group already returns (mailEnabled,
    securityEnabled, groupTypes, onPremisesSyncEnabled, sync_source)."""
    from graph_mcp.tools import groups

    mcp, client = _register(groups)
    client._result = {
        "id": "g1",
        "groupTypes": ["Unified"],
        "securityEnabled": True,
        "mailEnabled": True,
        "onPremisesSyncEnabled": True,
        "isAssignableToRole": True,
    }
    result = json.loads(
        (await mcp.call_tool("graph_get_group", {"group_id": "g1"}))[0][0].text
    )

    assert result["mailEnabled"] is True
    assert result["securityEnabled"] is True
    assert result["groupTypes"] == ["Unified"]
    assert result["onPremisesSyncEnabled"] is True
    assert result["sync_source"] == "on-premises"
    assert result["isAssignableToRole"] is True


@pytest.mark.asyncio
async def test_list_user_groups_includes_is_assignable_to_role_per_group():
    """AC5/TC7: every entry graph_list_user_groups returns must carry the
    correct isAssignableToRole for that specific group, and the field must
    be requested via $select."""
    from graph_mcp.tools import groups

    mcp, client = _register(groups)
    client._result = {
        "value": [
            {
                "id": "g1",
                "groupTypes": [],
                "mailEnabled": False,
                "isAssignableToRole": True,
            },
            {
                "id": "g2",
                "groupTypes": [],
                "mailEnabled": False,
                "isAssignableToRole": None,
            },
        ]
    }
    result = json.loads(
        (await mcp.call_tool("graph_list_user_groups", {"user_id": "u1"}))[0][0].text
    )

    by_id = {g["id"]: g for g in result["groups"]}
    assert by_id["g1"]["isAssignableToRole"] is True
    assert by_id["g2"]["isAssignableToRole"] is None
    assert "isAssignableToRole" in client.calls[0][1]["$select"]


# --- PRD-21391: graph_list_user_roles ---------------------------------------


@pytest.mark.asyncio
async def test_graph_list_user_roles_returns_active_global_admin():
    """TC1/AC1: a known Global Administrator's user_id must come back with a
    role entry named "Global Administrator", classification "active". Also
    covers half of TC6/AC4: the only Graph call made is a GET."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    client._result = {
        "value": [
            {
                "id": "role-ga",
                "displayName": "Global Administrator",
                "roleTemplateId": "62e90394-69f5-4237-9190-012177145e10",
            }
        ]
    }
    result = json.loads(
        (await mcp.call_tool("graph_list_user_roles", {"user_id": "u1"}))[0][0].text
    )

    assert result["user_id"] == "u1"
    assert result["count"] == 1
    assert result["roles"][0]["display_name"] == "Global Administrator"
    assert result["roles"][0]["classification"] == "active"
    assert client.calls[0][0] == "/users/u1/memberOf/microsoft.graph.directoryRole"
    assert client.methods == ["GET"]


@pytest.mark.asyncio
async def test_graph_list_user_roles_entry_shape():
    """TC3/AC2: every returned role entry carries display_name,
    classification and scope -- "active"/"directory" for every entry in
    this slice (PIM-eligible and AU-scoped roles are out of scope, see the
    connector docs)."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    client._result = {
        "value": [
            {
                "id": "role-ga",
                "displayName": "Global Administrator",
                "roleTemplateId": "62e90394-69f5-4237-9190-012177145e10",
            },
            {
                "id": "role-ua",
                "displayName": "User Administrator",
                "roleTemplateId": "fe930be7-5e62-47db-91af-98c3a49a38b1",
            },
        ]
    }
    result = json.loads(
        (await mcp.call_tool("graph_list_user_roles", {"user_id": "u1"}))[0][0].text
    )

    assert result["count"] == 2
    for role in result["roles"]:
        assert role["display_name"]
        assert role["classification"] == "active"
        assert role["scope"] == "directory"
        assert role["role_template_id"]


@pytest.mark.asyncio
async def test_graph_list_user_roles_issues_get_only():
    """TC6/AC4: across a result carrying role data, the fake Graph server
    must record only a GET for this tool -- never PATCH/POST/DELETE. This
    tool has no write path at all, so one call is enough to show the whole
    method surface it ever touches."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    client._result = {
        "value": [{"id": "role-ga", "displayName": "Global Administrator"}]
    }
    await mcp.call_tool("graph_list_user_roles", {"user_id": "u1"})

    assert client.methods == ["GET"]


@pytest.mark.asyncio
async def test_graph_list_user_roles_empty_for_non_admin():
    """TC7/AC5: a user with no directory role assignment gets an empty
    list back, not an error -- mirrors graph_list_auth_methods/
    graph_list_user_groups's empty-result contract."""
    from graph_mcp.tools import users

    mcp, client = _register(users)
    client._result = {"value": []}
    result = json.loads(
        (await mcp.call_tool("graph_list_user_roles", {"user_id": "u1"}))[0][0].text
    )

    assert result == {"user_id": "u1", "count": 0, "roles": []}


@pytest.mark.asyncio
async def test_graph_list_user_roles_unknown_user_returns_404_envelope():
    """TC8/AC6: a user_id that does not exist in the tenant must come back
    as the same structured 404 envelope every other user-scoped tool
    returns, not an unhandled exception."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import users

    class _NotFoundClient:
        async def get(self, path: str, params=None, extra_headers=None):
            raise GraphError(404, "Resource 'bad-user' does not exist.")

    mcp = FastMCP(name="test")
    users.register(mcp, lambda: _NotFoundClient())

    result = json.loads(
        (await mcp.call_tool("graph_list_user_roles", {"user_id": "bad-user"}))[0][0].text
    )

    assert result["error"]["code"] == "not_found"
    assert result["error"]["retryable"] is False


def test_applications_days_until_expiry_arithmetic():
    """Pure-function exactness check for days_until_expiry (PRD-21582 AC1/
    AC6): both `now` and `end_date_time` are fixed inputs here, decoupled
    from wall-clock timing, so the day-count math itself is verified exactly
    rather than only its sign."""
    import datetime as dt

    from graph_mcp.tools.applications import _days_until_expiry

    now = dt.datetime(2026, 11, 1, tzinfo=dt.UTC)
    assert _days_until_expiry("2026-11-17T00:00:00Z", now) == 16
    assert _days_until_expiry("2026-10-15T00:00:00Z", now) == -17
    assert _days_until_expiry(None, now) is None


@pytest.mark.asyncio
async def test_graph_list_applications_returns_secret_with_days_until_expiry():
    """TC1/AC1: a known app registration with a non-expired client secret
    must come back with key_id/display_name/start_date_time/end_date_time/
    hint, and a positive days_until_expiry. The exact day-count arithmetic
    is covered by test_applications_days_until_expiry_arithmetic above; this
    test only needs the sign, since it goes through the tool's real
    datetime.now() rather than an injected clock."""
    import datetime as dt

    from graph_mcp.tools import applications

    future = (dt.datetime.now(dt.UTC) + dt.timedelta(days=30)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    mcp, client = _register(applications)
    client._result = {
        "value": [
            {
                "appId": "app-1",
                "displayName": "Ginko-RMM-Sync",
                "passwordCredentials": [
                    {
                        "keyId": "key-1",
                        "displayName": "prod-secret",
                        "startDateTime": "2026-01-15T00:00:00Z",
                        "endDateTime": future,
                        "hint": "ab12",
                    }
                ],
            }
        ]
    }
    result = json.loads((await mcp.call_tool("graph_list_applications", {}))[0][0].text)

    assert client.calls[0][0] == "/applications"
    assert client.calls[0][1]["$select"] == "appId,displayName,passwordCredentials"
    app = result["applications"][0]
    assert app["app_id"] == "app-1"
    assert app["display_name"] == "Ginko-RMM-Sync"
    secret = app["secrets"][0]
    assert secret["key_id"] == "key-1"
    assert secret["display_name"] == "prod-secret"
    assert secret["start_date_time"] == "2026-01-15T00:00:00Z"
    assert secret["end_date_time"] == future
    assert secret["hint"] == "ab12"
    assert secret["days_until_expiry"] > 0


@pytest.mark.asyncio
async def test_graph_list_applications_includes_app_with_no_secrets():
    """TC2/AC2: an app registration with no passwordCredentials still
    appears in the result with secrets: [] -- not dropped, not an error."""
    from graph_mcp.tools import applications

    mcp, client = _register(applications)
    client._result = {
        "value": [
            {"appId": "app-cert-only", "displayName": "Cert-only-app", "passwordCredentials": []},
            {"appId": "app-no-key", "displayName": "No-key-field-app"},
        ]
    }
    result = json.loads((await mcp.call_tool("graph_list_applications", {}))[0][0].text)

    assert result["count"] == 2
    assert result["applications"][0]["secrets"] == []
    assert result["applications"][1]["secrets"] == []


@pytest.mark.asyncio
async def test_graph_list_applications_paginates_one_page_per_call():
    """TC3/AC3: more applications than max_results returns has_more=true and
    a next_page_token; passing that token back in fetches the remainder with
    no overlap or gap -- mirrors graph_list_users's one-page-per-call
    contract (test_list_users_stops_paginating_at_max_results above)."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import applications

    mcp = FastMCP(name="test")
    client = _QueuedClient(
        [
            {
                "value": [{"appId": f"app-{i}", "displayName": f"App {i}"} for i in range(3)],
                "@odata.nextLink": "https://graph.microsoft.com/v1.0/applications?$skiptoken=page2",
            },
            {"value": [{"appId": "app-3", "displayName": "App 3"}]},
        ]
    )
    applications.register(mcp, lambda: client)

    _, first = await mcp.call_tool("graph_list_applications", {"max_results": 3})
    page1 = json.loads(first["result"])
    assert page1["count"] == 3
    assert page1["has_more"] is True
    assert page1["next_page_token"] == "page2"
    assert len(client.calls) == 1

    _, second = await mcp.call_tool(
        "graph_list_applications", {"max_results": 3, "page_token": page1["next_page_token"]}
    )
    page2 = json.loads(second["result"])
    assert page2["count"] == 1
    assert page2["has_more"] is False
    assert page2["next_page_token"] is None
    assert client.calls[1][1]["$skiptoken"] == "page2"

    page1_ids = {a["app_id"] for a in page1["applications"]}
    page2_ids = {a["app_id"] for a in page2["applications"]}
    assert page1_ids | page2_ids == {"app-0", "app-1", "app-2", "app-3"}
    assert page1_ids.isdisjoint(page2_ids)


@pytest.mark.asyncio
async def test_graph_list_applications_issues_get_only():
    """TC4/AC4: across a result carrying application + secret data, the
    fake Graph server must record only a GET for this tool -- it has no
    write path at all."""
    from graph_mcp.tools import applications

    mcp, client = _register(applications)
    client._result = {
        "value": [
            {
                "appId": "app-1",
                "displayName": "Ginko-RMM-Sync",
                "passwordCredentials": [{"keyId": "key-1", "endDateTime": "2026-11-15T00:00:00Z"}],
            }
        ]
    }
    await mcp.call_tool("graph_list_applications", {})

    assert client.methods == ["GET"]


@pytest.mark.asyncio
async def test_graph_list_applications_empty_tenant():
    """TC5/AC5: a tenant with zero application registrations returns
    {count: 0, applications: [], has_more: false, next_page_token: null},
    not an error."""
    from graph_mcp.tools import applications

    mcp, client = _register(applications)
    client._result = {"value": []}
    result = json.loads((await mcp.call_tool("graph_list_applications", {}))[0][0].text)

    assert result == {
        "count": 0,
        "applications": [],
        "has_more": False,
        "next_page_token": None,
    }


@pytest.mark.asyncio
async def test_graph_list_applications_negative_days_until_expiry_for_expired_secret():
    """TC6/AC6: a client secret whose end_date_time is already in the past
    comes back with a negative days_until_expiry, distinguishing "already
    expired" from "expiring soon" without the caller parsing dates itself."""
    import datetime as dt

    from graph_mcp.tools import applications

    past = (dt.datetime.now(dt.UTC) - dt.timedelta(days=10)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    mcp, client = _register(applications)
    client._result = {
        "value": [
            {
                "appId": "app-1",
                "displayName": "Stale-app",
                "passwordCredentials": [
                    {
                        "keyId": "key-1",
                        "displayName": "old-secret",
                        "startDateTime": "2025-01-01T00:00:00Z",
                        "endDateTime": past,
                        "hint": "cd34",
                    }
                ],
            }
        ]
    }
    result = json.loads((await mcp.call_tool("graph_list_applications", {}))[0][0].text)

    assert result["applications"][0]["secrets"][0]["days_until_expiry"] < 0


# --- PRD-21580: graph_list_named_locations -----------------------------------


@pytest.mark.asyncio
async def test_list_named_locations_by_id_shapes_ip_location():
    """TC1/AC1: an ipNamedLocation response must come back with a derived
    location_type="ip" field, keeping ipRanges/isTrusted unchanged."""
    from graph_mcp.tools import conditional_access

    mcp, client = _register(conditional_access)
    client._result = {
        "id": "loc-1",
        "displayName": "Corporate network",
        "@odata.type": "#microsoft.graph.ipNamedLocation",
        "isTrusted": True,
        "ipRanges": [{"@odata.type": "#microsoft.graph.iPv4CidrRange", "cidrAddress": "203.0.113.0/24"}],
    }
    result = json.loads(
        (await mcp.call_tool("graph_list_named_locations", {"location_id": "loc-1"}))[0][0].text
    )

    assert client.calls[0][0] == "/identity/conditionalAccess/namedLocations/loc-1"
    assert result["location_type"] == "ip"
    assert result["isTrusted"] is True
    assert result["ipRanges"] == [
        {"@odata.type": "#microsoft.graph.iPv4CidrRange", "cidrAddress": "203.0.113.0/24"}
    ]


@pytest.mark.asyncio
async def test_list_named_locations_by_id_shapes_country_location():
    """TC2/AC2: a countryNamedLocation response must come back with
    location_type="country", keep countriesAndRegions, and must not
    fabricate an isTrusted key that only applies to IP locations."""
    from graph_mcp.tools import conditional_access

    mcp, client = _register(conditional_access)
    client._result = {
        "id": "loc-2",
        "displayName": "Blocked countries",
        "@odata.type": "#microsoft.graph.countryNamedLocation",
        "countriesAndRegions": ["CU", "IR", "KP"],
        "includeUnknownCountriesAndRegions": False,
    }
    result = json.loads(
        (await mcp.call_tool("graph_list_named_locations", {"location_id": "loc-2"}))[0][0].text
    )

    assert result["location_type"] == "country"
    assert result["countriesAndRegions"] == ["CU", "IR", "KP"]
    assert "isTrusted" not in result


@pytest.mark.asyncio
async def test_list_named_locations_without_id_lists_all():
    """TC3/AC3: with no location_id, the request must hit the collection
    endpoint (no id segment) and the result must contain every location
    returned, each shaped with a location_type."""
    from graph_mcp.tools import conditional_access

    mcp, client = _register(conditional_access)
    client._result = {
        "value": [
            {
                "id": "loc-1",
                "displayName": "Corporate network",
                "@odata.type": "#microsoft.graph.ipNamedLocation",
                "isTrusted": True,
                "ipRanges": [],
            },
            {
                "id": "loc-2",
                "displayName": "Blocked countries",
                "@odata.type": "#microsoft.graph.countryNamedLocation",
                "countriesAndRegions": ["CU"],
            },
        ]
    }
    result = json.loads((await mcp.call_tool("graph_list_named_locations", {}))[0][0].text)

    assert client.calls[0][0] == "/identity/conditionalAccess/namedLocations"
    assert result["count"] == 2
    types = {loc["id"]: loc["location_type"] for loc in result["named_locations"]}
    assert types == {"loc-1": "ip", "loc-2": "country"}
    assert result["has_more"] is False


@pytest.mark.asyncio
async def test_list_named_locations_without_id_reports_has_more():
    """TC4/AC4: a collection response carrying @odata.nextLink must come
    back with has_more=true and a next_page_token (the $skiptoken, not the
    full URL — same contract as graph_list_group_members), and must not
    return more than the connector's cap worth of items in one call."""
    from graph_mcp.tools import conditional_access

    mcp, client = _register(conditional_access)
    client._result = {
        "value": [{"id": f"loc-{i}", "@odata.type": "#microsoft.graph.ipNamedLocation"} for i in range(3)],
        "@odata.nextLink": "https://graph.microsoft.com/v1.0/identity/conditionalAccess/namedLocations?$skiptoken=page2",
    }
    result = json.loads(
        (await mcp.call_tool("graph_list_named_locations", {"max_results": 2}))[0][0].text
    )

    # The fake ignores $top and returns 3 rows for a page of 2: the third row
    # must stay reachable, so the token continues inside the source page
    # (PRD-22886) instead of jumping to Graph's next page and dropping it.
    assert result["has_more"] is True
    assert result["next_page_token"].startswith("mbcut1:")
    assert len(result["named_locations"]) == 2


@pytest.mark.asyncio
async def test_list_named_locations_unknown_id_returns_not_found_envelope():
    """TC5/AC5: an unknown/deleted location_id must come back as the
    structured not_found envelope, not an exception propagating out of the
    tool call."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import conditional_access

    class _NotFoundClient:
        async def get(self, path: str, params=None, extra_headers=None):
            raise GraphError(404, "Resource 'bad-loc' does not exist.")

    mcp = FastMCP(name="test")
    conditional_access.register(mcp, lambda: _NotFoundClient())

    result = json.loads(
        (await mcp.call_tool("graph_list_named_locations", {"location_id": "bad-loc"}))[0][0].text
    )

    assert result["error"]["code"] == "not_found"
    assert result["error"]["retryable"] is False


@pytest.mark.asyncio
async def test_list_named_locations_without_token_returns_no_token_envelope():
    """TC6/AC6: missing X-Ms-Graph-Token (client_factory() -> None) must
    return the connector's standard NO_TOKEN envelope, with or without
    location_id -- identical to every other tool's behavior."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import conditional_access
    from graph_mcp.tools._common import NO_TOKEN

    mcp = FastMCP(name="test")
    conditional_access.register(mcp, lambda: None)

    result_by_id = (await mcp.call_tool("graph_list_named_locations", {"location_id": "loc-1"}))[0][0].text
    result_list = (await mcp.call_tool("graph_list_named_locations", {}))[0][0].text

    assert result_by_id == NO_TOKEN
    assert result_list == NO_TOKEN


# --- PRD-21618: graph_service_principal_create_and_add_password ----------


def _sp_mcp(client):
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import service_principals

    mcp = FastMCP(name="test")
    service_principals.register(mcp, lambda: client)
    return mcp


async def _call_sp(client, **args):
    mcp = _sp_mcp(client)
    result = await mcp.call_tool("graph_service_principal_create_and_add_password", args)
    return json.loads(result[0][0].text)


@pytest.mark.asyncio
async def test_sp_create_and_add_password_creates_when_no_match():
    """TC1/AC1: zero existing service principals for app_id -> POST
    /servicePrincipals creates one, addPassword mints a credential on the
    new id, and the result reports created=true with the secret/key/window."""
    client = _RoutedClient(
        get_responses={"/servicePrincipals": {"value": []}},
        post_responses={
            "/servicePrincipals": {"id": "sp-new"},
            "/servicePrincipals/sp-new/addPassword": {
                "secretText": "s3cr3t",
                "keyId": "key-1",
                "displayName": "MSPbots MCP - Temporary Password",
                "startDateTime": "2026-10-31T12:00:00Z",
                "endDateTime": "2026-10-31T12:10:00Z",
            },
        },
    )
    payload = await _call_sp(client, app_id="app-1")

    assert client.post_calls[0] == ("/servicePrincipals", {"appId": "app-1"})
    assert client.post_calls[1][0] == "/servicePrincipals/sp-new/addPassword"
    assert payload["created"] is True
    assert payload["service_principal_id"] == "sp-new"
    assert payload["app_id"] == "app-1"
    assert payload["secret_text"] == "s3cr3t"
    assert payload["key_id"] == "key-1"
    assert payload["start_date_time"] == "2026-10-31T12:00:00Z"
    assert payload["end_date_time"] == "2026-10-31T12:10:00Z"


@pytest.mark.asyncio
async def test_sp_create_and_add_password_reuses_existing_match():
    """TC2/AC2: exactly one existing match -> POST /servicePrincipals is
    NOT called, addPassword is called on the existing id, created=false."""
    client = _RoutedClient(
        get_responses={
            "/servicePrincipals": {"value": [{"id": "sp-existing", "appId": "app-1"}]}
        },
        post_responses={
            "/servicePrincipals/sp-existing/addPassword": {
                "secretText": "s3cr3t2",
                "keyId": "key-2",
                "displayName": "MSPbots MCP - Temporary Password",
                "startDateTime": "2026-10-31T12:00:00Z",
                "endDateTime": "2026-10-31T12:10:00Z",
            },
        },
    )
    payload = await _call_sp(client, app_id="app-1")

    assert "/servicePrincipals" not in [c[0] for c in client.post_calls]
    assert client.post_calls == [
        ("/servicePrincipals/sp-existing/addPassword", client.post_calls[0][1])
    ]
    assert payload["created"] is False
    assert payload["service_principal_id"] == "sp-existing"


@pytest.mark.asyncio
async def test_sp_create_and_add_password_default_lifetime_is_ten_minutes():
    """TC3/AC3: no start_date_time/lifetime_minutes given -> the addPassword
    body's endDateTime is exactly 10 minutes after "now", and startDateTime
    is omitted from the body entirely (letting Graph apply its own "now")."""
    from datetime import UTC, datetime, timedelta

    client = _RoutedClient(
        get_responses={"/servicePrincipals": {"value": []}},
        post_responses={
            "/servicePrincipals": {"id": "sp-new"},
            "/servicePrincipals/sp-new/addPassword": {"secretText": "x", "keyId": "k"},
        },
    )
    before = datetime.now(UTC)
    await _call_sp(client, app_id="app-1")
    after = datetime.now(UTC)

    body = client.post_calls[1][1]["passwordCredential"]
    assert "startDateTime" not in body
    end = datetime.strptime(body["endDateTime"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    assert before + timedelta(minutes=10) - timedelta(seconds=2) <= end
    assert end <= after + timedelta(minutes=10) + timedelta(seconds=2)


@pytest.mark.asyncio
async def test_sp_create_and_add_password_custom_lifetime_and_start():
    """TC4/AC4: lifetime_minutes=30 with an explicit start_date_time ->
    endDateTime is exactly start_date_time + 30 minutes, and startDateTime
    is echoed into the request body as given."""
    client = _RoutedClient(
        get_responses={"/servicePrincipals": {"value": []}},
        post_responses={
            "/servicePrincipals": {"id": "sp-new"},
            "/servicePrincipals/sp-new/addPassword": {"secretText": "x", "keyId": "k"},
        },
    )
    await _call_sp(
        client, app_id="app-1", start_date_time="2026-11-01T00:00:00Z", lifetime_minutes=30
    )

    body = client.post_calls[1][1]["passwordCredential"]
    assert body["startDateTime"] == "2026-11-01T00:00:00Z"
    assert body["endDateTime"] == "2026-11-01T00:30:00Z"


@pytest.mark.asyncio
async def test_sp_create_and_add_password_invalid_start_date_time_returns_structured_error():
    """Review round 1 regression (PRD-21618): a malformed start_date_time
    must not raise an unhandled ValueError out of the tool call -- it has to
    surface as the connector's structured error envelope, same as every
    other error path in this tool. Neither POST call should fire once the
    date fails to parse."""
    client = _RoutedClient(
        get_responses={"/servicePrincipals": {"value": []}},
        post_responses={"/servicePrincipals": {"id": "sp-new"}},
    )
    payload = await _call_sp(client, app_id="app-1", start_date_time="not-a-date")

    assert payload["error"]["code"] == "invalid_argument"
    assert payload["error"]["retryable"] is False
    assert "not-a-date" in payload["error"]["message"]
    assert client.post_calls == [("/servicePrincipals", {"appId": "app-1"})]


@pytest.mark.asyncio
async def test_sp_create_and_add_password_create_failure_returns_envelope():
    """TC5/AC5: a 404 from the create-service-principal step (unknown
    app_id) surfaces as the structured not_found envelope, not an exception
    propagating out of the tool call."""
    client = _RoutedClient(
        get_responses={"/servicePrincipals": {"value": []}},
        post_responses={"/servicePrincipals": GraphError(404, "appId not found")},
    )
    payload = await _call_sp(client, app_id="bad-app")

    assert payload["error"]["code"] == "not_found"
    assert payload["error"]["retryable"] is False


@pytest.mark.asyncio
async def test_sp_create_and_add_password_ambiguous_match_returns_structured_error():
    """TC6/AC6: more than one existing service principal for app_id ->
    structured service_principal_ambiguous error listing the candidate ids,
    and neither POST /servicePrincipals nor POST .../addPassword is called."""
    client = _RoutedClient(
        get_responses={"/servicePrincipals": {"value": [{"id": "sp-a"}, {"id": "sp-b"}]}},
    )
    payload = await _call_sp(client, app_id="app-1")

    assert payload["error"]["code"] == "service_principal_ambiguous"
    assert payload["error"]["candidates"] == ["sp-a", "sp-b"]
    assert client.post_calls == []


@pytest.mark.asyncio
async def test_sp_create_and_add_password_without_token_returns_no_token_envelope():
    """TC8/AC8: no X-Ms-Graph-Token header (client_factory() -> None) ->
    the connector's standard NO_TOKEN envelope, unchanged from every other
    tool's behavior."""
    from graph_mcp.tools._common import NO_TOKEN

    mcp = _sp_mcp(None)
    result = (
        await mcp.call_tool(
            "graph_service_principal_create_and_add_password", {"app_id": "app-1"}
        )
    )[0][0].text
    assert result == NO_TOKEN


@pytest.mark.asyncio
async def test_sp_create_and_add_password_secret_appears_exactly_once():
    """TC9/AC9: secret_text appears exactly once in the JSON payload; there
    is no logging call anywhere in this code path to leak it a second time."""
    client = _RoutedClient(
        get_responses={"/servicePrincipals": {"value": []}},
        post_responses={
            "/servicePrincipals": {"id": "sp-new"},
            "/servicePrincipals/sp-new/addPassword": {
                "secretText": "only-once-secret",
                "keyId": "k",
            },
        },
    )
    mcp = _sp_mcp(client)
    raw = (
        await mcp.call_tool(
            "graph_service_principal_create_and_add_password", {"app_id": "app-1"}
        )
    )[0][0].text

    assert raw.count("only-once-secret") == 1


# --- PRD-21581: graph_get_security_defaults_policy ---------------------------


@pytest.mark.asyncio
async def test_graph_get_security_defaults_policy_returns_policy_fields():
    """TC1/AC1: happy path returns isEnabled + displayName (and whatever else
    Graph sends) sourced from the v1.0 policies endpoint, not hard-coded."""
    from graph_mcp.tools import policies

    mcp, client = _register(
        policies,
        get_result={
            "id": "00000000-0000-0000-0000-000000000005",
            "displayName": "Security Defaults",
            "description": "Security defaults is a set of basic identity security mechanisms.",
            "isEnabled": True,
        },
    )
    result = json.loads(
        (await mcp.call_tool("graph_get_security_defaults_policy", {}))[0][0].text
    )

    assert result["isEnabled"] is True
    assert result["displayName"] == "Security Defaults"
    assert client.calls == [
        (
            "/policies/identitySecurityDefaultsEnforcementPolicy",
            {"$select": "id,displayName,description,isEnabled"},
        )
    ]
    assert client.methods == ["GET"]


@pytest.mark.asyncio
async def test_graph_get_security_defaults_policy_reflects_disabled_state():
    """TC2/AC1: a disabled tenant gets isEnabled=false back -- proves the
    value is read from Graph's response, not hard-coded to true."""
    from graph_mcp.tools import policies

    mcp, client = _register(
        policies,
        get_result={
            "id": "00000000-0000-0000-0000-000000000005",
            "displayName": "Security Defaults",
            "description": "Security defaults is a set of basic identity security mechanisms.",
            "isEnabled": False,
        },
    )
    result = json.loads(
        (await mcp.call_tool("graph_get_security_defaults_policy", {}))[0][0].text
    )

    assert result["isEnabled"] is False


@pytest.mark.asyncio
async def test_graph_get_security_defaults_policy_returns_no_token_without_client():
    """TC4/AC3: the defensive branch -- client_factory() resolving to None
    (no per-request Graph client) must return the connector's standard
    NO_TOKEN envelope, not an unhandled exception. Normal /mcp traffic never
    reaches this because GatewayTokenMiddleware already rejects it with 401."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import policies

    mcp = FastMCP(name="test")
    policies.register(mcp, lambda: None)

    result = json.loads(
        (await mcp.call_tool("graph_get_security_defaults_policy", {}))[0][0].text
    )

    assert result["error"]["code"] == "not_configured"


@pytest.mark.asyncio
async def test_graph_get_security_defaults_policy_reports_insufficient_privileges():
    """TC5/AC4: a 403 from Graph (token lacks Policy.Read.All) surfaces as
    the connector's standard structured error envelope, reusing the existing
    GraphError/_classify mapping -- no new error-mapping logic in this tool."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import policies

    class _ForbiddenClient:
        async def get(self, path: str, params=None, extra_headers=None):
            raise GraphError(403, "Insufficient privileges to complete the operation.")

    mcp = FastMCP(name="test")
    policies.register(mcp, lambda: _ForbiddenClient())

    result = json.loads(
        (await mcp.call_tool("graph_get_security_defaults_policy", {}))[0][0].text
    )

    assert result["error"]["code"] == "unauthorized"
    assert result["error"]["retryable"] is False
    assert "Insufficient privileges" in result["error"]["message"]


@pytest.mark.asyncio
async def test_graph_get_security_defaults_policy_surfaces_rate_limit():
    """TC5/AC4: a 429 from Graph maps to rate_limited/retryable=True, same
    as every other tool's error path -- confirms this tool's call site wires
    into the shared _classify table rather than special-casing one status."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import policies

    class _RateLimitedClient:
        async def get(self, path: str, params=None, extra_headers=None):
            raise GraphError(429, "Too many requests.")

    mcp = FastMCP(name="test")
    policies.register(mcp, lambda: _RateLimitedClient())

    result = json.loads(
        (await mcp.call_tool("graph_get_security_defaults_policy", {}))[0][0].text
    )

    assert result["error"]["code"] == "rate_limited"
    assert result["error"]["retryable"] is True


@pytest.mark.asyncio
async def test_graph_get_security_defaults_policy_no_cross_tenant_leak():
    """TC6/AC5: two independently-constructed client_factorys (standing in for
    two concurrent requests, each carrying a different tenant's token) must
    each return only their own tenant's isEnabled value -- same shape as
    test_send_mail_attachments_do_not_leak_across_calls for an existing tool.
    Exercises, but does not re-implement, the connector's existing per-request
    contextvars isolation (server.py's GatewayTokenMiddleware)."""
    from graph_mcp.tools import policies

    mcp1, client1 = _register(
        policies,
        get_result={"id": "p1", "displayName": "Security Defaults", "isEnabled": True},
    )
    mcp2, client2 = _register(
        policies,
        get_result={"id": "p1", "displayName": "Security Defaults", "isEnabled": False},
    )

    result1 = json.loads(
        (await mcp1.call_tool("graph_get_security_defaults_policy", {}))[0][0].text
    )
    result2 = json.loads(
        (await mcp2.call_tool("graph_get_security_defaults_policy", {}))[0][0].text
    )

    assert result1["isEnabled"] is True
    assert result2["isEnabled"] is False
    assert client1.calls != [] and client2.calls != []

# --- PRD-21584: graph_create_invitation (Rewst gap-register item 16) --------

_INVITE_BASE_ARGS = {
    "invited_user_email_address": "admin@fabrikam.com",
    "invite_redirect_url": "https://ginko.com.au/",
}

_INVITE_GRAPH_RESPONSE = {
    "id": "a1b2c3d4-0000-1111-2222-333344445555",
    "invitedUser": {"id": "cbb896f9-8306-49d0-b56b-b8e39cd28825"},
    "invitedUserEmailAddress": "admin@fabrikam.com",
    "inviteRedirectUrl": "https://ginko.com.au/",
    "sendInvitationMessage": True,
    "inviteRedeemUrl": "https://login.microsoftonline.com/redeem?rd=...",
    "status": "PendingAcceptance",
}


@pytest.mark.asyncio
async def test_create_invitation_happy_path_required_fields_only():
    """TC1/AC1: required-only call posts the two required fields plus the
    sendInvitationMessage default, and returns the curated fields sourced
    from Graph's response."""
    from graph_mcp.tools import invitations

    mcp, client = _register(invitations, result=_INVITE_GRAPH_RESPONSE)
    result = json.loads(
        (await mcp.call_tool("graph_create_invitation", _INVITE_BASE_ARGS))[0][0].text
    )

    assert client.calls[0][0] == "/invitations"
    body = client.bodies[0]
    assert body["invitedUserEmailAddress"] == "admin@fabrikam.com"
    assert body["inviteRedirectUrl"] == "https://ginko.com.au/"
    assert body["sendInvitationMessage"] is True
    assert result == {
        "invited_user_id": "cbb896f9-8306-49d0-b56b-b8e39cd28825",
        "invited_user_email_address": "admin@fabrikam.com",
        "invite_redeem_url": "https://login.microsoftonline.com/redeem?rd=...",
        "status": "PendingAcceptance",
    }


@pytest.mark.asyncio
async def test_create_invitation_send_invitation_message_false():
    """TC2/AC2: an explicit false must be forwarded, not dropped like an
    omitted optional field would be."""
    from graph_mcp.tools import invitations

    mcp, client = _register(invitations, result=_INVITE_GRAPH_RESPONSE)
    await mcp.call_tool(
        "graph_create_invitation", {**_INVITE_BASE_ARGS, "send_invitation_message": False}
    )

    assert client.bodies[0]["sendInvitationMessage"] is False


@pytest.mark.asyncio
async def test_create_invitation_send_invitation_message_defaults_true():
    """TC3/AC2: omitting send_invitation_message still emails the guest,
    matching Rewst's own flow default."""
    from graph_mcp.tools import invitations

    mcp, client = _register(invitations, result=_INVITE_GRAPH_RESPONSE)
    await mcp.call_tool("graph_create_invitation", _INVITE_BASE_ARGS)

    assert client.bodies[0]["sendInvitationMessage"] is True


@pytest.mark.asyncio
async def test_create_invitation_forwards_display_name():
    """TC4/AC3: invited_user_display_name is forwarded verbatim as
    invitedUserDisplayName."""
    from graph_mcp.tools import invitations

    mcp, client = _register(invitations, result=_INVITE_GRAPH_RESPONSE)
    await mcp.call_tool(
        "graph_create_invitation",
        {**_INVITE_BASE_ARGS, "invited_user_display_name": "Alice Smith"},
    )

    assert client.bodies[0]["invitedUserDisplayName"] == "Alice Smith"


@pytest.mark.asyncio
async def test_create_invitation_builds_invited_user_message_info():
    """TC5/AC4: all three email-customization params combine into one
    invitedUserMessageInfo object, with cc_recipients shaped as Graph's
    emailAddress wrapper."""
    from graph_mcp.tools import invitations

    mcp, client = _register(invitations, result=_INVITE_GRAPH_RESPONSE)
    await mcp.call_tool(
        "graph_create_invitation",
        {
            **_INVITE_BASE_ARGS,
            "message_language": "en-US",
            "customized_message_body": "Welcome to the Ginko IT tenant.",
            "cc_recipients": ["helpdesk@ginko.com.au"],
        },
    )

    info = client.bodies[0]["invitedUserMessageInfo"]
    assert info["messageLanguage"] == "en-US"
    assert info["customizedMessageBody"] == "Welcome to the Ginko IT tenant."
    assert info["ccRecipients"] == [{"emailAddress": {"address": "helpdesk@ginko.com.au"}}]


@pytest.mark.asyncio
async def test_create_invitation_omits_empty_invited_user_message_info():
    """TC6/AC4: with none of the three email-customization params supplied,
    the request body must not carry invitedUserMessageInfo at all -- not
    even as an empty object."""
    from graph_mcp.tools import invitations

    mcp, client = _register(invitations, result=_INVITE_GRAPH_RESPONSE)
    await mcp.call_tool("graph_create_invitation", _INVITE_BASE_ARGS)

    assert "invitedUserMessageInfo" not in client.bodies[0]


@pytest.mark.asyncio
async def test_create_invitation_reports_insufficient_privileges():
    """TC8/AC6: Graph's 403 (token lacks User.Invite.All) must surface as
    this connector's standard unauthorized envelope."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import invitations

    client = _FailingPostClient(403)
    mcp = FastMCP(name="test")
    invitations.register(mcp, lambda: client)

    result = json.loads(
        (await mcp.call_tool("graph_create_invitation", _INVITE_BASE_ARGS))[0][0].text
    )

    assert result["error"]["code"] == "unauthorized"
    assert result["error"]["retryable"] is False


@pytest.mark.asyncio
async def test_create_invitation_reports_invalid_argument():
    """TC9/AC6: Graph's 400 (malformed email/redirect URL) must surface as
    invalid_argument, same mapping every other tool already gets from
    api_client._classify."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import invitations

    client = _FailingPostClient(400)
    mcp = FastMCP(name="test")
    invitations.register(mcp, lambda: client)

    result = json.loads(
        (await mcp.call_tool("graph_create_invitation", _INVITE_BASE_ARGS))[0][0].text
    )

    assert result["error"]["code"] == "invalid_argument"
    assert result["error"]["retryable"] is False


@pytest.mark.asyncio
async def test_create_invitation_returns_plain_object_id_for_chaining():
    """TC10/AC7: the returned invited_user_id must be the exact, unwrapped
    GUID string graph_assign_groups's user_id parameter expects -- no
    prefix, no wrapping, no extra lookup needed to chain the two tools."""
    from graph_mcp.tools import invitations

    guid = "11111111-2222-3333-4444-555555555555"
    mcp, client = _register(
        invitations, result={**_INVITE_GRAPH_RESPONSE, "invitedUser": {"id": guid}}
    )
    result = json.loads(
        (await mcp.call_tool("graph_create_invitation", _INVITE_BASE_ARGS))[0][0].text
    )

    assert result["invited_user_id"] == guid


@pytest.mark.asyncio
async def test_create_invitation_does_not_special_case_existing_guest():
    """TC11/AC8: whatever Graph returns for an already-invited guest (e.g.
    a status other than PendingAcceptance) is passed straight through the
    tool's normal curated-field mapping -- no duplicate-detection branch."""
    from graph_mcp.tools import invitations

    mcp, client = _register(
        invitations,
        result={**_INVITE_GRAPH_RESPONSE, "status": "Accepted"},
    )
    result = json.loads(
        (await mcp.call_tool("graph_create_invitation", _INVITE_BASE_ARGS))[0][0].text
    )

    assert client.calls[0][0] == "/invitations"
    assert result["status"] == "Accepted"
    assert result["invited_user_id"] == "cbb896f9-8306-49d0-b56b-b8e39cd28825"


@pytest.mark.asyncio
async def test_create_invitation_unauthorized_token_hits_backend():
    """TC12/AC9: this connector has no UI gate -- a token lacking
    User.Invite.All only ever gets rejected by the real POST /invitations
    call path itself, surfaced as unauthorized."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import invitations

    client = _FailingPostClient(403)
    mcp = FastMCP(name="test")
    invitations.register(mcp, lambda: client)

    result = json.loads(
        (await mcp.call_tool("graph_create_invitation", _INVITE_BASE_ARGS))[0][0].text
    )

    assert client.calls == [("POST", "/invitations")]
    assert result["error"]["code"] == "unauthorized"


# --- PRD-22034: graph_list_teams / graph_list_channels / graph_get_channel --


class _ForbiddenGetClient:
    """GET always raises a 403 -- stands in for a tenant that has not
    consented to the Graph scope a Teams tool needs.

    PRD-22034 rework (r3, D2): `token` defaults to "" (not a well-formed
    JWT), so the existing AC8 tests below keep asserting missing_scope with
    no edit -- `_granted_scopes("")` returns None, and None must default to
    missing_scope, not "assume granted".
    """

    def __init__(self, token: str = ""):
        self.token = token

    async def get(self, path: str, params=None, extra_headers=None):
        raise GraphError(403, "Authorization_RequestDenied: Insufficient privileges")


def _fake_jwt(**claims) -> str:
    """A synthetic, unsigned 3-part JWT carrying `claims` in its payload --
    enough for _decode_jwt_claims to read (PRD-22034 D2 tests); never meant
    to pass real signature verification."""
    header = base64.urlsafe_b64encode(b'{"alg":"none"}').rstrip(b"=").decode("ascii")
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode("ascii")
    return f"{header}.{payload}.sig"


@pytest.mark.asyncio
async def test_list_teams_paginates_with_skiptoken():
    """TC-TEAMS-001/AC1: graph_list_teams follows the same one-page-per-call
    pagination contract as graph_list_groups -- has_more=true carries the
    $skiptoken extracted from @odata.nextLink."""
    from graph_mcp.tools import teams

    mcp, client = _register(teams)
    client._result = {
        "value": [{"id": "t1", "displayName": "Mainstream SOP"}],
        "@odata.nextLink": "https://graph.microsoft.com/v1.0/teams?$skiptoken=P1",
    }
    first = json.loads((await mcp.call_tool("graph_list_teams", {}))[0][0].text)
    assert first["has_more"] is True
    assert first["next_page_token"] == "P1"

    client._result = {"value": [{"id": "t2", "displayName": "Other Team"}]}
    second = json.loads(
        (await mcp.call_tool("graph_list_teams", {"page_token": "P1"}))[0][0].text
    )
    assert second["has_more"] is False
    assert second["next_page_token"] is None
    assert client.calls[1][1]["$skiptoken"] == "P1"


@pytest.mark.asyncio
async def test_list_teams_last_page_has_no_next_token():
    """TC-TEAMS-002/AC1: a fake final page (no @odata.nextLink) must report
    has_more=false, next_page_token=null -- not an absent key."""
    from graph_mcp.tools import teams

    mcp, client = _register(teams, result={"value": [{"id": "t1"}]})
    result = json.loads((await mcp.call_tool("graph_list_teams", {}))[0][0].text)
    assert result["has_more"] is False
    assert result["next_page_token"] is None


@pytest.mark.asyncio
async def test_get_channel_missing_email_is_explicit_empty_string():
    """TC-TEAMS-008/AC7: a fake Graph payload with no `email` key must come
    back as email="" -- never a missing key, never null, never a tool
    failure (PRD-22034 Done-when 3)."""
    from graph_mcp.tools import teams

    mcp, client = _register(
        teams,
        result={
            "id": "c1",
            "displayName": "General",
            "membershipType": "standard",
            "webUrl": "https://teams.microsoft.com/l/channel/c1",
            "isArchived": False,
        },
    )
    result = json.loads(
        (await mcp.call_tool("graph_get_channel", {"team_id": "t1", "channel_id": "c1"}))[0][
            0
        ].text
    )
    assert result["email"] == ""
    assert "email" in result


@pytest.mark.asyncio
async def test_get_channel_passes_through_a_configured_email_unchanged():
    """TC-TEAMS-006/AC6 (unit half): a fake payload with a configured email
    passes through unchanged, not re-derived or normalized."""
    from graph_mcp.tools import teams

    mcp, client = _register(
        teams,
        result={
            "id": "c1",
            "displayName": "General",
            "membershipType": "standard",
            "webUrl": "https://teams.microsoft.com/l/channel/c1",
            "isArchived": False,
            "email": "general.team@contoso.com",
        },
    )
    result = json.loads(
        (await mcp.call_tool("graph_get_channel", {"team_id": "t1", "channel_id": "c1"}))[0][
            0
        ].text
    )
    assert result["email"] == "general.team@contoso.com"


@pytest.mark.asyncio
async def test_list_teams_names_missing_scope_on_403():
    """TC-TEAMS-009/AC8: a 403 (tenant has not consented) must come back as
    a structured error naming Team.ReadBasic.All, not Graph's generic
    message alone."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import teams

    mcp = FastMCP(name="test")
    teams.register(mcp, lambda: _ForbiddenGetClient())

    result = json.loads((await mcp.call_tool("graph_list_teams", {}))[0][0].text)
    assert result["error"]["code"] == "missing_scope"
    assert result["error"]["retryable"] is False
    assert result["error"]["missing_scope"] == "Team.ReadBasic.All"
    assert "Team.ReadBasic.All" in result["error"]["message"]


@pytest.mark.asyncio
async def test_list_channels_names_missing_scope_on_403():
    """TC-TEAMS-010/AC8: same as graph_list_teams, naming
    Channel.ReadBasic.All for graph_list_channels."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import teams

    mcp = FastMCP(name="test")
    teams.register(mcp, lambda: _ForbiddenGetClient())

    result = json.loads(
        (await mcp.call_tool("graph_list_channels", {"team_id": "t1"}))[0][0].text
    )
    assert result["error"]["code"] == "missing_scope"
    assert result["error"]["retryable"] is False
    assert result["error"]["missing_scope"] == "Channel.ReadBasic.All"
    assert "Channel.ReadBasic.All" in result["error"]["message"]


@pytest.mark.asyncio
async def test_get_channel_names_missing_scope_on_403():
    """TC-TEAMS-011/AC8: same as graph_list_teams, naming
    Channel.ReadBasic.All for graph_get_channel (escalates to
    ChannelSettings.Read.All only if a real tenant shows email needs it,
    see Open Questions)."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import teams

    mcp = FastMCP(name="test")
    teams.register(mcp, lambda: _ForbiddenGetClient())

    result = json.loads(
        (
            await mcp.call_tool("graph_get_channel", {"team_id": "t1", "channel_id": "c1"})
        )[0][0].text
    )
    assert result["error"]["code"] == "missing_scope"
    assert result["error"]["retryable"] is False
    assert result["error"]["missing_scope"] == "Channel.ReadBasic.All"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool,args,scope",
    [
        ("graph_list_teams", {}, "Team.ReadBasic.All"),
        ("graph_list_channels", {"team_id": "t1"}, "Channel.ReadBasic.All"),
        ("graph_get_channel", {"team_id": "t1", "channel_id": "c1"}, "Channel.ReadBasic.All"),
    ],
)
async def test_403_is_access_denied_not_missing_scope_when_scp_already_covers_it(
    tool, args, scope
):
    """TC-TEAMS-017/AC12: a 403 with a delegated token whose `scp` claim
    already carries the scope the failing tool needs must come back as
    Graph's own "unauthorized" envelope, not missing_scope -- consent is
    already granted, so the 403 has another cause (PRD-22034 r3, FIND1)."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import teams

    mcp = FastMCP(name="test")
    token = _fake_jwt(scp=f"{scope} Mail.Read")
    teams.register(mcp, lambda: _ForbiddenGetClient(token=token))

    result = json.loads((await mcp.call_tool(tool, args))[0][0].text)
    assert result["error"]["code"] == "unauthorized"
    assert "missing_scope" not in result["error"]


@pytest.mark.asyncio
async def test_403_is_access_denied_not_missing_scope_when_roles_already_covers_it():
    """TC-TEAMS-018/AC12: same as TC-TEAMS-017, but the token is an
    app-only/client-credentials token carrying the scope in `roles`
    instead of `scp` -- covers the ms-graph-app connector."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import teams

    mcp = FastMCP(name="test")
    token = _fake_jwt(roles=["Team.ReadBasic.All", "Mail.Read"])
    teams.register(mcp, lambda: _ForbiddenGetClient(token=token))

    result = json.loads((await mcp.call_tool("graph_list_teams", {}))[0][0].text)
    assert result["error"]["code"] == "unauthorized"
    assert "missing_scope" not in result["error"]


@pytest.mark.asyncio
async def test_list_channels_sends_prefer_include_unknown_enum_members():
    """TC-TEAMS-020/AC5: graph_list_channels must send
    `Prefer: include-unknown-enum-members` so an evolvable membershipType
    value (e.g. "shared") isn't reported as unknownFutureValue (PRD-22034
    r3, FIND2)."""
    from graph_mcp.tools import teams

    mcp, client = _register(teams, result={"value": []})
    await mcp.call_tool("graph_list_channels", {"team_id": "t1"})
    assert client.headers[-1] == {"Prefer": "include-unknown-enum-members"}


@pytest.mark.asyncio
async def test_get_channel_sends_prefer_include_unknown_enum_members():
    """TC-TEAMS-021/AC6: same as TC-TEAMS-020, for graph_get_channel."""
    from graph_mcp.tools import teams

    mcp, client = _register(
        teams,
        result={
            "id": "c1",
            "displayName": "General",
            "membershipType": "shared",
            "webUrl": "https://teams.microsoft.com/l/channel/c1",
            "isArchived": False,
        },
    )
    await mcp.call_tool("graph_get_channel", {"team_id": "t1", "channel_id": "c1"})
    assert client.headers[-1] == {"Prefer": "include-unknown-enum-members"}


@pytest.mark.asyncio
async def test_list_channels_filters_by_membership_type():
    """AC5 (unit half): membership_type is sent as an OData $filter; the
    real "only that type comes back" behavior is exercised manually on INT
    (TC-TEAMS-006) since this fake client does not emulate Graph's own
    filtering."""
    from graph_mcp.tools import teams

    mcp, client = _register(teams, result={"value": [{"id": "c1", "membershipType": "private"}]})
    await mcp.call_tool("graph_list_channels", {"team_id": "t1", "membership_type": "private"})
    assert client.calls[0][0] == "/teams/t1/channels"
    assert client.calls[0][1]["$filter"] == "membershipType eq 'private'"


@pytest.mark.asyncio
async def test_list_teams_by_user_id_applies_name_prefix_client_side():
    """AC3 (unit half): when user_id and name_prefix are both given, the
    prefix filter is applied client-side on the /joinedTeams page, since
    that endpoint has no server-side display-name filter (Tech design)."""
    from graph_mcp.tools import teams

    mcp, client = _register(
        teams,
        result={
            "value": [
                {"id": "t1", "displayName": "Mainstream SOP"},
                {"id": "t2", "displayName": "Other Team"},
            ]
        },
    )
    result = json.loads(
        (
            await mcp.call_tool(
                "graph_list_teams", {"user_id": "u1", "name_prefix": "Mainstream"}
            )
        )[0][0].text
    )
    assert client.calls[0][0] == "/users/u1/joinedTeams"
    assert [t["id"] for t in result["teams"]] == ["t1"]


@pytest.mark.asyncio
async def test_list_teams_by_user_id_omits_top_and_skiptoken():
    """TC-TEAMS-016/AC3,DW1 (rework round 2, D1): real Graph rejects $top on
    /users/{id}/joinedTeams ("Query option 'Top' is not allowed" -- prod
    tenant 2qmxyw, comment #1600390000061290). The recorded request must
    carry neither $top nor $skiptoken, regardless of page_size/page_token."""
    from graph_mcp.tools import teams

    mcp, client = _register(
        teams, result={"value": [{"id": "t1", "displayName": "Mainstream SOP"}]}
    )
    await mcp.call_tool("graph_list_teams", {"user_id": "u1", "page_size": 1})
    path, params = client.calls[0]
    assert path == "/users/u1/joinedTeams"
    assert "$top" not in params
    assert "$skiptoken" not in params


@pytest.mark.asyncio
async def test_list_teams_by_user_id_paginates_client_side():
    """TC-TEAMS-016/AC3,DW1: Graph does not paginate /users/{id}/joinedTeams
    (it returns the full list in one response, per the prod report this fix
    was written from), so graph_list_teams must apply page_size itself and
    hand back a next_page_token that produces the second half of the list
    on the next call -- one Graph call per tool call either way, same
    has_more/next_page_token shape the /teams branch already has."""
    from graph_mcp.tools import teams

    mcp, client = _register(
        teams,
        result={
            "value": [
                {"id": "t1", "displayName": "Team One"},
                {"id": "t2", "displayName": "Team Two"},
                {"id": "t3", "displayName": "Team Three"},
            ]
        },
    )
    first = json.loads(
        (await mcp.call_tool("graph_list_teams", {"user_id": "u1", "page_size": 2}))[0][0].text
    )
    assert [t["id"] for t in first["teams"]] == ["t1", "t2"]
    assert first["has_more"] is True
    assert first["next_page_token"] == "2"

    second = json.loads(
        (
            await mcp.call_tool(
                "graph_list_teams",
                {"user_id": "u1", "page_size": 2, "page_token": first["next_page_token"]},
            )
        )[0][0].text
    )
    assert [t["id"] for t in second["teams"]] == ["t3"]
    assert second["has_more"] is False
    assert second["next_page_token"] is None
    # Each tool call still makes exactly one Graph request, and neither
    # carries $top/$skiptoken.
    assert len(client.calls) == 2
    for _, params in client.calls:
        assert "$top" not in params
        assert "$skiptoken" not in params


@pytest.mark.asyncio
async def test_list_teams_returns_no_token_without_client():
    """Defensive branch: client_factory() resolving to None (no per-request
    Graph client) must return the connector's standard NO_TOKEN envelope,
    matching every other tool's behavior."""
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import teams

    mcp = FastMCP(name="test")
    teams.register(mcp, lambda: None)

    result = json.loads((await mcp.call_tool("graph_list_teams", {}))[0][0].text)
    assert result["error"]["code"] == "not_configured"


# --- PRD-22035: graph_send_channel_message ----------------------------------


class _ForbiddenPostClient:
    """POST always raises a 403 -- an app-only token, a tenant without
    ChannelMessage.Send consent, or a user who is not in the channel."""

    async def post(self, path: str, body=None, extra_headers=None):
        raise GraphError(403, "Forbidden")


@pytest.mark.asyncio
async def test_send_channel_message_posts_once_and_returns_ids():
    from graph_mcp.tools import teams

    mcp, client = _register(
        teams,
        result={
            "id": "1700000000000",
            "webUrl": "https://teams.microsoft.com/l/message/19:abc/1700000000000",
            "createdDateTime": "2026-11-10T03:00:00Z",
        },
    )
    result = json.loads(
        (
            await mcp.call_tool(
                "graph_send_channel_message",
                {"team_id": "t1", "channel_id": "19:abc", "body": "No engineer free", "subject": "NO_RESOURCE", "importance": "high"},
            )
        )[0][0].text
    )
    assert client.methods == ["POST"]
    assert client.calls[0][0] == "/teams/t1/channels/19:abc/messages"
    assert client.bodies[0] == {
        "body": {"contentType": "text", "content": "No engineer free"},
        "importance": "high",
        "subject": "NO_RESOURCE",
    }
    assert result == {
        "status": "sent",
        "message_id": "1700000000000",
        "webUrl": "https://teams.microsoft.com/l/message/19:abc/1700000000000",
        "sent_at": "2026-11-10T03:00:00Z",
        "team_id": "t1",
        "channel_id": "19:abc",
    }


@pytest.mark.asyncio
async def test_send_channel_message_builds_mentions_and_escapes_text():
    """Mentions force an HTML body; each <at id=n> must match mentions[n],
    and a plain-text body is escaped so ticket text stays text."""
    from graph_mcp.tools import teams

    mcp, client = _register(
        teams,
        result={"id": "m1"},
        get_result={"id": "guid-1", "displayName": "Tim <Ops>"},
    )
    await mcp.call_tool(
        "graph_send_channel_message",
        {
            "team_id": "t1",
            "channel_id": "c1",
            "body": "<script>x</script>\nline2",
            "mention_user_ids": ["tim@contoso.com", "tim@contoso.com"],
        },
    )
    assert client.methods == ["GET", "POST"]
    assert client.calls[0] == ("/users/tim@contoso.com", {"$select": "id,displayName"})
    body = client.bodies[0]
    assert body["body"]["contentType"] == "html"
    assert body["body"]["content"] == (
        '<p><at id="0">Tim &lt;Ops&gt;</at></p>&lt;script&gt;x&lt;/script&gt;<br>line2'
    )
    assert body["mentions"] == [
        {
            "id": 0,
            "mentionText": "Tim <Ops>",
            "mentioned": {"user": {"id": "guid-1", "displayName": "Tim <Ops>", "userIdentityType": "aadUser"}},
        }
    ]


@pytest.mark.asyncio
async def test_send_channel_message_refuses_too_many_mentions_without_calling_graph():
    from graph_mcp.tools import teams

    mcp, client = _register(teams)
    result = json.loads(
        (
            await mcp.call_tool(
                "graph_send_channel_message",
                {"team_id": "t1", "channel_id": "c1", "body": "x", "mention_user_ids": [f"u{i}" for i in range(6)]},
            )
        )[0][0].text
    )
    assert result["error"]["code"] == "invalid_argument"
    assert client.calls == []


@pytest.mark.asyncio
async def test_send_channel_message_refuses_oversized_body_without_truncating():
    from graph_mcp.tools import teams

    mcp, client = _register(teams)
    result = json.loads(
        (
            await mcp.call_tool(
                "graph_send_channel_message",
                {"team_id": "t1", "channel_id": "c1", "body": "a" * 28_001},
            )
        )[0][0].text
    )
    assert result["error"]["code"] == "invalid_argument"
    assert result["error"]["size"] == 28_001
    assert client.calls == []


@pytest.mark.asyncio
async def test_send_channel_message_403_explains_delegated_scope_and_membership():
    from mcp.server.fastmcp import FastMCP

    from graph_mcp.tools import teams

    mcp = FastMCP(name="test")
    teams.register(mcp, lambda: _ForbiddenPostClient())
    result = json.loads(
        (
            await mcp.call_tool(
                "graph_send_channel_message", {"team_id": "t1", "channel_id": "c1", "body": "x"}
            )
        )[0][0].text
    )
    assert result["error"]["code"] == "unauthorized"
    assert result["error"]["required_scope"] == "ChannelMessage.Send"
    assert "app-only" in result["error"]["message"]
    assert "member" in result["error"]["message"]


# --- PRD-22035 Done-when 8: an HTML body is sanitised before it is posted ----


async def _send_html(body: str, **extra):
    from graph_mcp.tools import teams

    mcp, client = _register(
        teams, result={"id": "m1"}, get_result={"id": "guid-1", "displayName": "Tim"}
    )
    args = {"team_id": "t1", "channel_id": "c1", "body": body, "body_content_type": "html", **extra}
    result = json.loads((await mcp.call_tool("graph_send_channel_message", args))[0][0].text)
    return result, client


@pytest.mark.asyncio
async def test_send_channel_message_html_strips_script_and_external_image():
    result, client = await _send_html(
        '<p>Alert</p><script>alert(1)</script><img src="https://example.com/x.png" alt="x">'
    )
    assert client.bodies[0]["body"] == {"contentType": "html", "content": "<p>Alert</p>"}
    assert result["status"] == "sent"
    assert result["removed"] == ["img", "script"]


@pytest.mark.asyncio
async def test_send_channel_message_html_drops_event_handlers_and_javascript_links():
    result, client = await _send_html(
        '<p onclick="steal()">Hi <a href="javascript:alert(1)">bad</a> '
        '<a href="https://contoso.com/t/1" target="_blank" onmouseover="x()">ticket</a></p>'
    )
    assert client.bodies[0]["body"]["content"] == (
        '<p>Hi <a>bad</a> <a href="https://contoso.com/t/1">ticket</a></p>'
    )
    assert result["removed"] == [
        "attribute:href",
        "attribute:onclick",
        "attribute:onmouseover",
        "attribute:target",
    ]


@pytest.mark.asyncio
async def test_send_channel_message_html_keeps_formatting_and_escapes_text():
    result, client = await _send_html(
        "<p><b>Ticket</b> &lt;b&gt;quoted&lt;/b&gt; <i>x</i></p><ul><li>a &amp; b</li></ul><br>"
    )
    assert client.bodies[0]["body"]["content"] == (
        "<p><b>Ticket</b> &lt;b&gt;quoted&lt;/b&gt; <i>x</i></p><ul><li>a &amp; b</li></ul><br>"
    )
    assert "removed" not in result


@pytest.mark.asyncio
async def test_send_channel_message_html_removes_content_of_style_iframe_and_svg():
    result, client = await _send_html(
        "<style>p{}</style><iframe src='https://evil'>fallback</iframe>"
        "<svg><script>x</script></svg>Text"
    )
    assert client.bodies[0]["body"]["content"] == "Text"
    assert result["removed"] == ["iframe", "style", "svg"]


@pytest.mark.asyncio
async def test_send_channel_message_html_body_cannot_forge_mention_tags():
    """<at> tags are built by the tool only; a forged one in the body is
    stripped (its text is kept) so it cannot break the mentions array."""
    result, client = await _send_html(
        '<at id="0">Everyone</at> hi', mention_user_ids=["tim@contoso.com"]
    )
    assert client.bodies[0]["body"]["content"] == '<p><at id="0">Tim</at></p>Everyone hi'
    assert result["removed"] == ["at"]


@pytest.mark.asyncio
async def test_send_channel_message_refuses_body_that_is_empty_after_sanitising():
    result, client = await _send_html(
        '<script>alert(1)</script><img src="https://example.com/x.png">'
    )
    assert result["error"]["code"] == "invalid_argument"
    assert result["error"]["removed"] == ["img", "script"]
    assert client.methods == []


@pytest.mark.asyncio
async def test_send_channel_message_text_body_is_not_sanitised():
    """A plain-text body is shown as text by Teams; it is sent unchanged."""
    from graph_mcp.tools import teams

    mcp, client = _register(teams, result={"id": "m1"})
    await mcp.call_tool(
        "graph_send_channel_message",
        {"team_id": "t1", "channel_id": "c1", "body": "<img src=x> <b>y</b>"},
    )
    assert client.bodies[0]["body"] == {"contentType": "text", "content": "<img src=x> <b>y</b>"}
