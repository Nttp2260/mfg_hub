import re

from rest_framework import serializers

from .models import AreaSetting, Issue, Part, PlanLine, ProductModel, Receipt, ShiftPeriod, StockAdjustment

MAX_QTY = 10_000_000
WHOLE_QTY = "Enter a whole quantity above zero."
QTY_ERRORS = {"invalid": WHOLE_QTY, "min_value": WHOLE_QTY}


def first_message(errors):
    """The first message in a serializer's errors, for example "plan_date: Date has wrong format."."""
    if isinstance(errors, dict):
        for field, value in errors.items():
            message = first_message(value)
            if message:
                return message if field in ("non_field_errors", "items", "shifts", "qty") else f"{field}: {message}"
        return ""
    if isinstance(errors, list):
        for value in errors:
            message = first_message(value)
            if message:
                return message
        return ""
    return str(errors)


def validated(serializer):
    """Check the input and return the clean values. Errors are sent as one readable text in `detail`."""
    if not serializer.is_valid():
        raise serializers.ValidationError({"detail": first_message(serializer.errors)})
    return serializer.validated_data


def image_version(part):
    """Empty when there is no photo. Changes with every new photo, so the frontend knows when to load it again."""
    return part.image.name.rsplit("/", 1)[-1] if part.image else ""


# ---- Rows ------------------------------------------------------------------

class ShiftPeriodSerializer(serializers.ModelSerializer):
    class Meta:
        model = ShiftPeriod
        fields = ["shift", "start", "end", "status"]


class ProductModelSerializer(serializers.ModelSerializer):
    units_per_hour = serializers.DecimalField(max_digits=8, decimal_places=2, coerce_to_string=False,
                                              allow_null=True, required=False)

    class Meta:
        model = ProductModel
        fields = ["id", "name", "units_per_hour"]

    def validate_units_per_hour(self, value):
        if value is not None and value <= 0:
            raise serializers.ValidationError("Enter a rate above zero, or leave it empty.")
        return value


class PartSerializer(serializers.ModelSerializer):
    image = serializers.SerializerMethodField()
    qpa = serializers.DecimalField(max_digits=8, decimal_places=3, coerce_to_string=False)
    qty_per_pallet = serializers.DecimalField(max_digits=10, decimal_places=3, coerce_to_string=False,
                                              min_value=0, required=False)

    class Meta:
        model = Part
        fields = ["id", "pn", "description", "qpa", "issue_type", "qty_per_pallet", "highlight", "image"]

    def get_image(self, part):
        return image_version(part)

    def validate_pn(self, value):
        if not re.match(r"^[A-Za-z0-9._-]+$", value):
            raise serializers.ValidationError("Use letters, digits, dot, dash and underscore only.")
        return value

    def validate_qpa(self, value):
        if value <= 0:
            raise serializers.ValidationError("QPA must be above zero.")
        return value

    def validate(self, data):
        # A PATCH may send only some fields, so the others come from the saved part.
        issue_type = data.get("issue_type", self.instance.issue_type if self.instance else "Pallet")
        qty_per_pallet = data.get("qty_per_pallet", self.instance.qty_per_pallet if self.instance else 0)
        if issue_type == "Pallet" and qty_per_pallet <= 0:
            raise serializers.ValidationError("A Pallet part needs a quantity per pallet above zero.")
        return data


class PartRowSerializer(serializers.ModelSerializer):
    """What plan lines, receipts, issues and adjustments all show about their part."""

    model_name = serializers.CharField(source="part.product_model.name", read_only=True)
    pn = serializers.CharField(source="part.pn", read_only=True)
    description = serializers.CharField(source="part.description", read_only=True)
    image = serializers.SerializerMethodField()
    username = serializers.CharField(source="user.username", read_only=True)

    def get_image(self, row):
        return image_version(row.part)


PART_FIELDS = ["id", "part", "model_name", "pn", "description", "image"]


class PlanLineSerializer(PartRowSerializer):
    username = serializers.CharField(source="created_by.username", read_only=True)
    qty = serializers.IntegerField(min_value=1, max_value=MAX_QTY, error_messages=QTY_ERRORS)
    received = serializers.SerializerMethodField()

    class Meta:
        model = PlanLine
        fields = PART_FIELDS + ["day", "qty", "received", "username"]
        read_only_fields = ["part", "day"]

    def get_received(self, line):
        return sum(receipt.qty for receipt in line.receipts.all())


class ReceiptSerializer(PartRowSerializer):
    qty = serializers.IntegerField(min_value=1, max_value=MAX_QTY, error_messages=QTY_ERRORS)

    class Meta:
        model = Receipt
        fields = PART_FIELDS + ["day", "time", "qty", "plan_day", "unplanned", "remark", "username"]
        read_only_fields = ["part", "day", "plan_day", "unplanned", "remark"]


class IssueSerializer(PartRowSerializer):
    qty = serializers.IntegerField(min_value=1, max_value=MAX_QTY, error_messages=QTY_ERRORS)

    class Meta:
        model = Issue
        fields = PART_FIELDS + ["day", "time", "qty", "line", "issue_type", "count", "username"]
        read_only_fields = ["part", "day", "issue_type", "count"]


class StockAdjustmentSerializer(PartRowSerializer):
    reason_name = serializers.CharField(source="get_reason_display", read_only=True)

    class Meta:
        model = StockAdjustment
        fields = PART_FIELDS + ["day", "time", "system_qty", "counted_qty", "difference", "reason_name", "note",
                                "username"]


# ---- Forms (one request saves several parts of one model) --------------------

class ItemSerializer(serializers.Serializer):
    part = serializers.IntegerField()
    qty = serializers.IntegerField(min_value=1, max_value=MAX_QTY, error_messages=QTY_ERRORS)


class PlanFormSerializer(serializers.Serializer):
    model = serializers.IntegerField()
    date = serializers.DateField()
    items = ItemSerializer(many=True, allow_empty=False)


class ReceiptFormSerializer(serializers.Serializer):
    model = serializers.IntegerField()
    plan_date = serializers.DateField()
    day = serializers.DateField(required=False, allow_null=True)
    time = serializers.CharField(required=False, allow_blank=True, default="")
    remark = serializers.CharField(required=False, allow_blank=True, default="", max_length=200)
    items = ItemSerializer(many=True, allow_empty=False)


class IssuePreviewSerializer(serializers.Serializer):
    model = serializers.IntegerField()
    issue_type = serializers.ChoiceField(choices=Part.IssueType.choices)
    count = serializers.IntegerField(min_value=1, max_value=100_000)


class IssueFormSerializer(IssuePreviewSerializer):
    line = serializers.CharField()
    day = serializers.DateField(required=False, allow_null=True)
    time = serializers.CharField(required=False, allow_blank=True, default="")
    part_ids = serializers.ListField(child=serializers.IntegerField(), allow_empty=False)


class CountSerializer(serializers.Serializer):
    part = serializers.IntegerField()
    counted = serializers.IntegerField(min_value=0, max_value=MAX_QTY)
    expected = serializers.IntegerField(help_text="Stock shown on the screen when the parts were counted.")


class AdjustmentFormSerializer(serializers.Serializer):
    model = serializers.IntegerField()
    reason = serializers.ChoiceField(choices=StockAdjustment.Reason.choices)
    note = serializers.CharField(required=False, allow_blank=True, default="", max_length=200)
    items = CountSerializer(many=True, allow_empty=False)

    def validate(self, data):
        if data["reason"] == StockAdjustment.Reason.OTHER and not data["note"]:
            raise serializers.ValidationError("Write a note when the reason is Other.")
        return data


class SettingsFormSerializer(serializers.ModelSerializer):
    alert_hours = serializers.DecimalField(max_digits=5, decimal_places=2)
    refresh_minutes = serializers.IntegerField(min_value=1, max_value=1440)
    lines = serializers.ListField(child=serializers.CharField(max_length=60), allow_empty=False)
    shifts = ShiftPeriodSerializer(many=True, allow_empty=False)

    class Meta:
        model = AreaSetting
        fields = ["alert_hours", "cutoff", "day_shift_end", "refresh_minutes", "lines", "shifts"]
        extra_kwargs = {"cutoff": {"required": True}, "day_shift_end": {"required": True}}

    def validate_alert_hours(self, value):
        if value <= 0:
            raise serializers.ValidationError("Enter a number above zero.")
        return value

    def validate_lines(self, lines):
        if len(set(lines)) != len(lines):
            raise serializers.ValidationError("Two production lines have the same name.")
        return lines
