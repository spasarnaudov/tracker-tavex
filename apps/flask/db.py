import atexit
import threading

from psycopg_pool import ConnectionPool

from config import DATABASE_CONFIG

POOL_MIN_SIZE = 1
POOL_MAX_SIZE = 5

_pool = None
_pool_lock = threading.Lock()


def _get_pool():
    global _pool

    with _pool_lock:
        if _pool is None:
            if isinstance(DATABASE_CONFIG, str):
                conninfo, connect_kwargs = DATABASE_CONFIG, {}
            else:
                conninfo, connect_kwargs = "", DATABASE_CONFIG

            _pool = ConnectionPool(
                conninfo,
                kwargs=connect_kwargs,
                min_size=POOL_MIN_SIZE,
                max_size=POOL_MAX_SIZE,
                # Drop connections broken by a database restart before reuse.
                check=ConnectionPool.check_connection,
                open=True,
            )
            atexit.register(_pool.close)

    return _pool


def get_connection():
    """Borrow a pooled connection: `with get_connection() as conn:`.

    On leaving the block the transaction is committed (or rolled back on an
    exception) and the connection goes back to the pool.
    """
    return _get_pool().connection()
