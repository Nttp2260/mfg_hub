from django.test import TestCase, override_settings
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
        c = self.client_for(self.member(RoleLevel.STAFF, [self.a]))  # EMD: Supervisor and up manage members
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


@override_settings(HUB_APP_MEMBERS={"invoice_tracking": {"manage_level": RoleLevel.SUPERVISOR, "areas": False}})
class PerAppMemberManagementTests(TestCase):
    """settings.HUB_APP_MEMBERS: an app where Supervisors manage members and there are no production areas."""

    BASE = "/api/accounts/apps/invoice_tracking"

    def setUp(self):
        self.n = 0

    def member(self, app=None, level=None):
        self.n += 1
        m = Member.objects.create_user(f"p{self.n}", f"P{self.n}", name=f"P {self.n}")
        if level:
            AppRole.objects.create(member=m, app=app, role_level=level)
        return m

    def client_for(self, m):
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION=f"Token {Token.objects.get_or_create(user=m)[0].key}")
        return c

    def test_supervisor_manages_without_areas(self):
        boss = self.client_for(self.member("invoice_tracking", RoleLevel.SUPERVISOR))
        other = self.member("invoice_tracking", RoleLevel.USER)
        new = self.member()
        r = boss.get(f"{self.BASE}/members")
        self.assertEqual(r.status_code, 200)
        self.assertEqual([x["value"] for x in r.data["roles"]], [RoleLevel.USER, RoleLevel.STAFF])
        self.assertFalse(r.data["usesAreas"])
        self.assertEqual(len(r.data["members"]), 2)  # everyone in the app, not filtered by area
        self.assertEqual(boss.put(f"{self.BASE}/members/{new.pk}", {"role": RoleLevel.STAFF}, format="json").status_code, 200)
        self.assertEqual(AppRole.objects.get(member=new, app="invoice_tracking").role_level, RoleLevel.STAFF)
        self.assertEqual(boss.put(f"{self.BASE}/members/{other.pk}", {"role": RoleLevel.SUPERVISOR}, format="json").status_code, 403)
        self.assertEqual(boss.delete(f"{self.BASE}/members/{other.pk}").status_code, 204)
        self.assertFalse(AppRole.objects.filter(member=other, app="invoice_tracking").exists())

    def test_supervisor_cannot_change_peers_and_staff_cannot_manage(self):
        boss = self.client_for(self.member("invoice_tracking", RoleLevel.SUPERVISOR))
        peer = self.member("invoice_tracking", RoleLevel.SUPERVISOR)
        self.assertEqual(boss.put(f"{self.BASE}/members/{peer.pk}", {"role": RoleLevel.USER}, format="json").status_code, 403)
        staff = self.client_for(self.member("invoice_tracking", RoleLevel.STAFF))
        self.assertEqual(staff.get(f"{self.BASE}/members").status_code, 403)

    def test_emd_still_needs_manager(self):
        sup = self.client_for(self.member("executive_mfg_dashboard", RoleLevel.SUPERVISOR))
        self.assertEqual(sup.get("/api/accounts/apps/executive_mfg_dashboard/members").status_code, 403)
        # A Supervisor of invoice_tracking has no say in EMD.
        both = self.member("invoice_tracking", RoleLevel.SUPERVISOR)
        self.assertEqual(self.client_for(both).get("/api/accounts/apps/executive_mfg_dashboard/members").status_code, 403)


class EmdSupervisorTests(TestCase):
    """Real settings: EMD Supervisors manage members of their own areas."""

    def test_supervisor_adds_people_to_own_area(self):
        area = ProductionArea.objects.create(app="executive_mfg_dashboard", name="CNBU4")
        boss = Member.objects.create_user("sup1", "S1", name="Sup")
        AppRole.objects.create(member=boss, app="executive_mfg_dashboard", role_level=RoleLevel.SUPERVISOR).areas.set([area])
        new = Member.objects.create_user("new1", "N1", name="New")
        AppRole.objects.create(member=new, app="executive_mfg_dashboard", role_level=RoleLevel.USER)  # joined on sign-in
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION=f"Token {Token.objects.get_or_create(user=boss)[0].key}")
        r = c.get("/api/accounts/apps/executive_mfg_dashboard/members")
        self.assertEqual(r.status_code, 200)
        self.assertIn(new.pk, [m["id"] for m in r.data["members"]])  # no area yet, still listed
        self.assertEqual([x["value"] for x in r.data["roles"]], [RoleLevel.USER, RoleLevel.STAFF])
        r = c.put(f"/api/accounts/apps/executive_mfg_dashboard/members/{new.pk}", {"role": RoleLevel.STAFF, "areas": ["CNBU4"]}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(c.put(f"/api/accounts/apps/executive_mfg_dashboard/members/{new.pk}",
                               {"role": RoleLevel.SUPERVISOR, "areas": ["CNBU4"]}, format="json").status_code, 403)
