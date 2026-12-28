"""Fresh OAuth token introspection against the configured managed provider."""

import json
import os
import time
from http.client import HTTPException as HTTPClientError
from urllib.error import URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from fastapi import HTTPException


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def introspect(token):
    endpoint = os.environ.get("REVIEW_INTROSPECTION_URL", "")
    issuer = os.environ.get("REVIEW_ISSUER")
    audience = os.environ.get("REVIEW_AUDIENCE")
    credentials = os.environ.get("REVIEW_INTROSPECTION_AUTHORIZATION")
    client = os.environ.get("REVIEW_CLIENT_ID")
    if urlsplit(endpoint).scheme != "https" or not all((issuer, audience, credentials, client)):
        raise HTTPException(503, "authentication_unavailable")
    request = Request(endpoint, data=urlencode({"token": token, "token_type_hint": "access_token"}).encode(),
                      headers={"Authorization": credentials, "Content-Type": "application/x-www-form-urlencoded",
                               "Accept": "application/json"})
    try:
        with build_opener(NoRedirect()).open(request, timeout=5) as response:
            raw = response.read(32769)
            if len(raw) > 32768:
                raise ValueError("introspection_response_too_large")
            data = json.loads(raw)
    except (URLError, OSError, ValueError, HTTPClientError):
        raise HTTPException(503, "authentication_unavailable") from None
    if not isinstance(data, dict):
        raise HTTPException(503, "authentication_unavailable")
    aud = data.get("aud")
    subject = data.get("sub")
    exp = data.get("exp")
    if (data.get("active") is not True or data.get("iss") != issuer
            or not (aud == audience or isinstance(aud, list) and audience in aud)
            or data.get("client_id") != client
            or type(exp) not in (float, int) or not time.time() < exp <= time.time() + 900
            or not isinstance(subject, str) or not 1 <= len(subject) <= 255):
        raise HTTPException(401, "session_invalid")
    scope = data.get("scope")
    amr = data.get("amr")
    if not isinstance(scope, str) or "review:workspace" not in scope.split() or not isinstance(amr, list) or "mfa" not in amr:
        raise HTTPException(403, "privileged_session_required")
    return subject
