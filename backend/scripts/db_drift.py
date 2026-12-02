from sqlalchemy import create_engine, inspect

import app.models  # noqa: F401
from app.core.config import get_settings
from app.core.database import Base

insp = inspect(create_engine(get_settings().database_url))
for t in Base.metadata.sorted_tables:
    if not insp.has_table(t.name):
        print("MISSING TABLE", t.name)
        continue
    have = {c["name"] for c in insp.get_columns(t.name)}
    for c in t.columns:
        if c.name not in have:
            print(
                "MISSING COLUMN",
                t.name,
                c.name,
                c.type,
                "nullable" if c.nullable else "NOT NULL",
            )
print("check done")
