import pytest

from graph_mcp.catalog import Op, XParam
from graph_mcp.catalog.query import QueryRefused, check_body_query, validate

ALL = ("select", "filter", "expand", "orderby", "search", "top", "skip", "count")
OP = Op(id="t.list", method="GET", path="/users", summary="", domain="users", category="read",
        query_options=ALL, pageable=True,
        extra_query=(XParam("period", "string", True), XParam("n", "integer"), XParam("flag", "boolean")))
NOEXTRA = Op(id="t.x", method="GET", path="/x", summary="", domain="users", category="read", query_options=ALL)
NARROW = Op(id="t.n", method="GET", path="/n", summary="", domain="users", category="read", query_options=("select",))


def v(**kw):
    kw.setdefault("extra", {"period": "D7"})
    return validate(OP, **kw).params


def refused(**kw):
    kw.setdefault("extra", {"period": "D7"})
    with pytest.raises(QueryRefused) as e:
        validate(OP, **kw)
    return str(e.value)


# ---- marker bisection attempts
BAD_FILTERS = [
    "startswith(passwordProfile/password,'a')",
    "passwordProfile/forceChangePasswordNextSignIn eq true",
    "passwordProfile ne null",
    "members/any(m:m/passwordProfile ne null)",
    "members/any(m:m/owners/all(o:o/passwordProfile ne null))",
    "members/any(password:password eq 'x')",
    "tolower(passwordProfile) gt 'a'",
    "PASSWORDPROFILE eq null",
    "passwordCredentials/any(c:c/secretText gt 'a')",
    "keyCredentials/any()",
    "extension_0123456789abcdef0123456789abcdef_marker eq 'a'",
    "onPremisesExtensionAttributes/extensionAttribute1 eq 'a'",
    "displayName eq 'a' or (id eq 'b' and not (passwordProfile eq null))",
    "id in ('a','b') and secretText gt 'x'",
    "microsoft.graph.user/passwordProfile eq null",
    "authentication/temporaryAccessPassMethods/any()",
    "a eq 1 and ((((passwordProfile eq null))))",
    "contains(tolower(concat(displayName,passwordProfile)),'a')",
    "deviceLocalCredentials/any()",
    "clientSecret ne null",
    "x/$it/passwordProfile eq null",
    "@odata.type eq 'a' and key eq 'a'",
]


@pytest.mark.parametrize("f", BAD_FILTERS)
def test_withheld_filter_refused(f):
    msg = refused(filter=f)
    assert "assword" not in msg and "ecret" not in msg and "extension" not in msg


@pytest.mark.parametrize("f", [
    "displayName eq 'a",                 # unbalanced quote
    "displayName eq 'a''",               # escaped quote leaves it open
    "(displayName eq 'a'",               # unbalanced paren
    "displayName eq 'a')",
    "displayName eq \"a\"",              # double quotes
    "displayName eq 'a' ; passwordProfile",
    "displayName eq 'a' && x",
    "displayNam%65 eq 'a'",              # encoded
    "%70asswordProfile eq null",
    "password eq null",        # nbsp
    "ｐasswordProfile eq null",      # fullwidth p
    "pаsswordProfile eq null",      # cyrillic a
    "passwordProfile​ eq null",     # zero width
    "a eq 1\x00",
    "a eq 1 and",
    "eq eq eq",
    "foo(a) eq 1",                       # unknown function
    "a eq datetime'2020-01-01'",
    "$root/x eq 1",
    "a eq 1 b",
    "any(m:m eq 1)",
    "members/any(m m eq 1)",
    "members/any(m:)",
    "a eq 1\x0b and b eq 2",
    "(" * 200 + "a eq 1" + ")" * 200,
    "not " * 200 + "a eq 1",
])
def test_syntax_refused(f):
    refused(filter=f)


@pytest.mark.parametrize("f", [
    "displayName eq 'O''Brien'",
    "startswith(displayName,'a') and accountEnabled eq true",
    "(department eq 'x' or department eq 'y') and not (userType eq 'Guest')",
    "assignedLicenses/any(l:l/skuId eq 3f2504e0-4f89-11d3-9a0c-0305e82c3301)",
    "members/any(m:m/id eq 'x')",
    "createdDateTime ge 2020-01-01T00:00:00Z and createdDateTime lt 2021-01-01",
    "id in ('a','b','c')",
    "members/$count ge 1",
    "proxyAddresses/any(x:startswith(x,'smtp'))",
    "microsoft.graph.user/displayName eq 'a'",
    "isof('microsoft.graph.user')",
    "displayName eq 'password'",            # values are not names
    "displayName eq 'a/b (c) ,d'",
    "length(displayName) gt 3 and tolower(mail) eq 'a@b.c'",
    "a add 1 gt -2",
    "id eq null",
    "flags has 'x'",
    "groups/any(g:g/members/all(m:m/accountEnabled eq true))",
    "a eq 1\n and b eq 2",
])
def test_valid_filter_passes(f):
    assert v(filter=f)["$filter"] == f.strip()


# ---- orderby / select / expand
@pytest.mark.parametrize("o", ["passwordProfile", "passwordProfile desc", "displayName,passwordProfile/x asc",
                               "tolower(clientSecret)", "extension_0123456789abcdef0123456789abcdef_x"])
def test_orderby_refused(o):
    refused(orderby=o)


def test_orderby_ok():
    assert v(orderby="displayName desc, createdDateTime asc")["$orderby"] == "displayName desc,createdDateTime asc"
    refused(orderby="displayName ascending")
    refused(orderby="a,,b")


@pytest.mark.parametrize("e", [
    "passwordCredentials", "keyCredentials", "*", "members,*", "members($expand=*)", "extensions",
    "members($select=passwordProfile)", "members($filter=passwordProfile ne null)",
    "members($expand=manager($orderby=clientSecret))", "microsoft.graph.group/passwordCredentials",
    "members($search=\"passwordProfile:x\")", "members($apply=groupby((a)))", "members(", "members)",
    "members($top=abc)", "manager/passwordProfile", "a,", "temporaryAccessPassMethods",
])
def test_expand_refused(e):
    msg = refused(expand=e)
    assert "assword" not in msg and "extensions" not in msg


def test_expand_ok():
    assert v(expand="members")["$expand"] == "members"
    got = v(expand="members($select=id,displayName;$filter=startswith(displayName,'a;b');$top=5;"
                   "$expand=manager($select=id);$count=true),owners")["$expand"]
    assert got.startswith("members(") and got.endswith(",owners")
    assert v(expand="manager/$ref")["$expand"] == "manager/$ref"


@pytest.mark.parametrize("s", ["extension_0123456789abcdef0123456789abcdef_x", "id,passwordProfile",
                               "onPremisesExtensionAttributes/extensionAttribute1", "a/passwordProfile", "clientSecret",
                               "id;passwordProfile", "id,(x)", "id,,name", "passаword"])
def test_select_refused(s):
    refused(select=s)


def test_select_ok():
    assert v(select="id, displayName")["$select"] == "id,displayName"
    assert v(select=["id", "mail"])["$select"] == "id,mail"
    assert v(select="*")["$select"] == "*"
    assert v(select="microsoft.graph.user/mail")["$select"]


# ---- search
@pytest.mark.parametrize("s", ['"passwordProfile:x"', 'passwordProfile:x', '"displayName:a" AND "clientSecret:b"',
                               '"a" OR secretText=b', '"abc', '"ｐasswordProfile：x"', "a\x00"])
def test_search_refused(s):
    refused(search=s)


def test_search_ok():
    assert v(search='"displayName:john"')["$search"] == '"displayName:john"'
    assert v(search='"password reset"')


# ---- options
def test_option_rules():
    assert "$filter" not in v(filter="  ")
    with pytest.raises(QueryRefused, match="option not supported"):
        validate(NARROW, filter="id eq 'a'")
    with pytest.raises(QueryRefused, match="option not supported"):
        validate(NARROW, top=5)
    assert validate(NARROW, select="id").params == {"$select": "id"}
    assert validate(NOEXTRA).params == {"$top": "100"} or validate(NOEXTRA).params == {}
    assert v(top=5000)["$top"] == "999"
    assert v(top=0)["$top"] == "1"
    assert v()["$top"] == "100"
    assert v(skip=3)["$skip"] == "3"
    refused(skip=-1)
    refused(skip="x")
    refused(top="1; $filter")
    refused(top=True)
    assert v(count=True)["$count"] == "true"
    assert "$count" not in v(count=False)
    refused(count="yes")
    refused(count=1)
    refused(filter=5)
    refused(select=[1])
    refused(search=["a"])


def test_extra():
    assert v(extra={"period": "D7", "n": 3, "flag": True}) | {} == {"$top": "100", "period": "D7", "n": "3", "flag": "true"}
    refused(extra={})
    refused(extra={"period": "D7", "bogus": "x"})
    refused(extra={"period": "D7", "n": "x"})
    refused(extra={"period": "D7", "flag": "maybe"})
    refused(extra={"period": "D7\n"})
    refused(extra={"period": "D7", "$filter": "x"})
    refused(extra={"period": 5})
    with pytest.raises(QueryRefused):
        validate(NOEXTRA, extra={"$apply": "x"})
    with pytest.raises(QueryRefused):
        validate(NOEXTRA, extra={"$skiptoken": "x"})


def test_messages_do_not_echo():
    for f in BAD_FILTERS:
        m = refused(filter=f)
        assert "'" not in m and f not in m
    assert refused(extra={"period": "D7", "Zq9marker": "x"}).find("Zq9marker") < 0


# ---- body queries
@pytest.mark.parametrize("body", [
    {"requests": [{"entityTypes": ["user"], "query": {"queryString": "passwordProfile:abc"}}]},
    {"requests": [{"entityTypes": ["user"], "fields": ["displayName", "passwordProfile"]}]},
    {"Query": "DeviceInfo | where DeviceName startswith 'a' | project clientSecret"},
    {"Query": "IdentityInfo | extend x = strcat('pass','word') | project x | where a | take 1"},
    {"Query": "T | project \\u0070asswordProfile"},
    {"filter": "passwordProfile ne null"},
    {"orderBy": [{"passwordProfile": "asc"}]},
    {"select": ["id", "extension_0123456789abcdef0123456789abcdef_x"]},
    {"ids": ["x"], "types": ["user", "passwordCredential"]},
    {"requests": [{"query": {"queryString": "ｐasswordProfile"}}]},
    {"a": {"b": [{"c": "secretText"}]}},
])
def test_body_refused(body):
    with pytest.raises(QueryRefused) as e:
        check_body_query(OP, body)
    assert "assword" not in str(e.value)


def test_body_ok():
    check_body_query(OP, None)
    check_body_query(OP, {"ids": ["3f2504e0-4f89-11d3-9a0c-0305e82c3301"], "types": ["user", "group"]})
    check_body_query(OP, {"requests": [{"entityTypes": ["driveItem"], "query": {"queryString": "budget report"},
                                        "from": 0, "size": 10}]})
    check_body_query(OP, {"Query": "DeviceEvents | where Timestamp > ago(1d) | summarize count() by ActionType"})
