"""Business domains for the Graph operation catalog.

One domain per operation, decided on the canonical path (the first segments,
and for shared heads such as /users/{id}/... the next segment).
"""
from __future__ import annotations

import re

DOMAINS: dict[str, str] = {
    "identity_governance": "Identity governance (entitlement management, lifecycle workflows, access reviews, terms of use)",
    "onedrive": "OneDrive and drives (drives, driveItems, shares)",
    "users": "Users (profile, licenses, manager, membership, settings, insights)",
    "sharepoint": "SharePoint sites, lists, pages, term store, file storage containers",
    "teams": "Microsoft Teams, chats, online meetings, calls, presence",
    "intune": "Intune device and app management",
    "security": "Security (alerts, incidents, hunting, labels, cases, threat intelligence)",
    "directory": "Directory core (domains, organization, subscribed SKUs, admin units, privacy, tenant relationships)",
    "identity_policies": "Identity and policies (conditional access, identity protection, user flows, tenant policies)",
    "solutions": "Solutions (Bookings, virtual events, backup and restore, migrations)",
    "applications": "Applications and service principals",
    "education": "Education",
    "roles": "Role management (RBAC, directory roles)",
    "onenote": "OneNote",
    "calendar": "Calendar (calendars, events, meeting times)",
    "planner": "To Do and Planner",
    "mail": "Mail (messages, folders, rules, mailbox settings)",
    "groups": "Groups",
    "admin": "Microsoft 365 admin (service health, Exchange, Teams, SharePoint settings)",
    "reports": "Usage reports and audit/sign-in logs",
    "print": "Cloud printing",
    "places": "Places (rooms, buildings)",
    "devices": "Entra registered devices",
    "auth_methods": "Authentication methods and their policies",
    "contacts": "Contacts and contact folders",
    "employee_experience": "Employee experience (Viva, learning, communities)",
    "connectors": "Search and external connections",
    "copilot": "Microsoft 365 Copilot",
    "activities": "User activities",
    "other": "Other",
}

_HEAD = {
    "identityGovernance": "identity_governance", "agreements": "identity_governance",
    "agreementAcceptances": "identity_governance",
    "drives": "onedrive", "shares": "onedrive",
    "sites": "sharepoint", "storage": "sharepoint",
    "deviceAppManagement": "intune", "deviceManagement": "intune",
    "security": "security", "informationProtection": "security", "compliance": "security",
    "solutions": "solutions", "education": "education",
    "teams": "teams", "chats": "teams", "communications": "teams", "teamwork": "teams",
    "appCatalogs": "teams", "teamsTemplates": "teams",
    "roleManagement": "roles", "directoryRoles": "roles", "directoryRoleTemplates": "roles",
    "identity": "identity_policies", "policies": "identity_policies",
    "identityProtection": "identity_policies", "identityProviders": "identity_policies",
    "authenticationMethodsPolicy": "auth_methods",
    "authenticationMethodConfigurations": "auth_methods",
    "servicePrincipals": "applications", "applications": "applications",
    "applicationTemplates": "applications", "oauth2PermissionGrants": "applications",
    "filterOperators": "applications", "functions": "applications",
    "admin": "admin",
    "directory": "directory", "organization": "directory", "domains": "directory",
    "domainDnsRecords": "directory", "subscribedSkus": "directory", "contracts": "directory",
    "directoryObjects": "directory", "schemaExtensions": "directory",
    "dataPolicyOperations": "directory", "privacy": "directory",
    "tenantRelationships": "directory", "invitations": "directory",
    "certificateBasedAuthConfiguration": "directory", "scopedRoleMemberships": "directory",
    "permissionGrants": "directory",
    "groupSettings": "groups", "groupSettingTemplates": "groups",
    "groupLifecyclePolicies": "groups",
    "reports": "reports", "auditLogs": "reports",
    "print": "print", "places": "places", "devices": "devices",
    "contacts": "contacts", "employeeExperience": "employee_experience",
    "copilot": "copilot", "planner": "planner",
    "external": "connectors", "connections": "connectors", "search": "connectors",
}

_USER_SEG = {
    "messages": "mail", "mailFolders": "mail", "outlook": "mail",
    "inferenceClassification": "mail", "mailboxSettings": "mail", "sendMail": "mail",
    "getMailTips": "mail", "translateExchangeIds": "mail",
    "events": "calendar", "calendars": "calendar", "calendar": "calendar",
    "calendarGroups": "calendar", "calendarView": "calendar", "findMeetingTimes": "calendar",
    "reminderView": "calendar",
    "drive": "onedrive", "drives": "onedrive",
    "followedSites": "sharepoint",
    "joinedTeams": "teams", "chats": "teams", "teamwork": "teams", "onlineMeetings": "teams",
    "adhocCalls": "teams", "presence": "teams",
    "authentication": "auth_methods",
    "managedDevices": "intune", "managedAppRegistrations": "intune", "cloudPCs": "intune",
    "deviceManagementTroubleshootingEvents": "intune",
    "getManagedAppDiagnosticStatuses": "intune", "getManagedAppPolicies": "intune",
    "getManagedDevicesWithAppFailures": "intune", "exportDeviceAndAppManagementData": "intune",
    "removeAllDevicesFromManagement": "intune", "wipeManagedAppRegistrationsByDeviceTag": "intune",
    "contacts": "contacts", "contactFolders": "contacts",
    "onenote": "onenote",
    "todo": "planner", "planner": "planner",
    "activities": "activities",
    "employeeExperience": "employee_experience",
    "dataSecurityAndGovernance": "security",
    "lifecycle": "identity_governance", "agreementAcceptances": "identity_governance",
    "solutions": "solutions",
}

_GROUP_SEG = {
    "sites": "sharepoint", "team": "teams", "onenote": "onenote", "planner": "planner",
    "calendar": "calendar", "calendarView": "calendar", "events": "calendar",
    "drive": "onedrive", "drives": "onedrive",
}


def _norm(seg: str) -> str:
    """Strip alternate-key / function suffix: users(userPrincipalName='x') -> users."""
    return re.sub(r"\(.*", "", seg)


def _base(segs: list[str]) -> tuple[str, list[str]]:
    """Return (head, remaining segments) with {id} or alternate key consumed."""
    head = _norm(segs[0])
    rest = segs[1:]
    if rest and rest[0].startswith("{") and head != "me" and "(" not in segs[0]:
        rest = rest[1:]
    return head, rest


def domain_of(path: str, operation_id: str = "") -> str:
    segs = [s for s in path.strip("/").split("/") if s]
    if not segs:
        return "other"
    raw_head = segs[0]
    head = _norm(raw_head)
    if head in ("users", "me"):
        rest = segs[1:] if head == "me" else segs[1:]
        if head == "users" and "(" not in raw_head and rest and rest[0].startswith("{"):
            rest = rest[1:]
        elif head == "users" and "(" not in raw_head and rest and rest[0].startswith("$"):
            return "users"
        if not rest:
            return "users"
        return _USER_SEG.get(_norm(rest[0]), "users")
    if head == "groups":
        rest = segs[1:]
        if "(" not in raw_head and rest and rest[0].startswith("{"):
            rest = rest[1:]
        if not rest:
            return "groups"
        return _GROUP_SEG.get(_norm(rest[0]), "groups")
    if head == "security" and len(segs) > 1 and segs[1] == "dataSecurityAndGovernance":
        return "security"
    if head == "policies" and len(segs) > 1 and segs[1] == "authenticationMethodsPolicy":
        return "auth_methods"
    if head == "reports" and len(segs) > 1 and segs[1] == "authenticationMethods":
        return "auth_methods"
    if head == "directory" and len(segs) > 1 and segs[1] == "recovery":
        return "directory"
    return _HEAD.get(head, "other")
