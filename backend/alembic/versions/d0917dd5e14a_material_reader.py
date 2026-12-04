"""Keep source files for the material reader and authenticate reader access."""

import sqlalchemy as sa
from alembic import op

revision = "d0917dd5e14a"
down_revision = "abc82ed41736"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("page_count", sa.Integer()))
    op.add_column("documents", sa.Column("original_data", sa.LargeBinary()))
    op.add_column("documents", sa.Column("preview_pdf", sa.LargeBinary()))
    op.create_table(
        "auth_sessions",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_auth_sessions_user_id", "auth_sessions", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_auth_sessions_user_id", table_name="auth_sessions")
    op.drop_table("auth_sessions")
    op.drop_column("documents", "preview_pdf")
    op.drop_column("documents", "original_data")
    op.drop_column("documents", "page_count")
