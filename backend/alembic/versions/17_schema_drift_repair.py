"""Repair schema objects missing from the model metadata history."""

from collections.abc import Sequence

import sqlalchemy as sa

import app.models  # noqa: F401
from alembic import context, op
from app.core.database import Base

revision: str = "17_schema_drift_repair"
down_revision: str | Sequence[str] | None = "16_web_sources"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _indexes(inspector: sa.Inspector, table_name: str) -> set[str]:
    names = {item["name"] for item in inspector.get_indexes(table_name)}
    if inspector.dialect.name == "sqlite":
        names.update(
            row[0]
            for row in op.get_bind().exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            )
        )
    return names


def _default_for(column: sa.Column):
    if isinstance(column.type, sa.Boolean):
        return sa.false()
    if isinstance(column.type, (sa.Integer, sa.Float)):
        return "0"
    if isinstance(column.type, sa.JSON):
        return (
            "{}" if column.default is not None and column.default.arg is dict else "[]"
        )
    if isinstance(column.type, sa.DateTime):
        return sa.text("CURRENT_TIMESTAMP")
    if isinstance(column.type, sa.Date):
        return sa.text("CURRENT_DATE")
    return ""


def upgrade() -> None:
    if context.is_offline_mode():
        return
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    # Existing migration history creates all current model tables. Keep this
    # guard so a partially applied or older database can recover safely.
    for table in Base.metadata.sorted_tables:
        if table.name not in tables:
            table.create(bind=bind, checkfirst=True)
            tables.add(table.name)
            inspector = sa.inspect(bind)

    for table in Base.metadata.sorted_tables:
        if table.name not in tables:
            continue
        existing_columns = {
            column["name"] for column in inspector.get_columns(table.name)
        }
        missing_columns = [
            column for column in table.columns if column.name not in existing_columns
        ]
        for column in missing_columns:
            server_default = column.server_default
            if column.name == "local_models_only":
                server_default = sa.false()
            if not column.nullable and server_default is None:
                server_default = _default_for(column)
            with op.batch_alter_table(table.name) as batch_op:
                batch_op.add_column(
                    sa.Column(
                        column.name,
                        column.type,
                        nullable=column.nullable,
                        server_default=server_default,
                    )
                )
            inspector = sa.inspect(bind)

        existing_indexes = _indexes(inspector, table.name)
        for index in table.indexes:
            if index.name not in existing_indexes:
                index.create(bind=bind, checkfirst=True)
                existing_indexes.add(index.name)


def downgrade() -> None:
    """Keep repaired schema objects in place when downgrading."""
