"""Short-lived, server-managed OAuth sessions for the desktop browser workspace."""

import base64
import json
import os
import secrets
import threading
import time
from hashlib import sha256
from http.client import HTTPException as HTTPClientError
from urllib.error import URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request as URLRequest, build_opener

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from .auth import NoRedirect

router = APIRouter(prefix="/review-auth")
_LOGIN = "__Host-review_login"
_SESSION = "__Host-review_session"
_lifetime = 900
# Single-process restricted demo. Restarting the service ends browser sessions.
_pending = {}
_sessions = {}
_lock = threading.Lock()


def _origin():
    origin = os.environ.get("REVIEW_WEB_ORIGIN", "")
    parsed = urlsplit(origin)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.path or parsed.query or parsed.fragment:
        raise HTTPException(503, "browser_authentication_unavailable")
    return origin


def _endpoint(name):
    value = os.environ.get(name, "")
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.fragment:
        raise HTTPException(503, "browser_authentication_unavailable")
    return value


def _put(table, value, seconds):
    key = secrets.token_urlsafe(32)
    with _lock:
        now = time.monotonic()
        for expired in [k for k, (deadline, _) in table.items() if deadline <= now]:
            del table[expired]
        if len(table) >= 256:
            raise HTTPException(503, "browser_authentication_busy")
        table[key] = (now + seconds, value)
    return key


def _get(table, key, consume=False):
    with _lock:
        item = table.pop(key, None) if consume else table.get(key)
        if not item or item[0] <= time.monotonic():
            table.pop(key, None)
            return None
        return item[1]


def _browser_request(request):
    origin = request.headers.get("origin")
    if (request.headers.get("x-review-workspace") != "1"
            or (origin is not None and origin != _origin())
            or (request.method != "GET" and origin != _origin())):
        raise HTTPException(403, "workspace_origin_required")
    _origin()


def authorization(request: Request, authorization: str | None = Header(default=None)):
    if authorization is not None:
        return authorization
    session = request.cookies.get(_SESSION)
    if session:
        _browser_request(request)
        token = _get(_sessions, session)
        if token:
            return "Bearer " + token
    return None


@router.get("/start")
def start(request: Request):
    origin = _origin()
    endpoint = _endpoint("REVIEW_AUTHORIZE_URL")
    client = os.environ.get("REVIEW_CLIENT_ID")
    if not client:
        raise HTTPException(503, "browser_authentication_unavailable")
    # Bind the one-use OAuth state to this browser and keep the PKCE verifier server-side.
    verifier = secrets.token_urlsafe(48)
    state = _put(_pending, verifier, 300)
    challenge = base64.urlsafe_b64encode(sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    query = urlencode({"response_type": "code", "client_id": client, "scope": "openid review:workspace",
                       "redirect_uri": origin + "/review-auth/callback", "state": state,
                       "code_challenge": challenge, "code_challenge_method": "S256"})
    response = RedirectResponse(endpoint + ("&" if "?" in endpoint else "?") + query, status_code=303)
    response.set_cookie(_LOGIN, state, max_age=300, secure=True, httponly=True, samesite="lax")
    return response


def _exchange(code, verifier, origin):
    endpoint = _endpoint("REVIEW_TOKEN_URL")
    auth = os.environ.get("REVIEW_TOKEN_AUTHORIZATION")
    if not auth:
        raise HTTPException(503, "browser_authentication_unavailable")
    request = URLRequest(endpoint, data=urlencode({"grant_type": "authorization_code", "code": code,
        "redirect_uri": origin + "/review-auth/callback", "code_verifier": verifier}).encode(),
        headers={"Authorization": auth, "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    try:
        with build_opener(NoRedirect()).open(request, timeout=5) as response:
            raw = response.read(32769)
            if len(raw) > 32768:
                raise ValueError("oversize_token_response")
            data = json.loads(raw)
        token = data["access_token"]
        if not isinstance(token, str) or not 1 <= len(token) <= 8000 or data.get("token_type", "").lower() != "bearer":
            raise ValueError("invalid_token_response")
        return token
    except (URLError, OSError, ValueError, KeyError, TypeError, AttributeError, HTTPClientError):
        raise HTTPException(503, "browser_authentication_unavailable") from None


@router.get("/callback")
def callback(request: Request, code: str = "", state: str = ""):
    from .api import execute

    origin = _origin()
    cookie = request.cookies.get(_LOGIN, "")
    if not code or len(code) > 4096 or not state or not state.isascii() or not cookie.isascii() or len(state) > 64 or not secrets.compare_digest(state, cookie):
        raise HTTPException(401, "login_invalid")
    verifier = _get(_pending, state, consume=True)
    if not verifier:
        raise HTTPException(401, "login_invalid")
    token = _exchange(code, verifier, origin)
    execute("Bearer " + token, "reviewer", "browser_sign_in", work=lambda db, actor: None)
    _get(_sessions, request.cookies.get(_SESSION), consume=True)
    session = _put(_sessions, token, _lifetime)
    response = RedirectResponse(origin + "/#/review", status_code=303)
    response.delete_cookie(_LOGIN, secure=True, httponly=True, samesite="lax")
    response.set_cookie(_SESSION, session, max_age=_lifetime, secure=True, httponly=True, samesite="strict")
    return response


@router.post("/logout")
def logout(request: Request):
    _browser_request(request)
    _get(_sessions, request.cookies.get(_SESSION), consume=True)
    response = Response(status_code=204)
    response.delete_cookie(_SESSION, secure=True, httponly=True, samesite="strict")
    return response
