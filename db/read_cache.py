"""Share read results within one render, never across users or Streamlit reruns."""

from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from functools import wraps
from threading import Lock
from weakref import WeakKeyDictionary, WeakSet

from sqlalchemy import event, inspect
from sqlalchemy.engine import Connection, Engine

_current = ContextVar("render_reads", default=None)
_installed = WeakSet()
_install_lock = Lock()
_committed_generations = WeakKeyDictionary()


class _ConnectionReader:
    """Let existing readers borrow a connection without closing its transaction."""

    def __init__(self, connection):
        self.connection = connection

    def connect(self):
        return nullcontext(self.connection)


@contextmanager
def shared_read_connection(source):
    """Group consecutive source reads, ending before UI widgets or writes run.

    The caller owns the lifetime. This does not retain a connection across
    renders, threads or workspaces, and preserves caller-owned adapters.
    """
    with source.connect() as connection:
        yield _ConnectionReader(connection)


def _key(value):
    if isinstance(value, Connection):
        return value.engine
    if isinstance(value, dict):
        return frozenset((key, _key(item)) for key, item in value.items())
    if isinstance(value, (set, frozenset)):
        return frozenset(_key(item) for item in value)
    if isinstance(value, (list, tuple)):
        return tuple(_key(item) for item in value)
    return value


class _ReadCache:
    def __init__(self):
        self.values = {}
        self.written = set()


def _before_execute(connection, cursor, statement, parameters, context, executemany):
    cache = _current.get()
    if cache is None:
        return
    # Invalidate before a write so services also see their uncommitted changes.
    # Unknown statements invalidate conservatively, including data-changing CTEs.
    sql = " ".join(statement.upper().split())
    control = sql.startswith(("SAVEPOINT ", "RELEASE SAVEPOINT ")) or sql in (
        "BEGIN",
        "SET TRANSACTION READ ONLY",
        "PRAGMA QUERY_ONLY=ON",
        "PRAGMA QUERY_ONLY",
    )
    if not control and not sql.startswith(("SELECT ", "SHOW ", "PRAGMA MAIN.", "PRAGMA TEMP.")):
        cache.values.clear()
        cache.written.add(connection)


def _finish(connection):
    cache = _current.get()
    if cache is not None and connection in cache.written:
        cache.values.clear()
        cache.written.discard(connection)


def install_read_invalidation(engine):
    """Install context-aware listeners once, before publishing a shared engine.

    Listeners have no render/user state. They remain installed to avoid mutating
    SQLAlchemy's listener collections while other threads execute statements.
    Disposable/test engines can also be registered on first scoped read.
    """
    with _install_lock:
        if engine in _installed:
            return
        event.listen(engine, "before_cursor_execute", _before_execute)
        event.listen(engine, "commit", _finish)
        event.listen(engine, "rollback", _finish)
        _installed.add(engine)


def refresh_committed_reads(source):
    """Make a completed application write visible to other scopes on this engine."""
    engine = _key(source)
    if isinstance(engine, Engine):
        with _install_lock:
            _committed_generations[engine] = _committed_generations.get(engine, 0) + 1


@contextmanager
def read_scope(*, fresh=False):
    """Keep one render's reads together and discard them on every exit path.

    Nested services reuse the active scope. Outside a scope, readers always
    query the database. Successful or attempted writes invalidate scoped reads.
    """
    if _current.get() is not None and not fresh:
        yield
        return
    cache = _ReadCache()
    token = _current.set(cache)
    try:
        yield
    finally:
        cache.values.clear()
        cache.written.clear()
        _current.reset(token)


def read_cached(function):
    """Memoize a read service whose first argument is an engine or connection.

    Callers treat returned domain objects/collections as read-only. Cached
    values are local to the current read_scope, with no TTL or global state.
    """

    @wraps(function)
    def wrapped(source, *args, **kwargs):
        cache = _current.get()
        cache_source = source.connection if isinstance(source, _ConnectionReader) else source
        # Transaction adapters retain their caller-owned connection semantics.
        if cache is None or not isinstance(cache_source, (Engine, Connection)):
            return function(source, *args, **kwargs)
        engine = _key(cache_source)
        install_read_invalidation(engine)
        with _install_lock:
            generation = _committed_generations.get(engine, 0)
        key = (function, engine, generation, _key(args), _key(kwargs))
        if key not in cache.values:
            cache.values[key] = function(source, *args, **kwargs)
        return cache.values[key]

    return wrapped


@read_cached
def table_names(connection):
    """Inspect the current default schema at most once within a read scope."""
    return frozenset(inspect(connection).get_table_names())


def has_table(connection, name):
    if _current.get() is None:
        return inspect(connection).has_table(name)
    return name in table_names(connection)
