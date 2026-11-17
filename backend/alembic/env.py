"""Alembic environment for the application SQLAlchemy metadata."""

from logging.config import fileConfig
from pathlib import Path

from sqlalchemy import engine_from_config, pool

import app.models  # noqa: F401
from alembic import context
from app.core.config import Settings
from app.core.database import Base, normalize_database_url

config = context.config
# Alembic commands must use the process environment without loading project secrets.
database_url = Settings(_env_file=None).database_url
if database_url is None:
    raise RuntimeError("DATABASE_URL must be set before running Alembic.")
url = normalize_database_url(database_url)
database_url = url.render_as_string(hide_password=False)
if url.get_backend_name() == "sqlite" and url.database not in (
    None,
    "",
    ":memory:",
):
    Path(url.database).parent.mkdir(parents=True, exist_ok=True)
config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Run migrations without creating an Engine."""
    context.configure(
        url=database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations with a database connection."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
