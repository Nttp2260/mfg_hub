from rest_framework.views import exception_handler as drf_handler


def exception_handler(exc, context):
    """DRF errors carry both `detail` and `message`, so every frontend can read one shape."""
    response = drf_handler(exc, context)
    if response is not None and isinstance(response.data, dict) and "detail" in response.data:
        response.data["message"] = str(response.data["detail"])
    return response
