"""Catalog tools: search / describe / read-next plus one tool per (domain, category).

Every tool here is shipped switched off (explicit.py): hidden and refused unless the request
carries the explicit-tools header. They take operation ids from the Graph v1.0 catalog and typed
parameters; there is no arbitrary path or URL. One logic is shared by all 110 domain tools.
"""

from __future__ import annotations

import base64
import json
import re
from collections import Counter
from collections.abc import Callable
from typing import Annotated, Any
from urllib.parse import parse_qsl, urlsplit

import httpx
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from .. import explicit
from .._json import _compact, error_envelope
from ..catalog import Op, executor, paging, withheld
from ..catalog import get as get_catalog
from ..catalog.domains import DOMAINS
from ..config import Settings

try:
    from ..catalog import query as query_mod
except ImportError:  # pragma: no cover - the validator ships with the catalog
    query_mod = None  # type: ignore[assignment]

try:
    from ..catalog.categories import recoverable_note as _recoverable_note
except ImportError:  # pragma: no cover - helper added by the catalog builder
    _recoverable_note = None

GENERIC_RECOVERY = "Not recoverable unless the service keeps a recycle bin (drive items go to the recycle bin)."
NOT_LIVE = "[not yet tested with a live account]"
SECRET_FIRST = "Returns a password / secret in plain text."
DEFAULT_MAX_ITEMS = 100
MAX_ITEMS_LIMIT = 999
NO_TOKEN = error_envelope("not_configured", "No Graph access token. Send the X-Ms-Graph-Token header.", False)

# Test hook: an httpx transport used by every Sender built here.
_TRANSPORT: httpx.AsyncBaseTransport | None = None

TOOL_NAMES: set[str] = set()

_CATEGORY_TEXT = {
    "read": "reads directory, configuration and operational data",
    "read_restricted": "reads personal or security content (mail, files, chats, sign-in and audit logs, "
    "authentication methods, security alerts, user reports) or returns plain-text secrets",
    "write": "creates or changes data (POST, PATCH, PUT, actions)",
    "delete": "deletes data",
}

# Properties a secret-returning operation may release, by the last segment of its id.
_RELEASE: dict[str, frozenset[str]] = {
    "addPassword": frozenset({"secretText"}),
    "addTokenSigningCertificate": frozenset({"key", "password", "secretText"}),
    "resetPassword": frozenset({"newPassword"}),
    "CreateTemporaryAccessPassMethods": frozenset({"temporaryAccessPass"}),
    "createUploadSession": frozenset({"uploadUrl"}),
    "GetDeviceLocalCredentials": frozenset({"credentials", "passwordBase64"}),
    "generateDownloadUri": frozenset({"downloadUri"}),
    "getOmaSettingPlainTextValue": frozenset({"value"}),
    "createDownloadUrl": frozenset({"value"}),
    "recoverPasscode": frozenset({"value"}),
    "createLink": frozenset({"link", "webUrl"}),
    "preview": frozenset({"getUrl", "postUrl"}),
    "ListManifests": frozenset({"sasToken"}),
    "GetManifests": frozenset({"sasToken"}),
    "GetRecoveryKeys": frozenset({"key"}),
    "getDeploymentAccessKey": frozenset({"value"}),
    "getDeploymentPackageUri": frozenset({"value"}),
    "regenerateDeploymentAccessKey": frozenset({"value", "accessKey"}),
}
_RELEASE_DEFAULT = frozenset({"value", "secretText", "key", "password", "link", "webUrl", "uploadUrl", "previewUrl"})


def release_for(op: Op) -> frozenset[str]:
    """Properties kept in the result of a secret operation (nothing else is released)."""
    return _RELEASE.get(op.id.rsplit(".", 1)[-1], _RELEASE_DEFAULT)


# ---------------------------------------------------------------- helpers

def _err(code: str, message: str, retryable: bool = False) -> str:
    return error_envelope(code, message, retryable)


def _token() -> str | None:
    from ..server import _gateway_token_var

    return _gateway_token_var.get()


def _sender(token: str, settings: Settings) -> executor.Sender:
    return executor.Sender(token, settings.graph_base_url, transport=_TRANSPORT)


def _short(text: Any, n: int = 80) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", " ", str(text))[:n]


def _recoverable(op: Op) -> str:
    """Recoverability line of a delete; the op's own risk text is authoritative and shown separately."""
    if op.method != "DELETE" or op.risk:
        return ""
    if _recoverable_note is not None:
        try:
            note = _recoverable_note(op.method, op.path)
        except Exception:  # pragma: no cover - defensive
            note = None
        if note:
            return str(note)
    return GENERIC_RECOVERY


def _schema_lines(cat, op: Op) -> list[str]:
    sch = cat.schema(op.body_schema) if op.body_schema else {}
    props = sch.get("p") or {}
    if not props:
        return []
    req = set(sch.get("req") or [])
    lines = []
    for name, spec in props.items():
        if withheld.is_withheld(name) and not op.secret and op.method == "GET":
            continue
        t = spec.get("t") or spec.get("r") or "object"
        if t == "array":
            t = f"array of {spec.get('i') or spec.get('ir') or 'object'}"
        if spec.get("e"):
            t += " one of " + "|".join(map(str, spec["e"][:12]))
        flag = " (required)" if name in req else ""
        ro = " (read only)" if spec.get("ro") else ""
        lines.append(f"  {name}: {t}{flag}{ro}")
    return lines


def describe_text(op: Op) -> str:
    cat = get_catalog()
    out = []
    if op.secret:
        rest = (op.risk or "").replace(SECRET_FIRST[:-1] + ":", "").strip()
        out.append(SECRET_FIRST + (" " + rest[:1].upper() + rest[1:] if rest else ""))
    out.append(f"{op.id}: {op.summary}")
    out.append(f"{op.method} {op.path}   [{op.category}]")
    out.append(f"Call tool: {op.tool}")
    if op.risk and not op.secret:
        out.append(f"Risk: {op.risk}")
    rec = _recoverable(op)
    if rec:
        out.append(rec)
    if op.method in ("POST", "PATCH", "PUT", "DELETE"):
        out.append("Change: sent once, never retried; if the result is unknown check the current state first.")
    if op.path_params:
        out.append("path_params: " + ", ".join(op.path_params))
    if op.query_options:
        out.append("Query options: " + ", ".join(op.query_options))
    if op.extra_query:
        out.append("extra: " + ", ".join(f"{x.name} ({x.type}{', required' if x.required else ''})" for x in op.extra_query))
    if op.body_schema or op.request_kind:
        if op.request_kind == "binary":
            out.append("Body: raw file; pass content_base64 and content_type (up to 4 MiB).")
        else:
            lines = _schema_lines(cat, op)
            out.append(("Body (JSON object" + (", required" if op.body_required else "") + "):") if lines or op.body_required
                       else "Body: JSON object (optional).")
            out.extend(lines)
    if op.pageable:
        out.append("Paged: a long result returns cursor; pass cursor to graph_read_next.")
    if op.lro:
        out.append("Long-running: the result carries operation_monitor, a path to poll.")
    if op.alt:
        out.append("Same operation on other paths: " + ", ".join(op.alt[:6]))
    if op.doc_url:
        out.append("Docs: " + op.doc_url)
    out.append(NOT_LIVE)
    return "\n".join(out)


# ---------------------------------------------------------------- body checks

_PY_TYPES = {"string": str, "boolean": bool, "array": list, "object": dict}


def _type_ok(value: Any, t: str | None) -> bool:
    if t in _PY_TYPES:
        return isinstance(value, _PY_TYPES[t])
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return True


def _check_body(cat, op: Op, body: Any) -> tuple[str | None, Any]:
    """Returns (refusal text or None, body with property names in the schema's casing)."""
    if body is None:
        return ("body is required." if op.body_required else None), None
    if not isinstance(body, dict):
        return "body must be a JSON object.", body
    if not op.body_schema and not op.request_kind:
        return "this operation takes no body.", body
    sch = cat.schema(op.body_schema) if op.body_schema else {}
    props = sch.get("p") or {}
    if props:
        by_lower: dict[str, str] = {}
        for name in props:
            by_lower.setdefault(name.lower(), name)
        canon: dict[str, Any] = {}
        unknown = []
        for k, v in body.items():
            if not isinstance(k, str):
                unknown.append(str(k))
                continue
            if k.startswith("@odata."):
                canon[k] = v
                continue
            name = by_lower.get(k.lower())
            if name is None:
                unknown.append(k)
            elif name in canon:
                return f"body property {_short(name, 60)} is given more than once (names differ only by case).", body
            else:
                canon[name] = v
        if unknown:
            return ("unknown body property: " + ", ".join(_short(k, 60) for k in sorted(unknown)[:5])
                    + ". See graph_describe_operation."), body
        body = canon
        for k, v in body.items():
            spec = props.get(k)
            if spec is None or v is None:
                continue
            if not _type_ok(v, spec.get("t")):
                return f"body property {_short(k, 60)} must be of type {spec.get('t')}.", body
            if spec.get("e") and isinstance(v, str) and v not in spec["e"]:
                return f"body property {_short(k, 60)} must be one of: " + ", ".join(map(str, spec["e"][:12])), body
    present = {k.lower() for k in body if isinstance(k, str)}
    missing = [r for r in sch.get("req") or [] if r.lower() not in present and not r.startswith("@odata.")]
    if missing:
        return "missing required body property: " + ", ".join(missing[:8]), body
    return None, body


# ---------------------------------------------------------------- response shaping

WITHHELD_ROWS_NOTE = "some rows are withheld; paging is not available for this list"


def _pop_ci(d: dict, key: str) -> None:
    for k in [k for k in d if isinstance(k, str) and k.lower() == key.lower()]:
        del d[k]


def _strip_file(data: Any, release: frozenset[str]) -> Any:
    """Strip JSON-looking text / binary bodies (text/plain, octet-stream, text/json ...); other text stays as is."""
    if not (isinstance(data, dict) and "content_type" in data and ("text" in data or "base64" in data)):
        return data
    text = data.get("text")
    if text is None:
        try:
            text = base64.b64decode(data["base64"]).decode("utf-8-sig")
        except (ValueError, UnicodeDecodeError):
            return data
    text = text.lstrip("\ufeff \t\r\n")
    if text[:1] not in ("{", "["):
        return data
    try:
        parsed = json.loads(text)
    except ValueError:
        return data
    out = {k: v for k, v in data.items() if k not in ("text", "base64")}
    out["text"] = json.dumps(withheld.strip(parsed, release=release), separators=(",", ":"))
    return out


def _change_json(op: Op, out: executor.Outcome) -> str:
    data = out.data
    if data is not None:
        rel = release_for(op) if op.secret else frozenset()
        data = withheld.strip(_strip_file(data, rel), release=rel)
    return executor.success_json(executor.Outcome(out.kind, out.status, data=data, monitor_url=out.monitor_url, note=out.note))


def _read_json(op: Op, out: executor.Outcome, *, max_items: int, base_url: str, token: str,
               guard: paging.PageLoopGuard | None = None) -> str:
    raw = out.data
    if op.secret:  # never truncated, never paged
        rel = release_for(op)
        return _compact({"result": withheld.strip(_strip_file(raw, rel), release=rel)})
    data = withheld.strip(_strip_file(raw, frozenset()))
    if not isinstance(data, dict):
        return _compact({"result": data})
    # the next link comes from the stripped page: rows dropped by type take it away, so they cannot be counted by paging
    next_link = next((v for k, v in data.items() if isinstance(k, str) and k.lower() == "@odata.nextlink"), None)
    if not isinstance(next_link, str):
        next_link = None
    _pop_ci(data, "@odata.nextLink")
    rows = data.get("value")
    raw_rows = raw.get("value") if isinstance(raw, dict) else None
    withheld_rows = isinstance(rows, list) and isinstance(raw_rows, list) and len(raw_rows) > len(rows)
    if isinstance(rows, list) and len(rows) > max_items:
        data["value"] = rows[:max_items]
        hint = ("repeat with a smaller top" if max_items >= MAX_ITEMS_LIMIT
                else "repeat with a smaller top or larger max_items (max 999)")
        data["note"] = f"Result cut: rows {max_items + 1}.. were not returned; {hint}."
        if withheld_rows:
            data["note"] += " " + WITHHELD_ROWS_NOTE[0].upper() + WITHHELD_ROWS_NOTE[1:] + "."
        return _compact(data)
    if withheld_rows:
        data["note"] = WITHHELD_ROWS_NOTE
        return _compact(data)
    if next_link:
        guard = guard or paging.PageLoopGuard()
        if guard.seen(next_link):
            data["note"] = "The next-page link repeats an earlier one; paging stopped."
            return _compact(data)
        cursor = paging.make_cursor(next_link, base_url=base_url, operation_id=op.id,
                                    token_fingerprint=paging.token_fingerprint(token), seen=guard.hashes())
        if cursor:
            data["cursor"] = cursor
            data["note"] = "More results: pass cursor to graph_read_next."
        else:
            data["note"] = "More results exist but the next-page link is not on the Graph host and was refused."
    return _compact(data)


def _outcome_json(op: Op, out: executor.Outcome, *, max_items: int, base_url: str, token: str,
                  guard: paging.PageLoopGuard | None = None, echoed: list[executor.Echo] | None = None) -> str:
    if out.kind != "success":
        return executor.error_json(executor.redacted_outcome(out, echoed or []))
    if op.method == "GET":
        return _read_json(op, out, max_items=max_items, base_url=base_url, token=token, guard=guard)
    return _change_json(op, out)


def _clamp(max_items: int | None) -> int:
    try:
        n = int(max_items) if max_items is not None else DEFAULT_MAX_ITEMS
    except (TypeError, ValueError):
        n = DEFAULT_MAX_ITEMS
    if n < 1:
        raise ValueError(f"max_items must be at least 1 (up to {MAX_ITEMS_LIMIT}).")
    return min(n, MAX_ITEMS_LIMIT)


def _under_withheld_nav(op: Op) -> bool:
    """True if a read of this op would list, count or fetch items of a withheld navigation property."""
    if op.secret or not (op.method == "GET" or op.category in ("read", "read_restricted")):
        return False
    return any(seg.lower() in withheld.WITHHELD_NAV for seg in op.path.split("/") if seg and not seg.startswith("{"))



# ---------------------------------------------------------------- the shared operation runner

async def run_operation(
    settings: Settings, domain: str, category: str, operation_id: str, *, path_params: dict | None = None,
    select=None, filter=None, expand=None, orderby=None, search=None, top=None, count=None, skip=None,
    extra=None, body=None, content_base64=None, content_type=None, max_items=None,
) -> str:
    tool = f"graph_{domain}_{category}"
    token = _token()
    if not token:
        return NO_TOKEN
    cat = get_catalog()
    op = cat.get(operation_id) if isinstance(operation_id, str) else None
    if op is None:
        alias = cat.alias_of(operation_id) if isinstance(operation_id, str) else None
        hint = f" Its canonical operation id is {alias}." if alias else ""
        return _err("unknown_operation", f"Unknown operation {_short(operation_id)!r}.{hint} Find ids with graph_search_operations.")
    if op.tool != tool:
        return _err("wrong_tool", f"Operation {op.id} belongs to {op.tool}; call that tool instead of {tool}.")
    if _under_withheld_nav(op):
        return _err("invalid_argument", "Not sent: property not permitted in this operation.")
    try:
        path = executor.build_path(op.path, path_params)
    except executor.RequestError as e:
        return _err("invalid_argument", f"Not sent: {e}")
    params: dict[str, Any] = {}
    if op.method == "GET" or any(v is not None for v in (select, filter, expand, orderby, search, top, count, skip, extra)):
        if query_mod is None:
            return _err("unavailable", "Query validation is not available.")
        try:
            params = dict(query_mod.validate(op, select=select, filter=filter, expand=expand, orderby=orderby,
                                         search=search, top=top, skip=skip, count=count, extra=extra).params)
        except query_mod.QueryRefused as e:
            return _err("invalid_argument", f"Not sent: {_short(e, 300)}")
    try:
        max_n = _clamp(max_items)
    except ValueError as e:
        return _err("invalid_argument", f"Not sent: {e}")
    if op.method == "GET" and top is None and "$top" in params:  # default page size follows max_items
        params["$top"] = str(min(max_n, 999))
    kwargs: dict[str, Any] = {}
    if op.method in ("POST", "PATCH", "PUT"):
        if op.request_kind == "binary":
            if body is not None:
                return _err("invalid_argument", "Not sent: this operation takes a file; pass content_base64 and content_type.")
            try:
                kwargs["raw_body"], kwargs["content_type"] = executor.decode_upload(content_base64, content_type)
            except executor.RequestError as e:
                return _err("invalid_argument", f"Not sent: {e}")
        else:
            if content_base64 is not None or content_type is not None:
                return _err("invalid_argument", "Not sent: this operation takes a JSON body, not a file.")
            problem, body = _check_body(cat, op, body)
            if problem is None and body is not None and op.category in ("read", "read_restricted") and not op.secret:
                # query-like POST bodies (search, getByIds, hunting); write bodies may name any property
                if query_mod is None:
                    return _err("unavailable", "Query validation is not available.")
                try:
                    query_mod.check_body_query(op, body)
                except query_mod.QueryRefused as e:
                    problem = _short(e, 300)
            if problem:
                return _err("invalid_argument", f"Not sent: {problem}")
            if body is not None:
                kwargs["json_body"] = body
    elif body is not None or content_base64 is not None:
        return _err("invalid_argument", f"Not sent: {op.method} takes no body.")
    async with _sender(token, settings) as s:
        out = await s.send(op.method, path, params=params or None, **kwargs)
    sch = cat.schema(op.body_schema) if op.body_schema else {}
    protect = set(sch.get("p") or {}) | executor.path_words(op.path) | set(path_params or {})
    echoed = executor.collect_strings(body=kwargs.get("json_body"), path_params=path_params, params=params,
                                      protect=protect)
    return _outcome_json(op, out, max_items=max_n, base_url=settings.graph_base_url, token=token, echoed=echoed)


async def run_next(settings: Settings, cursor: str, max_items: int | None) -> str:
    token = _token()
    if not token:
        return NO_TOKEN
    try:
        url, op_id, seen = paging.read_cursor_full(cursor, base_url=settings.graph_base_url,
                                        token_fingerprint=paging.token_fingerprint(token))
    except paging.CursorError as e:
        return _err("invalid_cursor", str(e))
    op = get_catalog().get(op_id)
    if (op is None or op.method != "GET" or op.secret or op.category not in ("read", "read_restricted")
            or op.tool not in TOOL_NAMES or _under_withheld_nav(op)):
        return _err("invalid_cursor", "Cursor not accepted: the operation is not available for paging.")
    try:
        max_n = _clamp(max_items)
    except ValueError as e:
        return _err("invalid_argument", f"Not sent: {e}")
    guard = paging.PageLoopGuard(seen=seen)
    guard.seen(url)
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    rel = (executor.relative_to_base(url, settings.graph_base_url) or parts.path).split("?")[0]
    headers = {"ConsistencyLevel": "eventual"} if executor.needs_consistency(query, rel) else None
    async with _sender(token, settings) as s:
        out = await s.send("GET", url, headers=headers)
    return _outcome_json(op, out, max_items=max_n, base_url=settings.graph_base_url, token=token,
                         guard=guard, echoed=executor.collect_strings(params=query, protect=executor.path_words(op.path)))


# ---------------------------------------------------------------- tool texts

def _coverage(ops: list[Op]) -> str:
    roots: Counter[str] = Counter()
    for o in ops:
        segs = [s for s in o.path.split("/") if s and not s.startswith("{")]
        roots["/" + "/".join(segs[:2])] += 1
    top = [f"{r} ({n})" for r, n in roots.most_common(8)]
    return ", ".join(top) + (", ..." if len(roots) > 8 else "")


def tool_description(domain: str, category: str, ops: list[Op]) -> str:
    title = DOMAINS.get(domain, domain)
    secrets = [o for o in ops if o.secret]
    parts = []
    if secrets:
        names = ", ".join(sorted({o.id.rsplit(".", 1)[-1] for o in secrets})[:10])
        parts.append(f"{SECRET_FIRST} Operations here that return secrets: {names}; the secret appears only in the result of that call "
                     "and nowhere else.")
    parts.append(f"Microsoft Graph v1.0, {title}: {_CATEGORY_TEXT[category]} ({len(ops)} operations).")
    parts.append("Pass operation_id (find it with graph_search_operations, read its parameters with graph_describe_operation) "
                 "plus path_params and query options; only operations of this domain and class are accepted, "
                 "others are refused with the tool to call.")
    parts.append("Covers: " + _coverage(ops) + ".")
    non_get = [o for o in ops if o.method != "GET"]
    if category == "write":
        parts.append("Changes data in the tenant: the effect of each operation is in graph_describe_operation. Some operations "
                     "are high risk (passwords, roles, policies, consent, device wipe, sending mail); their risk is stated there. "
                     "Sent once, never retried; if the outcome is unknown, check the state before repeating.")
    elif category == "delete":
        parts.append("Deletes data. Whether a deletion can be undone is stated per operation in graph_describe_operation "
                     "(soft-deleted directory objects can be restored for 30 days; drive items go to the recycle bin; "
                     "otherwise not recoverable unless the service keeps a recycle bin). Sent once, never retried.")
    elif non_get:
        if any(o.secret for o in non_get):
            parts.append(f"{len(non_get)} operations here are POST/PUT actions (read-only query actions such as getByIds or "
                         "checkMemberGroups, and the secret-returning ones named above, which create the secret and so change state); "
                         "sent once, never retried.")
        else:
            parts.append(f"Also includes read-only query actions ({len(non_get)} POST operations such as getByIds or "
                         "checkMemberGroups) that do not change data; sent once, never retried.")
    else:
        parts.append("Read only. Long lists return a cursor for graph_read_next.")
    if category in ("read", "read_restricted"):
        parts.append("Secrets, tokens, custom fields and pre-authenticated links are withheld from results unless an operation "
                     "is marked as returning them.")
    parts.append(NOT_LIVE)
    return " ".join(parts)


def tool_annotations(category: str, ops: list[Op]) -> ToolAnnotations:
    non_get = any(o.method != "GET" for o in ops)
    if category == "read" or (category == "read_restricted" and not non_get):
        return ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True)
    if category == "read_restricted":
        return ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True)
    if category == "delete":
        return ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=True)
    destructive = any(o.method in ("PATCH", "PUT") or o.risk for o in ops)
    return ToolAnnotations(readOnlyHint=False, destructiveHint=destructive, idempotentHint=False, openWorldHint=True)


# ---------------------------------------------------------------- registration

_Str = Annotated[str | list[str] | None, Field(description="OData value; a list is joined with commas")]


def _make_tool(settings: Settings, domain: str, category: str, with_body: bool) -> Callable[..., Any]:
    if with_body:
        async def tool(
            operation_id: Annotated[str, Field(description="Operation id from graph_search_operations")],
            path_params: Annotated[dict[str, str] | None, Field(description="Values for the {placeholders} of the path")] = None,
            select: _Str = None, filter: _Str = None, expand: _Str = None, orderby: _Str = None, search: _Str = None,
            top: Annotated[int | None, Field(description="Page size ($top)")] = None,
            count: Annotated[bool | None, Field(description="$count=true")] = None,
            skip: Annotated[int | None, Field(description="$skip")] = None,
            extra: Annotated[dict[str, str | int | bool] | None, Field(description="Extra query parameters declared by the operation")] = None,
            body: Annotated[dict[str, Any] | None, Field(description="JSON body; keys checked against the operation schema")] = None,
            content_base64: Annotated[str | None, Field(description="File content, base64 (binary uploads, up to 4 MiB)")] = None,
            content_type: Annotated[str | None, Field(description="MIME type of the upload, e.g. application/pdf")] = None,
            max_items: Annotated[int, Field(description="Most rows returned (default 100)")] = DEFAULT_MAX_ITEMS,
        ) -> str:
            return await run_operation(
                settings, domain, category, operation_id, path_params=path_params, select=select, filter=filter,
                expand=expand, orderby=orderby, search=search, top=top, count=count, skip=skip, extra=extra, body=body,
                content_base64=content_base64, content_type=content_type, max_items=max_items)
    else:
        async def tool(  # type: ignore[misc]
            operation_id: Annotated[str, Field(description="Operation id from graph_search_operations")],
            path_params: Annotated[dict[str, str] | None, Field(description="Values for the {placeholders} of the path")] = None,
            select: _Str = None, filter: _Str = None, expand: _Str = None, orderby: _Str = None, search: _Str = None,
            top: Annotated[int | None, Field(description="Page size ($top)")] = None,
            count: Annotated[bool | None, Field(description="$count=true")] = None,
            skip: Annotated[int | None, Field(description="$skip")] = None,
            extra: Annotated[dict[str, str | int | bool] | None, Field(description="Extra query parameters declared by the operation")] = None,
            max_items: Annotated[int, Field(description="Most rows returned (default 100)")] = DEFAULT_MAX_ITEMS,
        ) -> str:
            return await run_operation(
                settings, domain, category, operation_id, path_params=path_params, select=select, filter=filter,
                expand=expand, orderby=orderby, search=search, top=top, count=count, skip=skip, extra=extra,
                max_items=max_items)
    tool.__name__ = f"graph_{domain}_{category}"
    return tool


def register(mcp: FastMCP, settings: Settings | None = None) -> list[str]:
    """Register the 3 meta tools and one tool per non-empty (domain, category); all gated."""
    settings = settings or Settings()
    cat = get_catalog()
    ro = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
    meta = {explicit.MARK: True}
    names: list[str] = []

    def add(fn, name, description, annotations):
        mcp.add_tool(fn, name=name, description=description, annotations=annotations, meta=meta)
        names.append(name)

    async def graph_search_operations(
        query: Annotated[str, Field(description="Words to look for in operation ids, summaries and paths")],
        domain: Annotated[str | None, Field(description="Limit to one domain")] = None,
        category: Annotated[str | None, Field(description="read | read_restricted | write | delete")] = None,
        method: Annotated[str | None, Field(description="GET | POST | PATCH | PUT | DELETE")] = None,
        limit: Annotated[int, Field(description="Most results (1-50)")] = 20,
    ) -> str:
        found = cat.search(query, domain=domain, category=category, method=method, limit=max(1, min(int(limit), 50)))
        rows = [{"operation_id": o.id, "method": o.method, "path": o.path, "summary": o.summary, "tool": o.tool,
                 **({"secret": True} if o.secret else {})} for o in found]
        return _compact({"operations": rows, "note": "Read parameters with graph_describe_operation, run with the tool named."})

    async def graph_describe_operation(
        operation_id: Annotated[str, Field(description="Operation id")],
    ) -> str:
        op = cat.get(operation_id) if isinstance(operation_id, str) else None
        if op is None:
            alias = cat.alias_of(operation_id) if isinstance(operation_id, str) else None
            hint = f" Its canonical operation id is {alias}." if alias else ""
            return _err("unknown_operation", f"Unknown operation {_short(operation_id)!r}.{hint}")
        return describe_text(op)

    async def graph_read_next(
        cursor: Annotated[str, Field(description="cursor from an earlier result")],
        max_items: Annotated[int, Field(description="Most rows returned (default 100)")] = DEFAULT_MAX_ITEMS,
    ) -> str:
        return await run_next(settings, cursor, max_items)

    add(graph_search_operations, "graph_search_operations",
        "Searches the Microsoft Graph v1.0 operation catalog by words; returns operation ids, paths and the tool to call. "
        "Optional filters: domain, category, method.", ro)
    add(graph_describe_operation, "graph_describe_operation",
        "Describes one Graph operation: the tool to use, path and query parameters, body fields, risk, whether a delete can be "
        "undone, paging and alternative paths.", ro)
    add(graph_read_next, "graph_read_next",
        "Gets the next page of a Graph list result from the cursor an earlier call returned (GET only; the cursor is checked again).", ro)

    for domain, cats in cat.domains().items():
        for category, n in cats.items():
            if not n:
                continue
            ops = cat.by_tool(domain, category)
            if not ops:
                continue
            with_body = any(o.body_schema or o.request_kind for o in ops)
            add(_make_tool(settings, domain, category, with_body), f"graph_{domain}_{category}",
                tool_description(domain, category, ops), tool_annotations(category, ops))
    TOOL_NAMES.update(names)
    explicit.install(mcp, names)
    return names
