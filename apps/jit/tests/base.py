from datetime import datetime
from unittest.mock import patch

from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from apps.accounts.models import AppRole, Member, ProductionArea, RoleLevel
from apps.jit.models import Part, ProductModel

BASE = "/api/jit"


def at(text):
    """Pretend it is this factory time, e.g. at("2026-12-17 07:45")."""
    when = timezone.make_aware(datetime.strptime(text, "%Y-%m-%d %H:%M"))
    return patch("django.utils.timezone.now", return_value=when)


class JitData:
    """One area with a model (10 units per hour) and two parts. Mixed into the test cases."""

    def setUp(self):
        self.area = ProductionArea.objects.create(app="jit", name="A1")
        self.other_area = ProductionArea.objects.create(app="jit", name="A2")
        self.model = ProductModel.objects.create(area=self.area, name="M1", units_per_hour=10)
        self.pallet = Part.objects.create(product_model=self.model, pn="P1", qpa=1, issue_type="Pallet", qty_per_pallet=4)
        self.unit = Part.objects.create(product_model=self.model, pn="U1", qpa=2, issue_type="Unit", position=1)
        self.member = Member.objects.create_user("tester", "E0", name="Tester")
        self.staff = self.client_for(RoleLevel.STAFF)
        self.supervisor = self.client_for(RoleLevel.SUPERVISOR)
        self.manager = self.client_for(RoleLevel.MANAGER)

    def client_for(self, level, areas=None):
        n = Member.objects.count()
        member = Member.objects.create_user(f"user{n}", f"E{n}", name=f"User {n}")
        if level:
            role = AppRole.objects.create(member=member, app="jit", role_level=level)
            role.areas.set([self.area] if areas is None else areas)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {Token.objects.create(user=member).key}")
        return client

    def receive(self, part, qty, client=None, **extra):
        body = {"model": part.product_model_id, "plan_date": "2026-12-16", "items": [{"part": part.pk, "qty": qty}], **extra}
        return (client or self.staff).post(f"{BASE}/receipts", body, format="json")

    def issue(self, part, count, client=None, **extra):
        body = {"model": part.product_model_id, "issue_type": part.issue_type, "count": count,
                "line": "Main Line 1", "part_ids": [part.pk], **extra}
        return (client or self.staff).post(f"{BASE}/issues", body, format="json")

    def adjust(self, part, counted, expected, client=None, **extra):
        body = {"model": part.product_model_id, "reason": "count",
                "items": [{"part": part.pk, "counted": counted, "expected": expected}], **extra}
        return (client or self.supervisor).post(f"{BASE}/adjustments", body, format="json")
