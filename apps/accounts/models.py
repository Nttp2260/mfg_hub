from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class RoleLevel(models.IntegerChoices):
    USER = 1, "User"
    STAFF = 2, "Staff"
    SUPERVISOR = 3, "Supervisor"
    MANAGER = 4, "Manager"
    ADMINISTRATOR = 99, "Administrator"




class MemberManager(BaseUserManager):
    def create_user(self, username, emp_id, password=None, **extra):
        if not username:
            raise ValueError("username is required")
        if extra.get("email"):
            extra["email"] = self.normalize_email(extra["email"])
        user = self.model(username=username.lower(), emp_id=emp_id, **extra)
        user.set_password(password)  # None -> unusable password (AD users)
        user.save(using=self._db)
        return user

    def create_superuser(self, username, emp_id, password, **extra):
        extra.update(is_staff=True, is_superuser=True)
        return self.create_user(username, emp_id, password, **extra)


class Member(AbstractBaseUser, PermissionsMixin):
    """A person who can sign in. AD users are created on their first login."""

    emp_id = models.CharField("employee ID", max_length=20, unique=True)
    username = models.CharField(max_length=100, unique=True)
    name = models.CharField(max_length=200, blank=True)
    email = models.EmailField(unique=True, blank=True, null=True)
    department = models.CharField(max_length=250, blank=True)
    is_staff = models.BooleanField("Django admin access", default=False)
    is_active = models.BooleanField(default=True)
    is_local = models.BooleanField("local password (not AD)", default=False)
    date_joined = models.DateTimeField(default=timezone.now)

    objects = MemberManager()
    USERNAME_FIELD = "username"
    REQUIRED_FIELDS = ["emp_id"]

    def __str__(self):
        return f"{self.emp_id}, {self.name or self.username}"

    @property
    def uses_local_password(self):
        return self.is_superuser or self.is_local


def validate_app(value):
    if value not in settings.HUB_APPS:
        raise ValidationError(f"Unknown app '{value}'. Known apps: {', '.join(settings.HUB_APPS)}.")


class ProductionArea(models.Model):
    """A production area such as CNBU4, owned by one app (each app keeps its own list).
    Areas are data, never part of a project or app name."""

    app = models.CharField(max_length=50, validators=[validate_app])
    name = models.CharField(max_length=50)
    description = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["app", "name"]
        constraints = [models.UniqueConstraint(fields=["app", "name"], name="area_name_unique_per_app")]

    def __str__(self):
        return f"{self.name} ({self.app})"


class AppRole(models.Model):
    """What a member may do in one app. No row = no access to that app."""

    member = models.ForeignKey(Member, on_delete=models.CASCADE, related_name="app_roles")
    app = models.CharField(max_length=50, validators=[validate_app])
    role_level = models.IntegerField(choices=RoleLevel.choices, default=RoleLevel.USER)
    all_areas = models.BooleanField(default=False, help_text="May see every production area of this app.")
    areas = models.ManyToManyField(ProductionArea, blank=True, related_name="app_roles")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["member", "app"], name="one_role_per_app")]
        ordering = ["app"]

    def __str__(self):
        return f"{self.member.username} · {self.app} · {self.get_role_level_display()}"


class AppAccessBlock(models.Model):
    """Someone a manager removed from an app that adds people on sign-in (HUB_APP_MEMBERS auto_join_role).
    While this row exists, signing in does not give them access again; adding them on the Members page clears it."""

    member = models.ForeignKey(Member, on_delete=models.CASCADE, related_name="app_blocks")
    app = models.CharField(max_length=50, validators=[validate_app])
    blocked_by = models.ForeignKey(Member, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["member", "app"], name="one_block_per_app")]

    def __str__(self):
        return f"{self.member.username} · {self.app} (removed)"
