"""User management in the app (Cognito user pool), so administrators do not need the AWS console.

Roles are Cognito groups. A user's role is the highest group they are in:
    master-administrator > admin > viewer
Masters have every administrator right as well.

Who may do what (checked here, on the server):
    list users, invite users              admin, master   (an admin invites as viewer or admin only)
    change role between viewer and admin  admin, master   (an admin cannot change a master)
    grant or remove master                master
    disable / enable                      admin: viewers and admins only; master: everyone
    delete, reset password                master
Guards: nobody changes, disables or deletes their own account here, and the last enabled master cannot be disabled,
deleted or demoted. These guards apply to the app only; the Cognito console and the AWS CLI are not restricted.

Audit log (minimal): the last 500 changes in s3://<output bucket>/user-admin/audit.json (who, what, target, when).
"""

from __future__ import annotations

import os
import re
import time
from typing import Any

from . import common

MASTER, ADMIN, VIEWER = "master-administrator", "admin", "viewer"
ROLES = (MASTER, ADMIN, VIEWER)  # highest first
ROLE_LABELS = {MASTER: "Master administrator", ADMIN: "Administrator", VIEWER: "Viewer"}
POOL_ID = os.environ.get("USER_POOL_ID", "")
AUDIT_KEY = "user-admin/audit.json"
AUDIT_MAX = 500
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,}$")
USERNAME = re.compile(r"^[\w\-.@+]{1,128}$")


def role_of(groups: set[str] | list[str]) -> str | None:
    g = set(groups)
    return next((r for r in ROLES if r in g), None)


class Directory:
    """Cognito access. Replaced by a fake in tests."""

    def __init__(self, pool_id: str = POOL_ID):
        self.pool = pool_id

    @property
    def c(self):
        return common.client("cognito-idp")

    def list_users(self) -> list[dict[str, Any]]:
        users, kw = [], {"UserPoolId": self.pool, "Limit": 60}
        while True:
            r = self.c.list_users(**kw)
            users += r.get("Users", [])
            if not r.get("PaginationToken"):
                break
            kw["PaginationToken"] = r["PaginationToken"]
        members: dict[str, set[str]] = {}
        for g in ROLES:
            kw = {"UserPoolId": self.pool, "GroupName": g, "Limit": 60}
            while True:
                try:
                    r = self.c.list_users_in_group(**kw)
                except self.c.exceptions.ResourceNotFoundException:  # group not created yet
                    break
                for u in r.get("Users", []):
                    members.setdefault(u["Username"], set()).add(g)
                if not r.get("NextToken"):
                    break
                kw["NextToken"] = r["NextToken"]
        out = []
        for u in users:
            attrs = {a["Name"]: a["Value"] for a in u.get("Attributes", [])}
            out.append({"username": u["Username"], "email": attrs.get("email", ""), "email_verified": attrs.get("email_verified") == "true",
                        "status": u.get("UserStatus", ""), "enabled": bool(u.get("Enabled", True)), "groups": sorted(members.get(u["Username"], set())),
                        "created_at": str(u.get("UserCreateDate", "")), "updated_at": str(u.get("UserLastModifiedDate", ""))})
        return out

    def create(self, email: str) -> str:
        r = self.c.admin_create_user(UserPoolId=self.pool, Username=email, DesiredDeliveryMediums=["EMAIL"],
                                     UserAttributes=[{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"}])
        return r["User"]["Username"]

    def add_group(self, username: str, group: str) -> None:
        self.c.admin_add_user_to_group(UserPoolId=self.pool, Username=username, GroupName=group)

    def remove_group(self, username: str, group: str) -> None:
        self.c.admin_remove_user_from_group(UserPoolId=self.pool, Username=username, GroupName=group)

    def disable(self, username: str) -> None:
        self.c.admin_disable_user(UserPoolId=self.pool, Username=username)
        self.c.admin_user_global_sign_out(UserPoolId=self.pool, Username=username)  # refresh tokens stop working

    def enable(self, username: str) -> None:
        self.c.admin_enable_user(UserPoolId=self.pool, Username=username)

    def delete(self, username: str) -> None:
        self.c.admin_user_global_sign_out(UserPoolId=self.pool, Username=username)
        self.c.admin_delete_user(UserPoolId=self.pool, Username=username)

    def reset_password(self, username: str) -> None:
        self.c.admin_reset_user_password(UserPoolId=self.pool, Username=username)

    def sign_out(self, username: str) -> None:
        self.c.admin_user_global_sign_out(UserPoolId=self.pool, Username=username)


DIRECTORY = Directory()
_NAMES: dict[str, Any] = {"at": 0.0, "map": {}}


def email_of(username: str) -> str:
    """Email for a Cognito username (sub), cached 5 minutes. Falls back to the username."""
    if time.time() - _NAMES["at"] > 300:
        try:
            _NAMES["map"] = {u["username"]: u["email"] for u in DIRECTORY.list_users()}
        except Exception:  # noqa: BLE001 - FinOps must not fail because the directory cannot be read
            _NAMES["map"] = {}
        _NAMES["at"] = time.time()
    return _NAMES["map"].get(username) or username


# ── audit ─────────────────────────────────────────────────────────────────────────────────────────
def _audit(actor: dict[str, str], action: str, target: dict[str, Any], detail: str = "") -> None:
    try:
        log = common.s3_get(AUDIT_KEY) or {"entries": []}
        log["entries"] = ([{"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "actor": actor["email"] or actor["username"], "action": action,
                            "target": target.get("email") or target.get("username"), "detail": detail[:200]}] + log["entries"])[:AUDIT_MAX]
        common.s3_put(AUDIT_KEY, log)
    except Exception:  # noqa: BLE001 - the change itself already happened; a failed log line must not hide it
        pass


def audit_log(limit: int = 50) -> list[dict[str, Any]]:
    return ((common.s3_get(AUDIT_KEY) or {}).get("entries") or [])[:limit]


# ── rules ─────────────────────────────────────────────────────────────────────────────────────────
class Forbidden(Exception):
    """The caller's role does not allow this. Mapped to HTTP 403."""


def _find(users: list[dict[str, Any]], username: str) -> dict[str, Any]:
    if not USERNAME.match(username or ""):
        raise ValueError("invalid user")
    u = next((x for x in users if x["username"] == username), None)
    if not u:
        raise LookupError("user not found")
    return u


def _whoami(users: list[dict[str, Any]], actor: dict[str, str]) -> dict[str, str]:
    """Access tokens carry no email: take it from the directory for the audit log."""
    me = next((u for u in users if u["username"] == actor["username"]), None)
    return {**actor, "email": actor.get("email") or (me or {}).get("email", "")}


def _enabled_masters(users: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [u for u in users if MASTER in u["groups"] and u["enabled"]]


def _not_self(actor: dict[str, str], target: dict[str, Any]) -> None:
    if target["username"] == actor["username"]:
        raise Forbidden("You cannot change your own account here.")


def _not_last_master(users: list[dict[str, Any]], target: dict[str, Any], what: str) -> None:
    if MASTER in target["groups"] and target["enabled"] and len(_enabled_masters(users)) <= 1:
        raise Forbidden(f"{target['email']} is the last active master administrator and cannot be {what}. Make another user master first.")


def _view(u: dict[str, Any], actor_role: str, actor: dict[str, str]) -> dict[str, Any]:
    role = role_of(u["groups"])
    target_master = role == MASTER
    is_self = u["username"] == actor["username"]
    master = actor_role == MASTER
    return {**u, "role": role, "role_label": ROLE_LABELS.get(role or "", "No role"), "is_self": is_self,
            "can": {"set_role": not is_self and (master or not target_master), "disable": not is_self and (master or not target_master),
                    "delete": not is_self and master, "reset_password": not is_self and master and u["status"] != "FORCE_CHANGE_PASSWORD"}}


def list_users(actor: dict[str, str], actor_role: str, d: Directory | None = None) -> dict[str, Any]:
    d = d or DIRECTORY
    users = d.list_users()
    actor = _whoami(users, actor)
    order = {r: i for i, r in enumerate(ROLES)}
    rows = sorted((_view(u, actor_role, actor) for u in users), key=lambda u: (order.get(u["role"], 9), u["email"]))
    return {"users": rows, "roles": [{"id": r, "label": ROLE_LABELS[r]} for r in ROLES],
            "assignable_roles": list(ROLES) if actor_role == MASTER else [ADMIN, VIEWER], "me": {"role": actor_role, "username": actor["username"]},
            "audit": audit_log(), "note": "Role and access changes apply at the user's next sign-in or token refresh (within one hour)."}


def _set_groups(d: Directory, u: dict[str, Any], role: str) -> None:
    d.add_group(u["username"], role)
    for g in u["groups"]:
        if g in ROLES and g != role:
            d.remove_group(u["username"], g)


def invite(body: dict[str, Any], actor: dict[str, str], actor_role: str, d: Directory | None = None) -> dict[str, Any]:
    d = d or DIRECTORY
    email = str(body.get("email") or "").strip().lower()
    role = str(body.get("role") or VIEWER)
    if not EMAIL.match(email):
        raise ValueError("Enter a valid email address.")
    if role not in ROLES:
        raise ValueError(f"role must be one of {', '.join(ROLES)}")
    if role == MASTER and actor_role != MASTER:
        raise Forbidden("Only a master administrator can grant the master administrator role.")
    users = d.list_users()
    actor = _whoami(users, actor)
    if any(u["email"].lower() == email for u in users):
        raise ValueError(f"{email} already has an account.")
    username = d.create(email)
    d.add_group(username, role)
    _audit(actor, "invite", {"email": email}, f"role {role}")
    return {"ok": True, "username": username, "message": f"Invitation sent to {email} with a temporary password (valid 7 days)."}


def set_role(body: dict[str, Any], actor: dict[str, str], actor_role: str, d: Directory | None = None) -> dict[str, Any]:
    d = d or DIRECTORY
    role = str(body.get("role") or "")
    if role not in ROLES:
        raise ValueError(f"role must be one of {', '.join(ROLES)}")
    users = d.list_users()
    actor = _whoami(users, actor)
    u = _find(users, str(body.get("username") or ""))
    _not_self(actor, u)
    current = role_of(u["groups"])
    if actor_role != MASTER and (current == MASTER or role == MASTER):
        raise Forbidden("Only a master administrator can grant or remove the master administrator role.")
    if current == MASTER and role != MASTER:
        _not_last_master(users, u, "demoted")
    if current == role and set(u["groups"]) & set(ROLES) == {role}:
        return {"ok": True, "message": "No change."}
    _set_groups(d, u, role)
    _audit(actor, "set_role", u, f"{current or 'none'} -> {role}")
    return {"ok": True, "message": f"{u['email']} is now {ROLE_LABELS[role]}. It applies at their next sign-in or token refresh."}


def set_enabled(body: dict[str, Any], actor: dict[str, str], actor_role: str, d: Directory | None = None) -> dict[str, Any]:
    d = d or DIRECTORY
    enabled = bool(body.get("enabled"))
    users = d.list_users()
    actor = _whoami(users, actor)
    u = _find(users, str(body.get("username") or ""))
    _not_self(actor, u)
    if MASTER in u["groups"] and actor_role != MASTER:
        raise Forbidden("Only a master administrator can disable or enable a master administrator.")
    if not enabled:
        _not_last_master(users, u, "disabled")
        d.disable(u["username"])
    else:
        d.enable(u["username"])
    _audit(actor, "enable" if enabled else "disable", u)
    return {"ok": True, "message": f"{u['email']} {'enabled' if enabled else 'disabled and signed out'}."}


def delete(body: dict[str, Any], actor: dict[str, str], actor_role: str, d: Directory | None = None) -> dict[str, Any]:
    d = d or DIRECTORY
    if actor_role != MASTER:
        raise Forbidden("Only a master administrator can delete users.")
    users = d.list_users()
    actor = _whoami(users, actor)
    u = _find(users, str(body.get("username") or ""))
    _not_self(actor, u)
    _not_last_master(users, u, "deleted")
    d.delete(u["username"])
    _audit(actor, "delete", u)
    return {"ok": True, "message": f"{u['email']} deleted."}


def reset_password(body: dict[str, Any], actor: dict[str, str], actor_role: str, d: Directory | None = None) -> dict[str, Any]:
    d = d or DIRECTORY
    if actor_role != MASTER:
        raise Forbidden("Only a master administrator can reset passwords.")
    users = d.list_users()
    actor = _whoami(users, actor)
    u = _find(users, str(body.get("username") or ""))
    _not_self(actor, u)
    if u["status"] == "FORCE_CHANGE_PASSWORD":
        raise ValueError(f"{u['email']} has not accepted the invitation yet; there is no password to reset.")
    if not u["enabled"]:
        raise ValueError(f"{u['email']} is disabled. Enable the account first.")
    d.reset_password(u["username"])
    _audit(actor, "reset_password", u)
    return {"ok": True, "message": f"{u['email']} receives a verification code by email and must set a new password at the next sign-in."}


ACTIONS = {"invite": invite, "role": set_role, "enabled": set_enabled, "delete": delete, "reset-password": reset_password}
