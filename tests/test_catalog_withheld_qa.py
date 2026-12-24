"""QA return: secret-bearing property names the first list missed."""

import gzip
import json
from pathlib import Path

import pytest

from graph_mcp.catalog import withheld as w
from tests.test_catalog_query import refused

NAMES = [
    "remoteAssistanceSessionUrl", "azureOperationalInsightsWorkspaceKey", "kerberosTicket",
    "standardQRCode", "temporaryQRCode", "macOsUnlockCode", "activationLockBypassCode", "transportKey",
]
KEPT = ["standardQRCodeLifetimeInDays", "ticketNumber", "ticketSystem", "remoteAssistanceSessionErrorDetails",
        "publicKey", "keyId", "sessionId"]


@pytest.mark.parametrize("name", NAMES)
def test_stripped_and_refused(name):
    assert w.strip({name: "V", "id": "1", "n": {name: "V"}}) == {"id": "1", "n": {}}
    assert w.is_withheld(name)
    for kw in ({"select": f"id,{name}"}, {"filter": f"{name} eq 'guess'"}, {"orderby": name}):
        refused(**kw)


@pytest.mark.parametrize("name", KEPT)
def test_neighbours_not_over_blocked(name):
    assert not w.is_withheld(name)


def test_catalog_scan_no_key_ticket_qr_sessionurl_names_left():
    data = Path(w.__file__).parent / "data" / "schemas.json.gz"
    schemas = json.load(gzip.open(data))
    names = set()

    def walk(n):
        if isinstance(n, dict):
            if isinstance(n.get("p"), dict):
                names.update(n["p"])
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)

    walk(schemas)
    assert len(names) > 1000
    ok = {"defaultpasskeyprofile", "passkeyprofiles", "passkeytype", "resourceaccountkeyauthenticationmethods", "keyid", "keyids", "keyrestrictions", "keystrength", "keyvaultname", "keywordfilter", "keywords",
          "changekey", "browselocationitemkey", "restoreditemkey", "publickey", "publickeycredential",
          "publickeyinfrastructure", "tokenencryptionkeyid", "issuersubjectkeyidentifier", "registrykeystates",
          "showlegendkey", "firewallmergekeyingmodulesettings", "firewallpresharedkeyencodingmethod",
          "ticketinfo", "ticketnumber", "ticketsystem", "standardqrcodelifetimeindays",
          "temporaryqrcodelifetimeindays", "remoteassistancesessionerrordetails", "sessionid",
          "keyboardblockautocorrect", "keyboardblockdictation", "keyboardblockpredictive",
          "keyboardblockshortcuts", "keyboardblockspellcheck", "windowsstoreenableprivatestoreonly"}
    left = [n for n in names
            if any(s in n.lower() for s in ("key", "ticket", "qrcode", "sessionurl"))
            and not w.is_withheld(n) and n.lower() not in ok
            and not n.lower().endswith(("lifetimeindays",))]
    assert left == [], left
