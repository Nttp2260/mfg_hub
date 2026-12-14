"""Split Invoice Tracking by production area.

Existing rows, uploads and MRP codes all came from the CNBU4 file, so they move to the CNBU4 area of this app
(created if missing; a fresh install with no data or roles gets no area). Members who already had an Invoice Tracking role get CNBU4 too, so nobody loses access.
"""
import django.db.models.deletion
from django.db import migrations, models

APP = "invoice_tracking"
FIRST_AREA = "CNBU4"


def move_to_first_area(apps, schema_editor):
    ProductionArea = apps.get_model("accounts", "ProductionArea")
    AppRole = apps.get_model("accounts", "AppRole")
    models_ = [apps.get_model(APP, name) for name in ("Shipment", "ImportBatch", "Mrp")]
    roles = AppRole.objects.filter(app=APP, all_areas=False)
    if not roles.exists() and not any(m.objects.exists() for m in models_):
        return  # fresh install: an Administrator creates the areas
    area, _ = ProductionArea.objects.get_or_create(app=APP, name=FIRST_AREA)
    for name in ("Shipment", "ImportBatch", "Mrp"):
        apps.get_model(APP, name).objects.filter(area__isnull=True).update(area=area)
    for role in roles:
        if not role.areas.filter(app=APP).exists():
            role.areas.add(area)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0004_rename_app_rolling"),
        ("invoice_tracking", "0002_shipment_deleted_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="importbatch", name="area",
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="accounts.productionarea"),
        ),
        migrations.AddField(
            model_name="shipment", name="area",
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="accounts.productionarea"),
        ),
        migrations.AddField(
            model_name="mrp", name="area",
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name="+", to="accounts.productionarea"),
        ),
        migrations.RemoveConstraint(model_name="shipment", name="invoice_tracking_unique_delivery_order"),
        migrations.AlterField(model_name="mrp", name="code", field=models.CharField(max_length=20)),
        migrations.RunPython(move_to_first_area, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="importbatch", name="area",
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="accounts.productionarea"),
        ),
        migrations.AlterField(
            model_name="shipment", name="area",
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="accounts.productionarea"),
        ),
        migrations.AlterField(
            model_name="mrp", name="area",
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="+", to="accounts.productionarea"),
        ),
        migrations.AddConstraint(
            model_name="shipment",
            constraint=models.UniqueConstraint(
                condition=models.Q(delivery_order__isnull=False), fields=("area", "delivery_order"),
                name="invoice_tracking_unique_delivery_order_per_area",
            ),
        ),
        migrations.AddConstraint(
            model_name="mrp",
            constraint=models.UniqueConstraint(fields=("area", "code"), name="invoice_tracking_mrp_unique_per_area"),
        ),
    ]
