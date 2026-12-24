import collections
import csv
import pathlib

import pytest

from graph_mcp.catalog.domains import DOMAINS, domain_of

CSV = pathlib.Path("/work/in/allspecs/ms-graph.endpoints.csv")

SPOT = [
    ("/users/{user-id}/messages", "mail"),
    ("/me/messages/{message-id}", "mail"),
    ("/me/mailFolders/{mailFolder-id}/childFolders", "mail"),
    ("/users/{user-id}/sendMail", "mail"),
    ("/users/{user-id}/events", "calendar"),
    ("/me/calendars/{calendar-id}/events", "calendar"),
    ("/me/findMeetingTimes", "calendar"),
    ("/users/{user-id}/drive/root", "onedrive"),
    ("/drives/{drive-id}/items/{driveItem-id}", "onedrive"),
    ("/shares/{sharedDriveItem-id}", "onedrive"),
    ("/users/{user-id}/joinedTeams/{team-id}/channels", "teams"),
    ("/me/chats", "teams"),
    ("/teams/{team-id}/members", "teams"),
    ("/groups/{group-id}/team/channels", "teams"),
    ("/groups/{group-id}/drive", "onedrive"),
    ("/groups/{group-id}/sites/{site-id}/lists", "sharepoint"),
    ("/groups/{group-id}/members", "groups"),
    ("/groups/{group-id}/planner/plans", "planner"),
    ("/sites/{site-id}/lists", "sharepoint"),
    ("/users/{user-id}/authentication/methods", "auth_methods"),
    ("/me/authentication/passwordMethods", "auth_methods"),
    ("/users/{user-id}/managedDevices/{managedDevice-id}", "intune"),
    ("/users/{user-id}/managedAppRegistrations", "intune"),
    ("/deviceManagement/managedDevices", "intune"),
    ("/deviceAppManagement/mobileApps", "intune"),
    ("/users/{user-id}/contacts", "contacts"),
    ("/me/contactFolders", "contacts"),
    ("/users/{user-id}/onenote/notebooks", "onenote"),
    ("/me/todo/lists", "planner"),
    ("/planner/plans/{plannerPlan-id}", "planner"),
    ("/users/{user-id}", "users"),
    ("/me", "users"),
    ("/users/{user-id}/manager", "users"),
    ("/users(userPrincipalName='{userPrincipalName}')/messages", "mail"),
    ("/users(userPrincipalName='{userPrincipalName}')", "users"),
    ("/applications(appId='{appId}')", "applications"),
    ("/servicePrincipals/{servicePrincipal-id}", "applications"),
    ("/identity/conditionalAccess/policies", "identity_policies"),
    ("/roleManagement/directory/roleAssignments", "roles"),
    ("/auditLogs/signIns", "reports"),
    ("/reports/getEmailActivityCounts(period='{period}')", "reports"),
    ("/security/alerts_v2", "security"),
    ("/domains/{domain-id}", "directory"),
    ("/admin/serviceAnnouncement/issues", "admin"),
]


def test_spot():
    for path, want in SPOT:
        assert domain_of(path, "") == want, path


def test_domains_known():
    assert len(DOMAINS) == 30 and "other" in DOMAINS


@pytest.mark.skipif(not CSV.exists(), reason="csv missing")
def test_all_ops():
    rows = list(csv.DictReader(CSV.open()))
    assert len(rows) == 18243
    cnt = collections.Counter()
    for r in rows:
        d = domain_of(r["path"], r["operation_id"])
        assert d in DOMAINS, r
        cnt[d] += 1
    for d, n in sorted(cnt.items(), key=lambda t: -t[1]):
        print(f"{d:22s}{n}")
    assert sum(cnt.values()) == 18243
    assert cnt["other"] < 18243 * 0.01
