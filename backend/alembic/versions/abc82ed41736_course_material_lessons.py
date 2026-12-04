"""Scope study material to subjects and track its use in lessons."""

from alembic import op
import sqlalchemy as sa


revision = "abc82ed41736"
down_revision = "e42559a466ca"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("subject", sa.String(120)))
    op.add_column("documents", sa.Column("content_hash", sa.String(64)))
    op.create_unique_constraint("uq_document_upload", "documents", ["user_id", "subject", "content_hash"])
    op.add_column("document_chunks", sa.Column("location", sa.Integer()))
    op.create_table(
        "concept_materials",
        sa.Column("concept_id", sa.Integer(), sa.ForeignKey("concepts.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("chunk_id", sa.Integer(), sa.ForeignKey("document_chunks.id", ondelete="CASCADE"), primary_key=True),
    )
    op.create_index("ix_concept_materials_chunk_id", "concept_materials", ["chunk_id"])
    op.add_column("lesson_blocks", sa.Column("generation_id", sa.String(32)))
    op.add_column("lesson_blocks", sa.Column("source_chunk_ids", sa.ARRAY(sa.Integer())))


def downgrade() -> None:
    op.drop_column("lesson_blocks", "source_chunk_ids")
    op.drop_column("lesson_blocks", "generation_id")
    op.drop_index("ix_concept_materials_chunk_id", table_name="concept_materials")
    op.drop_table("concept_materials")
    op.drop_column("document_chunks", "location")
    op.drop_constraint("uq_document_upload", "documents", type_="unique")
    op.drop_column("documents", "content_hash")
    op.drop_column("documents", "subject")
