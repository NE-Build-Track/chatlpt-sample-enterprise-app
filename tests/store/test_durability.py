"""Migrations and the declared schema agree, and the generated docs are current."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from sqlalchemy import inspect

from chatlpt.docs_gen import generate
from chatlpt.errors import AppError
from chatlpt.store import SqlStore, current_revision, head_revision
from chatlpt.store.migrate import MIGRATIONS_DIR
from chatlpt.store.schema import VERSION_TABLE, metadata


async def test_migrated_database_matches_the_declared_schema(tmp_path: Path) -> None:
    store = await SqlStore.connect(f"sqlite+aiosqlite:///{tmp_path}/d.db")
    try:
        assert await current_revision(store.engine) == head_revision()
        async with store.engine.connect() as conn:
            tables = await conn.run_sync(
                lambda sync: {
                    t: {c["name"] for c in inspect(sync).get_columns(t)}
                    for t in inspect(sync).get_table_names()
                }
            )
    finally:
        await store.close()
    for table in metadata.sorted_tables:
        assert table.name in tables, (
            f"migration missing table {table.name}: add a migration in store/migrations/versions"
        )
        declared = {c.name for c in table.columns}
        assert declared == tables[table.name], (
            f"{table.name}: schema.py has {sorted(declared)} but the migrations create {sorted(tables[table.name])}. "
            "Add a migration and run `uv run chatlpt gen-docs`."
        )


def test_the_first_migration_is_0100_and_every_script_is_from_it_on() -> None:
    scripts = sorted(path.name for path in (MIGRATIONS_DIR / "versions").glob("[0-9]*.py"))
    assert scripts[0] == "0100_initial_schema.py", (
        f"{scripts[0]}: a database starts at 0100 (D47). Add a schema change on top of the last script"
    )


@pytest.mark.parametrize("revision", ["0001", "0004", "9999"])
async def test_a_database_another_release_made_is_refused_and_left_as_it_is(
    tmp_path: Path, revision: str
) -> None:
    file = tmp_path / "other.db"
    with closing(sqlite3.connect(file)) as conn, conn:
        conn.execute("CREATE TABLE users (id TEXT)")
        conn.execute("INSERT INTO users VALUES ('kept')")
        conn.execute(f"CREATE TABLE {VERSION_TABLE} (version_num VARCHAR(32) NOT NULL)")
        conn.execute(f"INSERT INTO {VERSION_TABLE} VALUES (?)", (revision,))  # noqa: S608 - constant
    before = file.read_bytes()
    with pytest.raises(AppError, match=f"at schema revision {revision}.*empty database"):
        await SqlStore.connect(f"sqlite+aiosqlite:///{file}")
    with closing(sqlite3.connect(file)) as conn:
        assert conn.execute("SELECT id FROM users").fetchall() == [("kept",)]
        assert conn.execute(f"SELECT version_num FROM {VERSION_TABLE}").fetchall() == [(revision,)]  # noqa: S608
        tables = {name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert tables == {"users", VERSION_TABLE}
    assert len(before) == file.stat().st_size


def test_generated_docs_are_current() -> None:
    out = Path(__file__).resolve().parents[2] / "docs" / "generated"
    stale = generate(out, check=True)
    assert stale == [], f"docs/generated is stale ({stale}): run `uv run chatlpt gen-docs`"
