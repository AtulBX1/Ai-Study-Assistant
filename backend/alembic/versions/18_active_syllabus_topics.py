"""Add an active syllabus preference and syllabus-linked flashcards."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import context, op

revision: str = "18_active_syllabus_topics"
down_revision: str | Sequence[str] | None = "17_schema_drift_repair"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns(table: str) -> set[str]:
    return {item["name"] for item in sa.inspect(op.get_bind()).get_columns(table)}


def _foreign_keys(table: str) -> set[str]:
    return {
        item.get("name") for item in sa.inspect(op.get_bind()).get_foreign_keys(table)
    }


def _indexes(table: str) -> set[str]:
    return {item["name"] for item in sa.inspect(op.get_bind()).get_indexes(table)}


def upgrade() -> None:
    if context.is_offline_mode():
        op.add_column("users", sa.Column("active_syllabus_id", sa.Integer()))
        op.create_foreign_key(
            "fk_users_active_syllabus_id_syllabi",
            "users",
            "syllabi",
            ["active_syllabus_id"],
            ["id"],
            ondelete="SET NULL",
        )
        op.create_index("ix_users_active_syllabus_id", "users", ["active_syllabus_id"])
        op.add_column("flashcards", sa.Column("syllabus_topic_id", sa.Integer()))
        op.create_foreign_key(
            "fk_flashcards_syllabus_topic_id_syllabus_topics",
            "flashcards",
            "syllabus_topics",
            ["syllabus_topic_id"],
            ["id"],
            ondelete="SET NULL",
        )
        op.create_index(
            "ix_flashcards_syllabus_topic_id",
            "flashcards",
            ["syllabus_topic_id"],
        )
        return
    if "active_syllabus_id" not in _columns("users"):
        with op.batch_alter_table("users") as batch:
            batch.add_column(sa.Column("active_syllabus_id", sa.Integer()))
            batch.create_foreign_key(
                "fk_users_active_syllabus_id_syllabi",
                "syllabi",
                ["active_syllabus_id"],
                ["id"],
                ondelete="SET NULL",
            )
    if "ix_users_active_syllabus_id" not in _indexes("users"):
        op.create_index("ix_users_active_syllabus_id", "users", ["active_syllabus_id"])
    if "syllabus_topic_id" not in _columns("flashcards"):
        with op.batch_alter_table("flashcards") as batch:
            batch.add_column(sa.Column("syllabus_topic_id", sa.Integer()))
            batch.create_foreign_key(
                "fk_flashcards_syllabus_topic_id_syllabus_topics",
                "syllabus_topics",
                ["syllabus_topic_id"],
                ["id"],
                ondelete="SET NULL",
            )
    if "ix_flashcards_syllabus_topic_id" not in _indexes("flashcards"):
        op.create_index(
            "ix_flashcards_syllabus_topic_id",
            "flashcards",
            ["syllabus_topic_id"],
        )


def downgrade() -> None:
    if "ix_flashcards_syllabus_topic_id" in _indexes("flashcards"):
        op.drop_index("ix_flashcards_syllabus_topic_id", table_name="flashcards")
    if "syllabus_topic_id" in _columns("flashcards"):
        with op.batch_alter_table("flashcards") as batch:
            if "fk_flashcards_syllabus_topic_id_syllabus_topics" in _foreign_keys(
                "flashcards"
            ):
                batch.drop_constraint(
                    "fk_flashcards_syllabus_topic_id_syllabus_topics",
                    type_="foreignkey",
                )
            batch.drop_column("syllabus_topic_id")
    if "ix_users_active_syllabus_id" in _indexes("users"):
        op.drop_index("ix_users_active_syllabus_id", table_name="users")
    if "active_syllabus_id" in _columns("users"):
        with op.batch_alter_table("users") as batch:
            if "fk_users_active_syllabus_id_syllabi" in _foreign_keys("users"):
                batch.drop_constraint(
                    "fk_users_active_syllabus_id_syllabi", type_="foreignkey"
                )
            batch.drop_column("active_syllabus_id")
