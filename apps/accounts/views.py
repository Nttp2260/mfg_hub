from django.contrib.auth.models import update_last_login
from django.db import transaction
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.decorators import api_view, authentication_classes, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle

from . import ad
from .members import auto_join
from .models import Member
from .serializers import MemberSerializer

BAD_LOGIN = "Username or password is incorrect."


def fail(message, code):
    return Response({"detail": message, "message": message}, status=code)


class LoginThrottle(AnonRateThrottle):
    scope = "login"


def find_or_create_ad_member(username, info):
    member = Member.objects.filter(username=username).first()
    if member is None:
        return Member.objects.create_user(
            username=username,
            emp_id=info["emp_id"] or username,
            name=info["name"], email=info["email"], department=info["department"],
        )
    # Keep name / department in step with AD.
    member.name = info["name"] or member.name
    member.department = info["department"] or member.department
    member.save(update_fields=["name", "department"])
    return member


@api_view(["POST"])
@authentication_classes([])  # a stale token left in the browser must not block signing in
@permission_classes([AllowAny])
@throttle_classes([LoginThrottle])
def login(request):
    username = str(request.data.get("username", "")).strip().lower()
    password = str(request.data.get("password", ""))
    if not username or not password:
        return fail("Enter your username and password.", status.HTTP_400_BAD_REQUEST)

    member = Member.objects.filter(username=username).first()
    if member and member.uses_local_password:
        if not member.check_password(password):
            return fail(BAD_LOGIN, status.HTTP_401_UNAUTHORIZED)
    else:
        try:
            info = ad.authenticate(username, password)
        except ad.ADUnavailable as exc:
            return fail(str(exc), status.HTTP_503_SERVICE_UNAVAILABLE)
        if info is None:
            return fail(BAD_LOGIN, status.HTTP_401_UNAUTHORIZED)
        with transaction.atomic():
            member = find_or_create_ad_member(username, info)

    if not member.is_active:
        return fail("This account is disabled.", status.HTTP_403_FORBIDDEN)
    app = str(request.data.get("app", "")).strip()
    if app:
        auto_join(member, app)  # apps that add everyone who signs in (settings.HUB_APP_MEMBERS)
    token, _ = Token.objects.get_or_create(user=member)
    update_last_login(None, member)
    return Response({"token": token.key, "member": MemberSerializer(member).data})


@api_view(["POST"])
def logout(request):
    Token.objects.filter(user=request.user).delete()
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["GET"])
def me(request):
    return Response(MemberSerializer(request.user).data)
