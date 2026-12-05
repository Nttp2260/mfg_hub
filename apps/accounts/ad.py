"""Active Directory sign-in (same AD as PMS-PLUS-BE)."""
import logging

import ldap3
from django.conf import settings

log = logging.getLogger(__name__)


class ADUnavailable(Exception):
    """AD is not configured or cannot be reached (not the user's fault)."""


def authenticate(username, password):
    if not username or not password:
        return None
    if not settings.AD_SERVER:
        raise ADUnavailable("AD sign-in is not configured on this server.")
    try:
        server = ldap3.Server(settings.AD_SERVER, connect_timeout=5)
        conn = ldap3.Connection(server, user=f"{settings.AD_DOMAIN}\\{username}", password=password,
                                receive_timeout=10)
        if not conn.bind():
            return None
        try:
            conn.search(
                search_base=settings.AD_BASE_DN,
                search_filter=f"(sAMAccountName={ldap3.utils.conv.escape_filter_chars(username)})",
                attributes=["displayName", "mail", "department", "employeeID", "extensionAttribute15"],
            )
            entry = conn.entries[0] if conn.entries else None
            value = lambda attr: (getattr(entry, attr).value or "") if entry and attr in entry else ""
            return {
                # Some accounts have no employeeID; extensionAttribute15 holds it instead.
                "emp_id": value("employeeID") or value("extensionAttribute15"),
                "name": value("displayName"),
                "email": value("mail") or None,
                "department": value("department"),
            }
        finally:
            conn.unbind()
    except ldap3.core.exceptions.LDAPException as exc:
        log.warning("AD sign-in failed for %s: %s", username, exc)
        raise ADUnavailable("Cannot reach Active Directory. Try again later.") from exc
