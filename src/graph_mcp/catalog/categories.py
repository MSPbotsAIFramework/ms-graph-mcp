"""Operation classification for the Graph catalog.

classify(method, path, operation_id, summary) -> Classification.
Categories: read, read_restricted, write, delete. Anything unclear is write.
Secret-returning ops are read_restricted whatever their method (secret=True).
"""
from __future__ import annotations

import re
from typing import NamedTuple

READ = "read"
READ_RESTRICTED = "read_restricted"
WRITE = "write"
DELETE = "delete"
CATEGORIES = (READ, READ_RESTRICTED, WRITE, DELETE)


class Classification(NamedTuple):
    category: str
    secret: bool
    risk: str | None
    lro: bool
    reason: str


def _norm(path: str) -> str:
    """Canonical form: /me/... is /users/{user-id}/..."""
    if path == "/me" or path.startswith("/me/"):
        return "/users/{user-id}" + path[3:]
    return path


# ---------------------------------------------------------------------------
# Secret ops: main output is a plaintext secret (or a pre-authenticated link).
# (method, regex on normalized path, reason). Found by scanning response
# schemas of the v1.0 spec for secretText/newPassword/temporaryAccessPass/key/
# uploadUrl/downloadUrl/sasToken/credentials-like properties, each reviewed by
# hand. Properties that are always null on read (secretKey of software OATH,
# vppToken.token, keyCredential.key from addKey, activationLockBypassCode,
# adDomainPassword, webPushEncryptionSecret) were reviewed and NOT listed:
# the response stripper withholds them instead.
# ---------------------------------------------------------------------------
_ID = r"\{[^/]+\}"
SECRET_OPS: list[tuple[str, str, str]] = [
    ("POST", rf"^/(applications|servicePrincipals)/{_ID}/addPassword$",
     "returns the generated client secret (secretText)"),
    ("POST", rf"^/(applications|servicePrincipals)/{_ID}/microsoft\.graph\.addPassword$",
     "returns the generated client secret (secretText)"),
    ("POST", rf"^/servicePrincipals/{_ID}/addTokenSigningCertificate$",
     "returns the generated token-signing key credential and its password"),
    ("POST", rf"^/servicePrincipals/{_ID}/getPasswordSingleSignOnCredentials$",
     "returns stored single sign-on username and password"),
    ("POST", rf"^/users/{_ID}/authentication/temporaryAccessPassMethods$",
     "returns the temporary access pass in plain text (shown once)"),
    ("POST", rf"^/users/{_ID}/authentication/methods/{_ID}/resetPassword$",
     "returns the new temporary password (newPassword)"),
    ("GET", rf"^/informationProtection/bitlocker/recoveryKeys/{_ID}$",
     "returns the BitLocker recovery key with $select=key"),
    ("GET", rf"^/directory/deviceLocalCredentials/{_ID}$",
     "returns the local administrator (LAPS) password"),
    ("POST", r"/createLink$",
     "returns a sharing link that grants access to the item"),
    ("POST", r"/createUploadSession$",
     "returns a pre-authenticated upload URL"),
    ("POST", rf"^/drives/{_ID}/items/{_ID}/preview$",
     "returns a pre-authenticated embeddable preview URL"),
    ("GET", r"/microsoft\.graph\.security\.getDeploymentAccessKey\(\)$",
     "returns the Defender for Identity sensor deployment access key"),
    ("POST", r"/microsoft\.graph\.security\.regenerateDeploymentAccessKey$",
     "returns a newly generated Defender for Identity deployment access key"),
    ("GET", r"/microsoft\.graph\.security\.getDeploymentPackageUri\(\)$",
     "returns a pre-authenticated download URL of the sensor package"),
    ("POST", r"/createDownloadUrl$",
     "returns a pre-authenticated log download URL (and decryption key)"),
    ("POST", rf"^/identityGovernance/accessReviews/historyDefinitions/{_ID}/instances/{_ID}/generateDownloadUri$",
     "returns a pre-authenticated download URI of the access review history"),
    ("POST", rf"^/deviceManagement/managedDevices/{_ID}/recoverPasscode$",
     "returns the device passcode"),
    ("POST", rf"^/users/{_ID}/managedDevices/{_ID}/recoverPasscode$",
     "returns the device passcode"),
    ("GET", r"/getOmaSettingPlainTextValue\(",
     "returns the plain-text value of an encrypted OMA-URI setting"),
    ("GET", r"^/reports/partners/billing/manifests(/" + _ID + r")?$",
     "returns the SAS token of the billing data blob"),
]
_SECRET_RE = [(m, re.compile(p), r) for m, p, r in SECRET_OPS]


# ---------------------------------------------------------------------------
# POST ops that only query. (regex on normalized path, category, reason).
# Everything else that is a POST is a write.
# ---------------------------------------------------------------------------
POST_READ_ALLOWLIST: list[tuple[str, str, str]] = [
    (r"/getByIds$", READ, "directory lookup of objects by id"),
    (r"/(checkMemberGroups|checkMemberObjects)$", READ, "membership check, no change"),
    (r"/(getMemberGroups|getMemberObjects)$", READ, "membership lookup, no change"),
    (r"/validateProperties$", READ, "validates display name/mail nickname, no change"),
    (r"/getAvailableExtensionProperties$", READ, "lists extension properties"),
    (r"^/identity/conditionalAccess/evaluate$", READ, "what-if evaluation of CA policies, no change"),
    (rf"^/identityGovernance/entitlementManagement/accessPackages/{_ID}/getApplicablePolicyRequirements$",
     READ, "policy requirement lookup"),
    (rf"^/groups/{_ID}/checkGrantedPermissionsForApp$", READ, "permission lookup"),
    (r"^/communications/getPresencesByUserId$", READ_RESTRICTED, "presence lookup (availability and status text of users)"),
    (r"/getPositionOfWebPart$", READ, "layout lookup"),
    (r"^/deviceManagement/reports/get[A-Za-z]+$", READ, "Intune report query (exportable report get* action)"),
    (r"^/solutions/backupRestore/restorePoints/search$", READ, "restore point search"),
    (rf"^/solutions/bookingBusinesses/{_ID}/getStaffAvailability$", READ, "staff availability query"),
    (r"^/search/query$", READ_RESTRICTED, "Microsoft Search over mail, files, messages, people"),
    (r"^/security/microsoft\.graph\.security\.runHuntingQuery$", READ_RESTRICTED, "advanced hunting query over security telemetry"),
    (r"/getMailTips$", READ_RESTRICTED, "returns recipients' out-of-office text and mailbox state"),
    (r"/findMeetingTimes$", READ_RESTRICTED, "reads attendees' calendar availability"),
    (r"/getSchedule$", READ_RESTRICTED, "reads free/busy of calendars"),
    (r"/onenote/notebooks/getNotebookFromWebUrl$", READ_RESTRICTED, "resolves a OneNote notebook"),
]
_POST_READ_RE = [(re.compile(p), c, r) for p, c, r in POST_READ_ALLOWLIST]


# ---------------------------------------------------------------------------
# Restricted GET (personal or security content).
# ---------------------------------------------------------------------------
_RESTRICTED_SEGS = {
    "messages", "mailfolders", "childfolders", "attachments", "conversations", "threads",
    "posts", "chats", "hostedcontents", "replies", "onenote", "contactfolders",
    "calendar", "calendars", "calendarview", "calendargroups", "reminderview",
    "authentication", "auditlogs", "auditevents", "directoryaudits", "signins",
    "onlinemeetings", "onlinemeetingconversations", "adhoccalls", "transcripts", "recordings",
    "insights", "mailboxsettings", "outlook", "todo", "inferenceclassification",
    "bitlocker", "devicelocalcredentials", "mailboxes", "content", "$value", "workbook",
    "attendancereports", "attendancerecords", "registrations", "submissions",
    "subjectrightsrequests", "learningcourseactivities", "notes",
    "getallmessages()", "getallretainedmessages()", "recoverykeys",
    "callrecords", "presence", "presences", "interactionhistory", "messagetraces",
    "getallenterpriseinteractions()", "getallonlinemeetingmessages()",
    "getalltargetedmessages()", "getallretainedtargetedmessages()",
}
# Segments that carry a key suffix such as `registrations(email='{email}')`.
_RESTRICTED_SEG_PREFIXES = (
    "registrations", "learningcourseactivities", "exportdeviceandappmanagementdata",
)
_RESTRICTED_FIRST = {"security", "identityprotection", "compliance", "privacy"}
_SECURITY_PUBLIC = {"threatintelligence", "labels", "triggers", "triggertypes"}
_USER_ONLY_SEGS = {"contacts", "events", "activities", "profile", "people", "analytics"}
_REPORT_USER = re.compile(
    r"UserDetail|UserActivity|userRegistrationDetails|PrintUsageByUser|UserArchivedPrintJobs|"
    r"MailboxUsageDetail|OneDriveUsageAccountDetail|SharePointSiteUsageDetail|UserCoverage|"
    r"RepeatOffenders|credentialUserRegistrationDetails|GroupArchivedPrintJobs|PrinterArchivedPrintJobs", re.I)
_BOOKING_PERSONAL = {"appointments", "customers"}


def _restricted_get(path: str) -> str | None:
    segs = [s.lower() for s in path.strip("/").split("/")]
    first = segs[0]
    low = path.lower()
    if first in ("admin",) and len(segs) > 1 and segs[1] == "servicesannouncement":
        return None
    if first == "admin" and len(segs) > 1 and segs[1] == "serviceannouncement":
        return None
    if first == "security" and not (len(segs) > 1 and segs[1] in _SECURITY_PUBLIC):
        return "security data (alerts, incidents, cases, hunting, identities)"
    if first in _RESTRICTED_FIRST - {"security"}:
        return "security/privacy data"
    if first == "reports":
        if _REPORT_USER.search(path):
            return "user-level usage report"
        return None
    if first == "copilot" and len(segs) > 1 and segs[1] == "reports":
        return "user-level Copilot usage report" if _REPORT_USER.search(path) else None
    if first == "informationprotection" and "threatassessmentrequests" in segs:
        return "threat assessment content"
    if first == "solutions" and any(s in _BOOKING_PERSONAL for s in segs) and "bookingbusinesses" in segs:
        return "booking customer personal data"
    for s in segs:
        if s in _RESTRICTED_SEGS and not (s == "messages" and first == "devicemanagement"):
            return f"personal content ({s})"
        if s.startswith(_RESTRICTED_SEG_PREFIXES):
            return f"personal content ({s.split('(')[0]})"
        if s.endswith("restoresessions"):
            return "backup restore sessions (mailbox, drive and site restore content)"
    if first in ("users", "groups") or segs[0] in ("me",):
        for s in segs:
            if s in _USER_ONLY_SEGS and not (s == "events" and first == "solutions"):
                return f"personal content ({s})"
    if "/$value" in low or low.endswith("$value"):
        return "binary content"
    return None


# ---------------------------------------------------------------------------
# High-risk writes: (methods, regex on normalized path, risk text). First wins.
# ---------------------------------------------------------------------------
_W = {"POST", "PATCH", "PUT", "DELETE"}
HIGH_RISK: list[tuple[set[str], str, str]] = [
    # --- access sharing, governance and partner relationships (specific rules first) ---
    (_W, r"^/(drives|shares|sites|storage/fileStorage/(containers|deletedContainers))/.*(/permissions?(/|$)|/invite$)",
     "Changes who can access files, lists, sites or storage containers (sharing permissions); can give other people access or remove it."),
    (_W, r"^/storage/fileStorage/containerTypeRegistrations/[^/]+/applicationPermissionGrants",
     "Grants or revokes an application's permissions on a storage container type."),
    (_W, r"^/tenantRelationships/delegatedAdminRelationships",
     "Changes a GDAP delegated admin relationship or its access assignments; a partner tenant can gain or lose admin roles in this tenant."),
    (_W, r"^/tenantRelationships/delegatedAdminCustomers",
     "Changes a partner's delegated admin customer record or its service management details."),
    (_W, r"^/tenantRelationships",
     "Changes the multi-tenant organization (member tenants, join requests) or other cross-tenant relationships."),
    (_W, r"^/identityGovernance/privilegedAccess/",
     "Changes Privileged Identity Management for groups: eligible or active assignments give or remove membership or ownership of a group (privilege change)."),
    (_W, r"^/identityGovernance/appConsent",
     "Reviews or changes admin consent requests; approving one can give an application API permissions."),
    (_W, r"^/identityGovernance/accessReviews/.*/applyDecisions$",
     "Applies access review decisions now: users whose access was denied lose it (memberships and assignments are removed)."),
    (_W, r"^/identityGovernance/accessReviews/.*/(batchRecordDecisions|batchApplyCustomDataProvidedResourceDecisions)$",
     "Records access review decisions in bulk; with auto-apply on, denied users lose access when the review ends."),
    (_W, r"^/identityGovernance/accessReviews/.*/stop$",
     "Stops an access review early; pending decisions are finalized and may be applied."),
    (_W, r"^/identityGovernance/accessReviews/.*/sendReminder$",
     "Sends reminder emails to the reviewers of an access review."),
    (_W, r"^/identityGovernance/accessReviews",
     "Changes access review definitions, instances or decisions (access governance)."),
    (_W, r"^/identityGovernance/entitlementManagement/.*(resourceRoles|resourceRoleScopes|resourceScopes|/resources|resourceRequests|resourceEnvironments|externalOriginResourceConnectors)",
     "Changes which groups, applications or sites an access package or catalog can give access to (access-granting change)."),
    (_W, r"^/identityGovernance/entitlementManagement",
     "Changes entitlement management (access packages, policies, assignments, catalogs); can give or remove users' access to groups, apps and sites."),
    (_W, r"^/(policies/)?authenticationMethodsPolicy",
     "Changes which sign-in methods (MFA, FIDO2, passwordless, Temporary Access Pass) the tenant allows and who may use them."),
    (_W, r"^/certificateBasedAuthConfiguration|^/organization/[^/]+/certificateBasedAuthConfiguration|^/directory/publicKeyInfrastructure",
     "Changes certificate-based authentication: which certificate authorities are trusted for user sign-in."),
    (_W, r"^/directory/recovery",
     "Starts, changes or cancels a directory recovery job or snapshot; recovery overwrites current directory objects with an earlier state."),
    (_W, r"^/directory/administrativeUnits",
     "Changes administrative units, which scope admin role permissions to a set of users, groups and devices."),
    (_W, r"^/auditLogs/signIns/(confirmCompromised|confirmSafe|dismiss)$",
     "Sets the risk state of the users behind the given sign-ins (compromised, safe or dismissed); can trigger risk-based policies."),
    (_W, r"/(appManagementPolicies|tokenIssuancePolicies|tokenLifetimePolicies|claimsMappingPolicies|homeRealmDiscoveryPolicies)(/\{[^}]+\})?/\$ref$",
     "Attaches or detaches a tenant policy (token, claims or app management) to an application or service principal."),
    (_W, r"/remoteDesktopSecurityConfiguration",
     "Changes the remote desktop security configuration of a service principal (approved client apps, target device groups)."),
    (_W, r"/synchronization/acquireAccessToken$",
     "Sets the credentials Entra provisioning uses to connect to the target application."),
    (_W, r"/cloudPCs/\{[^}]+\}/reprovision$",
     "Reprovisions a Cloud PC: it is rebuilt and local data on it is lost."),
    (_W, r"/cloudPCs/\{[^}]+\}/endGracePeriod$",
     "Ends the grace period of a Cloud PC early; the Cloud PC is deprovisioned and its data lost."),
    (_W, r"/cloudPCs/\{[^}]+\}/reboot$",
     "Restarts a Cloud PC; unsaved work of the signed-in user is lost."),
    (_W, r"/cloudPCs/\{[^}]+\}/resize$",
     "Resizes a Cloud PC to another size/license (cost impact); the Cloud PC restarts."),
    (_W, r"/wipeManagedAppRegistrationsByDeviceTag$",
     "Wipes company data from the managed app registrations of all devices with the given device tag."),
    (_W, r"/restoreFactoryDefaults$",
     "Resets a printer to factory defaults; its configuration is lost."),
    (_W, r"^/storage/fileStorage/(containers|deletedContainers)/[^/]+/lock$",
     "Locks a SharePoint Embedded container; its content becomes read-only."),
    (_W, r"^/storage/fileStorage/(containers|deletedContainers)/[^/]+/unlock$",
     "Unlocks a SharePoint Embedded container; its content becomes writable again."),
    (_W, r"^/storage/fileStorage/(containers|deletedContainers)/[^/]+/activate$",
     "Activates a SharePoint Embedded container so it can be used."),
    (_W, r"^/solutions/backupRestore/enable$",
     "Turns on the Microsoft 365 Backup service for the tenant."),
    (_W, r"^/solutions/backupRestore/protectionUnits/[^/]+/offboard$",
     "Offboards a backup protection unit; the mailbox, drive or site is no longer backed up."),
    (_W, r"^/solutions/backupRestore/restoreSessions/[^/]+/activate$",
     "Starts a restore session: backed-up content is written back and can overwrite current content."),
    (_W, r"^/chats/\{[^}]+\}/removeAllAccessForUser$",
     "Removes a user's access to a chat and its history."),
    (_W, r"^/communications/calls/\{[^}]+\}/transfer$", "Transfers an active call to another person or number."),
    (_W, r"^/communications/calls/\{[^}]+\}/answer$", "Answers an incoming call; media starts flowing."),
    (_W, r"^/communications/calls/\{[^}]+\}/reject$", "Rejects an incoming call; the caller is told it was declined."),
    (_W, r"^/communications/calls/\{[^}]+\}/updateRecordingStatus$",
     "Tells participants that call recording started or stopped."),
    (_W, r"/schedule/share$", "Publishes the team schedule; team members are notified of the shared shifts."),
    (_W, r"/teamwork/deleteTargetedMessage$", "Deletes a targeted Teams message."),
    (_W, r"/reportMessage$",
     "Reports a message to Microsoft as junk, phishing or not junk; the message may be moved."),
    (_W, r"/distributionLists/\{[^}]+\}/(addMembers|deleteMembers)$",
     "Changes the members of a personal distribution list; mail sent to the list reaches them."),
    (_W, r"^/solutions/migrations/crossTenantMigrationJobs.*/migrate$",
     "Starts a cross-tenant user migration: the user's data is moved to another tenant."),
    (_W, r"/resetPassword$|/changePassword$|/authentication/passwordMethods", "Resets or changes a user's password."),
    (_W, r"/authentication/temporaryAccessPassMethods", "Creates or removes a Temporary Access Pass, which lets the holder sign in as the user."),
    (_W, r"/authentication/", "Creates, changes or removes a user's sign-in (MFA/auth) method."),
    (_W, r"/(addPassword|removePassword|addKey|removeKey|addTokenSigningCertificate|setVerifiedPublisher|unsetVerifiedPublisher)$|/passwordCredentials|/keyCredentials|/federatedIdentityCredentials|/synchronization/secrets|/uploadClientCertificate$|/updateAdDomainPassword$",
     "Adds, replaces or removes application credentials (secrets, keys, certificates)."),
    (_W, r"^/oauth2PermissionGrants|/oauth2PermissionGrants|/appRoleAssignments|/appRoleAssignedTo|/delegatedPermissionClassifications|/permissionGrantPolicies|/permissionGrants|/grant$|/consent",
     "Grants or revokes API permissions / admin consent."),
    (_W, r"^/roleManagement/|^/directoryRoles|^/directoryRoleTemplates|/roleAssignments|/transitiveRoleAssignments|^/privilegedAccess|/scopedRoleMembers|/roleAssignmentSchedule|/roleEligibilitySchedule|/eligibilityScheduleRequests|/assignmentScheduleRequests|/privilegedRoleAssignmentRequests|/microsoft\.graph\.entitlementManagement",
     "Changes directory role assignments or PIM activation (privilege change)."),
    (_W, r"^/identity/conditionalAccess|^/policies/(conditionalAccess|authorization|authenticationMethods|authenticationStrength|crossTenantAccess|identitySecurityDefaults|permissionGrant|featureRolloutPolicies|homeRealmDiscovery|claimsMapping|activityBasedTimeout|adminConsentRequest|tokenIssuance|tokenLifetime|b2cAuthenticationMethods|deviceRegistration|mobilityManagement|externalIdentities|appManagement|servicePrincipalCreation|federatedToken|roleManagement|authenticationFlows|enableDefaultAuthorization|identityRiskPolicy)|^/identity/(namedLocations|authenticationEventsFlows|customAuthenticationExtensions|apiConnectors|b2xUserFlows|userFlowAttributes|identityProviders|authenticationEventListeners|continuousAccessEvaluationPolicy|securityDefaults)|^/directory/(crossTenantAccessPolicy|federationConfigurations|onPremisesSynchronization|certificateAuthorities|publicKeyInfrastructure)|^/identityProtection/(riskyUsers|riskyServicePrincipals)/(confirmCompromised|dismiss|confirmSafe)|^/identityProtection/",
     "Changes tenant identity security policy (conditional access, authentication or cross-tenant policy)."),
    (_W, r"^/policies/", "Changes a tenant-wide policy."),
    (_W, r"^/domains|^/organization|^/directory/(federation|domains)|/federationConfiguration|/verify$|/forceTakeover$|/promote$|^/admin/|^/settings|^/directorySettingTemplates|^/directory/onPremises|^/contracts|^/subscribedSkus|^/teamwork/(teamsAppSettings)|^/groupSettings|/branding|^/places",
     "Changes tenant-wide settings, domains, federation or organization configuration."),
    (_W, r"/sendMail$|/send$|/forward$|/replyAll$|/reply$|/microsoft\.graph\.sendMail$",
     "Sends email or a message to other people; cannot be recalled."),
    (_W, r"^/(users|groups)/.*(/events(/\{[^/]+\})?|/(accept|tentativelyAccept|decline|cancel|snooze|dismissReminder))$",
     "Creates or changes a calendar event; attendees may receive invitations or cancellations."),
    (_W, r"(?=^/(chats|teams|teamwork|communications)(/|$)|^/users/\{[^}]+\}/(chats|joinedTeams|onlineMeetings|teamwork)(/|$)).*(/|^)(messages|replies|hostedContents|sendActivityNotification|softDelete|undoSoftDelete|onlineMeetings)(/|$)|/chats$|/microsoft\.graph\.teamsAdministration",
     "Posts, changes or removes Teams chat or channel messages or meetings visible to other people."),
    (_W, r"^/invitations", "Invites an external user; an invitation email can be sent."),
    (_W, r"managedDevices/\{[^}]+\}/(wipe|retire|resetPasscode|remoteLock|cleanWindowsDevice|rebootNow|shutDown|disableLostMode|enableLostMode|bypassActivationLock|recoverPasscode|requestRemoteAssistance|locateDevice|windowsDefenderScan|deprovision|setDeviceName|logoutSharedAppleDeviceActiveUser|activateDeviceEsim|removeDevicesFromLocalAdminGroup|triggerConfigurationManagerAction|initiateOnDemandProactiveRemediation|reprovisionCloudPc|createDeviceLog|rotate|sendCustomNotificationToCompanyPortal|pauseConfigurationRefresh|updateWindowsDeviceAccount|syncDevice)|/(wipe|retire|resetPasscode|remoteLock|rebootNow|shutDown|remoteLock)$|managedDevices/\{[^}]+\}$|/bulkWipe|/executeAction$|/deleteUserFromSharedAppleDevice$|^/deviceManagement/(deviceCompliancePolicies|deviceConfigurations|configurationPolicies|deviceManagementScripts|deviceShellScripts|deviceHealthScripts|intents|windowsAutopilot|importedWindowsAutopilot|templates|compliancePolicies|windowsFeatureUpdateProfiles|windowsQualityUpdateProfiles|windowsDriverUpdateProfiles)|^/deviceAppManagement/",
     "Acts on enrolled devices or changes Intune policy that is pushed to managed devices (wipe, retire, lock, reset, policy deployment)."),
    (_W, r"^/devices/\{[^}]+\}$|^/devices$|/registeredOwners|/registeredUsers|/bitlocker", "Changes or removes a device identity (Entra device registration)."),
    (_W, r"/permanentDelete$|^/directory/deletedItems|^/directory/deletedItems/|/restore$|/microsoft\.graph\.identityGovernance\.restore$",
     "Restores or permanently deletes directory/files items."),
    (_W, r"/revokeSignInSessions$|/invalidateAllRefreshTokens$|/revokeSessions$|/signOutFromAllSessions$|/exportPersonalData$|/removeAllDevicesFromManagement$",
     "Signs the user out everywhere or exports/bulk-removes the user's data."),
    (_W, r"/assignLicense$|/microsoft\.graph\.assignLicense$|/licenseDetails|/subscribedSkus", "Changes license assignments (billing impact)."),
    (_W, r"^/security/cases|^/security/(alerts|alerts_v2|incidents|collaboration|identities|attackSimulation|labels|triggers|auditLog)|/microsoft\.graph\.security\.(purgeData|applyHold|removeHold|export|invokeAction|remediate|moveAlerts|mergeIncidents)",
     "Changes security cases, incidents, holds or remediation state; some actions delete mail/data."),
    (_W, r"^/users/\{[^}]+\}$|^/users$|^/groups/\{[^}]+\}$|^/groups$|^/teams/\{[^}]+\}$|^/teams$|^/sites/\{[^}]+\}$|^/drives/\{[^}]+\}$|^/storage/fileStorage/containers/\{[^}]+\}$|^/applications/\{[^}]+\}$|^/servicePrincipals/\{[^}]+\}$|/members(/\{[^}]+\})?/\$ref$|/owners(/\{[^}]+\})?/\$ref$|/microsoft\.graph\.(archive|unarchive|clone)$|/(archive|unarchive|clone)$|/members$|/owners$|/addMember$|/removeMember$|/members/add$|/members/remove$",
     "Creates, changes or removes a user, group, team, site, drive, application or membership."),
]
_HR_RE = [(m, re.compile(p), t) for m, p, t in HIGH_RISK]

# Recoverability of deletes: one statement per operation, shared by classify() and the
# tools layer (which calls recoverable_note to describe a delete).
_PERMANENT_DELETE = re.compile(r"^/directory/deletedItems/\{[^}]+\}$|^/directory/deletedItems/\{[^}]+\}/")
_RECOVERABLE: list[tuple[re.Pattern, str]] = [
    (re.compile(r"^/groups/\{[^}]+\}$"),
     "Microsoft 365 groups: soft-deleted, recoverable 30 days; security groups: permanent."),
    (re.compile(r"^/teams/\{[^}]+\}$"),
     "The backing Microsoft 365 group is soft-deleted, recoverable 30 days."),
    (re.compile(r"^/(users|applications|servicePrincipals|directory/administrativeUnits)/\{[^}]+\}$"),
     "Soft-deleted, recoverable 30 days."),
    (re.compile(r"^/drives/\{[^}]+\}/items/\{[^}]+\}$"),
     "Moved to the recycle bin, recoverable until it is emptied."),
]


def recoverable_note(method: str, path: str) -> str | None:
    """One-sentence recoverability statement for a DELETE, or None when nothing is known."""
    if method.upper() != "DELETE":
        return None
    p = _norm(path)
    if _PERMANENT_DELETE.search(p):
        return "Permanently deletes a soft-deleted directory object; cannot be recovered."
    for r, text in _RECOVERABLE:
        if r.search(p):
            return text
    return None


# ---------------------------------------------------------------------------
# Long-running operations (202 + Location). The spec does not document 202,
# so this list follows Microsoft docs.
# ---------------------------------------------------------------------------
LRO_PATHS: list[tuple[str, str]] = [
    ("POST", r"^/teams$"),
    ("POST", rf"^/teams/{_ID}/(clone|archive|unarchive)$"),
    ("POST", rf"^/teams/{_ID}/channels/{_ID}/(archive|unarchive)$"),
    ("POST", rf"^/teams/{_ID}/channels/{_ID}/completeMigration$"),
    ("POST", rf"^/drives/{_ID}/items/{_ID}/copy$"),
    ("POST", rf"^/drives/{_ID}/items/{_ID}/(follow|unfollow)$"),
    ("POST", r"/onenote/.*/(copyNotebook|copyToNotebook|copyToSectionGroup|copyToSection)$"),
    ("POST", r"/exportPersonalData$"),
    ("POST", r"/microsoft\.graph\.security\.(estimateStatistics|purgeData|exportResult|exportReport|addToReviewSet|applyHold|removeHold|updateIndex|export|close|reopen|activate|release)$"),
    ("POST", r"/exportItems$"),
    ("POST", r"/microsoft\.graph\.partners\.billing\.export$"),
    ("POST", r"^/solutions/backupRestore/.*/(activate|deactivate|provision)$"),
    ("POST", r"/deviceManagement/virtualEndpoint/cloudPCs/\{[^}]+\}/(reprovision|resize|restore|endGracePeriod)$"),
    ("POST", r"^/directory/recovery/.*"),
    ("POST", r"/provisionOnDemand$"),
]
_LRO_RE = [(m, re.compile(p)) for m, p in LRO_PATHS]


def classify(method: str, path: str, operation_id: str = "", summary: str = "") -> Classification:
    m = method.upper()
    p = _norm(path)
    lro = any(mm == m and r.search(p) for mm, r in _LRO_RE)

    for sm, r, why in _SECRET_RE:
        if sm == m and r.search(p):
            risk = "Returns a password / secret in plain text: " + why + "."
            if m != "GET":
                hr = _high_risk(m, p)
                if hr:
                    risk = risk + " " + hr
            return Classification(READ_RESTRICTED, True, risk, lro, "secret: " + why)

    if m == "GET":
        why = _restricted_get(p)
        if why:
            return Classification(READ_RESTRICTED, False, None, lro, "restricted: " + why)
        return Classification(READ, False, None, lro, "GET")

    if m == "DELETE":
        note = recoverable_note(m, p)
        if _PERMANENT_DELETE.search(p):
            risk = note
        else:
            risk = _high_risk(m, p)
            if note:
                risk = (risk or "Deletes the object.") + " " + note
            elif risk:
                risk += " Assume not recoverable unless the service keeps a recycle bin."
        return Classification(DELETE, False, risk, lro, "DELETE")

    if m == "POST":
        for r, cat, why in _POST_READ_RE:
            if r.search(p):
                return Classification(cat, False, None, lro, "query POST: " + why)
        return Classification(WRITE, False, _high_risk(m, p), lro, "POST")

    if m in ("PATCH", "PUT"):
        return Classification(WRITE, False, _high_risk(m, p), lro, m)

    return Classification(WRITE, False, None, lro, f"unknown method {m}: treated as write")


def _high_risk(method: str, p: str) -> str | None:
    for methods, r, text in _HR_RE:
        if method in methods and r.search(p):
            return text
    return None
