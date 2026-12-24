"""Opaque, tamper-evident paging cursors for Graph @odata.nextLink values.

A cursor wraps a nextLink that points at the configured Graph host and API
version, bound to the caller's token fingerprint and a per-process key.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import time
from urllib.parse import unquote, urlsplit

MAX_LINK_LENGTH = 4096
CURSOR_TTL_SECONDS = 3600
_VERSION = 1
MAX_SEEN = 50
_KEY = os.urandom(32)
_DEFAULT_PORTS = {"https": 443, "http": 80}


class CursorError(ValueError):
    """The cursor is invalid; the message is safe to show to the caller."""


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(text: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError) as exc:
        raise CursorError("Invalid cursor") from exc


def _sign(payload: bytes) -> bytes:
    return hmac.new(_KEY, payload, hashlib.sha256).digest()


def token_fingerprint(token: str) -> str:
    """Short one-way id of the caller: tid/oid claims of a JWT, else the token."""
    material = token or ""
    parts = material.split(".")
    if len(parts) == 3:
        try:
            claims = json.loads(_b64d(parts[1]))
            if isinstance(claims, dict):
                ids = [str(claims.get("tid") or ""), str(claims.get("oid") or "")]
                if any(ids):
                    material = "jwt:" + "|".join(ids)
        except (CursorError, ValueError, UnicodeDecodeError):
            pass
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


def _effective_port(parts) -> int | None:
    try:
        return parts.port or _DEFAULT_PORTS.get(parts.scheme)
    except ValueError:
        return None


def _link_problem(link: str, base_url: str) -> str | None:
    """Return why `link` is not acceptable for `base_url`, or None."""
    if not isinstance(link, str) or not link:
        return "empty link"
    if len(link) > MAX_LINK_LENGTH:
        return "link too long"
    if any(ord(c) < 0x21 or ord(c) == 0x7F or c == "\\" for c in link):
        return "illegal characters in link"
    try:
        url, base = urlsplit(link), urlsplit(base_url)
    except ValueError:
        return "malformed link"
    if base.scheme not in ("https", "http") or not base.hostname:
        return "invalid base url"
    if url.scheme != base.scheme:
        return "scheme not allowed"
    if "@" in url.netloc or url.username is not None or url.password is not None:
        return "credentials in link"
    if url.fragment:
        return "fragment in link"
    if (url.hostname or "").lower() != base.hostname.lower():
        return "host not allowed"
    if _effective_port(url) != _effective_port(base):
        return "port not allowed"
    base_path = base.path.rstrip("/")
    if not (url.path == base_path or url.path.startswith(base_path + "/")):
        return "API version or path not allowed"
    decoded = unquote(unquote(url.path))
    if any(seg in ("..", ".") for seg in decoded.replace("\\", "/").split("/")):
        return "path traversal in link"
    return None


def make_cursor(
    next_link: str, *, base_url: str, operation_id: str, token_fingerprint: str,
    seen: list[str] | None = None,
) -> str | None:
    """Wrap an acceptable nextLink into an opaque cursor, else return None."""
    if _link_problem(next_link, base_url) is not None:
        return None
    payload = json.dumps(
        {"v": _VERSION, "u": next_link, "o": operation_id,
         "f": token_fingerprint, "t": int(time.time()), "s": list(seen or [])[-MAX_SEEN:]},
        separators=(",", ":"),
    ).encode("utf-8")
    return _b64e(payload) + "." + _b64e(_sign(payload))


def read_cursor(cursor: str, *, base_url: str, token_fingerprint: str) -> tuple[str, str]:
    """Validate a cursor and return (absolute url, operation_id)."""
    url, op, _ = read_cursor_full(cursor, base_url=base_url, token_fingerprint=token_fingerprint)
    return url, op


def read_cursor_full(
    cursor: str, *, base_url: str, token_fingerprint: str
) -> tuple[str, str, list[str]]:
    """Validate a cursor and return (absolute url, operation_id, hashes of links already followed)."""
    if not isinstance(cursor, str) or not cursor or len(cursor) > 3 * MAX_LINK_LENGTH:
        raise CursorError("Invalid cursor")
    head, sep, tail = cursor.partition(".")
    if not sep:
        raise CursorError("Invalid cursor")
    payload, mac = _b64d(head), _b64d(tail)
    if not hmac.compare_digest(mac, _sign(payload)):
        raise CursorError("Invalid cursor")
    try:
        data = json.loads(payload)
        url, op, fp, issued = data["u"], data["o"], data["f"], data["t"]
        if data["v"] != _VERSION or not all(isinstance(x, str) for x in (url, op, fp)):
            raise ValueError
        issued = float(issued)
        seen = data.get("s", [])
        if not isinstance(seen, list) or len(seen) > MAX_SEEN or not all(isinstance(x, str) and len(x) <= 64 for x in seen):
            raise ValueError
    except (ValueError, KeyError, TypeError) as exc:
        raise CursorError("Invalid cursor") from exc
    if not hmac.compare_digest(fp.encode(), token_fingerprint.encode()):
        raise CursorError("Cursor was issued for a different sign-in; repeat the original request")
    age = time.time() - issued
    if age > CURSOR_TTL_SECONDS or age < -60:
        raise CursorError("Cursor expired; repeat the original request")
    problem = _link_problem(url, base_url)
    if problem:
        raise CursorError(f"Cursor not accepted: {problem}")
    return url, op, seen


def link_hash(url: str) -> str:
    return hashlib.sha256(url.split("#", 1)[0].encode("utf-8")).hexdigest()[:16]


class PageLoopGuard:
    """Detects a nextLink that repeats (e.g. /groups/delta that never advances).

    Links are tracked by hash so the set can travel inside a signed cursor.
    """

    def __init__(self, max_tracked: int = 1000, seen: list[str] | None = None) -> None:
        self._seen: dict[str, None] = dict.fromkeys(seen or [])
        self._max = max_tracked

    def seen(self, url: str) -> bool:
        """True if this link was already followed (or tracking limit is hit)."""
        key = link_hash(url)
        if key in self._seen:
            return True
        if len(self._seen) >= self._max:
            return True
        self._seen[key] = None
        return False

    def hashes(self) -> list[str]:
        """Most recent followed-link hashes, for the next cursor."""
        return list(self._seen)[-MAX_SEEN:]


page_loop_guard = PageLoopGuard
Guard = PageLoopGuard
