import json
import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from apps.accounts.models import AppRole, Member, ProductionArea, RoleLevel

MEDIA = tempfile.mkdtemp()
URL = "/api/executive_mfg_dashboard/uploads"


@override_settings(MEDIA_ROOT=MEDIA)
class UploadApiTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        self.a = ProductionArea.objects.create(app="executive_mfg_dashboard", name="CNBU4")
        self.b = ProductionArea.objects.create(app="executive_mfg_dashboard", name="CNBU5")
        self.client = self.as_role(RoleLevel.STAFF, areas=[self.a])

    def as_role(self, level, username="staff1", areas=(), all_areas=False):
        member = Member.objects.create_user(username, username.upper())
        if level:
            role = AppRole.objects.create(member=member, app="executive_mfg_dashboard", role_level=level, all_areas=all_areas)
            role.areas.set(areas)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {Token.objects.create(user=member).key}")
        return client

    def create(self, client=None, area="CNBU4", month="2026-12", as_of="2026-12-14", expect=201):
        res = (client or self.client).post(URL, {
            "file": SimpleUploadedFile("Rolling Estimation 2612.xlsx", b"xlsx-bytes"),
            "meta": SimpleUploadedFile("meta.json", json.dumps({"area": area, "month": month, "asOf": as_of}).encode()),
            "tables": SimpleUploadedFile("tables.json", json.dumps(
                {"tDaily": [{"a": 1}, {"a": 2}], "tPlan": [], "junk": [1]}).encode()),
        })
        self.assertEqual(res.status_code, expect, res.content)
        return res.json()

    def patch(self, id, body, client=None):
        return (client or self.client).patch(f"{URL}/{id}", body, format="json")

    def test_access_by_role(self):
        self.assertEqual(APIClient().get(URL).status_code, 401)
        self.assertEqual(self.as_role(None, "nobody").get(URL).status_code, 403)
        viewer = self.as_role(RoleLevel.USER, "viewer", areas=[self.a])
        self.assertEqual(viewer.get(URL).status_code, 200)
        res = viewer.post(URL, {})
        self.assertEqual(res.status_code, 403)
        self.assertIn("Staff", res.json()["message"])

    def test_create_list_tables_file(self):
        up = self.create()
        self.assertEqual((up["area"], up["month"], up["asOf"]), ("CNBU4", "2026-12", "2026-12-14"))
        self.assertEqual(up["rowCounts"], {"tDaily": 2, "tPlan": 0})
        self.assertEqual(up["uploadedBy"], "staff1")
        self.assertFalse(up["pinned"])

        self.assertEqual([u["id"] for u in self.client.get(URL).json()], [up["id"]])
        tables = self.client.get(f"{URL}/{up['id']}/tables").json()["tables"]
        self.assertEqual(tables["tDaily"], [{"a": 1}, {"a": 2}])
        res = self.client.get(f"{URL}/{up['id']}/file")
        self.assertEqual(b"".join(res.streaming_content), b"xlsx-bytes")

    def test_area_is_required_and_must_be_assigned(self):
        self.assertIn("area is required", self.create(area="", expect=400)["message"])
        self.create(area="CNBU5", expect=400)   # exists, but staff1 is not assigned to it
        self.create(area="NOPE", expect=400)

    def test_members_only_see_their_areas(self):
        admin = self.as_role(RoleLevel.STAFF, "both", all_areas=True)
        mine = self.create()
        other = self.create(admin, area="CNBU5")

        self.assertEqual([u["id"] for u in self.client.get(URL).json()], [mine["id"]])
        self.assertEqual(len(admin.get(URL).json()), 2)
        self.assertEqual([u["id"] for u in admin.get(URL, {"area": "CNBU5"}).json()], [other["id"]])
        # Another area's upload is invisible: every route answers 404
        self.assertEqual(self.client.get(f"{URL}/{other['id']}/tables").status_code, 404)
        self.assertEqual(self.client.get(f"{URL}/{other['id']}/file").status_code, 404)
        self.assertEqual(self.patch(other["id"], {"pinned": True}).status_code, 404)
        self.assertEqual(self.client.delete(f"{URL}/{other['id']}").status_code, 404)

    def test_pin_unpins_others_in_same_area_and_month(self):
        admin = self.as_role(RoleLevel.STAFF, "both", all_areas=True)
        a1, a2 = self.create(), self.create()
        a_nov = self.create(month="2026-11", as_of=None)
        b1 = self.create(admin, area="CNBU5")
        for up, client in ((a_nov, None), (b1, admin), (a1, None), (a2, None)):
            self.assertTrue(self.patch(up["id"], {"pinned": True}, client).json()["pinned"])
        state = {u["id"]: u["pinned"] for u in admin.get(URL).json()}
        self.assertEqual(state, {a1["id"]: False, a2["id"]: True, a_nov["id"]: True, b1["id"]: True})

    def test_change_month_and_delete(self):
        up = self.create()
        self.assertEqual(self.patch(up["id"], {"month": "2027-01"}).json()["month"], "2027-01")
        self.assertEqual(self.client.delete(f"{URL}/{up['id']}").status_code, 204)
        self.assertEqual(self.client.get(URL).json(), [])

    def test_errors_are_json_message(self):
        res = self.client.post(URL, {})
        self.assertEqual(res.status_code, 400)
        self.assertIn("message", res.json())
        self.assertEqual(self.patch("00000000-0000-0000-0000-000000000000", {}).status_code, 404)
