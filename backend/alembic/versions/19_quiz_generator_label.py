"""Persist the hosted provider and model that generated each quiz."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import context, op

revision: str = "19_quiz_generator_label"
down_revision: str | Sequence[str] | None = "18_active_syllabus_topics"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if context.is_offline_mode() or "generator" not in {
        column["name"] for column in sa.inspect(op.get_bind()).get_columns("quizzes")
    }:
        op.add_column("quizzes", sa.Column("generator", sa.String(128), nullable=True))


def downgrade() -> None:
    if context.is_offline_mode() or "generator" in {
        column["name"] for column in sa.inspect(op.get_bind()).get_columns("quizzes")
    }:
        op.drop_column("quizzes", "generator")
