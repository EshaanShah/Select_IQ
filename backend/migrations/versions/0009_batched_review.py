"""B-01: record batched Groq review, partial interpretations, and per-attempt call counts."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0009_batched_review"
down_revision: str | None = "0008_satisfaction_feedback"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # SQLite cannot alter a CHECK constraint in place, so batch mode rebuilds the table.
    with op.batch_alter_table("brief_interpretations", recreate="always") as batch:
        batch.drop_constraint("ck_brief_interpretations_status", type_="check")
        batch.create_check_constraint(
            "ck_brief_interpretations_status", "status IN ('completed', 'partial', 'failed')"
        )
        batch.add_column(sa.Column("provider_calls", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("review_batches", sa.JSON(), nullable=True))
    op.execute(
        "UPDATE brief_interpretations SET provider_calls = "
        "CASE WHEN provider_called THEN 1 ELSE 0 END"
    )


def downgrade() -> None:
    op.execute("DELETE FROM brief_interpretations WHERE status = 'partial'")
    with op.batch_alter_table("brief_interpretations", recreate="always") as batch:
        batch.drop_column("review_batches")
        batch.drop_column("provider_calls")
        batch.drop_constraint("ck_brief_interpretations_status", type_="check")
        batch.create_check_constraint(
            "ck_brief_interpretations_status", "status IN ('completed', 'failed')"
        )
