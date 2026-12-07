import contextlib
import importlib
import sys
import types
from unittest import mock


class BusyError(Exception):
    pass


@contextlib.contextmanager
def load_database(connection_class):
    module_names = (
        'apsw',
        'dogepartylib.lib.config',
        'dogepartylib.lib.exceptions',
        'dogepartylib.lib.log',
        'dogepartylib.lib.util',
        'dogepartylib.lib.database',
    )
    missing = object()
    saved_modules = {
        name: sys.modules.get(name, missing) for name in module_names
    }

    apsw = types.ModuleType('apsw')
    apsw.BusyError = BusyError
    apsw.Connection = connection_class
    apsw.SQLITE_OPEN_READONLY = 1

    config = types.ModuleType('dogepartylib.lib.config')
    config.DATABASE = ':memory:'

    exceptions = types.ModuleType('dogepartylib.lib.exceptions')
    exceptions.DatabaseError = RuntimeError

    sys.modules['apsw'] = apsw
    sys.modules['dogepartylib.lib.config'] = config
    sys.modules['dogepartylib.lib.exceptions'] = exceptions
    sys.modules['dogepartylib.lib.log'] = types.ModuleType(
        'dogepartylib.lib.log'
    )
    sys.modules['dogepartylib.lib.util'] = types.ModuleType(
        'dogepartylib.lib.util'
    )
    sys.modules.pop('dogepartylib.lib.database', None)

    try:
        yield importlib.import_module('dogepartylib.lib.database')
    finally:
        for name, module in saved_modules.items():
            if module is missing:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module


class Cursor(object):
    def execute(self, statement, bindings=None):
        return self

    def close(self):
        pass


class Connection(object):
    instances = []

    def __init__(self, filename, flags=None):
        self.busy_timeout = 0
        self.__class__.instances.append(self)

    def cursor(self):
        return Cursor()

    def setbusytimeout(self, milliseconds):
        self.busy_timeout = milliseconds

    def setrowtrace(self, tracer):
        pass

    def setexectrace(self, tracer):
        pass


def test_connection_factory_sets_nonzero_busy_timeout():
    Connection.instances = []
    with load_database(Connection) as database:
        database.get_connection(
            read_only=False,
            foreign_keys=False,
            integrity_check=False,
        )

    assert Connection.instances[0].busy_timeout > 0


class BusyConnection(object):
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False


class BusyCursor(object):
    def execute(self, statement, bindings=None):
        raise BusyError('database is locked')


def test_busy_mempool_rewrite_is_skipped():
    with load_database(Connection) as database:
        with mock.patch.object(database.logger, 'warning') as warning:
            refreshed = database.refresh_mempool(
                BusyConnection(), BusyCursor(), []
            )

    assert refreshed is False
    warning.assert_called_once()
