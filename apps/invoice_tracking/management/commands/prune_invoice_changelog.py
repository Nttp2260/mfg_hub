from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.invoice_tracking.models import ChangeLog, ImportBatch

KEEP_DAYS = 180


class Command(BaseCommand):
    help = f"Delete Invoice Tracking change history older than {KEEP_DAYS} days, and stale pending uploads. Run daily."

    def handle(self, *args, **options):
        cutoff = timezone.now() - timedelta(days=KEEP_DAYS)
        changes, _ = ChangeLog.objects.filter(at__lt=cutoff).delete()
        stale = ImportBatch.objects.filter(state=ImportBatch.State.PENDING, created_at__lt=timezone.now() - timedelta(days=1))
        expired = stale.update(state=ImportBatch.State.EXPIRED, rows=[], diff={})
        self.stdout.write(f"Deleted {changes} change log rows; expired {expired} pending uploads.")
