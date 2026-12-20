"""Reviewed v1.0 collections. Neither URL nor projection comes from callers."""
from collections.abc import Callable
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from .._json import InvalidPageToken, decode_cursor, encode_cursor, paged_json
from ..api_client import GraphClient, GraphError
from ._common import NO_TOKEN, skiptoken

COLLECTIONS = {
    "graph_list_devices": ("/devices", "Entra registered devices"),
    "graph_list_organizations": ("/organization", "tenant organization details"),
    "graph_list_directory_roles": ("/directoryRoles", "activated directory roles"),
    "graph_list_directory_role_templates": ("/directoryRoleTemplates", "directory role templates"),
    "graph_list_service_principals": ("/servicePrincipals", "enterprise applications and service principals"),
    "graph_list_organization_contacts": ("/contacts", "organization contacts, excluding personal contacts"),
    "graph_list_administrative_units": ("/directory/administrativeUnits", "administrative units"),
}


def register(mcp: FastMCP, client_factory: Callable[[], GraphClient | None]) -> None:
    def add(name: str, path: str, label: str) -> None:
        @mcp.tool(
            name=name,
            description=f"List {label} (IDs and names).\nPass next_page_token as page_token for more.",
            annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True),
        )
        async def read_collection(
            page_token: Annotated[str | None, Field(max_length=8192)] = None,
        ) -> str:
            client = client_factory()
            if client is None:
                return NO_TOKEN
            try:
                source, offset, size = decode_cursor(page_token, 100)
                params = {"$select": "id,displayName"}
                if source:
                    params["$skiptoken"] = source
                data = await client.get(path, params=params)
            except (GraphError, InvalidPageToken) as exc:
                return exc.to_envelope()
            return paged_json(
                "items", data["value"], offset=offset,
                next_token=skiptoken(data.get("@odata.nextLink")),
                cursor_for=lambda pos: encode_cursor(source, pos, size),
            )

    for name, (path, label) in COLLECTIONS.items():
        add(name, path, label)
