"""The EMD Portal frontend (formerly Rolling Tracker) uses the MFG-Hub-BE app "executive_mfg_dashboard" instead of "rolling".
Moves existing roles and production areas to the new app name. (The data module itself was recreated as apps/executive_mfg_dashboard.)"""
from django.db import migrations

OLD, NEW = "rolling", "executive_mfg_dashboard"


def rename(old, new):
    def run(apps, schema_editor):
        apps.get_model("accounts", "AppRole").objects.filter(app=old).update(app=new)
        apps.get_model("accounts", "ProductionArea").objects.filter(app=old).update(app=new)
    return run


class Migration(migrations.Migration):
    dependencies = [("accounts", "0003_area_app_no_default")]
    operations = [migrations.RunPython(rename(OLD, NEW), rename(NEW, OLD))]
