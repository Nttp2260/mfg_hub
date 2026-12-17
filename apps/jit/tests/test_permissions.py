from datetime import date

from django.test import TestCase
from rest_framework.test import APIClient

from apps.jit.models import Issue, PlanLine, Receipt

from .base import BASE, JitData

# endpoint -> lowest level for each method
RULES = [
    ("settings", {"get": 1, "put": 4}),
    ("models", {"get": 1, "post": 4}),
    ("models/{model}", {"patch": 4, "delete": 4}),
    ("parts?model={model}", {"get": 1, "post": 4}),
    ("parts/{part}", {"patch": 4, "delete": 4}),
    ("parts/{part}/image", {"get": 1, "post": 4, "delete": 4}),
    ("plan", {"get": 1, "post": 3}),
    ("plan/{plan}", {"patch": 4, "delete": 4}),
    ("receiving-sheet?model={model}", {"get": 1}),
    ("receipts", {"get": 1, "post": 2}),
    ("receipts/{receipt}", {"patch": 4, "delete": 4}),
    ("issue-preview?model={model}&issue_type=Pallet&count=1", {"get": 1}),
    ("issues", {"get": 1, "post": 2}),
    ("issues/{issue}", {"patch": 4, "delete": 4}),
    ("adjustments", {"get": 1, "post": 3}),
    ("dashboard", {"get": 1}),
    ("history", {"get": 1}),
    ("export", {"get": 1}),
]


class PermissionTests(JitData, TestCase):
    def setUp(self):
        super().setUp()
        day = date(2026, 12, 16)
        common = {"part": self.pallet, "day": day, "qty": 1}
        plan = PlanLine.objects.create(created_by=self.member, **common)
        receipt = Receipt.objects.create(plan_day=day, time="08:00", user=self.member, **common)
        issue = Issue.objects.create(time="08:00", line="L", issue_type="Pallet", count=1, user=self.member, **common)
        self.ids = {"model": self.model.pk, "part": self.pallet.pk, "plan": plan.pk, "receipt": receipt.pk, "issue": issue.pk}

    def call(self, client, method, path):
        return getattr(client, method)(f"{BASE}/{path.format(**self.ids)}", {} if method != "get" else None, format="json")

    def test_levels_below_the_limit_are_refused(self):
        clients = {level: self.client_for(level) for level in (0, 1, 2, 3)}
        for path, methods in RULES:
            for method, lowest in methods.items():
                for level, client in clients.items():
                    with self.subTest(path=path, method=method, level=level):
                        code = self.call(client, method, path).status_code
                        if level < lowest:
                            self.assertEqual(code, 403)
                        else:
                            self.assertNotEqual(code, 403)

    def test_sign_in_is_needed(self):
        for path, methods in RULES:
            for method in methods:
                with self.subTest(path=path, method=method):
                    self.assertEqual(self.call(APIClient(), method, path).status_code, 401)

    def test_other_areas_answer_404(self):
        manager = self.client_for(4, areas=[self.other_area])
        for path, methods in RULES:
            for method in methods:
                with self.subTest(path=path, method=method):
                    joined = path + ("&" if "?" in path else "?") + "area=A1"
                    self.assertEqual(self.call(manager, method, joined).status_code, 404)

    def test_records_of_another_area_cannot_be_used_from_your_own(self):
        manager = self.client_for(4, areas=[self.other_area])
        response = self.receive(self.pallet, 5, client=manager)
        self.assertEqual((response.status_code, response.data["detail"]), (400, "Choose a model."))
        self.assertEqual(manager.get(f"{BASE}/parts?model={self.model.pk}").status_code, 400)
        self.assertEqual(manager.get(f"{BASE}/dashboard").data["rows"], [])

    def test_area_must_be_chosen_with_several(self):
        user = self.client_for(1, areas=[self.area, self.other_area])
        self.assertEqual(user.get(f"{BASE}/dashboard").status_code, 400)
        self.assertEqual(user.get(f"{BASE}/dashboard?area=A2").status_code, 200)
