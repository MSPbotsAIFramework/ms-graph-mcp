"""OData query option validator (BRIEF rule 3).

Every option is parsed (never passed through as unparsed text). Any property,
navigation, path segment or lambda target that ``withheld.is_withheld`` flags is
refused, so withheld values cannot be bisected through $filter/$orderby/$search/
$expand. Refusal messages are generic and never echo caller input.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from .withheld import is_withheld


class QueryRefused(ValueError):
    """The query is not permitted; the message never echoes the caller's text."""


@dataclass
class Validated:
    params: dict[str, str]


_MAX_TEXT = 8000
_MAX_DEPTH = 12
_MAX_TOKENS = 1500
_FORBIDDEN_EXTRA = {"skiptoken", "deltatoken", "apply", "format", "compute", "$skiptoken", "$deltatoken"}


def _refuse_prop(where: str) -> QueryRefused:
    return QueryRefused(f"property not permitted in {where}")


def _refuse_syntax(where: str) -> QueryRefused:
    return QueryRefused(f"invalid {where} expression")


def _clean(text: Any, where: str) -> str:
    if not isinstance(text, str):
        raise _refuse_syntax(where)
    if len(text) > _MAX_TEXT or any((ord(c) < 32 and c not in "\t\r\n") or ord(c) == 127 for c in text):
        raise _refuse_syntax(where)
    t = text.strip()
    if not t:
        raise _refuse_syntax(where)
    return t


def _blocked(name: str) -> bool:
    return is_withheld(name) or any(is_withheld(s) for s in re.split(r"[/.]", name))


def _split_top(s: str, sep: str, where: str) -> list[str]:
    """Split on ``sep`` outside single quotes and parentheses; unbalanced input is refused."""
    parts: list[str] = []
    cur: list[str] = []
    depth = 0
    inq = False
    for ch in s:
        if inq:
            cur.append(ch)
            if ch == "'":
                inq = False  # '' re-opens on the next char
            continue
        if ch == "'":
            inq = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                raise _refuse_syntax(where)
        elif ch == sep and depth == 0:
            parts.append("".join(cur))
            cur = []
            continue
        cur.append(ch)
    if inq or depth != 0:
        raise _refuse_syntax(where)
    parts.append("".join(cur))
    return parts


# ---------------------------------------------------------------- $filter / $orderby expressions

_TOKEN_RE = re.compile(
    r"""
    (?P<ws>[ \t\r\n]+)
  | (?P<str>'(?:[^']|'')*')
  | (?P<guid>[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}(?![\w]))
  | (?P<date>\d{4}-\d\d-\d\d(?:[Tt]\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:[Zz]|[+-]\d\d:\d\d)?)?(?![\w]))
  | (?P<num>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?(?![\w.]))
  | (?P<ident>[A-Za-z_$@][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)
  | (?P<p>[()/,:\-])
    """,
    re.VERBOSE | re.ASCII,
)

_KEYWORDS = {"and", "or", "not", "eq", "ne", "gt", "ge", "lt", "le", "in", "has", "add", "sub", "mul", "div", "divby", "mod"}
_CMP = {"eq", "ne", "gt", "ge", "lt", "le", "has", "in"}
_FUNCS = {
    "startswith", "endswith", "contains", "substring", "tolower", "toupper", "trim", "length", "indexof",
    "concat", "matchespattern", "year", "month", "day", "hour", "minute", "second", "date", "time", "now",
    "round", "floor", "ceiling", "cast", "isof", "fractionalseconds", "totaloffsetminutes", "totalseconds",
    "mindatetime", "maxdatetime", "hassubset", "hassubsequence",
}
_LITERAL_WORDS = {"true", "false", "null"}


def _tokenize(text: str, where: str) -> list[tuple[str, str]]:
    toks: list[tuple[str, str]] = []
    pos = 0
    while pos < len(text):
        m = _TOKEN_RE.match(text, pos)
        if not m:
            raise _refuse_syntax(where)
        pos = m.end()
        kind = m.lastgroup or ""
        if kind != "ws":
            toks.append((kind, m.group()))
            if len(toks) > _MAX_TOKENS:
                raise _refuse_syntax(where)
    return toks


class _Parser:
    def __init__(self, text: str, where: str) -> None:
        self.where = where
        self.toks = _tokenize(text, where)
        self.i = 0
        self.depth = 0

    # token helpers
    def _peek(self, k: int = 0) -> tuple[str, str]:
        j = self.i + k
        return self.toks[j] if j < len(self.toks) else ("end", "")

    def _next(self) -> tuple[str, str]:
        t = self._peek()
        self.i += 1
        return t

    def _is_p(self, ch: str, k: int = 0) -> bool:
        return self._peek(k) == ("p", ch)

    def _expect_p(self, ch: str) -> None:
        if not self._is_p(ch):
            raise _refuse_syntax(self.where)
        self.i += 1

    def _is_word(self, words: set[str] | frozenset[str], k: int = 0) -> bool:
        kind, txt = self._peek(k)
        return kind == "ident" and txt.lower() in words

    def _enter(self) -> None:
        self.depth += 1
        if self.depth > _MAX_DEPTH * 3:
            raise _refuse_syntax(self.where)

    def _name(self, name: str) -> None:
        if _blocked(name):
            raise _refuse_prop(self.where)

    # grammar
    def parse_filter(self) -> None:
        self._or()
        if self._peek()[0] != "end":
            raise _refuse_syntax(self.where)

    def parse_orderby(self) -> None:
        self._or()
        if self._is_word({"asc", "desc"}):
            self.i += 1
        if self._peek()[0] != "end":
            raise _refuse_syntax(self.where)

    def _or(self) -> None:
        self._and()
        while self._is_word({"or"}):
            self.i += 1
            self._and()

    def _and(self) -> None:
        self._not()
        while self._is_word({"and"}):
            self.i += 1
            self._not()

    def _not(self) -> None:
        if self._is_word({"not"}):
            self.i += 1
            self._enter()
            self._not()
            self.depth -= 1
            return
        self._cmp()

    def _cmp(self) -> None:
        self._add()
        while self._is_word(_CMP):
            op = self._next()[1].lower()
            if op == "in":
                if self._is_p("("):
                    self.i += 1
                    self._expr_list()
                else:
                    self._add()
            else:
                self._add()

    def _expr_list(self) -> None:
        # after '('
        if self._is_p(")"):
            self.i += 1
            return
        while True:
            self._or()
            if self._is_p(","):
                self.i += 1
                continue
            self._expect_p(")")
            return

    def _add(self) -> None:
        self._mul()
        while self._is_word({"add", "sub"}):
            self.i += 1
            self._mul()

    def _mul(self) -> None:
        self._unary()
        while self._is_word({"mul", "div", "divby", "mod"}):
            self.i += 1
            self._unary()

    def _unary(self) -> None:
        if self._is_p("-"):
            self.i += 1
            self._enter()
            self._unary()
            self.depth -= 1
            return
        self._primary()

    def _primary(self) -> None:
        kind, txt = self._next()
        if kind in ("str", "num", "date", "guid"):
            return
        if kind == "p" and txt == "(":
            self._enter()
            self._or()
            self._expect_p(")")
            self.depth -= 1
            return
        if kind != "ident":
            raise _refuse_syntax(self.where)
        low = txt.lower()
        if low in _LITERAL_WORDS and not self._is_p("("):
            return
        if low in _KEYWORDS or low in ("asc", "desc"):
            raise _refuse_syntax(self.where)
        if self._is_p("("):
            if low not in _FUNCS:
                raise _refuse_syntax(self.where)
            self.i += 1
            self._enter()
            self._expr_list()
            self.depth -= 1
            self._continue_path()
            return
        if low.startswith("$") and low != "$it":
            raise _refuse_syntax(self.where)
        self._name(txt)
        self._continue_path(txt)

    def _continue_path(self, head: str = "") -> None:
        path = [head] if head else []
        while self._is_p("/"):
            self.i += 1
            kind, txt = self._next()
            if kind != "ident":
                raise _refuse_syntax(self.where)
            low = txt.lower()
            if low in ("any", "all") and self._is_p("("):
                self.i += 1
                self._lambda()
                path.append(low)
                continue
            if self._is_p("("):
                raise _refuse_syntax(self.where)
            self._name(txt)
            path.append(txt)
            if _blocked("/".join(path)):
                raise _refuse_prop(self.where)

    def _lambda(self) -> None:
        # after "any(" / "all("
        if self._is_p(")"):
            self.i += 1
            return
        kind, var = self._next()
        if kind != "ident" or "." in var or not self._is_p(":"):
            raise _refuse_syntax(self.where)
        self._name(var)
        self.i += 1
        self._enter()
        self._or()
        self.depth -= 1
        self._expect_p(")")


def _filter(text: Any, where: str = "$filter") -> str:
    t = _clean(text, where)
    _split_top(t, ",", where)  # balanced quotes/parentheses
    try:
        _Parser(t, where).parse_filter()
    except RecursionError:
        raise _refuse_syntax(where) from None
    return t


def _orderby(text: Any, where: str = "$orderby") -> str:
    t = _clean(text, where)
    items = _split_top(t, ",", where)
    out = []
    for it in items:
        it = it.strip()
        if not it:
            raise _refuse_syntax(where)
        try:
            _Parser(it, where).parse_orderby()
        except RecursionError:
            raise _refuse_syntax(where) from None
        out.append(it)
    return ",".join(out)


# ---------------------------------------------------------------- $select / $expand

_SELECT_ITEM = re.compile(r"^(?:\*|[A-Za-z_@][\w.@]*(?:/[A-Za-z_@][\w.@]*)*(?:/\*)?)$", re.ASCII)
_NAV_HEAD = re.compile(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*(?:/(?:[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*|\$ref|\$count))*$", re.ASCII)


def _select(text: Any, where: str = "$select") -> str:
    t = _clean(text, where)
    out = []
    for it in t.split(","):
        it = it.strip()
        if not _SELECT_ITEM.match(it):
            raise _refuse_syntax(where)
        if it != "*" and (_blocked(it.rstrip("*").rstrip("/")) or is_withheld(it)):
            raise _refuse_prop(where)
        out.append(it)
    return ",".join(out)


def _int_opt(v: str, where: str, *, minimum: int = 0, allow_max: bool = False) -> str:
    v = v.strip()
    if allow_max and v.lower() == "max":
        return "max"
    if not re.fullmatch(r"\d{1,9}", v) or int(v) < minimum:
        raise _refuse_syntax(where)
    return v


def _bool_opt(v: str, where: str) -> str:
    v = v.strip().lower()
    if v not in ("true", "false"):
        raise _refuse_syntax(where)
    return v


_OPT_RE = re.compile(r"^\$([A-Za-z]+)\s*=(.*)$", re.DOTALL | re.ASCII)


def _expand(text: Any, where: str = "$expand", depth: int = 0) -> str:
    t = _clean(text, where)
    if depth > 4:
        raise _refuse_syntax(where)
    out = []
    for item in _split_top(t, ",", where):
        item = item.strip()
        if not item:
            raise _refuse_syntax(where)
        opts: str | None = None
        if "(" in item:
            idx = item.index("(")
            if not item.endswith(")"):
                raise _refuse_syntax(where)
            head, opts = item[:idx].strip(), item[idx + 1 : -1]
            _split_top(opts, ";", where)  # the first "(" must close at the very end
        else:
            head = item
        if not _NAV_HEAD.match(head):
            raise _refuse_syntax(where)
        if _blocked(head):
            raise _refuse_prop(where)
        if opts is None:
            out.append(head)
            continue
        parts = []
        for p in _split_top(opts, ";", where):
            p = p.strip()
            m = _OPT_RE.match(p)
            if not m:
                raise _refuse_syntax(where)
            name, val = m.group(1).lower(), m.group(2)
            if name == "select":
                v = _select(val, where)
            elif name == "filter":
                v = _filter(val, where)
            elif name == "orderby":
                v = _orderby(val, where)
            elif name == "expand":
                v = _expand(val, where, depth + 1)
            elif name in ("top", "skip"):
                v = _int_opt(val, where)
            elif name == "levels":
                v = _int_opt(val, where, minimum=1, allow_max=True)
            elif name == "count":
                v = _bool_opt(val, where)
            elif name == "search":
                v = _search(val, where)
            else:
                raise _refuse_syntax(where)
            parts.append(f"${name}={v}")
        out.append(f"{head}({';'.join(parts)})" if parts else head)
    return ",".join(out)


# ---------------------------------------------------------------- $search

_SCOPE_RE = re.compile(r"([A-Za-z_@][\w.@/]*)\s*(?::|=|<>|!=|<=|>=|<|>)", re.ASCII)


def _search(text: Any, where: str = "$search") -> str:
    t = _clean(text, where)
    if len(t) > 1000:
        raise _refuse_syntax(where)
    if t.replace('\\"', "").count('"') % 2:
        raise _refuse_syntax(where)
    norm = unicodedata.normalize("NFKC", t)
    for cand in {t, norm}:
        for m in _SCOPE_RE.finditer(cand):
            segments = [x for x in re.split(r"[/.]", m.group(1)) if x] + [m.group(1)]
            if any(_blocked(x) for x in segments):
                raise _refuse_prop(where)
    return t


# ---------------------------------------------------------------- entry point


def _as_text(v: Any, where: str) -> str | None:
    if v is None:
        return None
    if isinstance(v, (list, tuple)):
        if not all(isinstance(x, str) for x in v):
            raise _refuse_syntax(where)
        v = ",".join(x.strip() for x in v if x.strip())
    if not isinstance(v, str):
        raise _refuse_syntax(where)
    return v if v.strip() else None


def _to_int(v: Any, where: str) -> int:
    if isinstance(v, bool):
        raise _refuse_syntax(where)
    if isinstance(v, int):
        return v
    if isinstance(v, str) and re.fullmatch(r"\s*\d{1,9}\s*", v):
        return int(v)
    raise _refuse_syntax(where)


def _extra(op: Any, extra: dict | None, params: dict[str, str]) -> None:
    declared = {x.name: x for x in op.extra_query}
    extra = dict(extra or {})
    for k, v in extra.items():
        if not isinstance(k, str) or k not in declared or k.lower().lstrip("$") in _FORBIDDEN_EXTRA:
            raise QueryRefused("extra query parameter not supported by this operation")
        x = declared[k]
        if x.type == "integer":
            val = str(_to_int(v, "extra parameter"))
        elif x.type == "boolean":
            if isinstance(v, bool):
                val = "true" if v else "false"
            elif isinstance(v, str) and v.strip().lower() in ("true", "false"):
                val = v.strip().lower()
            else:
                raise QueryRefused("extra query parameter has the wrong type")
        else:
            if not isinstance(v, str) or any(ord(c) < 32 or ord(c) == 127 for c in v) or len(v) > 2000:
                raise QueryRefused("extra query parameter has the wrong type")
            val = v
        params[k] = val
    for name, x in declared.items():
        if x.required and name not in params:
            raise QueryRefused(f"required extra query parameter missing: {name}")


def validate(
    op: Any,
    *,
    select: Any = None,
    filter: Any = None,  # noqa: A002
    expand: Any = None,
    orderby: Any = None,
    search: Any = None,
    top: Any = None,
    skip: Any = None,
    count: Any = None,
    extra: dict | None = None,
) -> Validated:
    supported = set(op.query_options)
    params: dict[str, str] = {}

    def need(name: str) -> None:
        if name not in supported:
            raise QueryRefused("option not supported by this operation")

    s = _as_text(select, "$select")
    if s is not None:
        need("select")
        params["$select"] = _select(s)
    f = _as_text(filter, "$filter")
    if f is not None:
        need("filter")
        params["$filter"] = _filter(f)
    e = _as_text(expand, "$expand")
    if e is not None:
        need("expand")
        params["$expand"] = _expand(e)
    o = _as_text(orderby, "$orderby")
    if o is not None:
        need("orderby")
        params["$orderby"] = _orderby(o)
    q = _as_text(search, "$search") if not isinstance(search, (list, tuple)) else None
    if isinstance(search, (list, tuple)):
        raise _refuse_syntax("$search")
    if q is not None:
        need("search")
        params["$search"] = _search(q)
    if skip is not None:
        need("skip")
        n = _to_int(skip, "$skip")
        if n < 0:
            raise _refuse_syntax("$skip")
        params["$skip"] = str(n)
    if count is not None:
        if isinstance(count, str) and count.strip().lower() in ("true", "false"):
            count = count.strip().lower() == "true"
        if not isinstance(count, bool):
            raise _refuse_syntax("$count")
        if count:
            need("count")
            params["$count"] = "true"
    if top is not None:
        need("top")
        params["$top"] = str(max(1, min(999, _to_int(top, "$top"))))
    elif op.pageable and "top" in supported:
        params["$top"] = "100"
    _extra(op, extra, params)
    return Validated(params=params)


# ---------------------------------------------------------------- query-like POST bodies

_WORD_RE = re.compile(r"[\w@$.]+", re.UNICODE)
_UNICODE_ESC = re.compile(r"\\u([0-9a-fA-F]{4})|\\x([0-9a-fA-F]{2})")
_KQL_DYNAMIC = (
    "strcat", "column_ifexists", "make_string", "base64_decode", "unicode_codepoints", "externaldata",
    "invoke", "replace_string", "replace_regex", "translate", "url_decode", "parse_urlquery",
)


def _text_variants(text: str) -> set[str]:
    norm = unicodedata.normalize("NFKC", text)
    dec = _UNICODE_ESC.sub(lambda m: chr(int(m.group(1) or m.group(2), 16)), norm)
    return {text, norm, dec, unicodedata.normalize("NFKC", dec)}


def _text_has_withheld(text: str) -> bool:
    for v in _text_variants(text):
        for tok in _WORD_RE.findall(v):
            tok = tok.strip(".")
            if tok and _blocked(tok):
                return True
            if "_" in tok and any(is_withheld(p) for p in tok.split("_") if p):
                return True
    return False


def _walk_body(node: Any, depth: int = 0) -> bool:
    if depth > 30:
        return True
    if isinstance(node, dict):
        for k, v in node.items():
            if isinstance(k, str) and (_text_has_withheld(k)):
                return True
            if _walk_body(v, depth + 1):
                return True
        return False
    if isinstance(node, (list, tuple)):
        return any(_walk_body(x, depth + 1) for x in node)
    if isinstance(node, str):
        if _text_has_withheld(node):
            return True
        low = node.lower()
        return any(f in low for f in _KQL_DYNAMIC) and "|" in node
    return False


def check_body_query(op: Any, body: Any) -> None:
    """Refuse a request body whose text references withheld property or column names.

    Scans every key and string (search queryString, entityTypes, fields, getByIds
    ids/types, hunting ``Query``, filter/orderBy/select) for withheld names as whole
    words; KQL text that builds names dynamically is refused too.
    """
    if body is None:
        return
    if not isinstance(body, (dict, list)):
        raise QueryRefused("invalid request body")
    if _walk_body(body):
        raise QueryRefused("property not permitted in request body")
