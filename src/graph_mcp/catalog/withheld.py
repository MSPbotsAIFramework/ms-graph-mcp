"""Withheld names and the response stripper (BRIEF rule 3).

Anything listed here is never returned by a normal tool and may not be used in
$select/$filter/$expand/$orderby/$search/$count or in query-like body fields.
Secret-returning tools pass ``release`` to keep exactly the named properties.
"""

from __future__ import annotations

import re
from typing import Any

# Lower-case property names removed at any depth.
WITHHELD_PROPS: frozenset[str] = frozenset(
    {
        # passwords
        "password", "newpassword", "currentpassword", "oldpassword", "temporarypassword",
        "passwordprofile", "passwordbase64", "passwordcredentials", "passwordcredential",
        "forcechangepasswordnextsignin", "forcechangepasswordnextsigninwithmfa",
        "smtppassword", "pfxpassword", "passphrase", "passcode", "pin",
        # secrets, tokens, key material
        "secrettext", "secretkey", "clientsecret", "sharedsecret", "secret", "secrets",
        "hint", "customkeyidentifier", "key", "keycredentials", "keycredential",
        "privatekey", "presharedkey", "psk", "productkey", "licensekey", "activationcode",
        "clientstate", "connectionstring", "verificationcode",
        "accesstoken", "refreshtoken", "idtoken", "token", "tokens", "devicetoken", "pushtoken",
        "bearertoken", "sastoken", "vpptoken", "vpptokens",
        # temporary access pass, recovery keys, LAPS
        "temporaryaccesspass", "temporaryaccesspassmethods", "recoverykey", "recoverykeys",
        "bitlockerrecoverykeys", "credentials", "devicelocalcredentials",
        "devicelocalcredentialinfo", "devicelocalcredential",
        # authenticator / FIDO / OATH
        "devicetag", "attestationcertificates", "softwareoathmethods",
        "softwareoathauthenticationmethod",
        # certificates and signing material
        "signingcertificate", "pfx", "pfxblob", "pfxpayload", "pkcs12", "certificatedata",
        "certificateblob", "certificate", "applepushnotificationcertificate",
        "preferredtokensigningkeythumbprint", "alternativesecurityids",
        "fileencryptioninfo", "encryptionkey", "mackey", "initializationvector",
        "profileidentifier",
        "customsecurityattributes", "inviteredeemurl", "redeemurl", "passwordsinglesignonsettings",
        # cost / billing rates
        "costrate", "costrates", "billingrate", "billingrates", "hourlyrate", "hourlycost",
        # custom fields
        "onpremisesextensionattributes", "extensionattributes", "extensions", "openextensions",
        "extensionproperties", "singlevalueextendedproperties", "multivalueextendedproperties",
        "customfields", "customfield", "customattributes",
        # remote login and pre-authenticated links
        "remoteloginurl", "remotelogin", "remotedesktopurl", "deeplink",
        "@microsoft.graph.downloadurl", "@content.downloadurl", "@microsoft.graph.tempauthurl",
        "downloadurl", "tempauthurl", "uploadurl", "sasuri", "sasurl", "azurestorageuri",
        "uploadstatesasuri", "link", "sharinglink", "sharedlink",
        # QA return: remote-session links, workspace keys, tickets, QR codes, unlock codes
        "remoteassistancesessionurl", "azureoperationalinsightsworkspacekey", "kerberosticket",
        "standardqrcode", "temporaryqrcode", "macosunlockcode", "activationlockbypasscode",
        "transportkey",
    }
)

# Names that cannot be listed: custom/extension fields, key-material suffixes, links.
WITHHELD_PATTERN: re.Pattern[str] = re.compile(
    r"""
      ^extension_[0-9a-f]{32}_              # directory extension attributes
    | ^ext[0-9a-z]{8}_                      # schema extension values
    | ^extensionattribute\d+$               # exchange / onprem custom attributes
    | ^onpremisesextensionattributes
    | ^(single|multi)valueextendedproperties
    | ^custom[_.\- ]?fields?
    | secret                                # clientSecret, secretText, sharedSecretKey ...
    | (password|passwd|passphrase|passcode)$
    | ^password(base64|hash|profile|credentials?)
    | token$                                # accessToken, refreshToken, deviceToken ...
    | ^(access|refresh|id|bearer|session|push|device|api|auth|sas)_?token
    | (private|secret|access|api|shared|signing|encryption|mac|session|master|recovery|
       bitlocker|presh?ared|license|product|activation)_?key$
    | ^(pfx|pkcs12)
    | (cost|billing|hourly)_?(rates?|cost)$
    | remote[_.\- ]?(login|logon|connection|desktop|session)
    | deep_?link
    | (workspace|transport)_?key$
    | (kerberos|session)_?(ticket|url)$
    | qr_?code$                             # standardQRCode, temporaryQRCode (not ...LifetimeInDays)
    | (unlock|bypass)_?code$
    | (download|upload|tempauth|sas)_?(url|uri)$
    | ^@(microsoft\.graph|content)\.(downloadurl|tempauthurl|sourceurl)$
    """,
    re.IGNORECASE | re.VERBOSE,
)

# Navigation properties and paths that carry withheld content (no $expand, no addressing).
WITHHELD_NAV: frozenset[str] = frozenset(
    {
        "passwordcredentials",
        "keycredentials",
        "passwordprofile",
        "passwordsinglesignonsettings",
        "customsecurityattributes",
        "temporaryaccesspassmethods",
        "authentication/temporaryaccesspassmethods",
        "softwareoathmethods",
        "authentication/softwareoathmethods",
        "bitlockerrecoverykeys",
        "informationprotection/bitlocker/recoverykeys",
        "devicelocalcredentials",
        "recoverykeys",
        "extensions",
        "openextensions",
        "extensionproperties",
        "singlevalueextendedproperties",
        "multivalueextendedproperties",
        "vpptokens",
        "applepushnotificationcertificate",
        "fileencryptioninfo",
        "onpremisesextensionattributes",
        "secrets",
        "synchronization/secrets",
        "credentials",
    }
)

# @odata.type values (lower-case, with #) whose objects are dropped.
WITHHELD_TYPES: frozenset[str] = frozenset(
    "#microsoft.graph." + t.lower()
    for t in (
        "passwordCredential",
        "keyCredential",
        "passwordProfile",
        "temporaryAccessPassAuthenticationMethod",
        "softwareOathAuthenticationMethod",
        "bitlockerRecoveryKey",
        "deviceLocalCredentialInfo",
        "deviceLocalCredential",
        "openTypeExtension",
        "extension",
        "vppToken",
        "applePushNotificationCertificate",
        "synchronizationSecretKeyStringValuePair",
        "fileEncryptionInfo",
        "sharingLink",
        "singleValueLegacyExtendedProperty",
        "multiValueLegacyExtendedProperty",
    )
)

_NOT_SECRET = frozenset({"skiptoken", "deltatoken", "$skiptoken", "$deltatoken", "$skip"})

# Pre-authenticated URLs are recognised by value too (SAS, sharing links, temp auth).
_PREAUTH_QUERY = re.compile(
    r"[?&;](sig|signature|tempauth|access_token|sastoken|skoid|x-amz-signature|"
    r"x-amz-credential|x-goog-signature)=",
    re.I,
)
_PREAUTH_PATH = re.compile(
    r"(/:[a-z]:/|//1drv\.ms/|onedrive\.live\.com/redir|guestaccess\.aspx|/download\.aspx|"
    r"[?&]share=|\.blob\.core\.windows\.net/[^?]*\?.*\bsv=)",
    re.I,
)
_META_SUFFIXES = ("@odata.count", "@odata.nextlink")
_DROP = object()


def _norm_type(t: str) -> str:
    t = t.strip().lower()
    if t.startswith("#"):
        t = t[1:]
    if t.startswith("collection(") and t.endswith(")"):
        t = t[11:-1]
    return "#" + t


def is_withheld_type(odata_type: Any) -> bool:
    return isinstance(odata_type, str) and _norm_type(odata_type) in WITHHELD_TYPES


def _name_hit(name: str) -> bool:
    if name in _NOT_SECRET:
        return False
    return name in WITHHELD_PROPS or name in WITHHELD_NAV or bool(WITHHELD_PATTERN.search(name))


def is_withheld(name: str) -> bool:
    """True if a property / navigation name or path must not be returned or referenced.

    Case-insensitive. Paths are checked per segment, type-cast prefixes and
    annotation suffixes (``prop@odata.type``) are looked through.
    """
    if not isinstance(name, str):
        return False
    low = name.strip().lower()
    if not low:
        return False
    if _name_hit(low):
        return True
    base = low.split("@", 1)[0] if not low.startswith("@") else low
    if base and base != low and _name_hit(base):
        return True
    for seg in re.split(r"[/\s]+", low):
        seg = seg.strip("()$")
        if not seg:
            continue
        cands = {seg, seg.lstrip("$")}
        if "@" in seg and not seg.startswith("@"):
            cands.add(seg.split("@", 1)[0])
        if "." in seg:
            cands.add(seg.rsplit(".", 1)[-1])
        if any(_name_hit(c) for c in cands):
            return True
    return False


def _preauth_value(v: str) -> bool:
    if "://" not in v:
        return False
    return bool(_PREAUTH_QUERY.search(v) or _PREAUTH_PATH.search(v))


_PAIR_NAME_KEYS = ("key", "name", "displayname", "omauri")


def _is_withheld_pair(node: dict, rel: frozenset[str]) -> bool:
    """A key/value pair whose key or name is a withheld name (e.g. omaSettings, extended properties)."""
    if "value" not in node or "value" in rel:
        return False
    for k, v in node.items():
        if isinstance(k, str) and k.lower() in _PAIR_NAME_KEYS and isinstance(v, str) and len(v) <= 300:
            if is_withheld(v) or any(is_withheld(part) for part in re.split(r"[/:.]", v) if part):
                return True
    return False


def _walk(node: Any, rel: frozenset[str]) -> Any:
    if isinstance(node, dict):
        if _is_withheld_pair(node, rel):
            return _DROP
        t = node.get("@odata.type")
        if is_withheld_type(t) and not any(isinstance(k, str) and k.lower() in rel for k in node):
            return _DROP
        out: dict[str, Any] = {}
        lossy: set[str] = set()
        for k, v in node.items():
            kl = k.lower() if isinstance(k, str) else k
            base = kl.split("@", 1)[0] if isinstance(kl, str) and not kl.startswith("@") else kl
            if kl not in rel and base not in rel and isinstance(k, str) and is_withheld(k):
                continue
            if isinstance(v, str) and kl not in rel and _preauth_value(v):
                continue
            if isinstance(v, list):
                items, dropped = _walk_list(v, rel)
                if dropped:
                    lossy.add(k)
                out[k] = items
                continue
            nv = _walk(v, rel)
            if nv is _DROP:
                continue
            out[k] = nv
        for k in lossy:
            prefix = "" if k == "value" else k
            for suf in _META_SUFFIXES:
                for ck in [c for c in out if c.lower() == prefix.lower() + suf]:
                    del out[ck]
            if k == "value":
                for ck in [c for c in out if c.lower() in _META_SUFFIXES]:
                    del out[ck]
        return out
    if isinstance(node, (list, tuple)):
        return _walk_list(list(node), rel)[0]
    return node


def _walk_list(items: list[Any], rel: frozenset[str]) -> tuple[list[Any], bool]:
    out: list[Any] = []
    dropped = False
    for it in items:
        if isinstance(it, str) and _preauth_value(it):
            continue
        nv = _walk(it, rel)
        if nv is _DROP:
            dropped = True
            continue
        out.append(nv)
    return out, dropped


def strip(data: Any, *, release: frozenset[str] = frozenset()) -> Any:
    """Deep copy of ``data`` without withheld content.

    Removes keys by name (any depth, case-insensitive), objects by
    ``@odata.type``, pre-authenticated URL values and secret-hinting names.
    Rows removed by type also remove the ``@odata.count`` / ``@odata.nextLink``
    of their collection so the number of dropped rows is not revealed.
    ``release`` keeps exactly the named keys (e.g. ``{"secretText"}``) and
    keeps a type-dropped object whose own keys include a released name; all
    other withheld content in it is still removed. A type-dropped root yields None.
    """
    rel = frozenset(r.lower() for r in release)
    res = _walk(data, rel)
    return None if res is _DROP else res


def strip_collection_meta(page: dict, *, release: frozenset[str] = frozenset()) -> dict:
    """Strip a raw collection page; count/nextLink go when rows were dropped by type.

    Call it on the raw upstream page (before ``strip``): once the rows are gone
    the loss can no longer be seen. Plain key stripping keeps count and nextLink.
    """
    res = strip(page, release=release)
    return res if isinstance(res, dict) else {}
