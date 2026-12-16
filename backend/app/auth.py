"""Google sign-in, opaque sessions, and workspace access checks."""
import base64
import hashlib
import secrets
import uuid
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from urllib.parse import urlencode, urlsplit
import json
import logging

from redis import Redis
from redis.exceptions import RedisError

import requests
import jwt
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.config import get_settings
from app.database import SessionLocal
from app.models import AgentRun, AnswerVersion, Citation, Document, OAuthIdentity, Question, Questionnaire, User, UserSession, Workspace, WorkspaceMembership

router = APIRouter(prefix="/auth")
logger = logging.getLogger(__name__)
current_user_id: ContextVar[uuid.UUID | None] = ContextVar("current_user_id", default=None)
SESSION_COOKIE = "answerforge_session"
FLOW_PATH = "/api/auth/google"


@lru_cache(maxsize=4)
def _auth0_signing_keys(domain: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"https://{domain}/.well-known/jwks.json", timeout=5)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def _valid_base_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return bool(parsed.hostname and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment and parsed.path in {"", "/"} and (parsed.scheme == "https" or (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"})))
    except ValueError:
        return False


def _secure() -> bool:
    return get_settings().public_base_url.startswith("https://")


def _flow_cookie(response, name, value):
    response.set_cookie(name, value, max_age=600, httponly=True, secure=_secure(), samesite="lax", path=FLOW_PATH)


@router.get("/status")
def status():
    settings = get_settings()
    return {
        "google_configured": bool(settings.google_client_id and settings.google_client_secret and _valid_base_url(settings.public_base_url)),
        "mcp_configured": bool(settings.auth0_domain and settings.auth0_audience and settings.auth0_link_client_id and settings.auth0_link_client_secret and _valid_base_url(settings.public_base_url)),
    }


@router.get("/google/start")
def google_start():
    settings = get_settings()
    if not settings.google_client_id or not settings.google_client_secret or not _valid_base_url(settings.public_base_url):
        raise HTTPException(status_code=503, detail="Google sign-in is not configured yet.")
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
    query = urlencode({"client_id": settings.google_client_id, "redirect_uri": settings.public_base_url.rstrip("/") + "/api/auth/google/callback", "response_type": "code", "scope": "openid email profile", "state": state, "nonce": nonce, "code_challenge": challenge, "code_challenge_method": "S256"})
    response = RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?" + query, status_code=302)
    for name, value in (("oauth_state", state), ("oauth_nonce", nonce), ("oauth_verifier", verifier)):
        _flow_cookie(response, name, value)
    return response


@router.get("/google/callback")
def google_callback(request: Request, code: str = "", state: str = ""):
    settings = get_settings()
    saved_state = request.cookies.get("oauth_state", "")
    nonce = request.cookies.get("oauth_nonce", "")
    verifier = request.cookies.get("oauth_verifier", "")
    if not settings.google_client_id or not settings.google_client_secret or not _valid_base_url(settings.public_base_url) or not code or not state or not saved_state or not secrets.compare_digest(state, saved_state) or not nonce or not verifier:
        raise HTTPException(status_code=400, detail="Sign-in could not be verified. Please try again.")
    try:
        token_response = requests.post("https://oauth2.googleapis.com/token", data={"code": code, "client_id": settings.google_client_id, "client_secret": settings.google_client_secret, "redirect_uri": settings.public_base_url.rstrip("/") + "/api/auth/google/callback", "grant_type": "authorization_code", "code_verifier": verifier}, timeout=15)
        token_response.raise_for_status()
        claims = id_token.verify_oauth2_token(token_response.json()["id_token"], google_requests.Request(), settings.google_client_id)
        if claims.get("iss") not in {"accounts.google.com", "https://accounts.google.com"} or not claims.get("email_verified") or not claims.get("sub") or not claims.get("email") or not secrets.compare_digest(str(claims.get("nonce", "")), nonce):
            raise ValueError("Invalid identity claims")
    except Exception as error:
        raise HTTPException(status_code=400, detail="Google sign-in could not be verified. Please try again.") from error
    subject, email = str(claims["sub"]), str(claims["email"]).lower()
    with SessionLocal() as db:
        identity = db.scalar(select(OAuthIdentity).where(OAuthIdentity.provider == "google", OAuthIdentity.subject == subject))
        if identity is None:
            user = User(name=str(claims.get("name") or email)[:255])
            db.add(user)
            db.flush()
            identity = OAuthIdentity(user_id=user.id, provider="google", subject=subject, email=email)
            db.add(identity)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                identity = db.scalar(select(OAuthIdentity).where(OAuthIdentity.provider == "google", OAuthIdentity.subject == subject))
                if identity is None:
                    raise HTTPException(status_code=503, detail="Could not create the account. Please try again.")
        token = secrets.token_urlsafe(32)
        db.add(UserSession(user_id=identity.user_id, token_digest=_digest(token), expires_at=datetime.now(timezone.utc) + timedelta(days=7)))
        db.commit()
    response = RedirectResponse(settings.public_base_url.rstrip("/") + "/?enter=1", status_code=303)
    response.set_cookie(SESSION_COOKIE, token, max_age=7 * 86400, httponly=True, secure=_secure(), samesite="lax", path="/")
    for name in ("oauth_state", "oauth_nonce", "oauth_verifier"):
        response.delete_cookie(name, path=FLOW_PATH, secure=_secure(), httponly=True, samesite="lax")
    return response

def auth0_link_start(request: Request):
    settings = get_settings()
    if not settings.auth0_domain or not settings.auth0_link_client_id or not settings.auth0_link_client_secret or not _valid_base_url(settings.public_base_url):
        raise HTTPException(status_code=503,detail="Missing credentials")
    with SessionLocal() as db:
        session = session_for(db, request.cookies.get(SESSION_COOKIE))
        if not session:
            raise HTTPException(status_code=401, detail="Sign in to continue.")
        session_id = str(session.id)

    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")

    attempt = {
        "session_id":session_id,
        "nonce":nonce,
        "verifier":verifier
    }

    attempt_string = json.dumps(attempt)
    redis = Redis.from_url(settings.redis_url,socket_connect_timeout=1,socket_timeout=1)
    try:
        redis.set(f"auth0-link:{state}",attempt_string,ex=600)
    except RedisError:
        raise HTTPException(status_code=503,detail="Redis could not be reached.")
    finally:
        redis.close()

    callback_url = settings.public_base_url.rstrip("/") + "/api/auth/auth0/callback"
    query = urlencode({
        "client_id": settings.auth0_link_client_id,
        "redirect_uri": callback_url,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "connection": "google-oauth2",
    })
    return RedirectResponse(f"https://{settings.auth0_domain}/authorize?{query}", status_code=303)


@router.post("/auth0/start")
def auth0_link_start_route(request: Request):
    try:
        return auth0_link_start(request)
    except HTTPException:
        return RedirectResponse("/?enter=1&mcp=error", status_code=303)


def auth0_link_callback(request: Request, code: str = "", state: str = ""):
    settings = get_settings()
    if not settings.auth0_domain or not settings.auth0_link_client_id or not settings.auth0_link_client_secret or not _valid_base_url(settings.public_base_url):
        raise HTTPException(status_code=503, detail="Account linking is not configured.")
    if not code or not state:
        logger.warning("auth0_link_callback_missing_parameters")
        raise HTTPException(status_code=400,detail="Account linking could not be verified.")
    with SessionLocal() as db:
            session = session_for(db, request.cookies.get(SESSION_COOKIE))
            if not session:
                raise HTTPException(status_code=401, detail="Sign in to continue.")
            session_id = str(session.id)

    redis = Redis.from_url(settings.redis_url,socket_connect_timeout=1,socket_timeout=1)
    raw_attempt = ""
    try:
        raw_attempt = redis.getdel(f"auth0-link:{state}") #reads and deletes as one operation
    except RedisError:
        raise HTTPException(status_code=503,detail="Redis could not be reached.")
    finally:
        redis.close()

    if not raw_attempt:
        raise HTTPException(status_code=400,detail="Attempt might have expired, already used or never existed.")

    try:
        attempt_data = json.loads(raw_attempt)
    except (json.JSONDecodeError,TypeError,UnicodeDecodeError):
        raise HTTPException(status_code=400,detail="Payload is malformed")

    if not isinstance(attempt_data, dict):
        raise HTTPException(status_code=400, detail="Invalid linking attempt")

    saved_session_id = attempt_data.get("session_id")
    nonce = attempt_data.get("nonce")
    verifier = attempt_data.get("verifier")

    if not all(isinstance(value, str) and value for value in (
        saved_session_id, nonce, verifier
    )):
        raise HTTPException(status_code=400, detail="Invalid linking attempt")

    if saved_session_id != session_id:
        raise HTTPException(status_code=400, detail="Invalid linking attempt")

    callback_url = settings.public_base_url.rstrip("/") + "/api/auth/auth0/callback"
    stage = "token_exchange"
    try:
        token_response = requests.post(f"https://{settings.auth0_domain}/oauth/token", data={
            "grant_type": "authorization_code",
            "client_id": settings.auth0_link_client_id,
            "client_secret": settings.auth0_link_client_secret,
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": callback_url,
        }, timeout=15, allow_redirects=False)
        token_response.raise_for_status()
        if not 200 <= token_response.status_code < 300:
            raise ValueError("Unexpected token endpoint response")
        token_data = token_response.json()
        link_id_token = token_data.get("id_token") if isinstance(token_data, dict) else None
        if not isinstance(link_id_token, str) or not link_id_token:
            raise ValueError("Missing ID token")
        stage = "token_verification"
        signing_key = _auth0_signing_keys(settings.auth0_domain).get_signing_key_from_jwt(link_id_token)
        claims = jwt.decode(
            link_id_token, signing_key.key, algorithms=["RS256"],
            audience=settings.auth0_link_client_id, issuer=f"https://{settings.auth0_domain}/",
            options={"require": ["exp", "iat", "iss", "aud", "sub", "nonce"]},
        )
        token_nonce, subject = claims.get("nonce"), claims.get("sub")
        if not isinstance(token_nonce, str) or not secrets.compare_digest(token_nonce.encode(), nonce.encode()):
            raise ValueError("Invalid nonce")
        if not isinstance(subject, str) or not subject:
            raise ValueError("Invalid subject")
        if (isinstance(claims["aud"], list) and len(claims["aud"]) > 1 or "azp" in claims) and claims.get("azp") != settings.auth0_link_client_id:
            raise ValueError("Invalid authorized party")
    except (requests.RequestException, jwt.PyJWTError, jwt.PyJWKClientError, ValueError, TypeError) as error:
        logger.warning("auth0_link_verification_failed stage=%s error_type=%s", stage, type(error).__name__)
        raise HTTPException(status_code=400, detail="Account linking could not be verified.") from None

    #Auth0 token has been verified
    email = claims.get("email")
    if (
        not isinstance(email, str)
        or not email.strip()
        or claims.get("email_verified") is not True
    ):
        raise HTTPException(status_code=400, detail="Invalid linking attempt")

    email = email.strip().lower()

    with SessionLocal() as db:
        cookie = request.cookies.get(SESSION_COOKIE)
        if not cookie:
            raise HTTPException(status_code=401, detail="Sign in to continue.")

        try:
            cookie_digest = _digest(cookie)
        except (UnicodeEncodeError, ValueError):
            raise HTTPException(status_code=401,detail="Invalid session cookie.")

        session = db.scalar(select(UserSession).where(UserSession.token_digest == cookie_digest, UserSession.revoked_at.is_(None), UserSession.expires_at > datetime.now(timezone.utc)).with_for_update())

        if not session or str(session.id) != session_id:
            raise HTTPException(status_code=401,detail="Not authorized.")

        existing_user = db.scalar(select(OAuthIdentity).where(OAuthIdentity.provider=="auth0",OAuthIdentity.subject == claims["sub"]))

        if existing_user is None:
            identity = OAuthIdentity(
                user_id=session.user_id,
                provider="auth0",
                subject=claims["sub"],
                email=email,
            )
            db.add(identity)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                raise HTTPException(status_code=409, detail="Could not link this identity. Please try again.") from None
        elif existing_user.user_id != session.user_id:
            raise HTTPException(status_code=409,detail="Invalid user")

        return RedirectResponse(settings.public_base_url.rstrip("/") + "/?enter=1", status_code=303)


@router.get("/auth0/callback")
def auth0_link_callback_route(request: Request, code: str = "", state: str = ""):
    try:
        return auth0_link_callback(request, code=code, state=state)
    except HTTPException:
        return RedirectResponse("/?enter=1&mcp=error", status_code=303)


def session_for(db, token: str | None):
    if not token:
        return None
    try:
        digest = _digest(token)
    except (UnicodeEncodeError, ValueError):
        return None
    return db.scalar(select(UserSession).where(UserSession.token_digest == digest, UserSession.revoked_at.is_(None), UserSession.expires_at > datetime.now(timezone.utc)))


@router.get("/me")
def me(request: Request):
    with SessionLocal() as db:
        session = session_for(db, request.cookies.get(SESSION_COOKIE))
        if not session:
            raise HTTPException(status_code=401, detail="Sign in to continue.")
        user = db.get(User, session.user_id)
        identity = db.scalar(select(OAuthIdentity).where(OAuthIdentity.user_id == user.id, OAuthIdentity.provider == "google"))
        mcp_identity = db.scalar(select(OAuthIdentity.id).where(OAuthIdentity.user_id == user.id, OAuthIdentity.provider == "auth0"))
        return {"id": str(user.id), "name": user.name, "email": identity.email if identity else None, "mcp_linked": mcp_identity is not None}


@router.post("/logout")
def logout(request: Request):
    with SessionLocal() as db:
        session = session_for(db, request.cookies.get(SESSION_COOKIE))
        if session:
            session.revoked_at = datetime.now(timezone.utc)
            db.commit()
    response = JSONResponse({"ok": True})
    response.delete_cookie(SESSION_COOKIE, path="/", secure=_secure(), httponly=True, samesite="lax")
    return response


def workspace_for_resource(db, kind: str, resource_id: uuid.UUID):
    models = {"workspaces": Workspace, "documents": Document, "questionnaires": Questionnaire, "questions": Question, "answer-versions": AnswerVersion, "citations": Citation, "agent-runs": AgentRun}
    model = models.get(kind)
    if model is None:
        return None
    obj = db.get(model, resource_id)
    if obj is None:
        return None
    if kind == "workspaces": return obj.id
    if kind in {"documents", "questionnaires"}: return obj.workspace_id
    if kind == "questions": return obj.questionnaire.workspace_id
    if kind == "answer-versions": return obj.question.questionnaire.workspace_id
    if kind == "citations": return obj.answer_version.question.questionnaire.workspace_id
    return obj.question.questionnaire.workspace_id


def has_membership(db, user_id, workspace_id):
    return bool(db.scalar(select(WorkspaceMembership.id).where(WorkspaceMembership.user_id == user_id, WorkspaceMembership.workspace_id == workspace_id)))


class WorkspaceAccessRevoked(Exception):
    pass


def require_workspace_access(db, user_id, workspace_id, *, lock=False):
    if user_id is None:
        raise WorkspaceAccessRevoked("Job has no authenticated requester; please retry.")
    statement = select(WorkspaceMembership.id).where(WorkspaceMembership.user_id == user_id, WorkspaceMembership.workspace_id == workspace_id)
    if lock:
        statement = statement.with_for_update()
    if not db.scalar(statement):
        raise WorkspaceAccessRevoked("Requester no longer has workspace access.")


def stream_authorized(request, db, workspace_id):
    session = session_for(db, request.cookies.get(SESSION_COOKIE))
    return bool(session and session.user_id == request.state.user_id and has_membership(db, session.user_id, workspace_id))
