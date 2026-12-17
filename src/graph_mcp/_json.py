"""Token-economical JSON serialization for tool return values.

Compact (no indent), non-ASCII-preserving, and size-capped so a single
tool call can never blow past the ~20,000-char budget an agent's context
can reasonably absorb.
"""

import base64
import binascii
import json
from collections.abc import Callable
from typing import Any

MAX_CHARS = 20_000

CURSOR_PREFIX = "mbcut1:"
_MAX_CURSOR_OFFSET = 10_000
_MAX_CURSOR_SIZE = 999
_CUT_NOTE = (
    "Result cut to {kept} of {total} items to stay under the size limit; "
    "call again with next_page_token for the rest."
)


def _compact(data: Any) -> str:
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False)


class InvalidPageToken(ValueError):
    """A next_page_token that is a damaged or made-up cut-and-continue cursor."""

    def to_envelope(self) -> str:
        return error_envelope(
            "invalid_page_token",
            "page_token is not valid; restart the list without page_token.",
            retryable=False,
        )


def encode_cursor(source_token: str | None, offset: int, size: int) -> str:
    """Opaque, stateless continuation inside one source page: the source token
    that fetched the page, rows already returned from it, and the page size."""
    body = json.dumps({"t": source_token, "o": offset, "n": size}, separators=(",", ":"))
    return CURSOR_PREFIX + base64.urlsafe_b64encode(body.encode()).decode()


def decode_cursor(page_token: str | None, size: int) -> tuple[str | None, int, int]:
    """Return (source_token, offset, size). A token without the cursor prefix
    is a plain source token: offset 0 and the caller's own size."""
    if not page_token or not page_token.startswith(CURSOR_PREFIX):
        return page_token or None, 0, size
    try:
        body = json.loads(base64.urlsafe_b64decode(page_token[len(CURSOR_PREFIX) :].encode()))
        token, offset, n = body["t"], body["o"], body["n"]
    except (ValueError, KeyError, TypeError, binascii.Error) as e:
        raise InvalidPageToken(page_token) from e
    if (
        not (token is None or isinstance(token, str))
        or type(offset) is not int
        or type(n) is not int
        or not 1 <= offset <= _MAX_CURSOR_OFFSET
        or not 1 <= n <= _MAX_CURSOR_SIZE
    ):
        raise InvalidPageToken(page_token)
    return token, offset, n


def paged_json(
    key: str,
    rows: list,
    *,
    offset: int = 0,
    limit: int | None = None,
    next_token: str | None,
    cursor_for: Callable[[int], str],
    base: dict[str, Any] | None = None,
    max_chars: int = MAX_CHARS,
) -> str:
    """One page of a paged list: the largest prefix of rows[offset:offset+limit]
    that fits max_chars (at least one row), with count/has_more/next_page_token
    describing what was actually returned. When rows are left over in this
    source page, next_page_token is cursor_for(<absolute offset of the next
    row>) and has_more is true; otherwise the source's own next_token is passed
    through unchanged and a page that fits looks exactly as it always did.
    """
    window = rows[offset:]
    page = window[:limit] if limit is not None else window

    def build(k: int) -> dict[str, Any]:
        left = len(window) > k
        out: dict[str, Any] = dict(base or {})
        out["count"] = k
        out[key] = page[:k]
        out["has_more"] = left or next_token is not None
        out["next_page_token"] = cursor_for(offset + k) if left else next_token
        if k < len(page):
            out["truncated"] = True
            out["original_count"] = len(page)
            out["note"] = _CUT_NOTE.format(kept=k, total=len(page))
        return out

    lo, hi = min(1, len(page)), len(page)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if len(_compact(build(mid))) <= max_chars:
            lo = mid
        else:
            hi = mid - 1
    return _compact(build(lo))


def dump_json_capped(data: Any, max_chars: int = MAX_CHARS) -> str:
    """Serialize data compactly, truncating the largest list field (or the
    top-level list) if the result would exceed max_chars, rather than ever
    returning an unbounded blob.
    """
    s = _compact(data)
    if len(s) <= max_chars:
        return s

    if isinstance(data, dict) and "next_page_token" in data:
        # A cut here would leave count/has_more/next_page_token describing rows
        # the caller never saw (PRD-22886). Paged tools use paged_json instead.
        return error_envelope(
            "result_too_large",
            "Result is too large to return in one piece; call again with a smaller max_results.",
            retryable=False,
        )

    if isinstance(data, list):
        return _truncate_list(data, max_chars, wrap_key="items")

    if isinstance(data, dict):
        list_keys = [k for k, v in data.items() if isinstance(v, list)]
        if list_keys:
            key = max(list_keys, key=lambda k: len(_compact(data[k])))
            items = data[key]
            lo, hi = 0, len(items)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                candidate = dict(data)
                candidate[key] = items[:mid]
                candidate["truncated"] = True
                candidate["truncated_field"] = key
                candidate["original_count"] = len(items)
                if len(_compact(candidate)) <= max_chars:
                    lo = mid
                else:
                    hi = mid - 1
            candidate = dict(data)
            candidate[key] = items[:lo]
            candidate["truncated"] = True
            candidate["truncated_field"] = key
            candidate["original_count"] = len(items)
            if "count" in candidate:
                candidate["count"] = lo
            candidate["note"] = (
                f"Result cut to {lo} of {len(items)} items to stay under the size limit; "
                "narrow the request (filters or a smaller limit) to see the rest."
            )
            return _compact(candidate)

    # Not list-shaped and still too big — return a short notice instead of
    # a giant unbounded string.
    return _compact(
        {
            "truncated": True,
            "note": f"Result too large ({len(s)} chars) to return in full and not list-shaped; narrow your query.",
        }
    )


def _truncate_list(items: list, max_chars: int, wrap_key: str) -> str:
    lo, hi = 0, len(items)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        candidate = {wrap_key: items[:mid], "truncated": True, "original_count": len(items)}
        if len(_compact(candidate)) <= max_chars:
            lo = mid
        else:
            hi = mid - 1
    return _compact({wrap_key: items[:lo], "truncated": True, "original_count": len(items)})


def error_envelope(
    code: str, message: str, retryable: bool, extra: dict[str, Any] | None = None
) -> str:
    """Additive, backward-compatible: when `extra` is omitted (every call
    site before PRD-20413), the output is byte-for-byte unchanged. When
    given, its keys are merged into the error object alongside code/
    message/retryable so a caller can branch on structured context
    (candidate lists, sibling file names, etc.) without parsing `message`.
    """
    error: dict[str, Any] = {"code": code, "message": message, "retryable": retryable}
    if extra:
        error.update(extra)
    return _compact({"error": error})
