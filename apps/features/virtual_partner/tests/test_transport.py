"""Offline adapter contracts. No DNS, accounts or external HTTP requests."""
from contextlib import contextmanager
import http.client
import socket
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from apps.features.virtual_partner.backend import acfun_account as acfun
from apps.features.virtual_partner.backend import bilibili
from apps.features.virtual_partner.backend import bilibili_account as bili
from apps.features.virtual_partner.backend import bilibili_media as media


@contextmanager
def response_for(adapter, body, *, length=None):
    # Exercise the actual HTTP parser, including Content-Length and close handling.
    client, server = socket.socketpair()
    with client, server, patch.object(adapter, '_connect', return_value=client):
        server.settimeout(1)
        server.sendall(b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: '
                       + str(len(body) if length is None else length).encode() + b'\r\n\r\n' + body)
        server.shutdown(socket.SHUT_WR)
        yield server


class PlatformTransportTests(unittest.TestCase):
    def test_foreign_cookie_targets_are_rejected_before_connect(self):
        for adapter, host, error in (
            (acfun, bili._API_HOST, acfun.AcfunAccountError),
            (bili, acfun._WWW_HOST, bili.BilibiliAccountError),
        ):
            with self.subTest(host=host), patch.object(adapter, '_connect') as connect:
                with self.assertRaises(error):
                    adapter._http_json(host, 'GET', '/', cookies={'sample': 'offline'})
                connect.assert_not_called()

    def test_authenticated_and_anonymous_requests_do_not_share_credentials(self):
        for adapter, host, marker in ((acfun, acfun._WWW_HOST, 'ac-only'), (bili, bili._API_HOST, 'b-only')):
            with response_for(adapter, b'{"code":0}') as server:
                adapter._http_json(host, 'GET', '/', cookies={'sample': marker})
                self.assertIn(f'Cookie: sample={marker}\r\n'.encode(), server.recv(4096))
        with response_for(bilibili, b'{"code":0,"data":{}}') as server:
            bilibili._request('/')
            self.assertNotIn(b'Cookie:', server.recv(4096))

    def test_account_rejects_truncated_json_even_with_a_valid_prefix(self):
        for adapter, host, error in (
            (acfun, acfun._WWW_HOST, acfun.AcfunAccountError),
            (bili, bili._API_HOST, bili.BilibiliAccountError),
        ):
            with self.subTest(host=host), response_for(adapter, b'{"code":0}', length=800):
                with self.assertRaises(error):
                    adapter._http_json(host, 'GET', '/')

    def test_account_limit_and_timeout_remain_platform_specific(self):
        for adapter, host, error, prefix in (
            (acfun, acfun._WWW_HOST, acfun.AcfunAccountError, 'ACFUN'),
            (bili, bili._API_HOST, bili.BilibiliAccountError, 'BILIBILI'),
        ):
            with self.subTest(host=host), response_for(adapter, b'', length=adapter._MAX_BYTES + 1):
                with self.assertRaises(error) as caught:
                    adapter._http_json(host, 'GET', '/')
                self.assertEqual(caught.exception.code, prefix + '_LIMIT')
            with patch.object(adapter, '_connect', side_effect=TimeoutError):
                with self.assertRaises(error) as caught:
                    adapter._http_json(host, 'GET', '/')
                self.assertEqual(caught.exception.code, prefix + '_TIMEOUT')

    def test_cover_is_not_extracted_from_overlong_page(self):
        with response_for(acfun, b'"coverUrl":"https://imgs.aixifan.com/valid.png"', length=512 * 1024 + 1):
            self.assertEqual(acfun.fetch_acfun_page_cover_url(1357), '')

    def test_cdn_rejects_invalid_ports_and_no_dns_for_malformed_covers(self):
        self.assertFalse(media.is_safe_media_url('https://cache.bilivideo.com:65536/test.mp4'))
        with patch('socket.getaddrinfo') as dns:
            self.assertEqual(acfun.fetch_acfun_cover_data_url('https://imgs.aixifan.com:bad/file.png'), '')
            self.assertEqual(bili.fetch_cover_data_url('https://i0.hdslb.com:bad/file.png'), '')
            dns.assert_not_called()

    def test_mixed_dns_records_do_not_open_any_socket(self):
        records = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, 443)) for ip in ('8.8.8.8', '127.0.0.1')]
        with patch('socket.getaddrinfo', return_value=records), patch('socket.socket') as opened:
            for adapter, host, error in (
                (acfun, acfun._WWW_HOST, acfun.AcfunAccountError),
                (bili, bili._API_HOST, bili.BilibiliAccountError),
            ):
                with self.assertRaises(error):
                    adapter._connect(host, time.monotonic() + 1)
            self.assertEqual(bili.fetch_cover_data_url('https://i0.hdslb.com/cover.jpg'), '')
            self.assertEqual(acfun.fetch_acfun_cover_data_url('https://imgs.aixifan.com/cover.jpg'), '')
            opened.assert_not_called()

    def test_relay_preserves_range_but_never_forwards_client_credentials(self):
        proxy = media.BilibiliMediaProxy()
        self.addCleanup(proxy.close)
        target = urlsplit(proxy.register('https://cache.bilivideo.com/clip.mp4',
                                         referer='https://www.bilibili.com/'))
        self.assertEqual(target.hostname, '127.0.0.1')
        with patch.object(media, '_MAX_STREAM_BYTES', 4):
            for length, expected in ((4, 206), (5, 502)):
                client, server = socket.socketpair()
                with self.subTest(length=length), client, server, \
                        patch.object(media.transport, 'connect', return_value=client):
                    server.settimeout(2)
                    server.sendall(f'HTTP/1.1 206 Partial Content\r\nContent-Length: {length}\r\n\r\ndata'.encode())
                    server.shutdown(socket.SHUT_WR)
                    conn = http.client.HTTPConnection('127.0.0.1', port=target.port, timeout=3)
                    try:
                        conn.request('GET', target.path, headers={
                            'Range': 'bytes=0-3', 'Cookie': 'synthetic=1', 'Authorization': 'test-only',
                        })
                        response = conn.getresponse()
                        self.assertEqual(response.status, expected)
                        self.assertEqual(response.read(), b'data' if expected == 206 else b'')
                        forwarded = server.recv(4096)
                        self.assertIn(b'Range: bytes=0-3', forwarded)
                        self.assertNotIn(b'Cookie:', forwarded)
                        self.assertNotIn(b'Authorization:', forwarded)
                    finally:
                        conn.close()
        proxy.close()
        self.assertIsNone(proxy._lookup(target.path.split('/')[-1].split('.')[0]))

    def test_deadline_and_stop_interrupt_stalled_media_then_next_request_succeeds(self):
        for stop in (True, False):
            stopped = threading.Event()
            client, server = socket.socketpair()
            with self.subTest(stop=stop), client, server, self.assertRaises(OSError) as raised:
                server.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nx')
                now = time.monotonic()
                with media.transport.request(client, 'cache.bilivideo.com', now + 2, 'GET', '/', {},
                                             tls=False, stopped=stopped, stream_deadline=now + 0.15) as response:
                    if stop:
                        stopped.set()
                    response.read(5)
            self.assertEqual(isinstance(raised.exception, TimeoutError), not stop)
        with response_for(acfun, b'{"result":0}'):
            self.assertEqual(acfun._http_json(acfun._WWW_HOST, 'GET', '/')[0], {'result': 0})
