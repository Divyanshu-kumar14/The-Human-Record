"""The v1 API compatibility policy. Build metadata is never an auth credential."""

import os
import re

from fastapi.responses import JSONResponse

MINIMUM_BUILD = 2
API_VERSION = "1"
ENVIRONMENTS = {"demo", "staging", "production"}
BUILD_NUMBER = re.compile(r"[1-9][0-9]{0,8}")
REVIEW_PREFIX = "/internal/v1"


def policy():
    environment = os.environ.get("TRACKER_ENV", "demo")
    minimum = os.environ.get("TRACKER_MIN_SAFE_BUILD", str(MINIMUM_BUILD))
    if environment not in ENVIRONMENTS or not BUILD_NUMBER.fullmatch(minimum):
        return None
    return environment, max(MINIMUM_BUILD, int(minimum))


def refusal(request, current):
    path = request.url.path
    if not path.startswith(("/v1/", "/internal/")):
        return None
    if current is None:
        return JSONResponse({"detail": "client_policy_unavailable"}, status_code=503)
    if path in ("/v1/compatibility", "/v1/methodology"):
        return None
    environment, minimum = current
    builds = request.headers.getlist("x-tracker-build")
    if (len(builds) != 1 or not BUILD_NUMBER.fullmatch(builds[0]) or int(builds[0]) < minimum
            or (path.startswith("/internal/") and not path.startswith(REVIEW_PREFIX + "/"))):
        return JSONResponse({"detail": "client_update_required", "minimum_build": minimum,
                             "message": "Update The Human Record to continue."}, status_code=426)
    if request.headers.getlist("x-tracker-environment") != [environment]:
        return JSONResponse({"detail": "client_environment_mismatch"}, status_code=409)
    return None
