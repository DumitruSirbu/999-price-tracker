"""Tests never reach the network. 999.md is always faked (httpx.MockTransport / fake client); this guard makes
that a rule rather than a habit: any socket connection that is not loopback or a unix socket fails the test.
Postgres for the database tests runs on localhost, so it is allowed."""
import ipaddress
import socket

import pytest

_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex


def _allowed(sock: socket.socket, address) -> bool:
    if sock.family == getattr(socket, "AF_UNIX", None):
        return True
    host = address[0] if isinstance(address, tuple) else address
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class NetworkBlocked(RuntimeError):
    pass


def _guarded(real):
    def connect(self, address):
        if not _allowed(self, address):
            raise NetworkBlocked(f"test tried to open a network connection to {address!r}; fake it instead")
        return real(self, address)
    return connect


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", _guarded(_real_connect))
    monkeypatch.setattr(socket.socket, "connect_ex", _guarded(_real_connect_ex))


@pytest.fixture(autouse=True)
def _no_dashboard_secrets_from_the_shell(monkeypatch):
    """Settings() reads DASHBOARD_PASSWORD(_HASH) from the environment; a developer who exported .env must get
    the same results as CI."""
    monkeypatch.delenv("DASHBOARD_PASSWORD_HASH", raising=False)
    monkeypatch.delenv("DASHBOARD_PASSWORD", raising=False)
