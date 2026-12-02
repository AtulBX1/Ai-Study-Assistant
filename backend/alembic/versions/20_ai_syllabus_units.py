"""Store AI-parsed syllabus uploads and their ordered units."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import context, op

revision: str = "20_ai_syllabus_units"
down_revision: str | Sequence[str] | None = "19_quiz_generator_label"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if context.is_offline_mode():
        _create_tables()
        return

    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if "syllabus" not in tables:
        _create_syllabus()
        tables.add("syllabus")
    if "syllabus_unit" not in tables:
        _create_syllabus_unit()
        tables.add("syllabus_unit")

    inspector = sa.inspect(op.get_bind())
    if "ix_syllabus_user_id" not in {
        index["name"] for index in inspector.get_indexes("syllabus")
    }:
        op.create_index("ix_syllabus_user_id", "syllabus", ["user_id"])
    if "ix_syllabus_unit_syllabus_id" not in {
        index["name"] for index in inspector.get_indexes("syllabus_unit")
    }:
        op.create_index(
            "ix_syllabus_unit_syllabus_id", "syllabus_unit", ["syllabus_id"]
        )


def _create_tables() -> None:
    _create_syllabus()
    op.create_index("ix_syllabus_user_id", "syllabus", ["user_id"])
    _create_syllabus_unit()
    op.create_index("ix_syllabus_unit_syllabus_id", "syllabus_unit", ["syllabus_id"])


def _create_syllabus() -> None:
    op.create_table(
        "syllabus",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_title", sa.String(length=255), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("generator", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    )


def _create_syllabus_unit() -> None:
    op.create_table(
        "syllabus_unit",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("syllabus_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("number", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("topics", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["syllabus_id"], ["syllabus.id"], ondelete="CASCADE"),
    )


def downgrade() -> None:
    if context.is_offline_mode():
        op.drop_index("ix_syllabus_unit_syllabus_id", table_name="syllabus_unit")
        op.drop_table("syllabus_unit")
        op.drop_index("ix_syllabus_user_id", table_name="syllabus")
        op.drop_table("syllabus")
        return
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if "syllabus_unit" in tables:
        indexes = {index["name"] for index in inspector.get_indexes("syllabus_unit")}
        if "ix_syllabus_unit_syllabus_id" in indexes:
            op.drop_index("ix_syllabus_unit_syllabus_id", table_name="syllabus_unit")
        op.drop_table("syllabus_unit")
    if "syllabus" in tables:
        indexes = {index["name"] for index in inspector.get_indexes("syllabus")}
        if "ix_syllabus_user_id" in indexes:
            op.drop_index("ix_syllabus_user_id", table_name="syllabus")
        op.drop_table("syllabus")
