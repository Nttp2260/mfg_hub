from django.test import TestCase
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from apps.accounts.models import AppRole, Member, ProductionArea, RoleLevel

BASE = "/api/accounts/apps/executive_mfg_dashboard"


class MemberManagementTests(TestCase):
    def setUp(self):
        self.a = ProductionArea.objects.create(app="executive_mfg_dashboard", name="CNBU4")
        self.b = ProductionArea.objects.create(app="executive_mfg_dashboard", name="CNBU5")
        self.n = 0

    def member(self, level=None, areas=(), all_areas=False):
        self.n += 1
        m = Member.objects.create_user(f"user{self.n}", f"E{self.n}", name=f"User {self.n}")
        if level:
            AppRole.objects.create(member=m, app="executive_mfg_dashboard", role_level=level, all_areas=all_areas).areas.set(areas)
        return m

    def client_for(self, m):
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION=f"Token {Token.objects.get_or_create(user=m)[0].key}")
        return c

    def put(self, c, m, **body):
        return c.put(f"{BASE}/members/{m.pk}", body, format="json")

    def test_staff_cannot_manage(self):
        c = self.client_for(self.member(RoleLevel.SUPERVISOR, [self.a]))
        self.assertEqual(c.get(f"{BASE}/members").status_code, 403)
        self.assertEqual(self.client_for(self.member()).get(f"{BASE}/members").status_code, 403)

    def test_unknown_app_is_404(self):
        c = self.client_for(self.member(RoleLevel.ADMINISTRATOR))
        self.assertEqual(c.get("/api/accounts/apps/nope/members").status_code, 404)

    def test_manager_sees_only_members_of_own_areas(self):
        mgr = self.member(RoleLevel.MANAGER, [self.a])
        in_a, in_b = self.member(RoleLevel.USER, [self.a]), self.member(RoleLevel.USER, [self.b])
        body = self.client_for(mgr).get(f"{BASE}/members").json()
        self.assertEqual({m["username"] for m in body["members"]}, {mgr.username, in_a.username})
        self.assertEqual(body["areas"], ["CNBU4"])
        self.assertEqual(max(r["value"] for r in body["roles"]), RoleLevel.SUPERVISOR)
        self.assertFalse(body["canSetAllAreas"])
        self.assertNotIn(in_b.username, str(body))

    def test_manager_adds_and_edits_within_limits(self):
        mgr = self.member(RoleLevel.MANAGER, [self.a])
        c, new = self.client_for(mgr), self.member()
        self.assertEqual([p["username"] for p in c.get(f"{BASE}/people", {"q": new.username}).json()], [new.username])

        res = self.put(c, new, role=RoleLevel.STAFF, areas=["CNBU4"])
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual((res.json()["role"], res.json()["areas"]), (2, ["CNBU4"]))
        self.assertEqual(self.put(c, new, role=RoleLevel.MANAGER, areas=["CNBU4"]).status_code, 403)
        self.assertEqual(self.put(c, new, role=RoleLevel.STAFF, areas=["CNBU4", "CNBU5"]).status_code, 403)
        self.assertEqual(self.put(c, new, role=RoleLevel.STAFF, areas=["CNBU4"], allAreas=True).status_code, 403)
        self.assertEqual(self.put(c, new, role=RoleLevel.STAFF, areas=[]).status_code, 400)

    def test_manager_cannot_touch_managers_or_self(self):
        mgr = self.member(RoleLevel.MANAGER, [self.a])
        other = self.member(RoleLevel.MANAGER, [self.a])
        c = self.client_for(mgr)
        self.assertEqual(self.put(c, other, role=1, areas=["CNBU4"]).status_code, 403)
        self.assertEqual(self.put(c, mgr, role=1, areas=["CNBU4"]).status_code, 403)
        self.assertEqual(c.delete(f"{BASE}/members/{mgr.pk}").status_code, 403)

    def test_manager_remove_keeps_other_areas(self):
        mgr = self.member(RoleLevel.MANAGER, [self.a])
        both = self.member(RoleLevel.STAFF, [self.a, self.b])
        self.assertEqual(self.client_for(mgr).delete(f"{BASE}/members/{both.pk}").status_code, 204)
        self.assertEqual([a.name for a in AppRole.objects.get(member=both).areas.all()], ["CNBU5"])
        only_a = self.member(RoleLevel.USER, [self.a])
        self.client_for(mgr).delete(f"{BASE}/members/{only_a.pk}")
        self.assertFalse(AppRole.objects.filter(member=only_a).exists())

    def test_admin_can_do_anything_but_change_self(self):
        admin = self.member(RoleLevel.ADMINISTRATOR)
        c, m = self.client_for(admin), self.member(RoleLevel.USER, [self.a])
        res = self.put(c, m, role=RoleLevel.MANAGER, areas=[], allAreas=True)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res.json()["allAreas"])
        self.assertEqual(len(c.get(f"{BASE}/members").json()["members"]), 2)
        self.assertEqual(self.put(c, admin, role=1, areas=["CNBU4"]).status_code, 403)
        self.assertEqual(c.delete(f"{BASE}/members/{m.pk}").status_code, 204)
        self.assertFalse(AppRole.objects.filter(member=m).exists())
