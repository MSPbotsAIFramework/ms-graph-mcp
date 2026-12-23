"""Request building, single-shot sender and outcome mapping for catalog tools.

The sender is independent of api_client: its own client, redirects never
followed, no retries except one retry of a GET on 429/503. The access token
is opaque (delegated or app-only) and is never put in any message.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, unquote, urlsplit

import httpx

from .._json import _compact, error_envelope

# httpx logs every request URL at INFO; paths and filters must never reach logs.
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)

GET_CAP = 8 * 1024 * 1024
BINARY_CAP = 1024 * 1024
UPLOAD_CAP = 4 * 1024 * 1024
RETRY_AFTER_CAP = 10.0
MAX_MESSAGE = 500

_TIMEOUT = httpx.Timeout(connect=5.0, read=30.0, write=10.0, pool=5.0)
_METHODS = {"GET", "POST", "PATCH", "PUT", "DELETE"}
_CHANGE = {"POST", "PATCH", "PUT", "DELETE"}
_CONTENT_TYPE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]{0,60}/[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]{0,100}$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_PCT_RE = re.compile(r"%(?![0-9A-Fa-f]{2})")
_BAD_VALUE_CHARS = set("/\\?#'\"(){}<>[]|^`;&")
_SEGMENT_RE = re.compile(r"\{([^{}]+)\}")
_ALLOWED_HEADERS = {"if-match", "prefer", "consistencylevel", "client-request-id", "accept-language"}
_DIRECTORY_PREFIXES = (
    "/users", "/groups", "/devices", "/serviceprincipals", "/applications",
    "/directoryobjects", "/contacts", "/administrativeunits", "/directoryroles",
    "/organization", "/orgcontacts",
)
_ADVANCED_FILTER_RE = re.compile(r"(?i)\b(ne|not|in|endswith|any|all)\b|\bendswith\s*\(|\$count")

UNKNOWN_TEXT = (
    "The result is unknown: the change may already have been carried out. "
    "Check the current state first and do not run it again."
)
NOT_CARRIED_OUT_TEXT = "Not carried out (throttled). Wait a moment and send it again."


class RequestError(ValueError):
    """Invalid input; nothing was sent."""


@dataclass
class Outcome:
    kind: str  # success | not_carried_out | refused | unknown | failed (reads only)
    status: int | None = None
    data: Any = None
    message: str = ""
    code: str | None = None
    retryable: bool = False
    retry_after: int | None = None
    monitor_url: str | None = None
    note: str | None = None

    @property
    def ok(self) -> bool:
        return self.kind == "success"


# ---------------------------------------------------------------- building

def check_path_param(name: str, value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise RequestError(f"Path parameter {name} must be a string.")
    v = str(value)
    if not v or v != v.strip():
        raise RequestError(f"Path parameter {name} must be non-empty and have no surrounding spaces.")
    if len(v) > 512:
        raise RequestError(f"Path parameter {name} is too long.")
    if _PCT_RE.search(v):
        raise RequestError(f"Path parameter {name} has an invalid '%' escape.")
    for candidate in (v, unquote(v), unquote(unquote(v))):
        if _CTRL_RE.search(candidate) or any(c in _BAD_VALUE_CHARS or c.isspace() for c in candidate):
            raise RequestError(f"Path parameter {name} has characters that are not allowed; pass only the plain id.")
        if ".." in candidate or candidate == ".":
            raise RequestError(f"Path parameter {name} must not contain '..'.")
    if "=" in v and re.match(r"^[A-Za-z]\w*=[^=]", v):
        raise RequestError(f"Path parameter {name} must be the plain id, not a key expression.")
    return quote(v, safe="@:%")


def build_path(template: str, path_params: dict[str, Any] | None) -> str:
    """Fill {name} placeholders of a catalog path template with checked, quoted values."""
    params = dict(path_params or {})
    names = _SEGMENT_RE.findall(template)
    missing = [n for n in names if n not in params]
    if missing:
        raise RequestError("Missing path parameter(s): " + ", ".join(missing))
    extra = [k for k in params if k not in names]
    if extra:
        raise RequestError("Unexpected path parameter(s): " + ", ".join(sorted(extra)))
    return _SEGMENT_RE.sub(lambda m: check_path_param(m.group(1), params[m.group(1)]), template)


def _qval(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (list, tuple)):
        return ",".join(_qval(x) for x in v)
    return str(v)


def needs_consistency(params: dict[str, Any] | None, path: str = "") -> bool:
    """True when the validated query needs ConsistencyLevel: eventual."""
    q = params or {}
    count = q.get("$count")
    if count is True or str(count).lower() == "true":
        return True
    if q.get("$search"):
        return True
    flt = q.get("$filter")
    if flt and _ADVANCED_FILTER_RE.search(_qval(flt)):
        return True
    if flt and q.get("$orderby") and path.lower().startswith(_DIRECTORY_PREFIXES):
        return True
    return False


def build_query(params: dict[str, Any] | None) -> str:
    parts = []
    for k, v in (params or {}).items():
        if v is None:
            continue
        if not re.fullmatch(r"\$?[A-Za-z][A-Za-z0-9_.]{0,63}", str(k)):
            raise RequestError(f"Invalid query parameter name: {str(k)[:40]!r}")
        val = _qval(v)
        if _CTRL_RE.search(val):
            raise RequestError(f"Query parameter {k} has control characters.")
        parts.append(f"{quote(str(k), safe='$')}={quote(val, safe=chr(39) + '(),:$*@')}")
    return "&".join(parts)


def decode_upload(content_base64: str, content_type: str) -> tuple[bytes, str]:
    """Validate a base64 upload; returns (bytes, content_type)."""
    if not isinstance(content_type, str) or not _CONTENT_TYPE_RE.match(content_type):
        raise RequestError("content_type must look like 'type/subtype'.")
    if not isinstance(content_base64, str) or not content_base64:
        raise RequestError("content_base64 is required.")
    if len(content_base64) > (UPLOAD_CAP * 4) // 3 + 8:
        raise RequestError("Upload is larger than 4 MiB; this tool cannot send it.")
    try:
        raw = base64.b64decode(content_base64, validate=True)
    except (binascii.Error, ValueError):
        raise RequestError("content_base64 is not valid base64.") from None
    if len(raw) > UPLOAD_CAP:
        raise RequestError("Upload is larger than 4 MiB; this tool cannot send it.")
    return raw, content_type


def _split_base(base_url: str) -> tuple[str, str, str]:
    u = urlsplit(base_url.rstrip("/"))
    return u.scheme, (u.netloc or "").lower(), u.path.rstrip("/")


def relative_to_base(url: str, base_url: str) -> str | None:
    """Path (+query) of url relative to base_url, or None if it is not on the same host and version."""
    try:
        u = urlsplit(url.strip())
        scheme, netloc, prefix = _split_base(base_url)
        if u.scheme != scheme or (u.netloc or "").lower() != netloc or u.fragment or "@" in u.netloc:
            return None
        if not u.path.startswith(prefix + "/") or _CTRL_RE.search(url):
            return None
        rel = u.path[len(prefix):]
        if ".." in unquote(rel) or "//" in rel or "\\" in unquote(rel):
            return None
        return rel + ("?" + u.query if u.query else "")
    except ValueError:
        return None


# ---------------------------------------------------------------- render

def _clean(text: Any, token: str = "") -> str:
    s = _CTRL_RE.sub(" ", str(text))
    if token:
        s = s.replace(token, "[redacted]")
    s = re.sub(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{8,}", "Bearer [redacted]", s)
    return s[:MAX_MESSAGE]


_QUOTED_RE = re.compile(r"'((?:[^']|'')*)'")
_DQUOTED_RE = re.compile(r'"((?:[^"\\]|\\.)*)"')
_MIN_BODY_LEN = 4
_MIN_OTHER_LEN = 6
_SECRET_KEY_PARTS = ("password", "passwd", "pwd", "secret", "token", "key", "credential", "passcode")
_WORD_CHAR = "A-Za-z0-9"


@dataclass(frozen=True)
class Echo:
    """A submitted value that must not appear in an error message."""

    value: str
    loose: bool = False  # True: match as a substring; False: only as a whole word


def _secret_key(key: Any) -> bool:
    k = str(key).lower()
    return any(part in k for part in _SECRET_KEY_PARTS)


def path_words(template: str) -> set[str]:
    """Lower-case words of a catalog path template (never redacted)."""
    return {w.lower() for w in re.split(r"[^A-Za-z0-9]+", template) if w}


def collect_strings(*, body: Any = None, path_params: Any = None, params: Any = None,
                    protect: Any = ()) -> list[Echo]:
    """Submitted values to hide in errors, longest first.

    Sources: string values of the body (all of them, loosely for secret-like keys),
    path parameter values and the quoted literals of $filter / $search (whole
    words, at least 6 characters). Names in ``protect`` (schema property names,
    path words) are never collected.
    """
    protected = {str(x).lower() for x in protect}
    found: dict[tuple[str, bool], None] = {}

    def add(v: str, loose: bool, minimum: int) -> None:
        if len(v) >= minimum and v.lower() not in protected:
            found[(v, loose)] = None

    def walk(node: Any, loose: bool, depth: int = 0) -> None:
        if depth > 20:
            return
        if isinstance(node, str):
            add(node, loose, _MIN_BODY_LEN)
        elif isinstance(node, dict):
            for k, v in node.items():
                walk(v, loose or _secret_key(k), depth + 1)
        elif isinstance(node, (list, tuple)):
            for v in node:
                walk(v, loose, depth + 1)

    walk(body, False)
    if isinstance(path_params, dict):
        for v in path_params.values():
            if isinstance(v, (str, int)) and not isinstance(v, bool):
                add(str(v), False, _MIN_OTHER_LEN)
    if isinstance(params, dict):
        flt = params.get("$filter")
        if isinstance(flt, str):
            for m in _QUOTED_RE.finditer(flt):
                add(m.group(1).replace("''", "'"), False, _MIN_OTHER_LEN)
        srch = params.get("$search")
        if isinstance(srch, str):
            for m in _DQUOTED_RE.finditer(srch):
                term = m.group(1).replace('\\"', '"')
                if re.match(r"^[A-Za-z_@][\w.@/]*:", term):
                    term = term.split(":", 1)[1]
                add(term.strip(), False, _MIN_OTHER_LEN)
    return sorted((Echo(v, loose) for v, loose in found), key=lambda e: len(e.value), reverse=True)


def redact(text: str, values: list[Echo]) -> str:
    """Replace the given values (also percent-encoded / JSON-escaped), whole-word unless loose."""
    for e in values:
        for variant in {e.value, quote(e.value, safe=""), json.dumps(e.value)[1:-1]}:
            if not variant:
                continue
            pat = re.escape(variant)
            if not e.loose:
                pat = f"(?<![{_WORD_CHAR}]){pat}(?![{_WORD_CHAR}])"
            text = re.sub(pat, "[redacted]", text, flags=re.IGNORECASE)
    return text


def redacted_outcome(outcome: Outcome, values: list[Echo]) -> Outcome:
    """Copy of a non-success outcome whose message and code echo none of the submitted values."""
    if outcome.kind == "success" or not values:
        return outcome
    from dataclasses import replace

    return replace(outcome, message=redact(outcome.message, values),
                   code=redact(outcome.code, values) if outcome.code else outcome.code)


def error_text(outcome: Outcome) -> str:
    """Plain text for a non-success outcome."""
    if outcome.kind == "success":
        return ""
    msg = outcome.message or {
        "not_carried_out": NOT_CARRIED_OUT_TEXT,
        "unknown": UNKNOWN_TEXT,
    }.get(outcome.kind, "The request failed.")
    if outcome.kind == "not_carried_out" and outcome.retry_after:
        msg += f" Retry-After: {outcome.retry_after} s."
    return msg


def error_json(outcome: Outcome) -> str:
    """Error envelope for a non-success outcome."""
    extra: dict[str, Any] = {"outcome": outcome.kind}
    if outcome.status:
        extra["status"] = outcome.status
    if outcome.retry_after:
        extra["retry_after"] = outcome.retry_after
    code = {"not_carried_out": "rate_limited", "unknown": "outcome_unknown"}.get(
        outcome.kind, outcome.code or "request_failed"
    )
    return error_envelope(code, error_text(outcome), outcome.retryable, extra)


def success_json(outcome: Outcome) -> str:
    body: dict[str, Any] = {"result": outcome.data if outcome.data is not None else "done"}
    if outcome.monitor_url:
        body["operation_monitor"] = outcome.monitor_url
    if outcome.note:
        body["note"] = outcome.note
    return _compact(body)


# ---------------------------------------------------------------- sender

def _retry_after(resp: httpx.Response) -> int | None:
    v = resp.headers.get("retry-after", "").strip()
    return min(int(v), 3600) if v.isdigit() else None


async def _read_capped(resp: httpx.Response, cap: int) -> tuple[bytes, bool]:
    buf = bytearray()
    async for chunk in resp.aiter_bytes():
        buf += chunk
        if len(buf) > cap:
            return bytes(buf[:cap]), True
    return bytes(buf), False


def _parse_json(body: bytes) -> Any:
    try:
        return json.loads(body.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError):
        return None


def _graph_error(body: bytes, token: str) -> tuple[str | None, str]:
    obj = _parse_json(body) if body else None
    if isinstance(obj, dict):
        err = obj.get("error")
        if isinstance(err, dict):
            return _clean(err.get("code") or "", token) or None, _clean(err.get("message") or "", token)
        if isinstance(err, str):
            return _clean(err, token), _clean(obj.get("error_description") or "", token)
    return None, ""


def _is_json_type(ct: str) -> bool:
    ct = ct.split(";")[0].strip().lower()
    return ct == "application/json" or ct.endswith("+json")


class Sender:
    """One-shot HTTP sender for catalog operations."""

    def __init__(self, token: str, base_url: str, transport: httpx.AsyncBaseTransport | None = None):
        if not token:
            raise ValueError("token is required")
        self._token = token
        self._base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False, transport=transport)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> "Sender":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.aclose()

    def _url(self, url_or_path: str, params: dict[str, Any] | None) -> tuple[str, str]:
        """Returns (full url, path for classification)."""
        s = str(url_or_path)
        if _CTRL_RE.search(s):
            raise RequestError("Invalid path.")
        if s.startswith("/"):
            if "?" in s or "#" in s:
                raise RequestError("Path must not contain a query; pass params.")
            if "//" in s or ".." in unquote(s) or "\\" in unquote(s):
                raise RequestError("Invalid path.")
            rel, path = s, s
        else:
            r = relative_to_base(s, self._base_url)
            if r is None:
                raise RequestError("URL is not on the configured Graph host and version.")
            if params:
                raise RequestError("params cannot be combined with a full URL.")
            rel, path = r, r.split("?")[0]
        url = self._base_url + rel
        q = build_query(params)
        if q:
            url += ("&" if "?" in url else "?") + q
        return url, path

    def _headers(self, extra: dict[str, str] | None, content_type: str | None) -> dict[str, str]:
        h = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        for k, v in (extra or {}).items():
            if str(k).lower() not in _ALLOWED_HEADERS:
                raise RequestError(f"Header {str(k)[:40]!r} is not allowed.")
            if _CTRL_RE.search(str(v)):
                raise RequestError("Invalid header value.")
            h[str(k)] = str(v)
        if content_type:
            h["Content-Type"] = content_type
        return h

    async def send(
        self,
        method: str,
        url_or_path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        raw_body: bytes | None = None,
        content_type: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> Outcome:
        method = method.upper()
        try:
            if method not in _METHODS:
                raise RequestError(f"Method {method} is not supported.")
            if json_body is not None and raw_body is not None:
                raise RequestError("Pass either json_body or raw_body.")
            if method in ("GET", "DELETE") and (json_body is not None or raw_body is not None):
                raise RequestError(f"{method} takes no body.")
            if raw_body is not None:
                if method != "PUT":
                    raise RequestError("A binary body is only sent with PUT.")
                if len(raw_body) > UPLOAD_CAP:
                    raise RequestError("Upload is larger than 4 MiB; this tool cannot send it.")
                if not content_type or not _CONTENT_TYPE_RE.match(content_type):
                    raise RequestError("content_type must look like 'type/subtype'.")
            url, path = self._url(url_or_path, params)
            hdrs = self._headers(headers, content_type if raw_body is not None else None)
            if method == "GET" and needs_consistency(params, path):
                hdrs.setdefault("ConsistencyLevel", "eventual")
            kwargs: dict[str, Any] = {}
            if raw_body is not None:
                kwargs["content"] = raw_body
            elif json_body is not None:
                kwargs["content"] = json.dumps(json_body, separators=(",", ":")).encode("utf-8")
                hdrs["Content-Type"] = "application/json"
        except RequestError as e:
            return Outcome("refused", None, message=f"Not sent: {e}", code="invalid_argument")
        except (TypeError, ValueError):
            return Outcome("refused", None, message="Not sent: body is not valid JSON.", code="invalid_argument")

        if method == "GET":
            return await self._get(url, path, hdrs)
        return await self._change(method, url, hdrs, kwargs)

    # -- writes: one attempt, never retried
    async def _change(self, method: str, url: str, hdrs: dict[str, str], kwargs: dict[str, Any]) -> Outcome:
        try:
            async with self._client.stream(method, url, headers=hdrs, **kwargs) as resp:
                body, over = await _read_capped(resp, GET_CAP)
                return self._map_change(resp, body, over)
        except Exception:  # timeout, disconnect, any httpx error
            return Outcome("unknown", None, message=UNKNOWN_TEXT)

    def _map_change(self, resp: httpx.Response, body: bytes, over: bool) -> Outcome:
        st = resp.status_code
        unknown = Outcome("unknown", st, message=UNKNOWN_TEXT)
        if st == 429:
            ra = _retry_after(resp)
            return Outcome("not_carried_out", st, message=NOT_CARRIED_OUT_TEXT, code="rate_limited",
                           retryable=True, retry_after=ra)
        if st == 408 or st >= 500 or 300 <= st < 400:
            return unknown
        if 400 <= st < 500:
            code, msg = _graph_error(body, self._token)
            text = f"Refused by Microsoft Graph (HTTP {st})" + (f" [{code}]" if code else "")
            text += f": {msg}" if msg else "."
            return Outcome("refused", st, message=text, code=code or f"http_{st}")
        if st == 204:
            return Outcome("success", st)
        if st not in (200, 201, 202):
            return unknown
        monitor = None
        note = None
        if st == 202 and resp.headers.get("location"):
            monitor = relative_to_base(resp.headers["location"], self._base_url)
            if monitor is None:
                note = "Accepted; the status link is not on the Graph host and is not returned."
        data = None if (over or not body.strip()) else _parse_json(body)
        if data is not None and _is_json_type(resp.headers.get("content-type", "application/json")):
            return Outcome("success", st, data=data, monitor_url=monitor, note=note)
        if st == 202 and monitor and data is None and not over:
            return Outcome("success", st, monitor_url=monitor, note="Accepted; still running. Poll the monitor path.")
        return unknown

    # -- reads
    async def _get(self, url: str, path: str, hdrs: dict[str, str]) -> Outcome:
        for attempt in (0, 1):
            try:
                async with self._client.stream("GET", url, headers=hdrs) as resp:
                    st = resp.status_code
                    if attempt == 0 and st in (429, 503):
                        ra = _retry_after(resp)
                        delay = float(min(ra if ra is not None else 1, RETRY_AFTER_CAP))
                        await resp.aread()
                    else:
                        return await self._map_get(resp, path)
            except Exception as e:
                return Outcome("failed", None, message=f"The request failed ({type(e).__name__}). It is safe to try again.",
                               code="upstream_error", retryable=True)
            await asyncio.sleep(delay)
        raise AssertionError("unreachable")

    async def _map_get(self, resp: httpx.Response, path: str) -> Outcome:
        st = resp.status_code
        ct = resp.headers.get("content-type", "")
        if st == 429:
            return Outcome("not_carried_out", st, message="Throttled by Microsoft Graph. Wait a moment and try again.",
                           code="rate_limited", retryable=True, retry_after=_retry_after(resp))
        if 300 <= st < 400:
            return Outcome("failed", st, message=f"Microsoft Graph answered with a redirect (HTTP {st}); redirects are not followed.",
                           code="redirect_not_followed")
        if st >= 400:
            body, _ = await _read_capped(resp, 64 * 1024)
            code, msg = _graph_error(body, self._token)
            text = f"Microsoft Graph returned HTTP {st}" + (f" [{code}]" if code else "")
            text += f": {msg}" if msg else "."
            transient = st >= 500 or st == 408
            return Outcome("failed" if transient else "refused", st, message=text, code=code or f"http_{st}",
                           retryable=transient)
        if st == 204:
            return Outcome("success", st)
        if path.endswith("/$count") or path.endswith("/%24count"):
            body, over = await _read_capped(resp, 64)
            try:
                if over:
                    raise ValueError
                return Outcome("success", st, data={"count": int(body.decode("ascii").strip())})
            except ValueError:
                return Outcome("failed", st, message="The count response was not a number.", code="bad_response")
        if _is_json_type(ct):
            body, over = await _read_capped(resp, GET_CAP)
            if over:
                return Outcome("failed", st, message="The response is larger than 8 MB. Narrow it with $select, $filter or $top.",
                               code="result_too_large")
            data = _parse_json(body) if body.strip() else {}
            if data is None:
                return Outcome("failed", st, message="The response was not valid JSON.", code="bad_response")
            return Outcome("success", st, data=data)
        body, over = await _read_capped(resp, BINARY_CAP)
        size = len(body)
        cl = resp.headers.get("content-length", "")
        if cl.isdigit():
            size = int(cl)
        base_ct = ct.split(";")[0].strip().lower() or "application/octet-stream"
        out: dict[str, Any] = {"content_type": base_ct, "size": size}
        texty = base_ct.startswith("text/") or base_ct.endswith(("xml", "json", "csv"))
        text = None
        if texty:
            try:
                text = body.decode("utf-8")
            except UnicodeDecodeError:
                if over:
                    text = body.decode("utf-8", "ignore")
        if text is not None:
            out["text"] = text
        else:
            out["base64"] = base64.b64encode(body).decode("ascii")
        if over:
            out["truncated"] = True
            out["note"] = ("The file is larger than the tool returns (limit 1 MiB); only the first 1 MiB is shown "
                           "and the rest cannot be fetched with this tool.")
        return Outcome("success", st, data=out)
