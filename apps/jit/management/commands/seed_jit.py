"""Create a production area with its shift table and the AC-198 B and AC-153 B material lists.

    python manage.py seed_jit --area BP10_CNBU4

Safe to run again: models that already exist are left as they are.
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.accounts.models import ProductionArea
from apps.jit.calculations.production_day import get_settings
from apps.jit.models import Part, ProductModel

# part number, description, QPA, issue type, quantity per pallet, marked red in the source sheet
AC198 = [
    ("3505280800", "END BLOCK EPE 702*369.6*138 WHT", 1, "Pallet", 4, False),
    ("3505281000", "END BLOCK EPE 702*369.6*86 WHT", 1, "Pallet", 4, False),
    ("3506677700", "END BLOCK EPE 702*370*105 WHT", 1, "Pallet", 4, False),
    ("3506677800", "END BLOCK EPE 702*370*119 WHT", 1, "Pallet", 4, False),
    ("3902338000", "BUS BAR ASSEMBLY ASSY AC-198 A", 1, "Unit", 4, True),
    ("3902337900", "BUS BAR ASSEMBLY ASSY AC-198 A", 1, "Unit", 4, True),
    ("3518464500", "CARTON CRGD PAPER 1260*715*224", 1, "Pallet", 4, False),
    ("3923941106", "CHASSIS ASSY AC-198 A", 1, "Unit", 4, False),
    ("3523371800", "PALLET PLYWOOD 1300*750*120", 0.25, "Pallet", 1, False),
    ("3515471002", "TUBE CRGD PAPER 1243*702*226", 1, "Pallet", 4, False),
    ("3517956200", "TRAY CRGD PAPER 1286*737*154", 0.5, "Pallet", 2, False),
    ("3502390800", "BAG PE 1286*737*522*0.1 CLR", 1, "Pallet", 5, False),
]
AC153 = [
    ("3506284502", "END BLOCK EPE 1184*754*124 WHT", 1, "Pallet", 5, False),
    ("3506284601", "END BLOCK EPE 1184*754*130 WHT", 1, "Pallet", 5, False),
    ("3520081900", "BAG PE 1035*650*800*0.1 CLR", 1, "Pallet", 5, False),
    ("3524029200", "PALLET PLYWOOD 1220*1016*120", 0.2, "Pallet", 1, False),
    ("3901082802", "BUS BAR ASSEMBLY CROWN CLIP SOCKET ASSY", 1, "Unit", 5, True),
    ("3901435601", "BUS BAR ASSEMBLY CROWN CLIP SOCKET ASSY", 1, "Unit", 5, True),
    ("3901946000", "BUS BAR ASSEMBLY CROWN CLIP SOCKET ASSY", 1, "Unit", 5, True),
    ("3922432404", "CHASSIS ASSY AC-153 A", 1, "Unit", 5, False),
]


class Command(BaseCommand):
    help = "Create a JIT production area with its shift table and material lists."

    def add_arguments(self, parser):
        parser.add_argument("--area", required=True, help="Production area name, for example BP10_CNBU4")

    @transaction.atomic
    def handle(self, *args, **options):
        area, _ = ProductionArea.objects.get_or_create(app="jit", name=options["area"])
        get_settings(area)
        for name, material_list in [("AC-198 B", AC198), ("AC-153 B", AC153)]:
            model, created = ProductModel.objects.get_or_create(area=area, name=name)
            if not created:
                self.stdout.write(f"{name} already exists, left as it is.")
                continue
            for position, (pn, description, qpa, issue_type, qty_per_pallet, highlight) in enumerate(material_list):
                Part.objects.create(product_model=model, pn=pn, description=description, qpa=qpa, issue_type=issue_type,
                                    qty_per_pallet=qty_per_pallet, highlight=highlight, position=position)
            self.stdout.write(f"Added {name} with {len(material_list)} parts.")
        self.stdout.write(self.style.WARNING(
            "Before going live:\n"
            "- Set the units per hour of each model in Settings. Hours left stay empty until then.\n"
            "- Confirm BAG PE 3502390800 in AC-198 B: the source sheet says 5 per pallet, most other parts say 4."))
