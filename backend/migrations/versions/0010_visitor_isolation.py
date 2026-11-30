"""B-13: record which anonymous visitor (browser) owns each project.

Existing projects are left unowned: they stay reachable by ID but no visitor lists them.
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0010_visitor_isolation"
down_revision: str | None = "0009_batched_review"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("owner_hash", sa.String(length=64), nullable=True))
    op.create_index("ix_projects_owner_hash", "projects", ["owner_hash"])


def downgrade() -> None:
    op.drop_index("ix_projects_owner_hash", table_name="projects")
    with op.batch_alter_table("projects") as batch:
        batch.drop_column("owner_hash")
