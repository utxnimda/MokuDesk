"""Optional real DSH transport checks use the pinned executable and loopback SSE."""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from apps.features.virtual_partner.backend import dsh_provider as dsh
from apps.features.virtual_partner.backend.api_profiles import ProviderError


class RuntimeTests(unittest.TestCase):
    def test_explicit_override_must_be_absolute_and_match_official_bytes(self):
        with patch.dict(os.environ, {dsh.RUNTIME_ENV: 'relative.exe'}):
            with self.assertRaisesRegex(ProviderError, '找不到'):
                dsh._runtime()
        with tempfile.TemporaryDirectory() as root:
            candidate = Path(root, dsh.RUNTIME_NAME)
            candidate.write_bytes(b'other bytes')
            with patch.dict(os.environ, {dsh.RUNTIME_ENV: str(candidate)}):
                with self.assertRaisesRegex(ProviderError, '摘要不匹配'):
                    dsh._runtime()

    def test_default_installation_resolves_only_inside_absolute_local_appdata(self):
        with tempfile.TemporaryDirectory() as root:
            candidate = Path(root, 'OpenDesk', 'partner-dsh', dsh.RUNTIME_VERSION,
                             'deepseek_harness_runtime', 'runtime', dsh.RUNTIME_NAME)
            candidate.parent.mkdir(parents=True)
            candidate.write_bytes(b'')
            with patch.dict(os.environ, {'LOCALAPPDATA': root}, clear=True):
                with self.assertRaisesRegex(ProviderError, '摘要不匹配'):
                    dsh._runtime()
                os.environ[dsh.RUNTIME_ENV] = ''
                with self.assertRaisesRegex(ProviderError, '找不到'):
                    dsh._runtime()


class MessagesEndpoint(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def emit(self, event, **data):
        value = json.dumps({'type': event, **data})
        self.wfile.write(f'event: {event}\ndata: {value}\n\n'.encode())
        self.wfile.flush()

    def do_POST(self):
        server = self.server
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        server.received.append((self.path, self.headers['x-api-key'], body))
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        start = {'id': 'fixture-message', 'type': 'message', 'role': 'assistant',
                 'model': 'partner-model', 'content': [], 'stop_reason': None,
                 'usage': {'input_tokens': 2, 'output_tokens': 0}}
        self.emit('message_start', message=start)
        if server.mode == 'tool':
            self.emit('content_block_start', index=0, content_block={'type': 'tool_use', 'id': 'fixture-call',
                                                                   'name': 'some_tool', 'input': {}})
            self.emit('content_block_stop', index=0)
            self.emit('message_delta', delta={'stop_reason': 'tool_use'}, usage={'output_tokens': 1})
            self.emit('message_stop')
            return
        self.emit('content_block_start', index=0, content_block={'type': 'text', 'text': ''})
        self.emit('content_block_delta', index=0, delta={'type': 'text_delta', 'text': 'first '})
        if server.mode == 'truncated':
            return
        server.saw_live_delta = server.release.wait(6)
        if server.mode == 'cancel':
            return
        self.emit('content_block_delta', index=0, delta={'type': 'text_delta', 'text': 'second'})
        self.emit('content_block_stop', index=0)
        self.emit('message_delta', delta={'stop_reason': 'end_turn'}, usage={'output_tokens': 2})
        self.emit('message_stop')


@unittest.skipUnless(os.environ.get(dsh.RUNTIME_ENV), 'Optional native DSH runtime is not configured')
class NativeTransportTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), MessagesEndpoint)
        self.server.received = []
        self.server.release = threading.Event()
        thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.release.set)
        self.cancel = threading.Event()
        self.fragments = []

    def reply(self, mode):
        self.server.mode = mode
        def delta(text):
            self.fragments.append(text)
            self.server.release.set()
            if mode == 'cancel':
                self.cancel.set()
        return dsh.reply(f'http://127.0.0.1:{self.server.server_port}/v1', 'partner-model', 'fixture-key',
                         [{'role': 'system', 'content': 'persona'},
                          {'role': 'user', 'content': 'earlier'}, {'role': 'assistant', 'content': 'old reply'},
                          {'role': 'user', 'content': '/latest'}], delta, self.cancel)

    def test_one_request_only_original_roles_and_live_deltas(self):
        self.assertEqual(self.reply('normal'), 'first second')
        self.assertEqual(self.fragments, ['first ', 'second'])
        self.assertTrue(self.server.saw_live_delta, 'first delta must arrive before the provider completes')
        self.assertEqual(len(self.server.received), 1)
        path, key, body = self.server.received[0]
        self.assertEqual((path, key, body['model'], body['system']), ('/v1/messages', 'fixture-key', 'partner-model', 'persona'))
        self.assertEqual(body['messages'], [
            {'role': role, 'content': [{'type': 'text', 'text': value}]} for role, value in (
                ('user', 'earlier'), ('assistant', 'old reply'), ('user', '/latest'))
        ])
        for unexpected in ('tools', 'dsh_session_log', 'dsh_plugin_packages'):
            self.assertNotIn(unexpected, body)

    def test_partial_reply_and_tool_response_fail_without_retries(self):
        for mode in ('truncated', 'tool'):
            with self.subTest(mode=mode), self.assertRaises(ProviderError) as error:
                self.reply(mode)
            self.assertNotEqual(error.exception.code, 'CANCELLED')
        self.assertEqual(len(self.server.received), 2)

    def test_cancel_after_first_live_delta(self):
        with self.assertRaises(ProviderError) as error:
            self.reply('cancel')
        self.assertEqual(error.exception.code, 'CANCELLED')
        self.assertEqual(self.fragments, ['first '])
        self.assertEqual(len(self.server.received), 1)
