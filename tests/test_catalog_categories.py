import csv
import collections
from pathlib import Path

import pytest

from graph_mcp.catalog.categories import CATEGORIES, classify, recoverable_note

CSV = Path("/work/in/allspecs/ms-graph.endpoints.csv")


def c(method, path):
    return classify(method, path, "", "")


CASES = [
    ("GET", "/users", "read", False),
    ("GET", "/me", "read", False),
    ("GET", "/users/{user-id}/memberOf", "read", False),
    ("GET", "/groups/{group-id}/members", "read", False),
    ("GET", "/domains", "read", False),
    ("GET", "/contacts/{orgContact-id}", "read", False),
    ("GET", "/admin/serviceAnnouncement/messages", "read", False),
    ("GET", "/deviceManagement/managedDevices", "read", False),
    ("GET", "/reports/getOffice365ActiveUserCounts(period='{period}')", "read", False),
    ("GET", "/security/threatIntelligence/hosts", "read", False),
    ("GET", "/solutions/virtualEvents/events", "read", False),
    ("GET", "/me/messages", "read_restricted", False),
    ("GET", "/users/{user-id}/mailFolders/{mailFolder-id}/messages", "read_restricted", False),
    ("GET", "/teams/{team-id}/channels/{channel-id}/messages", "read_restricted", False),
    ("GET", "/chats/{chat-id}/messages", "read_restricted", False),
    ("GET", "/drives/{drive-id}/items/{driveItem-id}/content", "read_restricted", False),
    ("GET", "/me/photo/$value", "read_restricted", False),
    ("GET", "/users/{user-id}/onenote/notebooks", "read_restricted", False),
    ("GET", "/me/contacts", "read_restricted", False),
    ("GET", "/users/{user-id}/events", "read_restricted", False),
    ("GET", "/me/calendar", "read_restricted", False),
    ("GET", "/users/{user-id}/authentication/methods", "read_restricted", False),
    ("GET", "/auditLogs/signIns", "read_restricted", False),
    ("GET", "/auditLogs/directoryAudits", "read_restricted", False),
    ("GET", "/security/alerts_v2", "read_restricted", False),
    ("GET", "/security/incidents", "read_restricted", False),
    ("GET", "/security/cases/ediscoveryCases", "read_restricted", False),
    ("GET", "/reports/getEmailActivityUserDetail(period='{period}')", "read_restricted", False),
    ("GET", "/identityProtection/riskyUsers", "read_restricted", False),
    ("GET", "/me/todo/lists", "read_restricted", False),
    ("GET", "/informationProtection/bitlocker/recoveryKeys", "read_restricted", False),
    ("GET", "/informationProtection/bitlocker/recoveryKeys/{bitlockerRecoveryKey-id}", "read_restricted", True),
    ("GET", "/directory/deviceLocalCredentials/{deviceLocalCredentialInfo-id}", "read_restricted", True),
    ("GET", "/security/identities/sensors/microsoft.graph.security.getDeploymentAccessKey()", "read_restricted", True),
    ("POST", "/applications/{application-id}/addPassword", "read_restricted", True),
    ("POST", "/servicePrincipals/{servicePrincipal-id}/addPassword", "read_restricted", True),
    ("POST", "/users/{user-id}/authentication/temporaryAccessPassMethods", "read_restricted", True),
    ("POST", "/me/authentication/temporaryAccessPassMethods", "read_restricted", True),
    ("POST", "/users/{user-id}/authentication/methods/{authenticationMethod-id}/resetPassword", "read_restricted", True),
    ("POST", "/drives/{drive-id}/items/{driveItem-id}/createLink", "read_restricted", True),
    ("POST", "/drives/{drive-id}/items/{driveItem-id}/createUploadSession", "read_restricted", True),
    ("POST", "/me/messages/{message-id}/attachments/createUploadSession", "read_restricted", True),
    ("POST", "/servicePrincipals/{servicePrincipal-id}/addTokenSigningCertificate", "read_restricted", True),
    ("POST", "/servicePrincipals/{servicePrincipal-id}/getPasswordSingleSignOnCredentials", "read_restricted", True),
    ("POST", "/directoryObjects/getByIds", "read", False),
    ("POST", "/users/{user-id}/checkMemberGroups", "read", False),
    ("POST", "/groups/{group-id}/getMemberObjects", "read", False),
    ("POST", "/applications/validateProperties", "read", False),
    ("POST", "/search/query", "read_restricted", False),
    ("POST", "/security/microsoft.graph.security.runHuntingQuery", "read_restricted", False),
    ("POST", "/deviceManagement/reports/getDeviceNonComplianceReport", "read", False),
    ("POST", "/users", "write", False),
    ("POST", "/users/{user-id}/sendMail", "write", False),
    ("POST", "/groups/{group-id}/members/$ref", "write", False),
    ("POST", "/teams", "write", False),
    ("POST", "/drives/{drive-id}/items/{driveItem-id}/copy", "write", False),
    ("POST", "/deviceManagement/managedDevices/{managedDevice-id}/wipe", "write", False),
    ("PATCH", "/users/{user-id}", "write", False),
    ("PUT", "/drives/{drive-id}/items/{driveItem-id}/content", "write", False),
    ("DELETE", "/users/{user-id}", "delete", False),
    ("DELETE", "/groups/{group-id}/members/{directoryObject-id}/$ref", "delete", False),
    ("DELETE", "/directory/deletedItems/{directoryObject-id}", "delete", False),
    # restricted reads (personal / security content)
    ("GET", "/copilot/interactionHistory/getAllEnterpriseInteractions()", "read_restricted", False),
    ("GET", "/copilot/users/{aiUser-id}/interactionHistory", "read_restricted", False),
    ("GET", "/copilot/users/{aiUser-id}/interactionHistory/getAllEnterpriseInteractions()", "read_restricted", False),
    ("GET", "/copilot/reports/getMicrosoft365CopilotUsageUserDetail(period='{period}',version='@version')", "read_restricted", False),
    ("GET", "/copilot/reports/getMicrosoft365CopilotUserCountSummary(period='{period}',version='@version')", "read", False),
    ("GET", "/communications/getAllOnlineMeetingMessages()", "read_restricted", False),
    ("GET", "/users/{user-id}/teamwork/getAllTargetedMessages()", "read_restricted", False),
    ("GET", "/users/{user-id}/teamwork/getAllRetainedTargetedMessages()", "read_restricted", False),
    ("GET", "/solutions/virtualEvents/townhalls/{virtualEventTownhall-id}/registrations(email='{email}')", "read_restricted", False),
    ("GET", "/solutions/virtualEvents/webinars/{virtualEventWebinar-id}/registrations(userId='{userId}')", "read_restricted", False),
    ("GET", "/employeeExperience/learningCourseActivities(externalcourseActivityId='{externalcourseActivityId}')", "read_restricted", False),
    ("GET", "/employeeExperience/learningProviders/{learningProvider-id}/learningCourseActivities(externalcourseActivityId='{x}')", "read_restricted", False),
    ("GET", "/users/{user-id}/employeeExperience/learningCourseActivities(externalcourseActivityId='{x}')", "read_restricted", False),
    ("GET", "/reports/getGroupArchivedPrintJobs(groupId='{groupId}',startDateTime={startDateTime},endDateTime={endDateTime})", "read_restricted", False),
    ("GET", "/reports/getPrinterArchivedPrintJobs(printerId='{printerId}',startDateTime={startDateTime},endDateTime={endDateTime})", "read_restricted", False),
    ("GET", "/admin/exchange/tracing/messageTraces", "read_restricted", False),
    ("GET", "/admin/exchange/tracing/messageTraces/{exchangeMessageTrace-id}/getDetailsByRecipient(recipientAddress='{r}')", "read_restricted", False),
    ("GET", "/users/{user-id}/exportDeviceAndAppManagementData()", "read_restricted", False),
    ("GET", "/users/{user-id}/exportDeviceAndAppManagementData(skip={skip},top={top})", "read_restricted", False),
    ("GET", "/solutions/backupRestore/restoreSessions", "read_restricted", False),
    ("GET", "/solutions/backupRestore/exchangeRestoreSessions/{exchangeRestoreSession-id}/mailboxRestoreArtifacts", "read_restricted", False),
    ("GET", "/solutions/backupRestore/sharePointRestoreSessions/{sharePointRestoreSession-id}", "read_restricted", False),
    ("GET", "/communications/callRecords/{callRecord-id}/sessions", "read_restricted", False),
    ("GET", "/communications/presences/{presence-id}", "read_restricted", False),
    ("GET", "/users/{user-id}/presence", "read_restricted", False),
    ("POST", "/communications/getPresencesByUserId", "read_restricted", False),
    ("GET", "/solutions/backupRestore/protectionPolicies", "read", False),
]


@pytest.mark.parametrize("method,path,cat,secret", CASES)
def test_spot(method, path, cat, secret):
    r = c(method, path)
    assert (r.category, r.secret) == (cat, secret), r


def test_lro():
    assert c("POST", "/teams/{team-id}/clone").lro
    assert not c("GET", "/teams").lro


RISK = [
    ("POST", "/users/{user-id}/authentication/methods/{authenticationMethod-id}/resetPassword", "password"),
    ("POST", "/users/{user-id}/authentication/temporaryAccessPassMethods", "Temporary Access Pass"),
    ("DELETE", "/users/{user-id}/authentication/phoneMethods/{phoneAuthenticationMethod-id}", "sign-in"),
    ("POST", "/applications/{application-id}/addKey", "credentials"),
    ("POST", "/roleManagement/directory/roleAssignments", "role"),
    ("POST", "/identity/conditionalAccess/policies", "policy"),
    ("POST", "/oauth2PermissionGrants", "permissions"),
    ("POST", "/users/{user-id}/appRoleAssignments", "permissions"),
    ("POST", "/users/{user-id}/sendMail", "Sends"),
    ("POST", "/me/messages/{message-id}/forward", "Sends"),
    ("POST", "/deviceManagement/managedDevices/{managedDevice-id}/retire", "devices"),
    ("POST", "/deviceManagement/managedDevices/{managedDevice-id}/resetPasscode", "devices"),
    ("DELETE", "/users/{user-id}", "recoverable 30 days"),
    ("DELETE", "/directory/deletedItems/{directoryObject-id}", "Permanently"),
    ("POST", "/directory/deletedItems/{directoryObject-id}/restore", "Restores"),
    ("POST", "/users/{user-id}/revokeSignInSessions", "Signs the user out"),
    ("PATCH", "/domains/{domain-id}", "tenant-wide"),
    ("POST", "/teams/{team-id}/channels/{channel-id}/messages", "Teams"),
    ("POST", "/invitations", "Invites"),
]


@pytest.mark.parametrize("method,path,frag", RISK)
def test_risk(method, path, frag):
    r = c(method, path)
    assert r.risk and frag.lower() in r.risk.lower(), r


def test_secret_risk_starts_with_plaintext():
    assert c("POST", "/applications/{application-id}/addPassword").risk.startswith(
        "Returns a password / secret in plain text")


def test_all_csv_ops():
    rows = list(csv.DictReader(CSV.open()))
    assert len(rows) > 18000
    counts = collections.Counter()
    secrets = []
    for r in rows:
        x = classify(r["method"], r["path"], r["operation_id"], r["summary"])
        assert x.category in CATEGORIES
        if r["method"] == "GET":
            assert x.category in ("read", "read_restricted")
        elif r["method"] == "DELETE":
            assert x.category == "delete"
        elif x.category in ("read", "read_restricted"):
            assert x.secret or "query POST" in x.reason
        else:
            assert x.category == "write"
        if x.secret:
            assert x.category == "read_restricted"
            secrets.append((r["method"], r["path"]))
        counts[x.category] += 1
    print(dict(counts), "secret:", len(secrets))
    assert counts["read"] > 3000 and counts["delete"] == 2397


RISK2 = [
    ("PATCH", "/tenantRelationships/delegatedAdminRelationships/{delegatedAdminRelationship-id}", "GDAP"),
    ("POST", "/tenantRelationships/delegatedAdminRelationships/{delegatedAdminRelationship-id}/accessAssignments", "GDAP"),
    ("DELETE", "/tenantRelationships/delegatedAdminCustomers/{delegatedAdminCustomer-id}", "delegated admin customer"),
    ("PATCH", "/tenantRelationships/multiTenantOrganization", "multi-tenant"),
    ("POST", "/tenantRelationships/multiTenantOrganization/tenants", "multi-tenant"),
    ("POST", "/identityGovernance/privilegedAccess/group/assignmentScheduleRequests", "Privileged Identity"),
    ("POST", "/identityGovernance/privilegedAccess/group/eligibilitySchedules", "Privileged Identity"),
    ("PATCH", "/identityGovernance/appConsent/appConsentRequests/{appConsentRequest-id}", "consent"),
    ("POST", "/identityGovernance/accessReviews/definitions/{accessReviewScheduleDefinition-id}/instances/{accessReviewInstance-id}/applyDecisions", "Applies access review"),
    ("POST", "/identityGovernance/accessReviews/definitions/{d}/instances/{i}/batchRecordDecisions", "decisions in bulk"),
    ("POST", "/identityGovernance/accessReviews/definitions/{d}/instances/{i}/stop", "Stops an access review"),
    ("POST", "/identityGovernance/accessReviews/definitions/{d}/instances/{i}/sendReminder", "reminder"),
    ("POST", "/identityGovernance/entitlementManagement/resourceRoleScopes", "access-granting"),
    ("POST", "/identityGovernance/entitlementManagement/accessPackages/{a}/resourceRoleScopes", "access-granting"),
    ("POST", "/identityGovernance/entitlementManagement/catalogs/{c}/resourceRoles", "access-granting"),
    ("POST", "/identityGovernance/entitlementManagement/assignmentRequests", "entitlement management"),
    ("PATCH", "/authenticationMethodsPolicy", "sign-in methods"),
    ("POST", "/authenticationMethodsPolicy/authenticationMethodConfigurations", "sign-in methods"),
    ("PATCH", "/policies/authenticationMethodsPolicy/authenticationMethodConfigurations/{a}", "sign-in methods"),
    ("DELETE", "/authenticationMethodsPolicy/authenticationMethodConfigurations/{a}", "sign-in methods"),
    ("POST", "/certificateBasedAuthConfiguration", "certificate"),
    ("DELETE", "/directory/recovery/jobs/{recoveryJobBase-id}", "recovery"),
    ("POST", "/directory/recovery/jobs", "recovery"),
    ("POST", "/directory/administrativeUnits", "administrative units"),
    ("DELETE", "/directory/administrativeUnits/{administrativeUnit-id}", "recoverable 30 days"),
    ("DELETE", "/directory/administrativeUnits/{administrativeUnit-id}/members/{directoryObject-id}/$ref", "administrative units"),
    ("POST", "/auditLogs/signIns/confirmCompromised", "risk state"),
    ("POST", "/auditLogs/signIns/confirmSafe", "risk state"),
    ("POST", "/auditLogs/signIns/dismiss", "risk state"),
    ("DELETE", "/groups/{group-id}/members/{directoryObject-id}/$ref", "membership"),
    ("DELETE", "/groups/{group-id}/owners/{directoryObject-id}/$ref", "membership"),
    ("DELETE", "/applications/{application-id}/owners/{directoryObject-id}/$ref", "membership"),
    ("DELETE", "/servicePrincipals/{servicePrincipal-id}/owners/{directoryObject-id}/$ref", "membership"),
    ("DELETE", "/applications/{application-id}/tokenLifetimePolicies/{tokenLifetimePolicy-id}/$ref", "policy"),
    ("POST", "/servicePrincipals/{servicePrincipal-id}/claimsMappingPolicies/$ref", "policy"),
    ("DELETE", "/applications/{application-id}/appManagementPolicies/{appManagementPolicy-id}/$ref", "policy"),
    ("PATCH", "/servicePrincipals/{servicePrincipal-id}/remoteDesktopSecurityConfiguration", "remote desktop"),
    ("POST", "/servicePrincipals/{servicePrincipal-id}/remoteDesktopSecurityConfiguration/targetDeviceGroups", "remote desktop"),
    ("POST", "/servicePrincipals/{servicePrincipal-id}/synchronization/acquireAccessToken", "credentials"),
    ("POST", "/deviceManagement/virtualEndpoint/cloudPCs/{cloudPC-id}/reprovision", "Reprovisions"),
    ("POST", "/users/{user-id}/cloudPCs/{cloudPC-id}/reprovision", "Reprovisions"),
    ("POST", "/deviceManagement/virtualEndpoint/cloudPCs/{cloudPC-id}/endGracePeriod", "grace period"),
    ("POST", "/users/{user-id}/cloudPCs/{cloudPC-id}/reboot", "Restarts"),
    ("POST", "/deviceManagement/virtualEndpoint/cloudPCs/{cloudPC-id}/resize", "Resizes"),
    ("POST", "/me/cloudPCs/{cloudPC-id}/resize", "Resizes"),
    ("POST", "/users/{user-id}/wipeManagedAppRegistrationsByDeviceTag", "Wipes"),
    ("POST", "/drives/{drive-id}/items/{driveItem-id}/invite", "access"),
    ("POST", "/drives/{drive-id}/items/{driveItem-id}/permissions", "access"),
    ("PATCH", "/drives/{drive-id}/items/{driveItem-id}/permissions/{permission-id}", "access"),
    ("DELETE", "/drives/{drive-id}/list/permissions/{permission-id}", "access"),
    ("DELETE", "/sites/{site-id}/permissions/{permission-id}", "access"),
    ("POST", "/sites/{site-id}/permissions", "access"),
    ("POST", "/shares/{sharedDriveItem-id}/permission/revokeGrants", "access"),
    ("POST", "/drives/{drive-id}/items/{driveItem-id}/permissions/{permission-id}/revokeGrants", "access"),
    ("POST", "/print/printers/{printer-id}/restoreFactoryDefaults", "factory defaults"),
    ("POST", "/print/pullPrintPrinters/{printer-id}/restoreFactoryDefaults", "factory defaults"),
    ("POST", "/storage/fileStorage/containers/{fileStorageContainer-id}/lock", "Locks"),
    ("POST", "/storage/fileStorage/containers/{fileStorageContainer-id}/unlock", "Unlocks"),
    ("POST", "/storage/fileStorage/containers/{fileStorageContainer-id}/activate", "Activates"),
    ("POST", "/solutions/backupRestore/protectionUnits/{p}/offboard", "Offboards"),
    ("POST", "/solutions/backupRestore/enable", "Backup"),
    ("POST", "/chats/{chat-id}/removeAllAccessForUser", "access to a chat"),
    ("POST", "/communications/calls/{call-id}/transfer", "Transfers"),
    ("POST", "/communications/calls/{call-id}/answer", "Answers"),
    ("POST", "/communications/calls/{call-id}/reject", "Rejects"),
    ("POST", "/communications/calls/{call-id}/updateRecordingStatus", "recording"),
    ("POST", "/teams/{team-id}/schedule/share", "schedule"),
    ("POST", "/users/{user-id}/teamwork/deleteTargetedMessage", "targeted"),
    ("POST", "/users/{user-id}/messages/{message-id}/reportMessage", "Reports"),
    ("POST", "/users/{user-id}/distributionLists/{d}/addMembers", "distribution list"),
    ("POST", "/solutions/migrations/crossTenantMigrationJobs/{j}/migrate", "migration"),
]


@pytest.mark.parametrize("method,path,frag", RISK2)
def test_risk_text_present(method, path, frag):
    r = c(method, path)
    assert r.risk and frag.lower() in r.risk.lower(), r


@pytest.mark.parametrize("path", [
    "/users/{user-id}/messages/{message-id}/createReply",
    "/users/{user-id}/messages/{message-id}/createReplyAll",
    "/me/messages/{message-id}/createForward",
])
def test_draft_creating_actions_do_not_claim_to_send(path):
    r = c("POST", path)
    assert not r.risk or "send" not in r.risk.lower()


def test_real_send_actions_keep_send_risk():
    for path in ("/users/{user-id}/messages/{message-id}/send", "/users/{user-id}/messages/{message-id}/reply",
                 "/users/{user-id}/messages/{message-id}/replyAll", "/users/{user-id}/messages/{message-id}/forward"):
        assert "Sends" in c("POST", path).risk


def test_secret_ops_stay_read_restricted():
    for method, path in (("POST", "/drives/{drive-id}/items/{driveItem-id}/createLink"),
                         ("POST", "/applications/{application-id}/addPassword"),
                         ("GET", "/directory/deviceLocalCredentials/{id}")):
        r = c(method, path)
        assert r.category == "read_restricted" and r.secret


DELETE_NOTES = [
    ("/groups/{group-id}", "Microsoft 365 groups: soft-deleted, recoverable 30 days; security groups: permanent."),
    ("/teams/{team-id}", "The backing Microsoft 365 group is soft-deleted, recoverable 30 days."),
    ("/users/{user-id}", "Soft-deleted, recoverable 30 days."),
    ("/applications/{application-id}", "Soft-deleted, recoverable 30 days."),
    ("/servicePrincipals/{servicePrincipal-id}", "Soft-deleted, recoverable 30 days."),
    ("/directory/administrativeUnits/{administrativeUnit-id}", "Soft-deleted, recoverable 30 days."),
    ("/drives/{drive-id}/items/{driveItem-id}", "Moved to the recycle bin, recoverable until it is emptied."),
    ("/directory/deletedItems/{directoryObject-id}", "Permanently deletes a soft-deleted directory object; cannot be recovered."),
    ("/domains/{domain-id}", None),
    ("/groups/{group-id}/members/{directoryObject-id}/$ref", None),
]


@pytest.mark.parametrize("path,note", DELETE_NOTES)
def test_recoverable_note(path, note):
    assert recoverable_note("DELETE", path) == note


def test_recoverable_note_only_for_delete():
    assert recoverable_note("GET", "/groups/{group-id}") is None
    assert recoverable_note("delete", "/groups/{group-id}") is not None


def test_delete_risk_has_exactly_one_recoverability_statement():
    r = c("DELETE", "/groups/{group-id}").risk
    assert r.count("recoverable") == 1 and "Assume not recoverable" not in r
    assert "Microsoft 365 groups: soft-deleted, recoverable 30 days; security groups: permanent." in r
    r = c("DELETE", "/drives/{drive-id}/items/{driveItem-id}").risk
    assert "recycle bin" in r and r.count("recover") == 1
    assert "Assume not recoverable" in c("DELETE", "/groups/{group-id}/members/{x}/$ref").risk
