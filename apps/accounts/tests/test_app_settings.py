from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from apps.accounts.models import AppRole, Member, ProductionArea, RoleLevel
from apps.executive_mfg_dashboard.models import Upload

BASE = "/api/accounts/apps/executive_mfg_dashboard"


class AppSettingsTests(TestCase):
    def setUp(self):
        self.admin = Member.objects.create_user("boss", "B1")
        AppRole.objects.create(member=self.admin, app="executive_mfg_dashboard", role_level=RoleLevel.ADMINISTRATOR)
        self.c = self.client_for(self.admin)

    def client_for(self, m):
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION=f"Token {Token.objects.get_or_create(user=m)[0].key}")
        return c

    def test_only_app_admin(self):
        mgr = Member.objects.create_user("mgr", "M1")
        AppRole.objects.create(member=mgr, app="executive_mfg_dashboard", role_level=RoleLevel.MANAGER, all_areas=True)
        self.assertEqual(self.client_for(mgr).get(f"{BASE}/areas").status_code, 403)

    def test_area_crud_is_per_app(self):
        res = self.c.post(f"{BASE}/areas", {"name": "CNBU4", "description": "Line 4"}, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(ProductionArea.objects.get().app, "executive_mfg_dashboard")
        self.assertEqual(self.c.post(f"{BASE}/areas", {"name": "CNBU4"}, format="json").status_code, 400)
        self.assertEqual(self.c.post(f"{BASE}/areas", {"name": "bad/name"}, format="json").status_code, 400)
        area_id = res.json()["id"]
        self.assertEqual(self.c.patch(f"{BASE}/areas/{area_id}", {"name": "CNBU-4"}, format="json").json()["name"], "CNBU-4")
        self.assertEqual([a["name"] for a in self.c.get(f"{BASE}/areas").json()], ["CNBU-4"])
        self.assertEqual(self.c.delete(f"{BASE}/areas/{area_id}").status_code, 204)

    @override_settings(MEDIA_ROOT="media-test-tmp")
    def test_area_with_uploads_cannot_be_deleted(self):
        area = ProductionArea.objects.create(app="executive_mfg_dashboard", name="CNBU4")
        u = Upload(area=area, file_name="x.xlsx", month="2026-12", tables={})
        u.file.save("x.xlsx", ContentFile(b"x"), save=False)
        u.save()
        try:
            res = self.c.delete(f"{BASE}/areas/{area.id}")
            self.assertEqual(res.status_code, 409)
            self.assertIn("1 uploaded file", res.json()["message"])
        finally:
            u.file.delete(save=False)
            import shutil; shutil.rmtree("media-test-tmp", ignore_errors=True)

    def test_local_account_and_password(self):
        res = self.c.post(f"{BASE}/local-members", {"username": "Op.Line4", "empId": "L-001", "name": "Operator", "password": "Strong-pass-2026"}, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.assertTrue(res.json()["isLocal"])
        m = Member.objects.get(username="op.line4")
        self.assertTrue(m.is_local and m.check_password("Strong-pass-2026"))
        self.assertFalse(m.app_roles.exists())
        self.assertEqual(self.c.post(f"{BASE}/local-members", {"username": "x2", "empId": "L-2", "name": "X", "password": "123"}, format="json").status_code, 400)

        self.assertEqual(self.c.post(f"{BASE}/members/{m.pk}/password", {"password": "Another-pass-2026"}, format="json").status_code, 204)
        m.refresh_from_db()
        self.assertTrue(m.check_password("Another-pass-2026"))
        ad_user = Member.objects.create_user("ad.user", "A1")
        self.assertEqual(self.c.post(f"{BASE}/members/{ad_user.pk}/password", {"password": "Another-pass-2026"}, format="json").status_code, 400)
