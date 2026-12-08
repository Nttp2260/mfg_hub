"""Write AD users into Member (the table sign-in fills), so roles can be given before first sign-in.

The AD lookup is done by scripts/export_ad_users.ps1 ([adsisearcher] on a domain-joined machine,
no password needed); it skips users AD does not have or has disabled. This command only takes
its CSV and creates/updates members the same way views.find_or_create_ad_member does.

CSV columns (from export_ad_users.ps1):
    username,emp_id,name,email,department,app,role,areas

    app    one of settings.HUB_APPS; empty = create the member only
    role   User | Staff | Supervisor | Manager  (default User)
    areas  production area names split by "|", or "*" for all areas

    python manage.py import_members ad_users.csv --dry-run
    python manage.py import_members ad_users.csv
"""
import csv

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.models import AppRole, Member, ProductionArea, RoleLevel

ROLES = {label.lower(): value for value, label in RoleLevel.choices if value != RoleLevel.ADMINISTRATOR}


class RowError(Exception):
    pass


class Command(BaseCommand):
    help = "Create or update AD members (and their app role) from export_ad_users.ps1's CSV."

    def add_arguments(self, parser):
        parser.add_argument("csv_path")
        parser.add_argument("--dry-run", action="store_true", help="Check every row, then roll back.")
        parser.add_argument("--encoding", default="utf-8-sig")

    def handle(self, csv_path, dry_run, encoding, **_):
        try:
            with open(csv_path, newline="", encoding=encoding) as f:
                rows = list(csv.DictReader(f))
        except OSError as exc:
            raise CommandError(exc)
        if not rows or not {"username", "emp_id"} <= set(rows[0]):
            raise CommandError("Not an export_ad_users.ps1 CSV (needs username and emp_id columns).")

        counts = {"created": 0, "updated": 0, "failed": 0}
        with transaction.atomic():
            for line, row in enumerate(rows, start=2):
                row = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
                try:
                    with transaction.atomic():
                        created = self.import_row(row)
                    counts["created" if created else "updated"] += 1
                except RowError as exc:
                    counts["failed"] += 1
                    self.stderr.write(f"line {line} ({row.get('username', '')}): {exc}")
            if dry_run:
                transaction.set_rollback(True)

        prefix = "[dry run] " if dry_run else ""
        self.stdout.write(self.style.SUCCESS(
            f"{prefix}created {counts['created']}, updated {counts['updated']}, failed {counts['failed']}"))

    def import_row(self, row):
        username = row.get("username", "").lower()
        if not username:
            raise RowError("username is empty")
        info = {"emp_id": row.get("emp_id", ""), "name": row.get("name", ""),
                "email": row.get("email") or None, "department": row.get("department", "")}
        if not info["emp_id"]:
            raise RowError("AD has no employeeID / extensionAttribute15")

        if Member.objects.filter(emp_id=info["emp_id"]).exclude(username=username).exists():
            raise RowError(f"emp_id {info['emp_id']} already belongs to another member")
        if info["email"] and Member.objects.filter(email__iexact=info["email"]).exclude(username=username).exists():
            raise RowError(f"email {info['email']} already belongs to another member")

        member = Member.objects.filter(username=username).first()
        created = member is None
        if created:
            # No password: AD members sign in through AD, same as views.find_or_create_ad_member.
            member = Member.objects.create_user(username=username, **info)
        else:
            if member.is_local or member.is_superuser:
                raise RowError("is a local/superuser account; not touched")
            for field, val in info.items():
                if val:
                    setattr(member, field, val)
            member.save()

        if row.get("app"):
            self.set_role(member, row)
        return created

    def set_role(self, member, row):
        app = row["app"]
        if app not in settings.HUB_APPS:
            raise RowError(f"unknown app '{app}'")
        level = ROLES.get((row.get("role") or "user").lower())
        if level is None:
            raise RowError(f"unknown role '{row.get('role')}'. Use: {', '.join(ROLES)}")

        areas_text = row.get("areas", "")
        all_areas = areas_text == "*"
        areas = []
        if areas_text and not all_areas:
            names = [n.strip() for n in areas_text.split("|") if n.strip()]
            areas = list(ProductionArea.objects.filter(app=app, name__in=names))
            missing = set(names) - {a.name for a in areas}
            if missing:
                raise RowError(f"unknown areas for {app}: {', '.join(sorted(missing))}")

        role, _ = AppRole.objects.update_or_create(
            member=member, app=app, defaults={"role_level": level, "all_areas": all_areas})
        role.areas.set(areas)
