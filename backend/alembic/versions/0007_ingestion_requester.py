"""Record who requested document ingestion."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0007_ingestion_requester"
down_revision = "0006_google_identity"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("ingestion_runs", sa.Column("requested_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True))


def downgrade():
    op.drop_column("ingestion_runs", "requested_by_id")
