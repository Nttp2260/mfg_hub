from django.conf import settings
from django.urls import set_script_prefix

# Django caches settings.STATIC_URL / MEDIA_URL (with the script prefix added) the first time they are read.
# runserver reads them at start-up, before any request has a prefix; clearing the cache lets the first real
# request add it. The static storage then keeps the first prefix it saw (e.g. /rolling/static/), which is fine:
# every app is on the same host, so the admin CSS loads whichever app's prefix it uses.
PREFIXED_SETTINGS = ("STATIC_URL", "MEDIA_URL")


class ForwardedPrefixMiddleware:
    """Apply X-Forwarded-Prefix from IIS or the Vite dev proxy (e.g. /rolling), so redirects and links (admin,
    static) carry the sub-path the app is published under. Must be first in MIDDLEWARE.
    Option A of the THBPOWARROOM guide (as PMS-PLUS-BE): MFG-Hub-BE serves several frontends, each with its own prefix."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        prefix = request.META.get("HTTP_X_FORWARDED_PREFIX", "").rstrip("/")
        if prefix.startswith("/"):
            request.META["SCRIPT_NAME"] = prefix
            request.path = prefix + request.path_info
            set_script_prefix(prefix + "/")
        else:  # never keep a prefix left over from an earlier request on this thread
            set_script_prefix(request.META.get("SCRIPT_NAME", "").rstrip("/") + "/")
        for name in PREFIXED_SETTINGS:  # recomputed on next read, with this request's prefix
            settings.__dict__.pop(name, None)
        return self.get_response(request)
