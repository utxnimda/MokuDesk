"""Explicit, unauthenticated TCP tunnels for HTTPS model requests."""
from __future__ import annotations

import ipaddress
import re
import select
import socket
import ssl
import time
from urllib.parse import urlsplit

from .ai_errors import AiError


def normalize_proxy_url(value: str) -> str:
    if value == '':
        return ''
    invalid = AiError('INVALID_PROXY', '代理地址须为 http://主机:端口 或 socks5://主机:端口，不支持认证或路径。')
    # Match the original input. urlsplit alone strips certain whitespace and
    # accepts e.g. credentials, trailing delimiters and bracket suffixes.
    match = re.fullmatch(
        r'(http|socks5)://(\[[0-9a-f:.]+\]|[a-z0-9.-]+):([0-9]{1,5})/?', value, re.ASCII | re.I,
    ) if isinstance(value, str) and len(value) <= 300 else None
    if not match or not 1 <= int(match[3]) <= 65535:
        raise invalid
    host = match[2].lower()
    if host.startswith('['):
        try:
            host = f'[{ipaddress.IPv6Address(host[1:-1])}]'
        except ValueError:
            raise invalid from None
    elif re.fullmatch(r'[0-9.]+', host):
        try:
            ipaddress.IPv4Address(host)
        except ValueError:
            raise invalid from None
    elif len(host) > 253 or any(
        not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', part) for part in host.split('.')
    ):
        raise invalid
    return f'{match[1].lower()}://{host}:{int(match[3])}'


def is_loopback(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host.rstrip('.').lower() == 'localhost'
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address.is_loopback


def _http_tunnel(sock, host, port, wait):
    authority = f'[{host}]:{port}' if ':' in host else f'{host}:{port}'
    sock.sendall(f'CONNECT {authority} HTTP/1.1\r\nHost: {authority}\r\n\r\n'.encode('ascii'))
    response = bytearray()
    while not response.endswith(b'\r\n\r\n'):
        wait(sock)
        block = sock.recv(4096)
        if not block or len(response) + len(block) > 16384:
            raise OSError
        response.extend(block)
    if not re.match(rb'HTTP/1\.[01] 200(?: |\r\n)', response) or b'\r\n\r\n' in response[:-4]:
        raise OSError


def _socks_tunnel(sock, host, port, wait):
    def receive(size):
        data = bytearray()
        while len(data) < size:
            wait(sock)
            block = sock.recv(size - len(data))
            if not block:
                raise OSError
            data.extend(block)
        return data

    # RFC 1928, NO AUTHENTICATION REQUIRED is the only advertised method.
    sock.sendall(b'\x05\x01\x00')
    if receive(2) != b'\x05\x00':
        raise OSError
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        name = host.encode('ascii')
        if not 1 <= len(name) <= 255:
            raise OSError
        target = bytes([3, len(name)]) + name  # The proxy resolves the origin.
    else:
        target = bytes([1 if address.version == 4 else 4]) + address.packed
    sock.sendall(b'\x05\x01\x00' + target + port.to_bytes(2, 'big'))
    reply = receive(4)
    if reply[:3] != b'\x05\x00\x00':
        raise OSError
    length = receive(1)[0] if reply[3] == 3 else {1: 4, 4: 16}.get(reply[3])
    if not length:
        raise OSError
    receive(length + 2)  # Consume BND.ADDR and BND.PORT before TLS starts.


def connect_tunnel(proxy_url, host, port, timeout, context, check_active):
    """Connect to the proxy only, then verify TLS against the origin within one budget."""
    proxy = urlsplit(proxy_url)
    deadline = time.monotonic() + timeout

    def remaining():
        if check_active:
            check_active()
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError
        return left

    def wait(stream, writing=False):
        while True:
            ready = select.select([] if writing else [stream], [stream] if writing else [], [], min(.1, remaining()))
            if ready[0] or ready[1]:
                return

    sock = None
    try:
        try:
            sock = socket.create_connection((proxy.hostname, proxy.port), timeout=remaining())
            sock.settimeout(remaining())
            tunnel = _http_tunnel if proxy.scheme == 'http' else _socks_tunnel
            tunnel(sock, host, port, wait)
        except TimeoutError:
            raise
        except OSError:
            raise AiError('API_PROXY', '无法建立代理隧道，请检查代理地址、端口和协议。') from None
        # No API request or credentials have been sent yet. The proxy does not
        # participate in hostname verification or get to select a trust store.
        sock = context.wrap_socket(sock, server_hostname=host, do_handshake_on_connect=False)
        sock.setblocking(False)
        while True:
            remaining()
            try:
                sock.do_handshake()
                break
            except ssl.SSLWantReadError:
                wait(sock)
            except ssl.SSLWantWriteError:
                wait(sock, writing=True)
        sock.settimeout(timeout)
        connected, sock = sock, None
        return connected
    finally:
        if sock is not None:
            sock.close()
