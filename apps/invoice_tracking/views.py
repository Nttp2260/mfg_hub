"""REST API of Invoice Tracking, under /api/invoice-tracking/ (MFG-Hub-BE app "invoice_tracking").
Uploads need Staff (MFG) or above."""
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.accounts.models import RoleLevel
from apps.core.permissions import HasAppRole

from .imports import StaleBatch, apply_batch, create_batch
from .models import ImportBatch
from .parser import ParseError, parse_workbook

APP = "invoice_tracking"
CanImport = HasAppRole(APP, read=RoleLevel.STAFF)
MAX_UPLOAD_BYTES = 20 * 1024 * 1024


def batch_summary(batch):
    return {
        "id": batch.pk,
        "fileName": batch.file_name,
        "snapshotAt": batch.snapshot_at.isoformat() if batch.snapshot_at else None,
        "state": batch.state,
        "uploadedBy": batch.uploaded_by.get_username(),
        "createdAt": batch.created_at.isoformat(),
        "appliedAt": batch.applied_at.isoformat() if batch.applied_at else None,
        "counts": batch.diff.get("counts", {}),
    }


@api_view(["GET", "POST"])
@permission_classes([CanImport])
def imports(request):
    """GET: recent uploads. POST (multipart, field "file"): parse and diff, nothing is written to Shipment yet."""
    if request.method == "GET":
        return Response([batch_summary(b) for b in ImportBatch.objects.select_related("uploaded_by")[:50]])

    upload = request.FILES.get("file")
    if upload is None:
        raise ValidationError({"detail": "Choose an Excel file to upload (field: file)."})
    if upload.size > MAX_UPLOAD_BYTES:
        raise ValidationError({"detail": "The file is larger than 20 MB."})
    try:
        parsed = parse_workbook(upload)
    except ParseError as error:
        raise ValidationError({"detail": str(error)})
    batch = create_batch(parsed, upload.name, request.user)
    return Response({**batch_summary(batch), "preview": batch.diff}, status=status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes([CanImport])
def import_detail(request, pk):
    batch = get_object_or_404(ImportBatch.objects.select_related("uploaded_by"), pk=pk)
    return Response({**batch_summary(batch), "preview": batch.diff})


@api_view(["POST"])
@permission_classes([CanImport])
def import_confirm(request, pk):
    """Body: {"useFile": "all"} or {"useFile": [{"deliveryOrder": "...", "field": "status"}, ...]}: conflicts where
    the file's Status / Pallet/QTY / Note replaces the app's value. Default: keep the app's values."""
    get_object_or_404(ImportBatch, pk=pk)
    choice = request.data.get("useFile") or []
    if choice == "all":
        use_file = "all"
    elif isinstance(choice, list):
        try:
            use_file = {(str(c["deliveryOrder"]), str(c["field"])) for c in choice}
        except (KeyError, TypeError):
            raise ValidationError({"detail": 'useFile items need "deliveryOrder" and "field".'})
    else:
        raise ValidationError({"detail": 'useFile must be "all" or a list.'})
    try:
        batch = apply_batch(pk, request.user, use_file)
    except StaleBatch as error:
        return Response({"detail": str(error)}, status=status.HTTP_409_CONFLICT)
    return Response(batch_summary(batch))
