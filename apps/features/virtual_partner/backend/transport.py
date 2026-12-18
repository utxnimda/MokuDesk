"""Partner-only HTTP mechanics. Endpoints, headers, credentials and parsing stay with the adapters."""
from __future__ import annotations

from contextlib import contextmanager
import http.client
import ipaddress
from queue import Empty, Queue
import socket
import ssl
import threading
import time

from opendesk_worker.ai_http import _ResponseInput


# DNS has no cancellation API. Timed-out lookups retain their slots until getaddrinfo returns.
_DNS_SLOTS = threading.BoundedSemaphore(4)


class DNSBusy(OSError):
    pass


class NonPublicAddress(OSError):
    pass


class ResponseLimit(OSError):
    pass


class IncompleteBody(OSError):
    pass


def remaining(deadline: float) -> float:
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError
    return seconds


def _public_addresses(host: str, port: int, deadline: float):
    remaining(deadline)
    result = Queue(maxsize=1)

    def resolve():
        try:
            result.put(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP))
        except (OSError, UnicodeError) as exc:
            result.put(exc)
        finally:
            _DNS_SLOTS.release()

    if not _DNS_SLOTS.acquire(blocking=False):
        raise DNSBusy
    try:
        threading.Thread(target=resolve, name='partner-dns', daemon=True).start()
    except Exception:
        _DNS_SLOTS.release()
        raise
    try:
        records = result.get(timeout=remaining(deadline))
    except Empty:
        raise TimeoutError from None
    if isinstance(records, Exception):
        raise OSError('DNS lookup failed') from records
    if not records:
        raise OSError('DNS returned no addresses')
    for _, _, _, _, address in records:
        ip = ipaddress.ip_address(address[0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise NonPublicAddress
    return records


def connect(host: str, deadline: float, *, port: int = 443, tls: bool = True):
    """Connect to the verified numeric peer only. TLS still authenticates the approved hostname."""
    records = _public_addresses(host, port, deadline)
    context = ssl.create_default_context() if tls else None
    for family, socktype, protocol, _, address in records:
        raw = socket.socket(family, socktype, protocol)
        try:
            raw.settimeout(remaining(deadline))
            raw.connect(address)
            raw.settimeout(remaining(deadline))
            return context.wrap_socket(raw, server_hostname=host) if context else raw
        except OSError as exc:
            raw.close()
            remaining(deadline)
            last_error = exc
        except Exception:
            raw.close()
            raise
    raise last_error


@contextmanager
def request(sock, host: str, deadline: float, method: str, path: str, headers: dict, *,
            body=None, port=None, tls=True, stream_deadline=None, stopped=None):
    """One request. No redirects, retries, shared cookies or implicit hostname re-resolution."""
    conn = (http.client.HTTPSConnection if tls else http.client.HTTPConnection)(host, port=port)
    conn.sock = sock

    stream_idle = None

    def check():
        if stopped and stopped.is_set():
            raise OSError('Media relay stopped')
        remaining(deadline)
        if stream_idle:
            remaining(stream_idle)

    class ResponseInput(_ResponseInput):
        def readinto(self, buffer):
            nonlocal stream_idle
            count = super().readinto(buffer)
            if stream_idle and count:
                stream_idle = time.monotonic() + 12
            return count

    try:
        sock.settimeout(remaining(deadline))
        conn.request(method, path, body=body, headers=headers)
        sock.setblocking(False)
        with http.client.HTTPResponse(ResponseInput(sock, check), method=method) as response:
            response.begin()
            check()
            if stream_deadline is not None:
                deadline = stream_deadline
                stream_idle = time.monotonic() + 12
            yield response
            check()
    finally:
        conn.close()


def read_bounded(response: http.client.HTTPResponse, limit: int) -> bytes:
    if response.length is not None and response.length > limit:
        raise ResponseLimit
    data = response.read(limit + 1)
    if len(data) > limit:
        raise ResponseLimit
    if response.length not in (None, 0):
        raise IncompleteBody
    return data
