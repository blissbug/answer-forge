from mcp.server.auth.provider import AccessToken, TokenVerifier

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import OAuthIdentity
import jwt
import asyncio

from app.database import SessionLocal


def find_user_id(db: Session,provider: str, subject:str) -> uuid.UUID | None:
    identity = db.scalar(select(OAuthIdentity).where(OAuthIdentity.provider == provider, OAuthIdentity.subject == subject))
    if identity and identity.user_id:
       return identity.user_id
    return None

def get_user_uuid(subject:str) -> uuid.UUID | None:
   with SessionLocal() as db:
      user_id = find_user_id(db,"auth0",subject)
      return user_id

class AnswerForgeTokenVerifier(TokenVerifier):
  def __init__(self, domain:str, audience: str):
     self.issuer = f"https://{domain}/"
     self.audience = audience
     self.client = jwt.PyJWKClient(f"https://{domain}/.well-known/jwks.json")

  async def verify_token(self,token:str) -> AccessToken | None:
    try:
      public_key = await asyncio.to_thread(self.client.get_signing_key_from_jwt,token)
      claims = jwt.decode(token,public_key.key,["RS256"],audience=self.audience,issuer=self.issuer,options={"require":["exp","iss","aud","sub"]})
      user_id = await asyncio.to_thread(get_user_uuid,claims["sub"])
      if not user_id:
         return None

      client_id = claims.get("azp") or claims.get("client_id")
      if not isinstance(client_id, str) or not client_id:
          return None

      scope = claims.get("scope", "")
      if not isinstance(scope, str):
          return None
      return AccessToken(
         token=token,
         client_id=client_id,
         scopes=scope.split(),
         expires_at=claims["exp"],
         resource=self.audience,
         subject=str(user_id)
      )
    except (jwt.PyJWTError,jwt.PyJWKClientError):
      return None
