import asyncio
from typing import Any

import httpx

from ._json import error_envelope

DEFAULT_BASE_URL = "https://graph.microsoft.com/v1.0"

_TIMEOUT = httpx.Timeout(connect=5.0, read=30.0, write=10.0, pool=5.0)
_RETRYABLE_STATUS = {429, 500, 502, 503, 504}
_MAX_RETRIES = 3
_MAX_BACKOFF_SECONDS = 20.0
# POST actions whose documented success is a bare 202 Accepted.
_BARE_202_SUFFIXES = ("/sendMail", "/cancel")

# One shared connection pool for the process lifetime. No credentials are
# ever stored on it — the access token is passed per-request via headers, so
# this is safe to share across tenants/requests (see server.py's contextvar-
# based token isolation, which is what actually keeps tenants apart).
_http_client: httpx.AsyncClient | None = None


def _get_http_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None:
        _http_client = httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=True)
    return _http_client


def get_http_client() -> httpx.AsyncClient:
    """The shared pool, for non-Graph fetches (send_mail's content_url)."""
    return _get_http_client()


# status_code -> (error code, retryable). status_code 0 means a network/
# connection-level failure (no response at all).
_STATUS_TO_CODE: dict[int, tuple[str, bool]] = {
    0: ("upstream_error", True),
    400: ("invalid_argument", False),
    401: ("unauthorized", False),
    403: ("unauthorized", False),
    404: ("not_found", False),
    422: ("invalid_argument", False),
    429: ("rate_limited", True),
}


def _classify(status_code: int) -> tuple[str, bool]:
    if status_code in _STATUS_TO_CODE:
        return _STATUS_TO_CODE[status_code]
    if status_code >= 500:
        return "upstream_error", True
    return "invalid_argument", False


UNKNOWN_OUTCOME_NOTE = (
    "The change may already have been carried out ({why}). Check the current "
    "state first (read the object back); do not send it again blindly."
)
NOT_CARRIED_OUT_NOTE = (
    "The change was not carried out: Microsoft Graph throttled the request "
    "(HTTP 429){wait}. It can be sent again after a short wait."
)


def unknown_outcome_message(why: str) -> str:
    return UNKNOWN_OUTCOME_NOTE.format(why=why)


class GraphError(Exception):
    """`outcome_unknown` is set only on a change (POST/PATCH/PUT/DELETE) whose
    result cannot be known: the message then says the change may already have
    been carried out, and the envelope is never retryable."""

    def __init__(self, status_code: int, message: str, outcome_unknown: bool = False):
        self.status_code = status_code
        self.message = message
        self.outcome_unknown = outcome_unknown
        super().__init__(f"Graph API error {status_code}: {message}")

    @property
    def retryable(self) -> bool:
        if self.outcome_unknown:
            return False
        return _classify(self.status_code)[1]

    def item_extra(self) -> dict[str, bool]:
        """`retryable` for per-item error dicts, only where the wording matters
        (unknown outcome, 429); other items keep their existing shape."""
        if self.outcome_unknown or self.status_code == 429:
            return {"retryable": self.retryable}
        return {}

    def to_envelope(self) -> str:
        if self.outcome_unknown:
            return error_envelope("upstream_error", self.message, False)
        code, retryable = _classify(self.status_code)
        return error_envelope(code, self.message, retryable)


class GraphClient:
    """Async httpx client wrapping the Microsoft Graph REST API.

    Reuses the module-level connection pool (see _get_http_client) across
    every call made through this instance, rather than opening a new
    connection per request.
    """

    def __init__(self, access_token: str, base_url: str = DEFAULT_BASE_URL):
        self._token = access_token
        self._base_url = base_url.rstrip("/")

    @property
    def token(self) -> str:
        """The caller's own bearer token, read-only (PRD-22034 D2) -- lets
        _common.py tell a genuinely missing scope apart from a 403 for any
        other reason, without reaching into a private attribute."""
        return self._token

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
        }

    def _clean_params(self, params: dict | None) -> dict:
        if not params:
            return {}
        return {k: v for k, v in params.items() if v is not None}

    async def get(
        self, path: str, params: dict | None = None, extra_headers: dict[str, str] | None = None
    ) -> Any:
        return await self._request("GET", path, params=params, extra_headers=extra_headers)

    async def post(
        self,
        path: str,
        body: Any = None,
        extra_headers: dict[str, str] | None = None,
    ) -> Any:
        return await self._request("POST", path, json_body=body, extra_headers=extra_headers)

    async def patch(self, path: str, body: Any = None) -> Any:
        return await self._request("PATCH", path, json_body=body)

    async def put(self, path: str, body: Any = None) -> Any:
        return await self._request("PUT", path, json_body=body)

    async def delete(self, path: str) -> Any:
        return await self._request("DELETE", path)

    async def get_content(self, path: str) -> bytes:
        """Fetch a drive item's raw `/content` bytes — not JSON, so this
        bypasses _parse_body entirely. Used for reading file content, where
        the response body IS the file, not a Graph resource envelope.
        """
        return await self._request("GET", path, raw=True)

    async def put_content(self, path: str, data: bytes, content_type: str) -> Any:
        """Upload a drive item's raw `/content` bytes — not JSON. Graph's
        simple-upload endpoint (this one) accepts the file body directly and
        is only valid for files up to 4MB; larger files need an upload
        session, not implemented here.
        """
        return await self._request("PUT", path, raw_body=data, content_type=content_type)

    async def _request(
        self,
        method: str,
        path: str,
        params: dict | None = None,
        json_body: Any = None,
        raw_body: bytes | None = None,
        content_type: str | None = None,
        raw: bool = False,
        extra_headers: dict[str, str] | None = None,
    ) -> Any:
        if method != "GET":
            return await self._send_change(
                method,
                path,
                json_body=json_body,
                raw_body=raw_body,
                content_type=content_type,
                extra_headers=extra_headers,
            )
        client = _get_http_client()
        # An absolute URL (e.g. an @odata.nextLink page cursor) is used as-is;
        # a relative path is resolved against the base URL.
        url = path if path.startswith("http") else f"{self._base_url}{path}"
        headers = self._headers()
        if content_type is not None:
            headers["Content-Type"] = content_type
        if extra_headers:
            headers.update(extra_headers)
        params = self._clean_params(params)

        last_exc: Exception | None = None
        for attempt in range(_MAX_RETRIES + 1):
            try:
                resp = await client.request(
                    method,
                    url,
                    headers=headers,
                    params=params,
                    json=json_body if raw_body is None else None,
                    content=raw_body,
                )
            except httpx.RequestError as e:
                last_exc = e
                if attempt < _MAX_RETRIES:
                    await asyncio.sleep(min(2**attempt, _MAX_BACKOFF_SECONDS))
                    continue
                raise GraphError(0, f"{e or type(e).__name__} (url={url})") from e

            if resp.status_code in _RETRYABLE_STATUS and attempt < _MAX_RETRIES:
                delay = self._retry_delay(resp, attempt)
                await asyncio.sleep(delay)
                continue

            self._raise_for_status(resp)
            return resp.content if raw else self._parse_body(resp)

        # Unreachable in practice (loop always returns or raises above), but
        # keeps type checkers happy and guards against future edits.
        if last_exc:
            raise GraphError(0, f"{last_exc}") from last_exc
        raise GraphError(0, "request failed with no response")

    async def _send_change(
        self,
        method: str,
        path: str,
        json_body: Any = None,
        raw_body: bytes | None = None,
        content_type: str | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> Any:
        """POST/PATCH/PUT/DELETE: sent exactly once, redirects not followed.
        Only 204, or a 2xx with a JSON body, is success. The two actions that
        document a bare 202 Accepted as their only success (sendMail, event
        cancel) may also succeed that way."""
        client = _get_http_client()
        url = path if path.startswith("http") else f"{self._base_url}{path}"
        headers = self._headers()
        if content_type is not None:
            headers["Content-Type"] = content_type
        if extra_headers:
            headers.update(extra_headers)
        try:
            resp = await client.request(
                method,
                url,
                headers=headers,
                json=json_body if raw_body is None else None,
                content=raw_body,
                follow_redirects=False,
            )
        except httpx.HTTPError as e:
            raise GraphError(
                0,
                unknown_outcome_message(f"no complete response: {type(e).__name__}"),
                outcome_unknown=True,
            ) from e

        status = resp.status_code
        if status == 429:
            retry_after = resp.headers.get("Retry-After")
            wait = f"; Retry-After {retry_after}s" if retry_after else ""
            raise GraphError(429, NOT_CARRIED_OUT_NOTE.format(wait=wait))
        if 300 <= status < 400:
            raise GraphError(
                status,
                unknown_outcome_message(f"Graph answered with a redirect, HTTP {status}"),
                outcome_unknown=True,
            )
        if status == 408 or status >= 500:
            raise GraphError(
                status,
                unknown_outcome_message(
                    f"HTTP {status}: {self._error_text(resp)}"
                ),
                outcome_unknown=True,
            )
        if status >= 400:
            self._raise_for_status(resp)
        if status == 204:
            return None
        if not resp.content:
            if status == 202 and method == "POST" and url.endswith(_BARE_202_SUFFIXES):
                return None
            raise GraphError(
                status,
                unknown_outcome_message(f"HTTP {status} with an empty body"),
                outcome_unknown=True,
            )
        try:
            return resp.json()
        except ValueError as e:
            raise GraphError(
                status,
                unknown_outcome_message(f"HTTP {status} with a body that is not JSON"),
                outcome_unknown=True,
            ) from e

    @staticmethod
    def _error_text(resp: httpx.Response) -> str:
        try:
            detail = resp.json()
            if isinstance(detail, dict) and isinstance(detail.get("error"), dict):
                return str(detail["error"].get("message") or detail)[:300]
            return str(detail)[:300]
        except ValueError:
            return (resp.text or "no body")[:300]

    def _retry_delay(self, resp: httpx.Response, attempt: int) -> float:
        retry_after = resp.headers.get("Retry-After")
        if retry_after:
            try:
                return min(float(retry_after), _MAX_BACKOFF_SECONDS)
            except ValueError:
                pass
        return min(2**attempt, _MAX_BACKOFF_SECONDS)

    def _parse_body(self, resp: httpx.Response) -> Any:
        if resp.status_code == 204 or not resp.content:
            return None
        try:
            return resp.json()
        except ValueError:
            return {"raw_response": resp.text}

    def _raise_for_status(self, resp: httpx.Response) -> None:
        if resp.status_code >= 400:
            try:
                detail = resp.json()
                # Graph error shape: {"error": {"code": "...", "message": "..."}}
                if isinstance(detail, dict):
                    msg = detail.get("error", {}).get("message") or str(detail)
                else:
                    msg = str(detail)
            except ValueError:
                msg = resp.text
            raise GraphError(resp.status_code, msg)
