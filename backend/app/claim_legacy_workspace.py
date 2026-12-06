"""Explicitly assign an unclaimed legacy workspace after its owner signs in.

Usage: python -m app.claim_legacy_workspace WORKSPACE_UUID GOOGLE_EMAIL
"""
import argparse
import uuid

from sqlalchemy import select
from app.database import SessionLocal
from app.models import OAuthIdentity, Workspace, WorkspaceMembership


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace_id", type=uuid.UUID)
    parser.add_argument("google_email")
    args = parser.parse_args()
    with SessionLocal() as db:
        workspace = db.get(Workspace, args.workspace_id)
        if workspace is None:
            parser.error("Workspace not found")
        if db.scalar(select(WorkspaceMembership.id).where(WorkspaceMembership.workspace_id == workspace.id)):
            parser.error("Workspace already has a member; refusing to assign it")
        identities = list(db.scalars(select(OAuthIdentity).where(OAuthIdentity.provider == "google", OAuthIdentity.email == args.google_email.strip().lower())))
        if len(identities) != 1:
            parser.error("Expected exactly one matching Google account; sign in first")
        db.add(WorkspaceMembership(workspace_id=workspace.id, user_id=identities[0].user_id, role="owner"))
        db.commit()
        print(f"Assigned workspace {workspace.id} to {args.google_email}.")


if __name__ == "__main__":
    main()
