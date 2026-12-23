"""Build the operation catalog data files from the Microsoft Graph v1.0 OpenAPI spec.

    python -m graph_mcp.catalog.build SPEC OUTDIR [--docs PATH]

Writes ops-<domain>.json.gz, schemas.json.gz, index.json.gz, search.json.gz and
aliases.json.gz into OUTDIR and the duplicate-path table (docs/graph-duplicate-paths.md).
Domain and category come from catalog.domains / catalog.categories (imported lazily).
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib
import json
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

METHODS = ("get", "post", "put", "patch", "delete")
QUERY_OPTIONS = ("select", "filter", "expand", "orderby", "search", "top", "skip", "count")
SUMMARY_MAX = 140
DATA_VERSION = 1

# Data file names (shared with the loader in catalog/__init__.py).
INDEX_FILE = "index.json.gz"
SEARCH_FILE = "search.json.gz"
ALIASES_FILE = "aliases.json.gz"
SCHEMAS_FILE = "schemas.json.gz"


def ops_file(domain: str) -> str:
    return f"ops-{domain}.json.gz"


# ---------------------------------------------------------------- spec helpers

def load_spec(path: str | Path) -> dict:
    import yaml

    with open(path, "rb") as fh:
        return yaml.load(fh, Loader=yaml.CSafeLoader)


def _ref_name(ref: str) -> str:
    return ref.rsplit("/", 1)[-1]


def _dumps(obj: Any) -> str:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=True)


class Spec:
    """Resolves $ref into components."""

    def __init__(self, doc: dict):
        comp = doc.get("components") or {}
        self.schemas: dict = comp.get("schemas") or {}
        self.responses: dict = comp.get("responses") or {}
        self.parameters: dict = comp.get("parameters") or {}
        self.request_bodies: dict = comp.get("requestBodies") or {}
        self.paths: dict = doc.get("paths") or {}

    @staticmethod
    def deref(obj: Any, table: dict) -> Any:
        hops = 0
        while isinstance(obj, dict) and "$ref" in obj and hops < 10:
            obj = table.get(_ref_name(obj["$ref"])) or {}
            hops += 1
        return obj

    def params(self, item: dict, op: dict) -> list[dict]:
        """Path-level + op-level parameters, refs resolved, op level wins."""
        merged: dict[tuple[str, str], dict] = {}
        for src in (item.get("parameters") or [], op.get("parameters") or []):
            for p in src:
                p = self.deref(p, self.parameters)
                if isinstance(p, dict) and p.get("name") and p.get("in"):
                    merged[(p["in"], p["name"])] = p
        return list(merged.values())

    def request_body(self, op: dict) -> dict:
        return self.deref(op.get("requestBody"), self.request_bodies) or {}

    def ok_response(self, op: dict) -> tuple[str | None, dict]:
        for code, r in (op.get("responses") or {}).items():
            if str(code)[0] == "2":
                return str(code), self.deref(r, self.responses) or {}
        return None, {}


# ---------------------------------------------------------------- slim schemas

_MAX_NESTED = 30
_MAX_ENUM = 40
_MAX_DERIVED = 300
_FORMATS = {"date-time", "date", "uuid", "byte", "binary", "duration", "time"}
_TYPES = ("string", "integer", "number", "boolean", "object", "array")


class Slimmer:
    """Turns spec schemas into the small form stored in schemas.json.gz.

    Slim schema: {"t": type, "req": [names], "p": {prop: spec}, "d": [derived schema names]}.
    Prop spec keys: t (type), e (enum), f (format), o (nested property names), r (named schema),
    i (item type), io (item nested names), ir (item named schema), ro (read only).
    `@odata.*` properties are left out; `@odata.type` is never reported as required.
    """

    def __init__(self, spec: Spec):
        self.s = spec
        self._flat: dict[str, dict] = {}
        self.derived: dict[str, list[str]] = defaultdict(list)
        for name, sch in spec.schemas.items():
            for member in (sch or {}).get("allOf") or []:
                if isinstance(member, dict) and "$ref" in member:
                    self.derived[_ref_name(member["$ref"])].append(name)

    @staticmethod
    def _empty() -> dict:
        return {"type": None, "props": {}, "req": [], "enum": None, "format": None,
                "items": None, "name": None, "ro": False}

    def _merge(self, out: dict, m: dict) -> None:
        out["props"].update(m["props"])
        out["req"].extend(r for r in m["req"] if r not in out["req"])
        for k in ("type", "enum", "format", "items"):
            if m[k] is not None:
                out[k] = m[k]

    def flatten(self, sch: Any, stack: tuple = ()) -> dict:
        """Follow refs and merge allOf into one flat description."""
        out = self._empty()
        if not isinstance(sch, dict):
            return out
        if "$ref" in sch:
            n = _ref_name(sch["$ref"])
            if n in self._flat:
                return self._flat[n]
            if n in stack:
                out["name"] = n
                return out
            res = self.flatten(self.s.schemas.get(n), stack + (n,))
            res = dict(res, name=n)
            if not stack:
                self._flat[n] = res
            return res
        for member in sch.get("allOf") or []:
            self._merge(out, self.flatten(member, stack))
        for key in ("anyOf", "oneOf"):
            members = [x for x in sch.get(key) or [] if not (isinstance(x, dict) and x.get("type") == "null")]
            if members and not sch.get("type"):
                m = self.flatten(members[0], stack)
                self._merge(out, m)
                out["name"] = m["name"]
        for pname, praw in (sch.get("properties") or {}).items():
            out["props"][pname] = praw
        for r in sch.get("required") or []:
            if r not in out["req"]:
                out["req"].append(r)
        for k, key in (("type", "type"), ("enum", "enum"), ("format", "format"), ("items", "items")):
            if sch.get(key):
                out[k] = sch[key]
        if sch.get("readOnly"):
            out["ro"] = True
        if out["type"] is None and out["props"]:
            out["type"] = "object"
        return out

    @staticmethod
    def _names(flat: dict) -> list[str]:
        return [n for n in flat["props"] if not n.startswith("@")][:_MAX_NESTED]

    @staticmethod
    def _typ(flat: dict) -> str:
        t = flat["type"] or ("object" if flat["props"] else "string")
        return t if t in _TYPES else "string"

    def prop(self, raw: Any) -> dict:
        flat = self.flatten(raw)
        spec: dict = {"t": self._typ(flat)}
        if flat["ro"]:
            spec["ro"] = 1
        if flat["enum"]:
            spec["e"] = [v for v in flat["enum"] if v is not None][:_MAX_ENUM]
        if flat["format"] in _FORMATS:
            spec["f"] = flat["format"]
        if spec["t"] == "object":
            names = self._names(flat)
            if names:
                spec["o"] = names
            if flat["name"]:
                spec["r"] = flat["name"]
        elif spec["t"] == "array":
            it = self.flatten(flat["items"])
            spec["i"] = self._typ(it)
            if spec["i"] == "object":
                names = self._names(it)
                if names:
                    spec["io"] = names
                if it["name"]:
                    spec["ir"] = it["name"]
            elif it["enum"]:
                spec["e"] = [v for v in it["enum"] if v is not None][:_MAX_ENUM]
        return spec

    def slim(self, sch: Any) -> dict:
        flat = self.flatten(sch)
        out: dict = {"t": self._typ(flat)}
        req = [r for r in flat["req"] if not r.startswith("@") and r in flat["props"]]
        if req:
            out["req"] = req
        props = {n: p for n, p in flat["props"].items() if not n.startswith("@")}
        if props:
            out["p"] = {n: self.prop(p) for n, p in props.items()}
        elif out["t"] == "array":
            out["i"] = self._typ(self.flatten(flat["items"]))
        if flat["enum"]:
            out["e"] = flat["enum"][:_MAX_ENUM]
        if flat["format"] in _FORMATS:
            out["f"] = flat["format"]
        return out

    def named(self, name: str) -> dict:
        """Slim form of a named schema, with its direct derived types."""
        out = self.slim({"$ref": f"#/components/schemas/{name}"})
        kids = sorted(self.derived.get(name, ()))
        if kids:
            if len(kids) <= _MAX_DERIVED:
                out["d"] = kids
            else:
                out["open"] = 1
        return out


class SchemaStore:
    """Collects the slim schemas used by request bodies (each stored once)."""

    def __init__(self, slimmer: Slimmer):
        self.sl = slimmer
        self.store: dict[str, dict] = {}

    def _add_named(self, name: str, depth: int) -> None:
        if name in self.store or name not in self.sl.s.schemas:
            return
        sch = self.sl.named(name)
        self.store[name] = sch
        for kid in sch.get("d", ()):
            self._add_named(kid, 0)
        if depth > 0:
            for p in (sch.get("p") or {}).values():
                for key in ("r", "ir"):
                    if p.get(key):
                        self._add_named(p[key], depth - 1)

    def body_key(self, sch: Any) -> str | None:
        """Store the body schema and return its key (schema name, or ~hash for inline ones)."""
        if not isinstance(sch, dict) or not sch:
            return None
        if "$ref" in sch:
            name = _ref_name(sch["$ref"])
            if name not in self.sl.s.schemas:
                return None
            self._add_named(name, 1)
            return name
        slim = self.sl.slim(sch)
        key = "~" + hashlib.sha1(_dumps(slim).encode()).hexdigest()[:10]
        if key not in self.store:
            self.store[key] = slim
            for p in (slim.get("p") or {}).values():
                for k in ("r", "ir"):
                    if p.get(k):
                        self._add_named(p[k], 0)
        return key


# ---------------------------------------------------------------- op extraction

_PATH_PARAM_RE = re.compile(r"\{([^}]+)\}")


def _short(text: str | None, fallback: str) -> str:
    s = " ".join((text or "").split()) or fallback
    return s if len(s) <= SUMMARY_MAX else s[: SUMMARY_MAX - 3].rstrip() + "..."


def _qtype(schema: dict | None) -> str:
    t = (schema or {}).get("type")
    return t if t in ("integer", "boolean") else "string"


def extract_params(spec: Spec, item: dict, op: dict, path: str) -> dict:
    """Path params (template order), supported $ options, extra query params."""
    declared = spec.params(item, op)
    qo: list[str] = []
    xq: list[dict] = []
    for p in declared:
        if p["in"] != "query":
            continue
        n = p["name"]
        if n.startswith("$") and n[1:] in QUERY_OPTIONS:
            qo.append(n[1:])
        else:
            xq.append({"n": n, "t": _qtype(p.get("schema")), "r": bool(p.get("required"))})
    qo.sort(key=QUERY_OPTIONS.index)
    xq.sort(key=lambda x: x["n"])
    eventual = any(p["in"] == "header" and p["name"].lower() == "consistencylevel" for p in declared)
    return {"pp": _PATH_PARAM_RE.findall(path), "qo": qo, "xq": xq, "ev": eventual}


def request_kind(spec: Spec, op: dict) -> tuple[str | None, Any]:
    """('json', schema) | ('binary', None) | (None, None)."""
    content = spec.request_body(op).get("content") or {}
    if not content:
        return None, None
    if "application/json" in content:
        return "json", (content["application/json"] or {}).get("schema")
    ct, body = next(iter(content.items()))
    schema = (body or {}).get("schema") or {}
    if ct == "application/octet-stream" or ct.startswith("image/") or schema.get("format") == "binary":
        return "binary", None
    return "json", schema


def response_kind(spec: Spec, op: dict) -> str:
    _, resp = spec.ok_response(op)
    content = resp.get("content") or {}
    if not content:
        return "none"
    if "application/json" in content:
        return "json"
    if "text/plain" in content:
        schema = (content["text/plain"] or {}).get("schema") or {}
        target = spec.deref(schema, spec.schemas) or {}
        if _ref_name(schema.get("$ref", "")) == "ODataCountResponse" or target.get("type") in ("integer", "number"):
            return "count"
        return "json"
    return "binary"


def docs_url(op: dict) -> str | None:
    return (op.get("externalDocs") or {}).get("url") or None


# ---------------------------------------------------------------- duplicate paths

def excluded(path: str) -> bool:
    """$batch and webhook subscriptions (need a public callback) are not in the catalog.

    Webhook subscriptions: /subscriptions and every nested `.../subscriptions` collection
    (drive items, lists, shares). `/directory/subscriptions` is commerce data and stays.
    """
    if "$batch" in path or path == "/subscriptions" or path.startswith("/subscriptions/"):
        return True
    return bool(_WEBHOOK_SUBS.search(path)) and not path.startswith("/directory/subscriptions")


_WEBHOOK_SUBS = re.compile(r"/subscriptions(/|$)")


_NESTED_KEY = re.compile(r"^\{[^}]*\d\}$")


def _collapse_recursion(path: str) -> set[str]:
    """Paths reachable by dropping `/<segment>/{x-idN}` pairs (recursive nesting such as
    childFolders/{mailFolder-id1}); the digit suffix is how the spec marks the nested level."""
    out: set[str] = set()
    todo = [path.split("/")]
    while todo:
        segs = todo.pop()
        for i in range(2, len(segs)):
            if _NESTED_KEY.match(segs[i]):
                nxt = segs[: i - 1] + segs[i + 1:]
                key = "/".join(nxt)
                if key not in out:
                    out.add(key)
                    todo.append(nxt)
    return out


class Folder:
    """Maps a (path, method) to its primary (path, method) when the operations are identical.

    Identical means: apart from the path parameters, same method, query parameters,
    request body and success response definition (and same pageable flag / operation type).
    """

    RULES = [
        ("me", "`/me/...` -> `/users/{user-id}/...` (signed-in user alias); when the two differ only in optional non-`$` query parameters (`includeHiddenMessages`, `includeHiddenFolders`) the fold still happens and the primary op declares them as optional extra query parameters"),
        ("alt-key", "alternate key `/users(userPrincipalName='{..}')` style -> `/users/{user-id}`"),
        ("calendar", "`/users|groups/{id}/calendar/events|calendarView` -> `/users|groups/{id}/events|calendarView` (default calendar alias)"),
        ("drive", "`/users|groups|sites/{id}/drive/...` and `.../drives/{drive-id}/...` -> `/drives/{drive-id}/...` (bare `GET .../drive` stays: it is the only way to learn a drive id)"),
        ("site", "`/groups/{id}/sites/{site-id}/...` -> `/sites/{site-id}/...`"),
        ("team", "`/groups/{id}/team/...` and `/users/{id}/joinedTeams/{team-id}/...` -> `/teams/{team-id}/...`"),
        ("chat", "`/users/{id}/chats/{chat-id}/...` -> `/chats/{chat-id}/...`"),
        ("planner", "`/users|groups/{id}/planner/plans|tasks|buckets/{x-id}/...` -> `/planner/plans|tasks|buckets/{x-id}/...`"),
        ("alias", "top-level aliases `/connections/...` -> `/external/connections/...`, `/agreements/...` -> `/identityGovernance/termsOfUse/agreements/...`"),
        ("recursive", "nested recursion `.../childFolders/{x-id1}/...` (parameter with a digit suffix) -> the un-nested path; only where the spec lists it in `x-ms-docs-grouped-path`"),
    ]

    def __init__(self, spec: Spec):
        self.spec = spec
        self.key_param: dict[str, str] = {}
        for p in spec.paths:
            m = re.fullmatch(r"/([A-Za-z]+)/(\{[^/}]+\})", p)
            if m:
                self.key_param[m.group(1)] = m.group(2)
        self.live: dict[tuple[str, str], dict] = {}
        self._sig: dict[tuple[str, str, bool], str] = {}
        for path, item in spec.paths.items():
            if excluded(path):
                continue
            for m in METHODS:
                op = item.get(m)
                if op and not op.get("deprecated"):
                    self.live[(path, m)] = op

    def signature(self, path: str, method: str, loose: bool = False) -> str:
        """Identity of an operation. `loose` ignores optional non-`$` query parameters."""
        key = (path, method, loose)
        if key not in self._sig:
            sp = self.spec
            item = sp.paths[path]
            op = item[method]
            params = sorted((p["in"], p["name"], bool(p.get("required")))
                            for p in sp.params(item, op) if p["in"] == "query"
                            and not (loose and not p["name"].startswith("$") and not p.get("required")))
            rb = sp.request_body(op)
            code, resp = sp.ok_response(op)
            self._sig[key] = _dumps([method, params, rb.get("content"), bool(rb.get("required")), code,
                                     resp.get("content"), "x-ms-pageable" in op,
                                     op.get("x-ms-docs-operation-type")])
        return self._sig[key]

    @staticmethod
    def rewrites(path: str, key_param: dict[str, str]) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []

        def add(rule: str, pattern: str, template: Callable[[re.Match], str]) -> None:
            m = re.match(pattern, path)
            if m:
                out.append((rule, template(m)))

        add("me", r"^/me(/.*)?$", lambda m: "/users/{user-id}" + (m.group(1) or ""))
        m = re.match(r"^/([A-Za-z]+)\([A-Za-z]+='\{[A-Za-z]+\}'\)(.*)$", path)
        if m and m.group(1) in key_param:
            out.append(("alt-key", f"/{m.group(1)}/{key_param[m.group(1)]}{m.group(2)}"))
        add("calendar", r"^/(users|groups)/(\{[^/}]+\})/calendar/(events|calendarView)(.*)$",
            lambda m: f"/{m.group(1)}/{m.group(2)}/{m.group(3)}{m.group(4)}")
        add("drive", r"^/(?:users|groups|sites)/\{[^/}]+\}/drive/(.+)$",
            lambda m: "/drives/{drive-id}/" + m.group(1))
        add("drive", r"^/(?:users|groups|sites)/\{[^/}]+\}/drives/\{drive-id\}(/.*)?$",
            lambda m: "/drives/{drive-id}" + (m.group(1) or ""))
        add("site", r"^/groups/\{[^/}]+\}/sites/\{site-id\}(/.*)?$",
            lambda m: "/sites/{site-id}" + (m.group(1) or ""))
        add("team", r"^/groups/\{[^/}]+\}/team(/.*)?$", lambda m: "/teams/{team-id}" + (m.group(1) or ""))
        add("team", r"^/users/\{[^/}]+\}/joinedTeams/\{team-id\}(/.*)?$",
            lambda m: "/teams/{team-id}" + (m.group(1) or ""))
        add("chat", r"^/users/\{[^/}]+\}/chats/\{chat-id\}(/.*)?$",
            lambda m: "/chats/{chat-id}" + (m.group(1) or ""))
        add("planner", r"^/(?:users|groups)/\{[^/}]+\}/planner/((?:plans|tasks|buckets)/\{[^/}]+\}(?:/.*)?)$",
            lambda m: "/planner/" + m.group(1))
        add("alias", r"^/connections(/.*)?$", lambda m: "/external/connections" + (m.group(1) or ""))
        add("alias", r"^/agreements(/.*)?$",
            lambda m: "/identityGovernance/termsOfUse/agreements" + (m.group(1) or ""))
        return out

    def _step(self, path: str, method: str) -> tuple[str, str] | None:
        sig = self.signature(path, method)
        for rule, new in self.rewrites(path, self.key_param):
            if (new, method) not in self.live:
                continue
            if self.signature(new, method) == sig:
                return rule, new
            if rule == "me" and self.signature(new, method, True) == self.signature(path, method, True):
                return rule, new  # only optional extra query parameters differ
        best = None
        collapsed = _collapse_recursion(path)
        for g in self.spec.paths[path].get("x-ms-docs-grouped-path") or []:
            if g in collapsed and (g, method) in self.live and self.signature(g, method) == sig:
                if best is None or (g.count("/"), g) < (best.count("/"), best):
                    best = g
        return ("recursive", best) if best is not None else None

    def extra_query(self, path: str, target: str, method: str) -> list[dict]:
        """Optional non-`$` query parameters of a folded path that the primary does not declare."""
        sp = self.spec
        have = {p["name"] for p in sp.params(sp.paths[target], sp.paths[target][method]) if p["in"] == "query"}
        return [p for p in sp.params(sp.paths[path], sp.paths[path][method])
                if p["in"] == "query" and p["name"] not in have
                and not p["name"].startswith("$") and not p.get("required")]

    def primary(self, path: str, method: str) -> tuple[str, list[str]]:
        """Final primary path and the rule chain used to reach it."""
        rules: list[str] = []
        seen = {path}
        while True:
            step = self._step(path, method)
            if step is None or step[1] in seen:
                return path, rules
            rules.append(step[0])
            path = step[1]
            seen.add(path)


# ---------------------------------------------------------------- main build

def _default_domain_of() -> Callable:
    return importlib.import_module("graph_mcp.catalog.domains").domain_of


def _default_classify() -> Callable:
    return importlib.import_module("graph_mcp.catalog.categories").classify


def build_records(spec_doc: dict, domain_of: Callable | None = None, classify: Callable | None = None):
    """Returns (records, schemas, folds, alias_map, stats). records use the design-doc keys."""
    domain_of = domain_of or _default_domain_of()
    classify = classify or _default_classify()
    spec = Spec(spec_doc)
    folder = Folder(spec)
    store = SchemaStore(Slimmer(spec))

    all_ops = [(p, m) for p, i in spec.paths.items() for m in METHODS if m in i]
    stats = {
        "total": len(all_ops),
        "deprecated": sum(1 for p, m in all_ops if spec.paths[p][m].get("deprecated")),
        "excluded": sum(1 for p, m in all_ops if excluded(p)),
        "live": len(folder.live),
    }

    folds: list[dict] = []
    alts: dict[tuple[str, str], list[str]] = defaultdict(list)
    alt_eventual: set[tuple[str, str]] = set()
    alt_xq: dict[tuple[str, str], dict[str, dict]] = defaultdict(dict)
    alias_of: dict[str, tuple[str, str]] = {}
    primaries: list[tuple[str, str]] = []
    for (path, method), op in sorted(folder.live.items()):
        target, rules = folder.primary(path, method)
        if target == path:
            primaries.append((path, method))
        else:
            alts[(target, method)].append(path)
            if extract_params(spec, spec.paths[path], op, path)["ev"]:
                alt_eventual.add((target, method))
            for xp in folder.extra_query(path, target, method):
                alt_xq[(target, method)].setdefault(
                    xp["name"], {"n": xp["name"], "t": _qtype(xp.get("schema")), "r": False})
            alias_of[op["operationId"]] = (target, method)
            folds.append({"path": path, "primary": target, "method": method, "rules": rules})

    records: list[dict] = []
    seen_ids: dict[str, tuple[str, str]] = {}
    for path, method in primaries:
        item = spec.paths[path]
        op = item[method]
        oid = op.get("operationId")
        if not oid:
            raise ValueError(f"operation without operationId: {method} {path}")
        if oid in seen_ids:
            raise ValueError(f"duplicate operationId {oid}: {seen_ids[oid]} and {(path, method)}")
        seen_ids[oid] = (path, method)
        summary = _short(op.get("summary"), oid)
        cls = classify(method.upper(), path, oid, summary)
        params = extract_params(spec, item, op, path)
        if alt_xq.get((path, method)):
            known = {x["n"] for x in params["xq"]}
            params["xq"] = sorted(params["xq"] + [x for n, x in alt_xq[(path, method)].items() if n not in known],
                                  key=lambda x: x["n"])
        rkind, rschema = request_kind(spec, op)
        body_key = store.body_key(rschema) if rkind == "json" and rschema else None
        rec: dict = {
            "id": oid, "m": method.upper(), "p": path, "s": summary,
            "dom": domain_of(path, oid), "cat": cls.category,
            "secret": 1 if cls.secret else 0, "risk": cls.risk or None,
            "pp": params["pp"], "qo": params["qo"], "xq": params["xq"],
            "body": body_key, "body_req": bool(spec.request_body(op).get("required")) and rkind is not None,
            "req": rkind, "resp": response_kind(spec, op),
            "page": "x-ms-pageable" in op, "lro": bool(cls.lro), "doc": docs_url(op),
            "alt": sorted(set(alts.get((path, method), ()))),
        }
        if params["ev"] or (path, method) in alt_eventual:
            rec["ev"] = 1
        records.append(rec)

    alias_map = {a: spec.paths[p][m]["operationId"] for a, (p, m) in sorted(alias_of.items())}
    stats.update(folded=len(folds), catalog=len(records))
    return records, store.store, folds, alias_map, stats


def _write_gz(path: Path, obj: Any) -> int:
    blob = gzip.compress(_dumps(obj).encode(), compresslevel=9, mtime=0)
    path.write_bytes(blob)
    return len(blob)


def _alt_words(rec: dict) -> str:
    """Words of folded alternate paths that the primary path lacks (e.g. 'me'), for search."""
    base = set(re.findall(r"[a-z]+", rec["p"].lower()))
    extra: list[str] = []
    for a in rec["alt"]:
        for w in re.findall(r"[a-z]+", re.sub(r"\{[^}]*\}", " ", a).lower()):
            if w not in base and w not in extra:
                extra.append(w)
    return " ".join(extra[:12])


def write_outputs(records: list[dict], schemas: dict, alias_map: dict, outdir: Path) -> dict[str, int]:
    outdir.mkdir(parents=True, exist_ok=True)
    for old in outdir.glob("ops-*.json.gz"):
        old.unlink()
    by_dom: dict[str, list[dict]] = defaultdict(list)
    for r in records:
        by_dom[r["dom"]].append(r)
    sizes: dict[str, int] = {}
    domains: dict[str, dict[str, int]] = {}
    ids: dict[str, list[str]] = {}
    rows: list[list] = []
    for dom in sorted(by_dom):
        recs = sorted(by_dom[dom], key=lambda r: (r["p"], r["m"], r["id"]))
        sizes[ops_file(dom)] = _write_gz(outdir / ops_file(dom), recs)
        domains[dom] = dict(sorted(Counter(r["cat"] for r in recs).items()))
        ids[dom] = [r["id"] for r in recs]
        rows += [[r["id"], r["m"], r["p"], r["s"], r["dom"], r["cat"], _alt_words(r)] for r in recs]
    sizes[SCHEMAS_FILE] = _write_gz(outdir / SCHEMAS_FILE, dict(sorted(schemas.items())))
    sizes[INDEX_FILE] = _write_gz(outdir / INDEX_FILE,
                                  {"v": DATA_VERSION, "count": len(records), "domains": domains, "ids": ids})
    sizes[SEARCH_FILE] = _write_gz(outdir / SEARCH_FILE, rows)
    sizes[ALIASES_FILE] = _write_gz(outdir / ALIASES_FILE, alias_map)
    return sizes


# ---------------------------------------------------------------- duplicate-path doc

def render_duplicates_doc(folds: list[dict], stats: dict) -> str:
    lines = [
        "# Graph duplicate paths",
        "",
        "<!-- generated by graph_mcp/catalog/build.py; do not edit by hand -->",
        "",
        "The v1.0 spec reaches one resource through many paths. The catalog keeps one primary",
        "operation per resource and verb; the other paths are folded into it, listed in the",
        "primary operation's `alt` field (shown by `graph_describe_operation`) and in the tables below.",
        "A fold happens only when the operations are identical apart from the path parameters:",
        "same method, same query parameters, same request body and same success response.",
        "Operations that differ in any of these stay separate even if the paths look alike.",
        "",
        f"- Spec operations: {stats['total']}",
        f"- Deprecated (dropped): {stats['deprecated']}",
        f"- `$batch` and webhook subscriptions `/subscriptions`, `.../subscriptions` (need a public callback; dropped): {stats['excluded']}",
        f"- Folded into another path: {stats['folded']}",
        f"- Catalog operations: {stats['catalog']}",
        "",
        "## Rules",
        "",
        "Tried in this order; folds can chain (e.g. `/me/drive/items/{id}` -> "
        "`/users/{user-id}/drive/items/{id}` -> `/drives/{drive-id}/items/{id}`). "
        "Ops folded are counted under the first rule of the chain.",
        "",
        "| rule | folds | ops folded |",
        "|---|---|---|",
    ]
    by_rule = Counter(f["rules"][0] for f in folds)
    for name, text in Folder.RULES:
        lines.append(f"| {name} | {text} | {by_rule.get(name, 0)} |")
    lines += [
        "",
        "Not folded on purpose: `GET /{users,groups,sites}/{id}/drive` (only way to learn a drive id);",
        "`/users/{id}/messages` vs `/users/{id}/mailFolders/{id}/messages` (different scope);",
        "`/users/{id}/calendars/{id}/events` vs `/users/{id}/events` (chosen vs default calendar);",
        "`$ref` and `$count` paths (own operations); any pair whose required parameters, body or response differ",
        "(`/me` vs `/users/{id}` may differ only in optional extra query parameters, see rule `me`).",
        "",
        "## Folded prefixes",
        "",
        "The part of the path that differs, with the number of operations folded.",
        "",
        "| folded prefix | primary prefix | rules | ops |",
        "|---|---|---|---|",
    ]
    prefix: Counter = Counter()
    for f in folds:
        a, b = f["path"].split("/"), f["primary"].split("/")
        k = 0
        while k < min(len(a), len(b)) - 1 and a[-1 - k] == b[-1 - k] and not a[-1 - k].startswith("{"):
            k += 1
        prefix[("/".join(a[: len(a) - k]) or "/", "/".join(b[: len(b) - k]) or "/", ">".join(f["rules"]))] += 1
    for (pa, pb, chain), n in sorted(prefix.items(), key=lambda kv: (-kv[1], kv[0])):
        lines.append(f"| `{pa}` | `{pb}` | {chain} | {n} |")
    lines += ["", "## All folded paths", "", "| folded path | primary path | rules | ops |", "|---|---|---|---|"]
    per_path: Counter = Counter((f["path"], f["primary"], ">".join(f["rules"])) for f in folds)
    for (p, primary, chain), n in sorted(per_path.items()):
        lines.append(f"| `{p}` | `{primary}` | {chain} | {n} |")
    lines.append("")
    return "\n".join(lines)


def build(spec_doc: dict, outdir: Path, docs_path: Path | None = None,
          domain_of: Callable | None = None, classify: Callable | None = None) -> dict:
    """Build all data files (and the docs table when docs_path is given). Returns stats."""
    records, schemas, folds, alias_map, stats = build_records(spec_doc, domain_of, classify)
    sizes = write_outputs(records, schemas, alias_map, Path(outdir))
    if docs_path is not None:
        docs_path = Path(docs_path)
        docs_path.parent.mkdir(parents=True, exist_ok=True)
        docs_path.write_text(render_duplicates_doc(folds, stats), encoding="utf-8")
    return dict(stats, schemas=len(schemas), bytes=sum(sizes.values()), files=sizes)


def main(argv: list[str] | None = None) -> int:
    default_docs = Path(__file__).resolve().parents[3] / "docs" / "graph-duplicate-paths.md"
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("spec")
    ap.add_argument("outdir")
    ap.add_argument("--docs", default=str(default_docs), help="duplicate-path table; '-' to skip")
    args = ap.parse_args(argv)
    stats = build(load_spec(args.spec), Path(args.outdir), None if args.docs == "-" else Path(args.docs))
    files = stats.pop("files")
    print(json.dumps(stats, indent=1))
    for name, size in sorted(files.items()):
        print(f"{size:>10}  {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
