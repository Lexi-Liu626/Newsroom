from __future__ import annotations

from sqlalchemy import inspect
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.db.base import Base

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def _upgrade_task_owner(connection: Connection) -> None:
    # create_all does not add columns to an existing tasks table.
    if "user_id" not in {item["name"] for item in inspect(connection).get_columns("tasks")}:
        if connection.dialect.name == "mysql":
            connection.exec_driver_sql(
                "ALTER TABLE tasks ADD COLUMN user_id INTEGER NULL, "
                "ADD FOREIGN KEY (user_id) REFERENCES users(id)"
            )
        else:
            connection.exec_driver_sql(
                "ALTER TABLE tasks ADD COLUMN user_id INTEGER REFERENCES users(id)"
            )
        connection.exec_driver_sql("CREATE INDEX ix_tasks_user_id ON tasks (user_id)")


async def init_db(
    database_url: str, *, echo: bool = False
) -> async_sessionmaker[AsyncSession]:
    from app import models  # noqa: F401 - register tables before create_all

    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()

    _engine = create_async_engine(database_url, echo=echo, hide_parameters=True, pool_pre_ping=True)
    async with _engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await connection.run_sync(_upgrade_task_owner)
    _session_factory = async_sessionmaker(_engine, expire_on_commit=False)
    from app.db.task_store import SqlTaskStore

    await SqlTaskStore(_session_factory).backfill_article_versions()
    return _session_factory


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    if _session_factory is None:
        raise RuntimeError("database is not initialized")
    return _session_factory


async def dispose_db() -> None:
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None
