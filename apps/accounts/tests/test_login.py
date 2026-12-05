from unittest import mock

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.accounts import ad
from apps.accounts.models import AppRole, Member, ProductionArea, RoleLevel

AD_INFO = {"emp_id": "12345", "name": "Somchai J.", "email": "somchai@example.com", "department": "MFG"}


@override_settings(AD_SERVER="ad.test", AD_DOMAIN="TEST", AD_BASE_DN="DC=test")
class LoginTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def login(self, username, password):
        return self.client.post("/api/accounts/login", {"username": username, "password": password}, format="json")

    @mock.patch.object(ad, "authenticate", return_value=AD_INFO)
    def test_first_ad_login_creates_member_without_roles(self, auth):
        res = self.login("Somchai.J", "secret")
        self.assertEqual(res.status_code, 200, res.content)
        auth.assert_called_once_with("somchai.j", "secret")
        self.assertEqual(res.json()["member"]["emp_id"], "12345")
        self.assertEqual(res.json()["member"]["roles"], {})
        self.assertFalse(Member.objects.get(username="somchai.j").has_usable_password())

    @mock.patch.object(ad, "authenticate", return_value=None)
    def test_wrong_ad_password_is_401(self, _):
        res = self.login("somchai.j", "wrong")
        self.assertEqual(res.status_code, 401)
        self.assertEqual(res.json()["message"], "Username or password is incorrect.")

    @mock.patch.object(ad, "authenticate", side_effect=ad.ADUnavailable("Cannot reach Active Directory."))
    def test_ad_down_is_503(self, _):
        self.assertEqual(self.login("somchai.j", "x").status_code, 503)

    def test_empty_password_never_reaches_ad(self):
        with mock.patch("ldap3.Connection") as conn:
            self.assertIsNone(ad.authenticate("somchai.j", ""))
            conn.assert_not_called()
        self.assertEqual(self.login("somchai.j", "").status_code, 400)

    @mock.patch.object(ad, "authenticate")
    def test_local_member_uses_own_password_not_ad(self, auth):
        Member.objects.create_user("local1", "L001", "pw-123", is_local=True)
        self.assertEqual(self.login("local1", "nope").status_code, 401)
        self.assertEqual(self.login("local1", "pw-123").status_code, 200)
        auth.assert_not_called()

    def test_stale_token_does_not_block_login(self):
        Member.objects.create_user("local1", "L001", "pw-123", is_local=True)
        self.client.credentials(HTTP_AUTHORIZATION="Token deleted-or-expired")
        self.assertEqual(self.login("local1", "pw-123").status_code, 200)

    def test_me_and_logout(self):
        m = Member.objects.create_user("local1", "L001", "pw-123", is_local=True)
        area = ProductionArea.objects.create(app="executive_mfg_dashboard", name="CNBU4")
        AppRole.objects.create(member=m, app="executive_mfg_dashboard", role_level=RoleLevel.STAFF).areas.add(area)
        token = self.login("local1", "pw-123").json()["token"]

        self.assertEqual(self.client.get("/api/accounts/me").status_code, 401)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token}")
        roles = self.client.get("/api/accounts/me").json()["roles"]
        self.assertEqual(roles, {"executive_mfg_dashboard": {"role": 2, "roleName": "Staff", "allAreas": False, "areas": ["CNBU4"]}})
        ProductionArea.objects.create(app="executive_mfg_dashboard", name="CNBU5")
        m.app_roles.update(all_areas=True)
        self.assertEqual(self.client.get("/api/accounts/me").json()["roles"]["executive_mfg_dashboard"]["areas"], ["CNBU4", "CNBU5"])

        self.assertEqual(self.client.post("/api/accounts/logout").status_code, 204)
        self.assertEqual(self.client.get("/api/accounts/me").status_code, 401)


class FakeEntry:
    def __init__(self, **attrs):
        self._attrs = {k: type("A", (), {"value": v})() for k, v in attrs.items()}

    def __contains__(self, name):
        return name in self._attrs

    def __getattr__(self, name):
        return self._attrs[name]


@override_settings(AD_SERVER="ad.test", AD_DOMAIN="TEST", AD_BASE_DN="DC=test")
class ADLookupTests(TestCase):
    def lookup(self, entry):
        with mock.patch("ldap3.Server"), mock.patch("ldap3.Connection") as conn:
            conn.return_value.bind.return_value = True
            conn.return_value.entries = [entry]
            return ad.authenticate("somchai.j", "secret")

    def test_emp_id_from_employee_id(self):
        info = self.lookup(FakeEntry(employeeID="111", extensionAttribute15="222", displayName="S"))
        self.assertEqual(info["emp_id"], "111")

    def test_emp_id_falls_back_to_extension_attribute_15(self):
        info = self.lookup(FakeEntry(employeeID=None, extensionAttribute15="222", displayName="S"))
        self.assertEqual(info["emp_id"], "222")
        self.assertEqual(info["name"], "S")
