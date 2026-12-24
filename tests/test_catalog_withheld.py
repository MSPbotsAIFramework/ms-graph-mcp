import json

import pytest

from graph_mcp.catalog import withheld as w

# (key, marker) pairs: every withheld name gets a unique marker value.
FIELDS = [
    "passwordProfile", "password", "newPassword", "secretText", "hint", "customKeyIdentifier",
    "key", "keyCredentials", "passwordCredentials", "accessToken", "refreshToken",
    "temporaryAccessPass", "recoveryKey", "passwordBase64", "credentials", "devicetag",
    "signingCertificate", "pfxBlob", "costRate", "billingRate", "hourlyRate",
    "onPremisesExtensionAttributes", "extensionAttribute7", "extension_0123456789abcdef0123456789abcdef_Dept",
    "ext1a2b3c4d_schema", "singleValueExtendedProperties", "multiValueExtendedProperties",
    "extensions", "remoteLoginUrl", "deepLink", "uploadUrl", "@microsoft.graph.downloadUrl",
    "clientSecret", "sharedSecret", "vppToken", "adminPassword", "someOddToken", "apiKey",
    "preSharedKey", "SECRETTEXT", "link",
]


def marker(i):
    return f"MARK{i:03d}ZZ"


def build():
    markers = {}
    flat = {}
    for i, k in enumerate(FIELDS):
        flat[k] = marker(i)
        markers[k] = marker(i)
    doc = {"id": "keep1", "displayName": "Keep Me", "@odata.count": 5, "@odata.nextLink": "https://graph.microsoft.com/v1.0/x?$skiptoken=abc"}
    doc.update(flat)
    doc["nested"] = {"a": {"b": {"c": dict(flat), "keep": "ok"}}, "arr": [dict(flat), {"keep": 1, **flat}]}
    doc["value"] = [
        {"id": "r1", **flat},
        {"@odata.type": "#microsoft.graph.passwordCredential", "keyId": "TYPEMARK1", "displayName": "TYPEMARK2"},
        {"@odata.type": "#microsoft.graph.keyCredential", "x": "TYPEMARK3"},
        {"@odata.type": "#Microsoft.Graph.BitlockerRecoveryKey", "id": "TYPEMARK4"},
        {"@odata.type": "#microsoft.graph.user", "id": "r2", "inner": {"@odata.type": "#microsoft.graph.temporaryAccessPassAuthenticationMethod", "id": "TYPEMARK5"}},
        {"@odata.type": "#microsoft.graph.deviceLocalCredentialInfo", "credentials": [{"passwordBase64": "TYPEMARK6"}]},
    ]
    doc["colMeta"] = [{"@odata.type": "#microsoft.graph.passwordCredential", "keyId": "TYPEMARK7"}]
    doc["colMeta@odata.count"] = 9
    doc["colMeta@odata.nextLink"] = "https://graph.microsoft.com/v1.0/y"
    doc["links"] = ["https://x.sharepoint.com/:b:/g/personal/a/Eabc?e=URLMARK1", "https://c.blob.core.windows.net/q/f?sv=2020&sig=URLMARK2", "plain"]
    doc["webUrl"] = "https://x.sharepoint.com/:w:/s/site/EURLMARK3?e=zz"
    doc["okUrl"] = "https://x.sharepoint.com/sites/team/Doc.docx"
    doc["fileEncryptionInfoX"] = {"@odata.type": "#microsoft.graph.fileEncryptionInfo", "encryptionKey": "TYPEMARK8"}
    return doc, list(markers.values())


def test_no_marker_survives():
    doc, marks = build()
    snapshot = json.dumps(doc, sort_keys=True)
    out = strip_ = w.strip(doc)
    text = json.dumps(out)
    assert json.dumps(doc, sort_keys=True) == snapshot  # input untouched
    for m in marks + [f"TYPEMARK{i}" for i in range(1, 9)] + [f"URLMARK{i}" for i in range(1, 4)]:
        assert m not in text, m
    assert out["id"] == "keep1" and out["nested"]["a"]["b"]["keep"] == "ok"
    assert out["okUrl"].endswith("Doc.docx")
    assert out["links"] == ["plain"]
    assert "webUrl" not in out
    assert strip_ is not doc


def test_count_and_nextlink_follow_type_drops_only():
    doc, _ = build()
    out = w.strip(doc)
    assert "@odata.count" not in out and "@odata.nextLink" not in out
    assert "colMeta@odata.count" not in out and "colMeta@odata.nextLink" not in out
    assert [r["id"] for r in out["value"] if "id" in r][:1] == ["r1"]
    page = {"@odata.count": 3, "@odata.nextLink": "n", "value": [{"id": 1, "password": "P1"}, {"id": 2}]}
    res = w.strip_collection_meta(page)
    assert res["@odata.count"] == 3 and res["@odata.nextLink"] == "n"
    assert res["value"] == [{"id": 1}, {"id": 2}]
    page["value"].append({"@odata.type": "#microsoft.graph.keyCredential"})
    res = w.strip_collection_meta(page)
    assert "@odata.count" not in res and "@odata.nextLink" not in res and len(res["value"]) == 2
    assert page["@odata.count"] == 3


@pytest.mark.parametrize(
    "rel, payload, kept",
    [
        ({"secretText"}, {"secretText": "S1", "hint": "H1", "keyId": "k", "customKeyIdentifier": "C1"}, {"secretText": "S1", "keyId": "k"}),
        ({"temporaryAccessPass"}, {"@odata.type": "#microsoft.graph.temporaryAccessPassAuthenticationMethod", "temporaryAccessPass": "T1", "isUsable": True}, {"@odata.type": "#microsoft.graph.temporaryAccessPassAuthenticationMethod", "temporaryAccessPass": "T1", "isUsable": True}),
        ({"newPassword"}, {"newPassword": "N1", "password": "P1"}, {"newPassword": "N1"}),
        ({"key"}, {"key": "K1", "keyCredentials": [{"a": 1}], "secretText": "S"}, {"key": "K1"}),
        ({"password"}, {"password": "P1", "newPassword": "N1", "adminPassword": "A1"}, {"password": "P1"}),
        ({"uploadUrl"}, {"uploadUrl": "https://u/x?sig=Z", "downloadUrl": "D"}, {"uploadUrl": "https://u/x?sig=Z"}),
        ({"link", "webUrl"}, {"link": {"type": "view", "webUrl": "https://x.sharepoint.com/:w:/s/a/Eq?e=1", "password": "P"}}, {"link": {"type": "view", "webUrl": "https://x.sharepoint.com/:w:/s/a/Eq?e=1"}}),
    ],
)
def test_release_only_named_keys(rel, payload, kept):
    assert w.strip(payload, release=frozenset(rel)) == kept
    assert w.strip(payload) != w.strip(payload, release=frozenset(rel))


def test_release_does_not_leak_nested_or_similar():
    d = {"secretText": "S", "nested": {"secretText": "S2", "passwordCredentials": [{"secretText": "S3"}]}}
    out = w.strip(d, release=frozenset({"secretText"}))
    assert out["secretText"] == "S" and "S3" not in json.dumps(out) and "passwordCredentials" not in out["nested"]
    assert w.strip({"secretTextX": "a", "newPassword": "b"}, release=frozenset({"secretText"})) == {}
    assert w.strip({"@odata.type": "#microsoft.graph.passwordCredential", "keyId": "q"}, release=frozenset({"secretText"})) is None


def test_is_withheld_names():
    for n in ["PASSWORDPROFILE", "secretText", "extension_0123456789abcdef0123456789abcdef_x", "extensionAttribute12",
              "onPremisesExtensionAttributes/extensionAttribute1", "singleValueExtendedProperties", "multiValueExtendedProperties",
              "users/passwordCredentials", "microsoft.graph.user/passwordProfile", "keyCredentials@odata.type",
              "authentication/temporaryAccessPassMethods", "@microsoft.graph.downloadUrl", "fooPassword", "myApiToken",
              "ext1a2b3c4d_schema", "hourlyRate", "billingRate", "signingCertificate", "bitlockerRecoveryKeys"]:
        assert w.is_withheld(n), n
    for n in ["displayName", "id", "mail", "userPrincipalName", "$skiptoken", "department", "@odata.type", "webUrl", "createdDateTime"]:
        assert not w.is_withheld(n), n
    assert w.WITHHELD_PATTERN.search("clientsecret")
    assert all(p == p.lower() for p in w.WITHHELD_PROPS | w.WITHHELD_NAV | w.WITHHELD_TYPES)
    for t in ["#microsoft.graph.passwordCredential", "#microsoft.graph.keyCredential", "#microsoft.graph.bitlockerRecoveryKey",
              "#microsoft.graph.deviceLocalCredentialInfo", "#microsoft.graph.temporaryAccessPassAuthenticationMethod"]:
        assert t.lower() in w.WITHHELD_TYPES
    assert w.is_withheld_type("#Collection(microsoft.graph.keyCredential)")
    assert not w.is_withheld_type("#microsoft.graph.user")


def test_scalars_and_tuples():
    assert w.strip("x") == "x" and w.strip(None) is None and w.strip(3) == 3
    assert w.strip([{"password": "a", "k": 1}]) == [{"k": 1}]


def test_new_withheld_names_and_split_entries():
    for n in ("customSecurityAttributes", "inviteRedeemUrl", "redeemUrl", "passwordSingleSignOnSettings",
              "profileIdentifier", "costRate"):
        assert w.is_withheld(n), n
    assert "profileidentifier" in w.WITHHELD_PROPS and "costrate" in w.WITHHELD_PROPS
    out = w.strip({"id": "1", "customSecurityAttributes": {"a": 1}, "inviteRedeemUrl": "u", "redeemUrl": "u",
                   "passwordSingleSignOnSettings": {"x": 1}})
    assert out == {"id": "1"}


def test_key_value_pairs_with_withheld_names_dropped():
    data = {"omaSettings": [
        {"@odata.type": "#microsoft.graph.omaSettingString", "displayName": "Wifi password", "omaUri": "./x/Password", "value": "HUNTER2"},
        {"displayName": "Ok", "omaUri": "./x/Mode", "value": "keep"}],
        "props": [{"key": "clientSecret", "value": "HUNTER3"}, {"name": "accessToken", "value": "HUNTER4"},
                  {"name": "color", "value": "blue"}]}
    out = w.strip(data)
    txt = json.dumps(out)
    assert "HUNTER" not in txt and "keep" in txt and "blue" in txt
    assert w.strip({"value": "plain"}, release=frozenset({"value"})) == {"value": "plain"}
