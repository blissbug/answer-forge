"""Google sign-in, opaque sessions, and workspace access checks."""
import base64
import hashlib
import secrets
import uuid
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit

import requests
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
current_user_id: ContextVar[uuid.UUID | None] = ContextVar("current_user_id", default=None)
SESSION_COOKIE = "answerforge_session"
FLOW_PATH = "/api/auth/google"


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
    return {"google_configured": bool(settings.google_client_id and settings.google_client_secret and _valid_base_url(settings.public_base_url))}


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
        return {"id": str(user.id), "name": user.name, "email": identity.email if identity else None}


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
