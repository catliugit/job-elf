"""block_network(): any socket connection to a host other than this machine fails at once (tests stay offline;
a forgotten real fetch shows up as a failure, never as a hang)."""
import socket
from unittest import mock

_LOCAL = ("127.0.0.1", "localhost", "::1")
_REAL_CONNECT = socket.socket.connect
_REAL_CREATE = socket.create_connection


def _check(address) -> None:
    host = address[0] if isinstance(address, tuple) else address
    if host not in _LOCAL:
        raise OSError(f"network blocked in tests: {host}")


def _connect(sock, address, *args, **kwargs):
    _check(address)
    return _REAL_CONNECT(sock, address, *args, **kwargs)


def _create_connection(address, *args, **kwargs):
    _check(address)
    return _REAL_CREATE(address, *args, **kwargs)


def block_network():
    """Start the block; returns a stop() function (use in setUpModule / tearDownModule)."""
    patches = [mock.patch.object(socket.socket, "connect", _connect),
               mock.patch.object(socket, "create_connection", _create_connection)]
    for p in patches:
        p.start()
    return lambda: [p.stop() for p in patches]
