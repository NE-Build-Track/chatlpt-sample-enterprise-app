"""Alembic migrations shipped inside the package, run on the app's own connection (``chatlpt migrate``).

The first is ``0100``, the whole schema, and a database starts there, empty (D47). One whose revision this
package does not know is refused as it is: it is neither upgraded nor changed. There is no downgrade.
"""

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

from chatlpt.errors import AppError
from chatlpt.store.schema import VERSION_TABLE

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


def alembic_config(connection: Connection | None = None) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.attributes["connection"] = connection
    return config


def head_revision() -> str:
    head = ScriptDirectory.from_config(alembic_config()).get_current_head()
    if head is None:
        raise RuntimeError(f"no migrations found in {MIGRATIONS_DIR}")
    return head


async def upgrade(engine: AsyncEngine, revision: str = "head") -> None:
    """Migrate the database. ``AppError``, with nothing changed, for one another release made."""
    async with engine.begin() as conn:
        await conn.run_sync(_upgrade, revision)


async def current_revision(engine: AsyncEngine) -> str | None:
    async with engine.connect() as conn:
        return await conn.run_sync(_current)


def _upgrade(connection: Connection, revision: str) -> None:
    found = _current(connection)
    if found is not None and not _known(found):
        raise AppError(
            f"the ChatLPT database is at schema revision {found}, which this release (at {head_revision()}) "
            "does not know: another release made it. It was not changed, and this release cannot upgrade it. "
            "Point CHATLPT_DATABASE_URL at an empty database, or run the release that made this one"
        )
    command.upgrade(alembic_config(connection), revision)


def _known(revision: str) -> bool:
    try:
        return ScriptDirectory.from_config(alembic_config()).get_revision(revision) is not None
    except CommandError:
        return False


def _current(connection: Connection) -> str | None:
    return MigrationContext.configure(
        connection, opts={"version_table": VERSION_TABLE}
    ).get_current_revision()
