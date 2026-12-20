import contextvars
from collections.abc import Callable

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from .api_client import GraphClient
from .config import Settings

# Per-request token isolation via contextvars.
# GatewayTokenMiddleware sets this before the MCP handler runs.
# Python asyncio copies context per task, so concurrent SSE connections are isolated.
_gateway_token_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "graph_gateway_token", default=None
)


def get_client_from_context(settings: Settings) -> GraphClient | None:
    """Resolve the active GraphClient for the current request context."""
    token = _gateway_token_var.get()
    if not token:
        return None
    return GraphClient(token, settings.graph_base_url)


class GatewayTokenMiddleware:
    """ASGI middleware.

    Reads X-Ms-Graph-Token from request headers and stores it in the contextvar.
    Returns 401 if the header is missing on /mcp requests.
    """

    def __init__(self, app: ASGIApp, settings: Settings):
        self.app = app
        self.settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if not path.startswith("/mcp"):
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        token = request.headers.get("x-ms-graph-token")
        if not token:
            response = JSONResponse(
                {
                    "error": "Missing credentials",
                    "message": "This server requires the X-Ms-Graph-Token header containing a valid Azure access token",
                    "required_headers": ["X-Ms-Graph-Token"],
                },
                status_code=401,
            )
            await response(scope, receive, send)
            return

        ctx_token = _gateway_token_var.set(token)
        try:
            await self.app(scope, receive, send)
        finally:
            _gateway_token_var.reset(ctx_token)


def create_mcp_server(settings: Settings) -> FastMCP:
    """Build the FastMCP server instance and register all Graph tools."""
    # DNS-rebinding protection is a browser-oriented safeguard that rejects
    # non-localhost Host headers with 421. Disable it so the server works
    # correctly behind a reverse proxy or docker network.
    mcp = FastMCP(
        name="graph-mcp",
        instructions=(
            "Microsoft Graph is the API for Entra ID and "
            "Microsoft 365 data. It exposes 10 tool domains modeling "
            "the identity lifecycle: users (search the directory, "
            "create/read/update accounts, "
            "reset passwords, list MFA methods, assign managers, revoke sessions), "
            "groups (search/list groups, manage a user's memberships and owned "
            "groups), licenses (check tenant SKU stock and assign/remove SKUs on a "
            "user — usage_location must be set first), domains, conditional "
            "access policies, and teams (find a team and its channels, post to a channel), "
            "mail (triage and send mail as the signed-in user), "
            "sites (read/write SharePoint document libraries), "
            "devices (list/remove a user's Intune-enrolled "
            "devices), calendar (list events, "
            "check free/busy, create and cancel events). "
            "Typical onboarding: graph_list_domains -> graph_check_user_exists "
            "-> graph_create_user -> "
            "graph_assign_groups -> graph_check_license_stock -> "
            "graph_assign_license -> graph_send_mail. Typical offboarding: "
            "graph_update_user(disable) -> graph_revoke_sessions -> "
            "graph_list_owned_groups -> graph_list_managed_devices -> "
            "graph_remove_managed_device -> graph_assign_license(remove) -> "
            "graph_remove_group_member -> graph_transfer_onedrive -> "
            "graph_start_cloud_sync. "
            "Typical scheduling: "
            "graph_get_user_availability -> graph_create_calendar_event. "
            "Typical team discovery: graph_list_teams -> graph_list_channels -> "
            "graph_get_channel -> graph_send_channel_message. All tools "
            "act on the caller's own tenant via a per-request token; no "
            "cross-tenant access."
        ),
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        stateless_http=True,
        json_response=True,
    )

    client_factory: Callable[[], GraphClient | None] = lambda: get_client_from_context(settings)

    from .tools import (
        applications,
        calendar,
        conditional_access,
        devices,
        domains,
        gdap_roles,
        groups,
        invitations,
        licenses,
        mail,
        offboarding,
        policies,
        service_principals,
        sites,
        teams,
        users,
    )

    users.register(mcp, client_factory)
    groups.register(mcp, client_factory)
    licenses.register(mcp, client_factory)
    mail.register(mcp, client_factory)
    sites.register(mcp, client_factory)
    devices.register(mcp, client_factory)
    domains.register(mcp, client_factory)
    applications.register(mcp, client_factory)
    calendar.register(mcp, client_factory)
    offboarding.register(mcp, client_factory)
    gdap_roles.register(mcp, client_factory)
    invitations.register(mcp, client_factory)
    conditional_access.register(mcp, client_factory)
    policies.register(mcp, client_factory)
    service_principals.register(mcp, client_factory)
    teams.register(mcp, client_factory)

    from .tools import directory
    directory.register(mcp, client_factory)
    for tool in mcp._tool_manager.list_tools():
        category = tool.fn.__module__.rsplit(".", 1)[-1]
        tool.meta = {"category": category, "tags": ["graph", category], **(tool.meta or {})}
        if tool.annotations.readOnlyHint is True:
            tool.annotations.destructiveHint = False
    return mcp
