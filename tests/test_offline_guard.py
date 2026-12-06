"""The conftest network guard: a test that tries to reach 999.md must fail, localhost must still work."""
import socket

import httpx
import pytest


def test_httpx_request_to_public_address_is_blocked():
    # 192.0.2.1 is TEST-NET-1 (RFC 5737, never routed), so even with the guard broken this test sends nothing to
    # 999.md. trust_env=False: no proxy, the connection goes straight to the guarded socket.
    with httpx.Client(trust_env=False, timeout=2) as c, pytest.raises(RuntimeError, match="network connection"):
        c.post("http://192.0.2.1/graphql", json={"query": "{__typename}"})


def test_raw_socket_to_public_ip_is_blocked():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(RuntimeError, match="network connection"):
            s.connect(("1.1.1.1", 443))
    finally:
        s.close()


def test_loopback_is_allowed():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0)); srv.listen(1)
    c = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        c.connect(srv.getsockname())
    finally:
        c.close(); srv.close()
