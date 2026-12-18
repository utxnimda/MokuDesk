"""Real loopback proxies and model service. No user settings or external DNS."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
from pathlib import Path
import select
import shutil
import socket
from socketserver import StreamRequestHandler, ThreadingTCPServer
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from opendesk_worker.ai_errors import AiError
from opendesk_worker.ai_http import api_connection, list_models_http, normalize_proxy_url, reply_http


def make_tls_fixture(directory):
    """Create a one-day loopback fixture. Neither path writes to a certificate store."""
    key, cert = directory / 'fixture.key', directory / 'fixture.pem'
    openssl = shutil.which('openssl')
    if not openssl and (git := shutil.which('git')):
        candidate = Path(git).parent.parent / 'usr/bin/openssl.exe'
        if candidate.is_file():
            openssl = str(candidate)
    if openssl:
        command = [openssl, 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
                   '-keyout', str(key), '-out', str(cert), '-subj', '/CN=model.invalid',
                   '-addext', 'subjectAltName=DNS:model.invalid,IP:2001:db8::1,IP:192.0.2.1']
    elif pwsh := shutil.which('pwsh'):
        # Some Windows Git distributions omit openssl.exe. Use only the temporary cwd.
        command = [pwsh, '-NoProfile', '-NonInteractive', '-Command', """
using namespace System.Security.Cryptography
using namespace System.Security.Cryptography.X509Certificates
$ErrorActionPreference = 'Stop'
$rsa = [RSA]::Create(2048)
$request = [CertificateRequest]::new('CN=model.invalid', $rsa, [HashAlgorithmName]::SHA256,
                                    [RSASignaturePadding]::Pkcs1)
$san = [SubjectAlternativeNameBuilder]::new()
$san.AddDnsName('model.invalid')
$san.AddIpAddress([ipaddress]'2001:db8::1')
$san.AddIpAddress([ipaddress]'192.0.2.1')
$request.CertificateExtensions.Add($san.Build())
$now = [DateTimeOffset]::UtcNow
$cert = $request.CreateSelfSigned($now.AddMinutes(-1), $now.AddDays(1))
[IO.File]::WriteAllText('fixture.key', $rsa.ExportPkcs8PrivateKeyPem())
[IO.File]::WriteAllText('fixture.pem', $cert.ExportCertificatePem())
"""]
    else:
        raise unittest.SkipTest('HTTPS fixture requires OpenSSL or PowerShell 7.1+')
    subprocess.run(command, cwd=directory, stdout=subprocess.DEVNULL, check=True, timeout=20)
    return cert, key


@contextmanager
def serving(server):
    with server:
        thread = threading.Thread(target=server.serve_forever, args=(.02,))
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join(2)


class Model(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def respond(self, mime, payload):
        self.server.received.append((self.path, self.headers['Host'], self.headers['Authorization']))
        self.send_response(200)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        self.respond('application/json', b'{"data":[{"id":"fixture"}]}')

    def do_POST(self):
        self.server.bodies.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
        self.respond('text/event-stream', b'data: {"choices":[{"index":0,"delta":{"content":"Hi"},"finish_reason":"stop"}]}\n\n'
                                          b'data: [DONE]\n\n')


class Relay(StreamRequestHandler):
    """Parse the proxy handshake, then forward opaque bytes to a local TLS server only."""
    timeout = 4

    def handle(self):
        server = self.server
        if server.protocol == 'http':
            request = self.rfile.readline()
            while not request.endswith(b'\r\n\r\n'):
                line = self.rfile.readline()
                if not line:
                    return
                request += line
            server.handshakes.append(request)
            success = b'HTTP/1.1 200 Connection established\r\n\r\n'
        else:
            hello = self.rfile.read(3)
            if hello != b'\x05\x01\x00':
                return
            if server.mode == 'auth':
                self.wfile.write(b'\x05\x02')
                return
            self.wfile.write(b'\x05\x00')
            start = self.rfile.read(4)
            if start[:3] != b'\x05\x01\x00':
                return
            if start[3] == 3:
                host = self.rfile.read(self.rfile.read(1)[0]).decode('ascii')
            else:
                host = str(ipaddress.ip_address(self.rfile.read({1: 4, 4: 16}[start[3]])))
            port = int.from_bytes(self.rfile.read(2), 'big')
            server.handshakes.append((start[3], host, port))
            success = b'\x05\x00\x00\x03\x03abc\x00\x00'
        if server.mode == 'stall':
            server.negotiating.set()
            try:
                self.request.recv(1)
            except ConnectionError:
                return  # The client was cancelled during negotiation.
            return
        if server.mode == 'reject':
            denied = b'HTTP/1.1 407 secret-proxy-reason\r\n\r\n' if server.protocol == 'http' else b'\x05\x05\x00\x01'
            self.wfile.write(denied)
            return
        self.wfile.write(success[:2])
        self.wfile.write(success[2:])
        if server.mode == 'stall-tls':
            try:
                while self.request.recv(4096):
                    server.negotiating.set()  # The TLS ClientHello arrived.
            except ConnectionError:
                return  # Cancelling the client may reset rather than half-close.
            return
        with socket.create_connection(server.origin, timeout=4) as upstream:
            peers = {self.request: upstream, upstream: self.request}
            while ready := select.select(list(peers), [], [], 4)[0]:
                for peer in ready:
                    try:
                        chunk = peer.recv(65536)
                        if not chunk:
                            return
                        peers[peer].sendall(chunk)
                    except ConnectionError:
                        return  # E.g. a client correctly rejecting a bad certificate.


@contextmanager
def proxy(protocol, origin=None, mode='relay'):
    server = ThreadingTCPServer(('127.0.0.1', 0), Relay)
    server.protocol, server.origin, server.mode = protocol, origin, mode
    server.handshakes, server.negotiating = [], threading.Event()
    server.url = f'{protocol}://127.0.0.1:{server.server_address[1]}'
    with serving(server):
        yield server


class ProxyTests(unittest.TestCase):
    def setUp(self):
        self.stop = threading.Event()
        # Even a regression falling back to direct DNS must not contact a network.
        resolve = socket.getaddrinfo

        def local_only(host, *args, **kwargs):
            self.assertIn(host, ('127.0.0.1', '::1'))
            return resolve(host, *args, **kwargs)

        self.enterContext(patch('socket.getaddrinfo', local_only))

    def models(self, url, proxy_url, timeout=3):
        return list_models_http(url, 'synthetic-key', self.stop, time.monotonic() + 5,
                                connect_timeout=timeout, proxy_url=proxy_url)

    def test_normalization_and_strict_validation_do_not_echo_input(self):
        for value, expected in [
            ('', ''), ('HTTP://Proxy.Example:0080/', 'http://proxy.example:80'),
            ('socks5://[0:0:0:0:0:0:0:1]:1080', 'socks5://[::1]:1080'),
            ('http://127.0.0.1:65535', 'http://127.0.0.1:65535'),
        ]:
            self.assertEqual(normalize_proxy_url(value), expected)
        for value in [None, False, 0, [], {}, ' ', 'http://x', 'https://x:443', 'socks5h://x:1080',
                      'http://:80', 'http://x:0', 'http://x:65536', 'http://x:+1', 'http://x:８０',
                      'http://x:80/path', 'http://x:80?', 'http://x:80#', 'http://x:80//', 'http://x:80\\',
                      'http://x:80\n', ' http://x:80', 'http://x:\t80', 'http://user:secret@x:80',
                      'http://@x:80', 'http://[::1]extra:80', 'http://::1:80', 'http://[::1%4]:80',
                      'http://[x]:80', 'http://x..a:80', 'http://-host:80', 'http://127.0.0.999:80']:
            with self.subTest(value=value), self.assertRaises(AiError) as caught:
                normalize_proxy_url(value)
            self.assertEqual(caught.exception.code, 'INVALID_PROXY')
            self.assertNotIn('secret', str(caught.exception))

    def test_localhost_and_loopback_do_not_go_through_a_proxy(self):
        with serving(ThreadingHTTPServer(('127.0.0.1', 0), Model)) as server, proxy('http', mode='reject') as relay:
            server.received = []
            for host in ('localhost', '127.0.0.1'):
                self.assertEqual(self.models(f'http://{host}:{server.server_port}/v1', relay.url), ['fixture'])
            self.assertEqual(relay.handshakes, [])
        for url in ('https://[::1]', 'https://[::ffff:127.0.0.1]', 'https://127.0.0.5', 'https://localhost'):
            with patch('http.client.HTTPSConnection.connect') as direct:
                with api_connection(url, connect_timeout=2, proxy_url='socks5://127.0.0.1:65535'):
                    direct.assert_called_once()

    def test_proxy_failure_never_retries_directly_or_discloses_secrets(self):
        for protocol, mode in [('http', 'reject'), ('socks5', 'reject'), ('socks5', 'auth')]:
            with self.subTest(protocol=protocol, mode=mode), proxy(protocol, mode=mode) as relay:
                with self.assertRaises(AiError) as caught:
                    self.models('https://model.invalid/v1', relay.url)
                self.assertEqual(caught.exception.code, 'API_PROXY')
                self.assertNotIn('secret', str(caught.exception))
                self.assertNotIn('synthetic-key', str(relay.handshakes))

    def test_stalled_tunnel_or_tls_honors_timeout_and_cancellation(self):
        for protocol, mode in [('http', 'stall'), ('socks5', 'stall'), ('http', 'stall-tls')]:
            with self.subTest(protocol=protocol, mode=mode), proxy(protocol, mode=mode) as relay:
                self.stop = threading.Event()
                with self.assertRaises(AiError) as caught:
                    self.models('https://model.invalid/v1', relay.url, timeout=.3)
                self.assertEqual(caught.exception.code, 'API_TIMEOUT')
                self.assertTrue(relay.negotiating.is_set())
                relay.negotiating.clear()
                self.stop = relay.negotiating
                start = time.monotonic()
                with self.assertRaises(AiError) as caught:
                    self.models('https://model.invalid/v1', relay.url)
                self.assertEqual(caught.exception.code, 'CANCELLED')
                self.assertLess(time.monotonic() - start, 2)

    def test_verified_https_catalog_and_stream_via_both_tunnels(self):
        temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        cert, key = make_tls_fixture(temp)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(cert, key)
        names = []
        tls.set_servername_callback(lambda _ssl, name, _ctx: names.append(name))
        client = ssl.create_default_context(cafile=str(cert))
        origin = ThreadingHTTPServer(('127.0.0.1', 0), Model)
        origin.socket = tls.wrap_socket(origin.socket, server_side=True)
        origin.received, origin.bodies = [], []
        self.enterContext(serving(origin))
        self.enterContext(patch('opendesk_worker.ai_http.ssl.create_default_context', return_value=client))
        for protocol in ('http', 'socks5'):
            with self.subTest(protocol=protocol), proxy(protocol, origin.server_address) as relay:
                endpoint = 'https://model.invalid:8443/v1'
                self.assertEqual(self.models(endpoint, relay.url), ['fixture'])
                chunks = []
                result = reply_http(endpoint, 'synthetic-key', b'{"stream":true}', chunks.append,
                                    self.stop, time.monotonic() + 5, proxy_url=relay.url)
                self.assertEqual((result, chunks, origin.bodies[-1]), ('Hi', ['Hi'], {'stream': True}))
                self.assertEqual(names[-2:], ['model.invalid'] * 2)
                self.assertEqual(origin.received[-2:], [(path, 'model.invalid:8443', 'Bearer synthetic-key')
                                                       for path in ('/v1/models', '/v1/chat/completions')])
                self.assertEqual(self.models('https://[2001:db8::1]', relay.url), ['fixture'])
                self.assertEqual(self.models('https://192.0.2.1', relay.url), ['fixture'])
                if protocol == 'http':
                    authorities = ['model.invalid:8443'] * 2 + ['[2001:db8::1]:443', '192.0.2.1:443']
                    self.assertEqual(relay.handshakes, [
                        f'CONNECT {a} HTTP/1.1\r\nHost: {a}\r\n\r\n'.encode() for a in authorities])
                else:
                    self.assertEqual(relay.handshakes, [(3, 'model.invalid', 8443)] * 2 +
                                     [(4, '2001:db8::1', 443), (1, '192.0.2.1', 443)])
                before = len(origin.received)
                with self.assertRaises(AiError) as caught:
                    self.models('https://different.invalid/v1', relay.url)
                self.assertEqual(caught.exception.code, 'API_NETWORK')
                untrusted = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                with patch('opendesk_worker.ai_http.ssl.create_default_context', return_value=untrusted):
                    with self.assertRaises(AiError) as caught:
                        self.models(endpoint, relay.url)
                    self.assertEqual(caught.exception.code, 'API_NETWORK')
                self.assertEqual(len(origin.received), before)
