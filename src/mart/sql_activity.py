"""Collect selected DuckDB statement templates for the current page operation."""

from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class SqlStatement:
    purpose: str
    sql: str
    subject: str = ''


_active = ContextVar('mart_sql_activity', default=None)


def capture_sql(operation, statements):
    token = _active.set(statements)
    try:
        return operation()
    finally:
        _active.reset(token)


def execute_visible(db, purpose, sql, args=None, *, subject=''):
    statements = _active.get()
    if statements is not None:
        # Retain the template once, regardless of how many rows/scopes use it.
        statements.setdefault(SqlStatement(purpose, sql, subject), None)
    return db.execute(sql) if args is None else db.execute(sql, args)
