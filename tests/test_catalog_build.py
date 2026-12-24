"""Catalog builder and loader tests, run on a small hand-made spec (real operation shapes)
with stub domain/category functions, so they do not depend on catalog/domains.py or categories.py."""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from graph_mcp.catalog import Catalog, build

ERR = {"4XX": {"$ref": "#/components/responses/error"}, "5XX": {"$ref": "#/components/responses/error"}}


def stub_domain(path: str, op_id: str) -> str:
    head = path.split("/")[1].split("(")[0]
    return {"users": "users", "me": "users", "drives": "onedrive", "teams": "teams", "groups": "groups",
            "chats": "teams", "admin": "admin"}.get(head, "other")


def stub_classify(method: str, path: str, op_id: str, summary: str):
    cat = {"GET": "read", "DELETE": "delete"}.get(method, "write")
    secret = "addPassword" in op_id
    return SimpleNamespace(category="read_restricted" if secret else cat, secret=secret,
                           risk="stub risk" if "assignLicense" in op_id else None, lro=False, reason="stub")


def uid(name="user-id", ref=None):
    return {"name": name, "in": "path", "required": True, "schema": {"type": "string"}}


def ok(schema_ref: str | None = None, content_type="application/json"):
    if schema_ref is None:
        return {"204": {"description": "Success"}, **ERR}
    return {"2XX": {"description": "ok", "content": {content_type: {"schema": {"$ref": schema_ref}}}}, **ERR}


def ref(name):
    return {"$ref": f"#/components/schemas/{name}"}


def listq(extra=()):
    base = [{"$ref": "#/components/parameters/top"}, {"$ref": "#/components/parameters/skip"},
            {"$ref": "#/components/parameters/search"}, {"$ref": "#/components/parameters/filter"},
            {"$ref": "#/components/parameters/count"}]
    for n in ("$orderby", "$select", "$expand"):
        base.append({"name": n, "in": "query", "schema": {"type": "array", "items": {"type": "string"}}})
    return base + list(extra)


def getop(op_id, schema, params=(), pageable=False, summary=None, **kw):
    op = {"operationId": op_id, "summary": summary or f"Get {op_id}", "parameters": list(params),
          "responses": ok(schema), **kw}
    if pageable:
        op["x-ms-pageable"] = {"nextLinkName": "@odata.nextLink"}
    return op


def make_spec() -> dict:
    msg = "#/components/schemas/microsoft.graph.message"
    user = "#/components/schemas/microsoft.graph.user"
    paths = {
        "/users/{user-id}": {
            "parameters": [uid()],
            "get": getop("users.user.GetUser", user, [{"name": "$select", "in": "query", "schema": {"type": "string"}}]),
            "patch": {"operationId": "users.user.UpdateUser", "summary": "Update user",
                      "requestBody": {"required": True, "content": {"application/json": {"schema": ref("microsoft.graph.user")}}},
                      "responses": ok()},
        },
        "/me": {"get": getop("me.user.GetUser", user, [{"name": "$select", "in": "query", "schema": {"type": "string"}},
                                                      {"name": "ConsistencyLevel", "in": "header", "schema": {"type": "string"}}])},
        "/users(userPrincipalName='{userPrincipalName}')": {
            "parameters": [{"name": "userPrincipalName", "in": "path", "required": True, "schema": {"type": "string"}}],
            "get": getop("users.user.GetUserByUpn", user, [{"name": "$select", "in": "query", "schema": {"type": "string"}}]),
        },
        "/users/{user-id}/assignLicense": {
            "parameters": [uid()],
            "post": {"operationId": "users.user.assignLicense", "summary": "Invoke action assignLicense",
                     "externalDocs": {"url": "https://learn.microsoft.com/graph/api/user-assignlicense?view=graph-rest-1.0"},
                     "requestBody": {"$ref": "#/components/requestBodies/assignLicenseRequestBody"},
                     "responses": ok(user), "x-ms-docs-operation-type": "action"},
        },
        "/me/assignLicense": {
            "post": {"operationId": "me.assignLicense", "summary": "Invoke action assignLicense",
                     "requestBody": {"$ref": "#/components/requestBodies/assignLicenseRequestBody"},
                     "responses": ok(user), "x-ms-docs-operation-type": "action"},
        },
        "/users/{user-id}/messages": {
            "parameters": [uid()],
            "get": getop("users.ListMessages", "#/components/responses/messageCollection", pageable=True,
                         params=listq([{"name": "includeHiddenMessages", "in": "query", "schema": {"type": "string"}}]),
                         summary="Get messages from users") | {"responses": {"2XX": {"$ref": "#/components/responses/messageCollection"}, **ERR}},
            "post": {"operationId": "users.CreateMessages", "summary": "Create message",
                     "requestBody": {"required": True, "content": {"application/json": {"schema": ref("microsoft.graph.message")}}},
                     "responses": ok(msg)},
        },
        "/me/messages": {
            "get": getop("me.ListMessages", None, pageable=True,
                         params=listq([{"name": "includeHiddenMessages", "in": "query", "schema": {"type": "string"}}]),
                         summary="Get messages from me") | {"responses": {"2XX": {"$ref": "#/components/responses/messageCollection"}, **ERR}},
        },
        # differs from the /users twin (extra query parameter) -> must stay separate
        "/users/{user-id}/messages/{message-id}": {
            "parameters": [uid(), uid("message-id")],
            "get": getop("users.GetMessages", msg, [{"name": "$select", "in": "query", "schema": {"type": "string"}}]),
        },
        "/me/messages/{message-id}": {
            "parameters": [uid("message-id")],
            "get": getop("me.GetMessages", msg, [{"name": "$select", "in": "query", "schema": {"type": "string"}},
                                                 {"name": "includeHiddenMessages", "in": "query", "schema": {"type": "string"}}]),
        },
        "/drives/{drive-id}/items/{driveItem-id}/content": {
            "parameters": [uid("drive-id"), uid("driveItem-id")],
            "get": {"operationId": "drives.GetItemsContent", "summary": "Get content",
                    "parameters": [{"name": "$format", "in": "query", "schema": {"type": "string"}}],
                    "responses": ok("#/components/schemas/stream", "application/octet-stream")},
            "put": {"operationId": "drives.UpdateItemsContent", "summary": "Update content",
                    "requestBody": {"required": True, "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}},
                    "responses": ok("#/components/schemas/microsoft.graph.driveItem")},
            "delete": {"operationId": "drives.DeleteItemsContent", "summary": "Delete content",
                       "parameters": [{"name": "If-Match", "in": "header", "schema": {"type": "string"}}],
                       "responses": ok()},
        },
        "/drives/{drive-id}": {"parameters": [uid("drive-id")], "get": getop("drives.drive.GetDrive", "#/components/schemas/microsoft.graph.driveItem")},
        "/groups/{group-id}/drive": {"parameters": [uid("group-id")], "get": getop("groups.GetDrive", "#/components/schemas/microsoft.graph.driveItem")},
        "/groups/{group-id}/drives/{drive-id}": {
            "parameters": [uid("group-id"), uid("drive-id")],
            "get": getop("groups.GetDrives", "#/components/schemas/microsoft.graph.driveItem")},
        "/users/{user-id}/messages/$count": {"parameters": [uid()], "get": {
            "operationId": "users.messages.GetCount", "summary": "Get the number of the resource",
            "responses": {"2XX": {"content": {"text/plain": {"schema": ref("ODataCountResponse")}}}, **ERR}}},
        "/teams/{team-id}": {"parameters": [uid("team-id")], "get": getop("teams.team.GetTeam", "#/components/schemas/microsoft.graph.team")},
        "/groups/{group-id}/team": {"parameters": [uid("group-id")], "get": getop("groups.GetTeam", "#/components/schemas/microsoft.graph.team")},
        "/users/{user-id}/joinedTeams/{team-id}": {
            "parameters": [uid(), uid("team-id")],
            "get": getop("users.GetJoinedTeams", "#/components/schemas/microsoft.graph.team")},
        # looks alike but is a different resource -> stays
        "/teams/{team-id}/primaryChannel": {"parameters": [uid("team-id")], "get": getop("teams.GetPrimaryChannel", "#/components/schemas/microsoft.graph.channel")},
        "/teams/{team-id}/channels/{channel-id}": {
            "parameters": [uid("team-id"), uid("channel-id")],
            "get": getop("teams.GetChannels", "#/components/schemas/microsoft.graph.channel"),
            "x-ms-docs-grouped-path": ["/teams/{team-id}/primaryChannel"]},
        # recursion with the spec's own grouping
        "/admin/mailboxes/{mailbox-id}/folders/{folder-id}": {
            "parameters": [uid("mailbox-id"), uid("folder-id")],
            "get": getop("admin.GetFolders", "#/components/schemas/microsoft.graph.folder")},
        "/admin/mailboxes/{mailbox-id}/folders/{folder-id}/childFolders/{folder-id1}": {
            "parameters": [uid("mailbox-id"), uid("folder-id"), uid("folder-id1")],
            "get": getop("admin.GetChildFolders", "#/components/schemas/microsoft.graph.folder"),
            "x-ms-docs-grouped-path": ["/admin/mailboxes/{mailbox-id}/folders/{folder-id}"]},
        # excluded / deprecated
        "/$batch": {"post": {"operationId": "batch.Post", "summary": "batch", "responses": ok()}},
        "/subscriptions": {"get": getop("subscriptions.List", None, summary="subs") | {"responses": ok()}},
        "/drives/{drive-id}/items/{driveItem-id}/subscriptions": {
            "parameters": [uid("drive-id"), uid("driveItem-id")],
            "post": {"operationId": "drives.items.CreateSubscriptions", "summary": "webhook", "responses": ok()}},
        "/sites/{site-id}/lists/{list-id}/subscriptions/{subscription-id}/reauthorize": {
            "parameters": [uid("site-id"), uid("list-id"), uid("subscription-id")],
            "post": {"operationId": "sites.lists.subscriptions.reauthorize", "summary": "webhook", "responses": ok()}},
        "/directory/subscriptions": {"get": getop("directory.ListSubscriptions", None, summary="commerce") | {"responses": ok()}},
        "/users/{user-id}/oldThing": {"parameters": [uid()],
                                       "get": getop("users.GetOldThing", user, deprecated=True),
                                       "delete": {"operationId": "users.DeleteOldThing", "summary": "x", "responses": ok()}},
        "/applications/{application-id}/addPassword": {
            "parameters": [uid("application-id")],
            "post": {"operationId": "applications.application.addPassword", "summary": "Invoke action addPassword",
                     "requestBody": {"required": True, "content": {"application/json": {"schema": {
                         "type": "object", "properties": {"passwordCredential": ref("microsoft.graph.passwordCredential")}}}}},
                     "responses": ok("#/components/schemas/microsoft.graph.passwordCredential")}},
    }
    comp = {
        "parameters": {
            "top": {"name": "$top", "in": "query", "schema": {"type": "integer", "minimum": 0}},
            "skip": {"name": "$skip", "in": "query", "schema": {"type": "integer"}},
            "search": {"name": "$search", "in": "query", "schema": {"type": "string"}},
            "filter": {"name": "$filter", "in": "query", "schema": {"type": "string"}},
            "count": {"name": "$count", "in": "query", "schema": {"type": "boolean"}},
        },
        "responses": {
            "error": {"description": "error"},
            "messageCollection": {"description": "ok", "content": {"application/json": {"schema": {
                "type": "object", "properties": {"value": {"type": "array", "items": ref("microsoft.graph.message")}}}}}},
        },
        "requestBodies": {"assignLicenseRequestBody": {"required": True, "content": {"application/json": {"schema": {
            "type": "object", "properties": {
                "addLicenses": {"type": "array", "items": ref("microsoft.graph.assignedLicense")},
                "removeLicenses": {"type": "array", "items": {"type": "string", "format": "uuid"}}}}}}}},
        "schemas": {
            "ODataCountResponse": {"type": "number", "format": "int64"},
            "stream": {"type": "string", "format": "binary"},
            "microsoft.graph.entity": {"title": "entity", "required": ["@odata.type"], "type": "object",
                                       "properties": {"id": {"type": "string"}, "@odata.type": {"type": "string"}}},
            "microsoft.graph.assignedLicense": {"type": "object", "properties": {
                "skuId": {"type": "string", "format": "uuid"}, "disabledPlans": {"type": "array", "items": {"type": "string"}}}},
            "microsoft.graph.passwordCredential": {"type": "object", "properties": {"displayName": {"type": "string", "nullable": True}}},
            "microsoft.graph.importance": {"type": "string", "enum": ["low", "normal", "high"]},
            "microsoft.graph.itemBody": {"type": "object", "properties": {"content": {"type": "string"}, "contentType": {"type": "string"}}},
            "microsoft.graph.user": {"allOf": [ref("microsoft.graph.entity"), {
                "type": "object", "required": ["@odata.type", "displayName"], "properties": {
                    "displayName": {"type": "string"}, "accountEnabled": {"type": "boolean", "nullable": True},
                    "assignedLicenses": {"type": "array", "items": ref("microsoft.graph.assignedLicense")},
                    "messages": {"type": "array", "items": ref("microsoft.graph.message"), "x-ms-navigationProperty": True}}}]},
            "microsoft.graph.message": {"allOf": [ref("microsoft.graph.entity"), {
                "type": "object", "properties": {
                    "subject": {"type": "string", "nullable": True},
                    "importance": {"anyOf": [ref("microsoft.graph.importance"), {"type": "object", "nullable": True}]},
                    "body": {"anyOf": [ref("microsoft.graph.itemBody"), {"type": "object", "nullable": True}]}}}]},
            "microsoft.graph.driveItem": {"allOf": [ref("microsoft.graph.entity"), {"type": "object", "properties": {"name": {"type": "string"}}}]},
            "microsoft.graph.team": {"allOf": [ref("microsoft.graph.entity"), {"type": "object", "properties": {"displayName": {"type": "string"}}}]},
            "microsoft.graph.channel": {"allOf": [ref("microsoft.graph.entity"), {"type": "object", "properties": {"displayName": {"type": "string"}}}]},
            "microsoft.graph.folder": {"allOf": [ref("microsoft.graph.entity"), {"type": "object", "properties": {"displayName": {"type": "string"}}}]},
            "microsoft.graph.specialUser": {"allOf": [ref("microsoft.graph.user"), {"type": "object", "properties": {"badge": {"type": "string"}}}]},
        },
    }
    return {"openapi": "3.0.4", "paths": paths, "components": comp}


@pytest.fixture(scope="module")
def built():
    records, schemas, folds, alias_map, stats = build.build_records(make_spec(), stub_domain, stub_classify)
    return SimpleNamespace(recs={r["id"]: r for r in records}, schemas=schemas, folds=folds,
                           aliases=alias_map, stats=stats)


# ---------------------------------------------------------------- exclusions

def test_deprecated_batch_and_subscriptions_dropped(built):
    assert "users.user.GetOldThing" not in built.recs  # deprecated
    assert "users.user.GetOldThing" not in built.aliases
    assert "users.DeleteOldThing" in built.recs  # sibling of a deprecated op stays
    assert not any(r["p"] in ("/$batch", "/subscriptions") for r in built.recs.values())
    assert built.stats["deprecated"] == 1 and built.stats["excluded"] == 4


def test_nested_webhook_subscriptions_dropped_but_commerce_subscriptions_stay(built):
    assert "drives.items.CreateSubscriptions" not in built.recs
    assert "sites.lists.subscriptions.reauthorize" not in built.recs
    assert "directory.ListSubscriptions" in built.recs
    assert build.excluded("/shares/{id}/list/subscriptions/{subscription-id}")
    assert build.excluded("/drives/{drive-id}/list/subscriptions/getVapidPublicKey()")
    assert not build.excluded("/directory/subscriptions/{companySubscription-id}")
    assert not build.excluded("/subscribedSkus")


# ---------------------------------------------------------------- fold rules

def test_me_folds_into_users_and_keeps_alt(built):
    assert "me.assignLicense" not in built.recs
    assert built.recs["users.user.assignLicense"]["alt"] == ["/me/assignLicense"]
    assert built.aliases["me.assignLicense"] == "users.user.assignLicense"
    # header-only difference (ConsistencyLevel) does not block the fold, and marks the primary
    assert built.recs["users.user.GetUser"]["alt"] == ["/me", "/users(userPrincipalName='{userPrincipalName}')"]
    assert built.recs["users.user.GetUser"]["ev"] == 1


def test_me_folds_when_only_optional_extra_query_param_differs(built):
    # /me/messages/{id} has an extra optional includeHiddenMessages parameter: folded, param carried over
    assert "me.GetMessages" not in built.recs
    r = built.recs["users.GetMessages"]
    assert r["alt"] == ["/me/messages/{message-id}"]
    assert r["xq"] == [{"n": "includeHiddenMessages", "t": "string", "r": False}]
    assert built.aliases["me.GetMessages"] == "users.GetMessages"
    assert built.recs["users.ListMessages"]["xq"] == [{"n": "includeHiddenMessages", "t": "string", "r": False}]


def test_me_not_folded_when_query_option_differs():
    me_get = {"parameters": [], "get": {"operationId": "me.X", "summary": "x", "parameters": [
        {"name": "$select", "in": "query", "schema": {"type": "string"}}], "responses": ok()}}
    users_get = {"parameters": [uid()], "get": {"operationId": "users.X", "summary": "x", "responses": ok()}}
    spec = {"paths": {"/me/x": me_get, "/users/{user-id}/x": users_get}, "components": {}}
    recs = build.build_records(spec, stub_domain, stub_classify)[0]
    assert {r["id"] for r in recs} == {"me.X", "users.X"}


def test_alt_key_folds_into_key_path(built):
    assert "users.user.GetUserByUpn" not in built.recs
    assert "/users(userPrincipalName='{userPrincipalName}')" in built.recs["users.user.GetUser"]["alt"]


def test_group_team_and_joined_team_fold_into_teams(built):
    assert built.recs["teams.team.GetTeam"]["alt"] == ["/groups/{group-id}/team", "/users/{user-id}/joinedTeams/{team-id}"]
    assert "groups.GetTeam" not in built.recs and "users.GetJoinedTeams" not in built.recs


def test_group_drive_item_folds_but_bare_drive_resolver_stays(built):
    assert "groups.GetDrives" not in built.recs
    assert built.recs["drives.drive.GetDrive"]["alt"] == ["/groups/{group-id}/drives/{drive-id}"]
    assert built.recs["groups.GetDrive"]["alt"] == []  # only way to learn a drive id


def test_lookalike_resources_not_folded(built):
    # primaryChannel vs channels/{id}: spec lists them as grouped, but they are different resources
    assert "teams.GetChannels" in built.recs and "teams.GetPrimaryChannel" in built.recs
    assert built.recs["teams.GetPrimaryChannel"]["alt"] == []


def test_recursive_child_path_folds_via_grouped_path(built):
    assert "admin.GetChildFolders" not in built.recs
    assert built.recs["admin.GetFolders"]["alt"] == ["/admin/mailboxes/{mailbox-id}/folders/{folder-id}/childFolders/{folder-id1}"]


def test_fold_counts(built):
    assert built.stats["folded"] == len(built.folds) == 9
    assert built.stats["catalog"] == len(built.recs)
    rules = {(f["path"], tuple(f["rules"])) for f in built.folds}
    assert ("/me/assignLicense", ("me",)) in rules
    assert ("/groups/{group-id}/drives/{drive-id}", ("drive",)) in rules


def test_chain_folds_record_every_rule():
    spec = make_spec()
    spec["paths"]["/me/joinedTeams/{team-id}"] = {
        "parameters": [uid("team-id")], "get": getop("me.GetJoinedTeams", "#/components/schemas/microsoft.graph.team")}
    _, _, folds, _, _ = build.build_records(spec, stub_domain, stub_classify)
    chain = [f for f in folds if f["path"] == "/me/joinedTeams/{team-id}"][0]
    assert chain["primary"] == "/teams/{team-id}" and chain["rules"] == ["me", "team"]


# ---------------------------------------------------------------- parameter extraction

def test_params_assign_license(built):
    r = built.recs["users.user.assignLicense"]
    assert r["m"] == "POST" and r["p"] == "/users/{user-id}/assignLicense"
    assert r["pp"] == ["user-id"] and r["qo"] == [] and r["xq"] == []
    assert r["req"] == "json" and r["body_req"] is True and r["resp"] == "json"
    assert r["doc"].endswith("user-assignlicense?view=graph-rest-1.0")
    assert r["cat"] == "write" and r["risk"] == "stub risk" and r["dom"] == "users"
    body = built.schemas[r["body"]]  # inline action body, stored once under a content key
    assert body["p"]["addLicenses"] == {"t": "array", "i": "object", "io": ["skuId", "disabledPlans"],
                                         "ir": "microsoft.graph.assignedLicense"}
    assert body["p"]["removeLicenses"] == {"t": "array", "i": "string"}


def test_params_list_messages_refs_and_extra_query(built):
    r = built.recs["users.ListMessages"]
    assert r["qo"] == ["select", "filter", "expand", "orderby", "search", "top", "skip", "count"]
    assert r["xq"] == [{"n": "includeHiddenMessages", "t": "string", "r": False}]
    assert r["pp"] == ["user-id"] and r["page"] is True and r["resp"] == "json" and r["req"] is None
    assert r["alt"] == ["/me/messages"]


def test_params_drive_content_put_binary(built):
    put = built.recs["drives.UpdateItemsContent"]
    assert put["req"] == "binary" and put["body"] is None and put["body_req"] is True
    assert put["pp"] == ["drive-id", "driveItem-id"] and put["resp"] == "json"
    get = built.recs["drives.GetItemsContent"]
    assert get["resp"] == "binary" and get["xq"] == [{"n": "$format", "t": "string", "r": False}] and get["qo"] == []
    delete = built.recs["drives.DeleteItemsContent"]
    assert delete["resp"] == "none" and delete["xq"] == []  # If-Match header is not a query param


def test_count_response_kind(built):
    assert built.recs["users.messages.GetCount"]["resp"] == "count"


def test_secret_flag_comes_from_classifier(built):
    r = built.recs["applications.application.addPassword"]
    assert r["secret"] == 1 and r["cat"] == "read_restricted" and r["m"] == "POST"


# ---------------------------------------------------------------- body schemas

def test_body_schema_merges_allof_resolves_chains_and_drops_odata_type(built):
    s = built.schemas["microsoft.graph.user"]
    assert s["req"] == ["displayName"]  # @odata.type never required
    assert list(s["p"]) == ["id", "displayName", "accountEnabled", "assignedLicenses", "messages"]
    assert s["d"] == ["microsoft.graph.specialUser"]
    assert "microsoft.graph.specialUser" in built.schemas  # derived types stored for @odata.type bodies
    assert built.schemas["microsoft.graph.specialUser"]["p"]["badge"] == {"t": "string"}
    m = built.schemas["microsoft.graph.message"]
    assert m["p"]["importance"] == {"t": "string", "e": ["low", "normal", "high"]}
    assert m["p"]["body"]["o"] == ["content", "contentType"] and m["p"]["body"]["r"] == "microsoft.graph.itemBody"


def test_body_schema_stored_once(built):
    keys = [r["body"] for r in built.recs.values() if r["body"]]
    assert keys.count("microsoft.graph.user") == 1 and "microsoft.graph.message" in keys
    assert len(built.schemas) == len(set(built.schemas))


# ---------------------------------------------------------------- lazy default imports

def test_domain_and_category_modules_imported_lazily(monkeypatch):
    dom = ModuleType("graph_mcp.catalog.domains")
    dom.domain_of = lambda p, o: "stubdom"
    cat = ModuleType("graph_mcp.catalog.categories")
    cat.classify = lambda m, p, o, s: SimpleNamespace(category="read", secret=False, risk=None, lro=True, reason="")
    monkeypatch.setitem(sys.modules, "graph_mcp.catalog.domains", dom)
    monkeypatch.setitem(sys.modules, "graph_mcp.catalog.categories", cat)
    records, *_ = build.build_records(make_spec())
    assert {r["dom"] for r in records} == {"stubdom"} and all(r["lro"] for r in records)


# ---------------------------------------------------------------- output files, loader, search

@pytest.fixture(scope="module")
def data_dir(tmp_path_factory):
    out = tmp_path_factory.mktemp("catalog")
    docs = out / "dup.md"
    stats = build.build(make_spec(), out, docs, stub_domain, stub_classify)
    return SimpleNamespace(path=out, docs=docs, stats=stats)


def test_files_written_and_small(data_dir):
    names = {p.name for p in data_dir.path.glob("*.json.gz")}
    assert {"index.json.gz", "schemas.json.gz", "search.json.gz", "aliases.json.gz",
            "ops-users.json.gz", "ops-onedrive.json.gz", "ops-teams.json.gz"} <= names
    assert data_dir.stats["bytes"] < 100_000
    recs = json.loads(gzip.open(data_dir.path / "ops-onedrive.json.gz").read())
    assert {r["dom"] for r in recs} == {"onedrive"}


def test_build_is_deterministic(data_dir, tmp_path):
    build.build(make_spec(), tmp_path, None, stub_domain, stub_classify)
    for p in data_dir.path.glob("*.json.gz"):
        assert (tmp_path / p.name).read_bytes() == p.read_bytes()


def test_duplicate_paths_doc(data_dir):
    text = data_dir.docs.read_text()
    assert "| folded path | primary path | rules | ops |" in text
    assert "| `/me/assignLicense` | `/users/{user-id}/assignLicense` | me | 1 |" in text
    assert "| `/groups/{group-id}/team` | `/teams/{team-id}` | team | 1 |" in text
    assert "| recursive |" in text and "Deprecated (dropped): 1" in text
    assert "includeHiddenMessages" in text and "webhook subscriptions" in text


def test_loader_is_lazy_per_domain(data_dir):
    cat = Catalog(data_dir.path)
    assert cat.count == data_dir.stats["catalog"] and len(cat.ops) == cat.count
    assert cat._by_dom == {} and cat._schemas is None and cat._raw is None
    op = cat.ops["users.user.assignLicense"]
    assert list(cat._by_dom) == ["users"]
    assert op.tool == "graph_users_write" and op.method == "POST" and op.path_params == ("user-id",)
    assert op.alt == ("/me/assignLicense",) and op.risk == "stub risk" and not op.secret
    assert "drives.drive.GetDrive" in cat.ops and "me.assignLicense" not in cat.ops
    assert cat.get("nope") is None
    with pytest.raises(KeyError):
        cat.ops["nope"]


def test_loader_api(data_dir):
    cat = Catalog(data_dir.path)
    doms = cat.domains()
    assert doms["users"]["write"] >= 1 and sum(sum(c.values()) for c in doms.values()) == cat.count
    assert all(o.domain == "onedrive" for o in cat.by_domain("onedrive"))
    assert cat.by_domain("nope") == []
    put = cat.ops["drives.UpdateItemsContent"]
    assert put.request_kind == "binary" and put.body_required and put.body_schema is None
    lst = cat.ops["users.ListMessages"]
    assert lst.pageable and lst.extra_query[0].name == "includeHiddenMessages" and lst.extra_query[0]["t"] == "string"
    assert cat.schema(cat.ops["users.CreateMessages"].body_schema)["p"]["subject"] == {"t": "string"}
    assert cat.schema("missing") == {}
    assert cat.alias_of("me.assignLicense") == "users.user.assignLicense" and cat.alias_of("x") is None
    assert cat.ops["applications.application.addPassword"].secret is True
    assert cat.ops["users.user.GetUser"].eventual is True


def test_search_ranking_and_filters(data_dir):
    cat = Catalog(data_dir.path)
    ids = lambda q, **kw: [o.id for o in cat.search(q, **kw)]  # noqa: E731
    assert ids("assign license")[0] == "users.user.assignLicense"
    assert ids("assignLicense")[0] == "users.user.assignLicense"  # camelCase split
    got = ids("messages")
    assert got.index("users.ListMessages") < got.index("users.CreateMessages") < got.index("users.GetMessages")
    assert ids("message", domain="users")[0] == ids("messages", domain="users")[0]  # plural folding
    assert "users.ListMessages" in ids("me messages")[:3]  # folded /me alt path words count
    assert ids("password", category="read_restricted") == ["applications.application.addPassword"]
    assert ids("password", category="write") == []
    assert set(ids("content", method="put")) == {"drives.UpdateItemsContent"}
    assert ids("content", domain="users") == []
    assert ids("zzz nothing") == []
    assert ids("list nothing at all") == []  # needs at least half of the words
    assert len(cat.search("user", limit=3)) == 3 and cat.search("user", limit=0) == []
    # helper paths ($count) rank below real ops unless asked for
    assert ids("messages")[-1] == "users.messages.GetCount"
    assert ids("messages count")[0] == "users.messages.GetCount"


def test_search_is_deterministic_and_empty_query_lists_in_order(data_dir):
    cat = Catalog(data_dir.path)
    a = [o.id for o in cat.search("user")]
    assert a == [o.id for o in Catalog(data_dir.path).search("user")]
    first = [o.id for o in cat.search("", limit=2)]
    assert first == [o.id for o in Catalog(data_dir.path).search("", limit=2)] and len(first) == 2
    assert len(cat.search("", domain="teams", limit=50)) == len(cat.by_domain("teams"))


def test_get_default_catalog_cached(monkeypatch, data_dir):
    import graph_mcp.catalog as c

    monkeypatch.setattr(c, "DATA_DIR", data_dir.path)
    c.reset()
    try:
        assert c.get() is c.get()
        assert c.get().count == data_dir.stats["catalog"]
        assert c.get(data_dir.path) is not c.get()
    finally:
        c.reset()


# ---------------------------------------------------------------- optional: real spec

REAL = Path("/work/in/allspecs/ms-graph-v1.0/openapi.yaml")


@pytest.mark.skipif(not REAL.exists() or not __import__("os").environ.get("GRAPH_REAL_SPEC"),
                    reason="set GRAPH_REAL_SPEC=1 to run against the real spec (slow)")
def test_real_spec_counts(tmp_path):  # pragma: no cover
    stats = build.build(build.load_spec(REAL), tmp_path, None, stub_domain, stub_classify)
    assert stats["total"] == 18243 and stats["catalog"] < stats["live"] and stats["bytes"] < 15_000_000
