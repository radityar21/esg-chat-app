"""In-app user management: role rules, guards, audit log and the HTTP routes (fake Cognito directory)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lambda"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from platform_api import common, handler, users as U  # noqa: E402
from test_platform_api import FakeS3, _http  # noqa: E402


class FakeDir(U.Directory):
    def __init__(self):
        self.u = {
            "m1": {"email": "raditya@x.co", "groups": {U.MASTER}, "enabled": True, "status": "CONFIRMED"},
            "a1": {"email": "andhika@x.co", "groups": {U.ADMIN}, "enabled": True, "status": "FORCE_CHANGE_PASSWORD"},
            "a2": {"email": "support@x.co", "groups": {U.ADMIN}, "enabled": True, "status": "CONFIRMED"},
            "v1": {"email": "viewer@x.co", "groups": {U.VIEWER}, "enabled": True, "status": "CONFIRMED"},
        }
        self.calls = []

    def list_users(self):
        return [{"username": k, "email": v["email"], "email_verified": True, "status": v["status"], "enabled": v["enabled"],
                 "groups": sorted(v["groups"]), "created_at": "", "updated_at": ""} for k, v in self.u.items()]

    def create(self, email):
        self.u["new"] = {"email": email, "groups": set(), "enabled": True, "status": "FORCE_CHANGE_PASSWORD"}
        return "new"

    def add_group(self, username, group):
        self.u[username]["groups"].add(group)

    def remove_group(self, username, group):
        self.u[username]["groups"].discard(group)

    def disable(self, username):
        self.u[username]["enabled"] = False

    def enable(self, username):
        self.u[username]["enabled"] = True

    def delete(self, username):
        del self.u[username]

    def reset_password(self, username):
        self.calls.append(("reset", username))


@pytest.fixture()
def d(monkeypatch):
    s3 = FakeS3()
    monkeypatch.setattr(common, "s3_get", s3.get)
    monkeypatch.setattr(common, "s3_put", s3.put)
    fake = FakeDir()
    monkeypatch.setattr(U, "DIRECTORY", fake)
    return fake


M = {"username": "m1", "email": ""}
A = {"username": "a2", "email": ""}


def test_role_is_the_highest_group():
    assert U.role_of({U.ADMIN, U.MASTER}) == U.MASTER and U.role_of({U.VIEWER}) == U.VIEWER and U.role_of(set()) is None


def test_admin_invites_viewers_and_admins_but_not_masters(d):
    assert U.invite({"email": "New@X.co", "role": "admin"}, A, U.ADMIN)["ok"]
    assert d.u["new"]["groups"] == {U.ADMIN} and d.u["new"]["email"] == "new@x.co"
    with pytest.raises(U.Forbidden):
        U.invite({"email": "b@x.co", "role": U.MASTER}, A, U.ADMIN)
    with pytest.raises(ValueError):
        U.invite({"email": "viewer@x.co"}, M, U.MASTER)  # already exists
    with pytest.raises(ValueError):
        U.invite({"email": "not-an-email"}, M, U.MASTER)


def test_admin_changes_roles_between_viewer_and_admin_only(d):
    U.set_role({"username": "v1", "role": "admin"}, A, U.ADMIN)
    assert d.u["v1"]["groups"] == {U.ADMIN}  # old group removed: one role per user
    for body in ({"username": "v1", "role": U.MASTER}, {"username": "m1", "role": "viewer"}):
        with pytest.raises(U.Forbidden):
            U.set_role(body, A, U.ADMIN)
    U.set_role({"username": "a1", "role": U.MASTER}, M, U.MASTER)  # several masters are allowed
    assert d.u["a1"]["groups"] == {U.MASTER}


def test_disable_rules(d):
    U.set_enabled({"username": "a1", "enabled": False}, A, U.ADMIN)  # admin may disable another admin
    assert d.u["a1"]["enabled"] is False
    with pytest.raises(U.Forbidden):
        U.set_enabled({"username": "m1", "enabled": False}, A, U.ADMIN)
    with pytest.raises(U.Forbidden):
        U.set_enabled({"username": "a2", "enabled": False}, A, U.ADMIN)  # not yourself


def test_delete_and_reset_are_master_only(d):
    with pytest.raises(U.Forbidden):
        U.delete({"username": "v1"}, A, U.ADMIN)
    with pytest.raises(U.Forbidden):
        U.reset_password({"username": "v1"}, A, U.ADMIN)
    U.reset_password({"username": "v1"}, M, U.MASTER)
    assert d.calls == [("reset", "v1")]
    with pytest.raises(ValueError):
        U.reset_password({"username": "a1"}, M, U.MASTER)  # invitation not accepted yet
    U.delete({"username": "v1"}, M, U.MASTER)
    assert "v1" not in d.u


def test_last_master_is_protected(d):
    d.u["m2"] = {"email": "m2@x.co", "groups": {U.MASTER}, "enabled": True, "status": "CONFIRMED"}
    U.set_role({"username": "m2", "role": "admin"}, M, U.MASTER)  # allowed: m1 remains master
    d.u["m2"] = {"email": "m2@x.co", "groups": {U.MASTER}, "enabled": False, "status": "CONFIRMED"}  # m1 is the only ACTIVE master
    other = {"username": "m2", "email": ""}
    for fn, body in ((U.delete, {"username": "m1"}), (U.set_enabled, {"username": "m1", "enabled": False}), (U.set_role, {"username": "m1", "role": "admin"})):
        with pytest.raises(U.Forbidden, match="last active master"):
            fn(body, other, U.MASTER)


def test_list_shows_permissions_and_audit(d):
    U.set_enabled({"username": "v1", "enabled": False}, M, U.MASTER)
    r = U.list_users(A, U.ADMIN)
    rows = {u["username"]: u for u in r["users"]}
    assert r["users"][0]["role"] == U.MASTER  # masters first
    assert rows["m1"]["can"] == {"set_role": False, "disable": False, "delete": False, "reset_password": False}
    assert rows["v1"]["can"]["disable"] and not rows["v1"]["can"]["delete"]
    assert rows["a2"]["is_self"] and not rows["a2"]["can"]["disable"]
    assert r["assignable_roles"] == [U.ADMIN, U.VIEWER]
    assert r["audit"][0]["action"] == "disable" and r["audit"][0]["actor"] == "raditya@x.co" and r["audit"][0]["target"] == "viewer@x.co"


def test_http_routes_and_roles(d, monkeypatch):
    monkeypatch.setattr(handler.agent_api, "_invoke_self", lambda p: None)
    def call(method, path, body=None, groups="[viewer]", sub="v1"):
        return handler.lambda_handler(_http(method, path, body, groups=groups, sub=sub))

    assert call("GET", "/admin/users")["statusCode"] == 403  # viewers cannot see users
    assert call("GET", "/admin/users", groups="[admin]", sub="a2")["statusCode"] == 200
    r = call("POST", "/admin/users/delete", {"username": "v1"}, groups="[admin]", sub="a2")
    assert r["statusCode"] == 403 and "master" in json.loads(r["body"])["error"]
    assert call("POST", "/admin/users/delete", {"username": "v1"}, groups=f"[{U.MASTER}]", sub="m1")["statusCode"] == 200
    assert call("POST", "/compliance/scan", {}, groups=f"[{U.MASTER}]", sub="m1")["statusCode"] == 200  # masters keep every admin right
    assert call("POST", "/admin/users/nope", {}, groups="[admin]", sub="a2")["statusCode"] == 404
