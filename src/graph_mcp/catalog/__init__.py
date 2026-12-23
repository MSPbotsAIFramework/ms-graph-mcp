"""Graph v1.0 operation catalog (built by catalog/build.py, loaded lazily).

    from graph_mcp.catalog import get
    cat = get()
    cat.ops["users.user.assignLicense"]      # Op
    cat.search("assign license", domain="users")

Data lives in catalog/data/: index.json.gz (ids per domain, counts), ops-<domain>.json.gz
(loaded on first use of that domain), schemas.json.gz, search.json.gz (light rows for search,
loaded on first search) and aliases.json.gz (folded operation id -> primary id).
"""
from __future__ import annotations

import gzip
import json
import re
import threading
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).parent / "data"

CATEGORIES = ("read", "read_restricted", "write", "delete")


@dataclass(frozen=True, slots=True)
class XParam:
    """An extra (non-$) query parameter declared by an operation."""

    name: str
    type: str = "string"  # string | integer | boolean
    required: bool = False

    def __getitem__(self, key: str) -> Any:  # also reachable with the record keys n / t / r
        return {"n": self.name, "t": self.type, "r": self.required}[key]


@dataclass(frozen=True, slots=True)
class Op:
    id: str
    method: str
    path: str  # canonical template, e.g. /users/{user-id}/messages
    summary: str
    domain: str
    category: str  # read | read_restricted | write | delete
    secret: bool = False
    risk: str | None = None
    path_params: tuple[str, ...] = ()
    query_options: tuple[str, ...] = ()  # subset of select filter expand orderby search top skip count
    extra_query: tuple[XParam, ...] = ()
    body_schema: str | None = None  # key for Catalog.schema()
    body_required: bool = False
    request_kind: str | None = None  # json | binary | None
    response_kind: str = "json"  # json | binary | none | count
    pageable: bool = False
    lro: bool = False
    doc_url: str | None = None
    alt: tuple[str, ...] = ()  # duplicate paths folded into this op
    eventual: bool = False  # Graph wants ConsistencyLevel: eventual for advanced queries

    @property
    def tool(self) -> str:
        return f"graph_{self.domain}_{self.category}"

    @classmethod
    def from_record(cls, r: dict) -> Op:
        return cls(
            id=r["id"], method=r["m"], path=r["p"], summary=r.get("s", ""), domain=r["dom"],
            category=r["cat"], secret=bool(r.get("secret")), risk=r.get("risk"),
            path_params=tuple(r.get("pp") or ()), query_options=tuple(r.get("qo") or ()),
            extra_query=tuple(XParam(x["n"], x.get("t", "string"), bool(x.get("r"))) for x in r.get("xq") or ()),
            body_schema=r.get("body"), body_required=bool(r.get("body_req")), request_kind=r.get("req"),
            response_kind=r.get("resp") or "json", pageable=bool(r.get("page")), lro=bool(r.get("lro")),
            doc_url=r.get("doc"), alt=tuple(r.get("alt") or ()), eventual=bool(r.get("ev")),
        )


def _read_gz(path: Path) -> Any:
    with gzip.open(path, "rb") as fh:
        return json.loads(fh.read())


# ---------------------------------------------------------------- search

_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
_STOP = frozenset({"a", "an", "the", "of", "for", "to", "in", "and", "or", "with", "by", "from"})


def _norm(word: str) -> str:
    w = word.lower()
    if len(w) > 3 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def _words(text: str) -> list[str]:
    return [_norm(w) for w in _WORD.findall(text)]


class _Row:
    __slots__ = ("id", "method", "path", "domain", "category", "id_t", "sum_t", "path_t", "tail_t", "alt_t",
                 "depth", "plain")

    def __init__(self, row: list):
        self.id, self.method, self.path, summary, self.domain, self.category, alt_words = row
        self.id_t = set(_words(self.id))
        self.sum_t = set(_words(summary))
        segs = [s for s in self.path.split("/") if s and not s.startswith("{")]
        self.path_t = set(_words(" ".join(segs)))
        self.tail_t = set(_words(segs[-1])) if segs else set()
        self.alt_t = set(_words(alt_words))
        self.depth = self.path.count("/")
        self.plain = not any(s.startswith("$") for s in segs)  # not a $count / $value / $ref helper


def _field_score(q: str, tokens: set[str], weight: float) -> float:
    if q in tokens:
        return weight
    if len(q) >= 3 and any(t.startswith(q) for t in tokens):
        return weight / 2
    return 0.0


def _score(rows_q: list[str], row: _Row, helpers: bool) -> tuple[float, int]:
    """(score, matched token count); every query token is scored against all fields."""
    total = 0.0
    hit = 0
    unmatched = set(row.id_t)
    for q in rows_q:
        parts = [_field_score(q, row.id_t, 3), _field_score(q, row.sum_t, 2), _field_score(q, row.path_t, 3),
                 _field_score(q, row.tail_t, 3.5), _field_score(q, row.alt_t, 1)]
        best = max(parts)
        if best:
            hit += 1
            total += best + 0.25 * (sum(1 for x in parts if x) - 1)
            unmatched = {t for t in unmatched if not (t == q or (len(q) >= 3 and t.startswith(q)))}
    total -= 1.0 * len(unmatched)  # prefer ops whose id says little more than the query
    if hit and not helpers and not row.plain:
        total -= 1.0
    return total - row.depth * 0.05, hit


class _Ops(Mapping):
    """Lazy id -> Op mapping; a domain file is read when one of its ops is first asked for."""

    def __init__(self, cat: Catalog):
        self._c = cat

    def __getitem__(self, op_id: str) -> Op:
        op = self._c.get(op_id)
        if op is None:
            raise KeyError(op_id)
        return op

    def __contains__(self, op_id: object) -> bool:
        return op_id in self._c._dom_of

    def __iter__(self) -> Iterator[str]:
        return iter(self._c._dom_of)

    def __len__(self) -> int:
        return len(self._c._dom_of)


class Catalog:
    def __init__(self, data_dir: Path | str | None = None):
        self.data_dir = Path(data_dir) if data_dir else DATA_DIR
        self._lock = threading.RLock()
        index = _read_gz(self.data_dir / "index.json.gz")
        self.count: int = index["count"]
        self._domains: dict[str, dict[str, int]] = index["domains"]
        self._dom_of: dict[str, str] = {i: d for d, ids in index["ids"].items() for i in ids}
        self._by_dom: dict[str, dict[str, Op]] = {}
        self._schemas: dict[str, dict] | None = None
        self._aliases: dict[str, str] | None = None
        self._raw: list[list] | None = None
        self._hay: list[str] = []
        self._row_cache: dict[int, _Row] = {}
        self.ops = _Ops(self)

    # -- lookups
    def _load_domain(self, domain: str) -> dict[str, Op]:
        with self._lock:
            ops = self._by_dom.get(domain)
            if ops is None:
                recs = _read_gz(self.data_dir / f"ops-{domain}.json.gz")
                ops = {r["id"]: Op.from_record(r) for r in recs}
                self._by_dom[domain] = ops
            return ops

    def get(self, op_id: str) -> Op | None:
        dom = self._dom_of.get(op_id)
        return self._load_domain(dom).get(op_id) if dom else None

    def domain_of(self, op_id: str) -> str | None:
        return self._dom_of.get(op_id)

    def by_domain(self, domain: str) -> list[Op]:
        if domain not in self._domains:
            return []
        return list(self._load_domain(domain).values())

    def by_tool(self, domain: str, category: str) -> list[Op]:
        return [o for o in self.by_domain(domain) if o.category == category]

    def domains(self) -> dict[str, dict[str, int]]:
        """{domain: {category: op count}}"""
        return {d: dict(c) for d, c in self._domains.items()}

    def schema(self, name: str) -> dict:
        """Slim body schema by key (see build.Slimmer); {} when unknown."""
        with self._lock:
            if self._schemas is None:
                self._schemas = _read_gz(self.data_dir / "schemas.json.gz")
        return self._schemas.get(name) or {}

    def alias_of(self, op_id: str) -> str | None:
        """Primary operation id for an id of a folded duplicate path (e.g. a `me.*` id)."""
        with self._lock:
            if self._aliases is None:
                path = self.data_dir / "aliases.json.gz"
                self._aliases = _read_gz(path) if path.exists() else {}
        return self._aliases.get(op_id)

    # -- search
    def _search_data(self) -> tuple[list[list], list[str]]:
        with self._lock:
            if self._raw is None:
                raw = _read_gz(self.data_dir / "search.json.gz")
                self._hay = [f"{r[0]} {r[3]} {r[2]} {r[6]}".lower() for r in raw]
                self._raw = raw
            return self._raw, self._hay

    def _row(self, i: int) -> _Row:
        row = self._row_cache.get(i)
        if row is None:
            row = self._row_cache[i] = _Row(self._raw[i])
        return row

    def search(self, text: str, domain: str | None = None, category: str | None = None,
               method: str | None = None, limit: int = 20) -> list[Op]:
        """Token search over id, summary and path (plurals folded, prefixes count half).

        All words must match; if nothing matches every word, ops matching at least half of them
        are returned. Ranking: score, then shallower path, then id (deterministic).
        """
        limit = max(0, int(limit))
        method = method.upper() if method else None
        raw, hay = self._search_data()
        words = _words(text or "")
        q = [w for w in dict.fromkeys(words) if w not in _STOP] or list(dict.fromkeys(words))
        idx = [i for i, r in enumerate(raw)
               if (not domain or r[4] == domain) and (not category or r[5] == category)
               and (not method or r[1] == method)]
        if not q:
            ranked = sorted(idx, key=lambda i: (raw[i][2].count("/"), raw[i][0]))
        else:
            helpers = any(w in ("count", "value", "ref") for w in q)
            stems = [w[: max(3, len(w) - 2)] for w in q]  # cheap pre-filter, exact scoring below
            need = len(q)
            found = [(i, sum(1 for st in stems if st in hay[i])) for i in idx]
            for want in (need, (need + 1) // 2):
                scored = []
                for i, n in found:
                    if n >= want:
                        row = self._row(i)
                        sc, hit = _score(q, row, helpers)
                        if hit >= want:
                            scored.append((sc, hit, row))
                if scored or want == (need + 1) // 2:
                    break
            scored.sort(key=lambda t: (-t[0], -t[1], t[2].depth, len(t[2].id), t[2].id))
            ranked = [t[2].id for t in scored]
            out = [self.get(i) for i in ranked[:limit]]
            return [o for o in out if o is not None]
        out = [self.get(raw[i][0]) for i in ranked[:limit]]
        return [o for o in out if o is not None]


_cache: Catalog | None = None
_cache_lock = threading.Lock()


def get(data_dir: Path | str | None = None) -> Catalog:
    """Process-wide Catalog (built lazily on first call). A data_dir returns a fresh, uncached one."""
    global _cache
    if data_dir is not None:
        return Catalog(data_dir)
    with _cache_lock:
        if _cache is None:
            _cache = Catalog()
        return _cache


def reset() -> None:
    """Drop the cached catalog (tests)."""
    global _cache
    with _cache_lock:
        _cache = None
