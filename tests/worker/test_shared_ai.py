import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from uuid import uuid4

from opendesk_worker.ai import SharedAI
from opendesk_worker.ai_errors import AiError

HOST_ENTRY = Path(__file__).resolve().parents[2] / 'apps/composition/worker/freeze_entry.py'


def host_rpc(directory, requests):
    frames = [json.dumps({'protocolVersion': 1, 'id': str(i), 'method': method, 'params': params})
              for i, (method, params) in enumerate(requests)]
    return subprocess.run([sys.executable, str(HOST_ENTRY)], cwd=directory, timeout=8, check=True,
                          env=dict(os.environ, OPENDESK_AI_CONFIG_DIR=str(directory)),
                          input=('\n'.join(frames) + '\n').encode(), capture_output=True)


class Vault:
    def __init__(self):
        self.keys = {}

    def put(self, key):
        ref = uuid4().hex
        self.keys[ref] = key
        return ref

    def has(self, ref):
        return ref in self.keys

    def get(self, ref):
        return self.keys[ref]

    def delete(self, ref):
        self.keys.pop(ref)


class SharedAiTests(unittest.TestCase):
    api = {'provider': 'api', 'baseUrl': 'https://model.invalid/v1', 'model': 'fixture'}

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.vault = Vault()
        self.ai = SharedAI(self.path, vault=self.vault)
        self.enterContext(patch('opendesk_worker.ai.ai_acp.acp_available', side_effect=lambda p, **_: p == 'cursor'))

    def test_modes_share_a_restartable_selection_and_preserve_endpoint_bound_credentials(self):
        self.assertFalse(self.ai.public()['configured'])
        self.assertIsNone(self.ai.target())
        configured = self.ai.save(dict(self.api, apiKey='fixture-secret'))
        self.assertTrue(configured['configured'])
        saved_target = self.ai.target()
        other = SharedAI(self.path, vault=self.vault)
        self.assertEqual(other.target(), saved_target)
        selected = other.save({'provider': 'cursor'})
        self.assertTrue(selected['configured'])
        self.assertTrue(selected['hasKey'])
        self.assertEqual(selected['available'], {'cursor': True, 'codex': False})
        messages = [{'role': 'user', 'content': 'hi'}]
        cancel = threading.Event()
        seen = []
        with patch('opendesk_worker.ai.ai_acp.reply_acp', return_value='hello') as acp:
            with self.assertRaises(AiError) as err:
                self.ai.reply(messages, seen.append, cancel, expected_target=saved_target)
            self.assertEqual(err.exception.code, 'CONNECTION_CHANGED')
            self.assertEqual(self.ai.reply(messages, seen.append, cancel), 'hello')
            acp.assert_called_once_with('cursor', messages, seen.append, cancel)
        self.assertFalse(self.ai.save({'provider': 'codex'})['configured'])
        self.assertIsNone(self.ai.target())
        with self.assertRaises(AiError) as err:
            self.ai.save(dict(self.api, baseUrl='https://other.invalid/v1'))
        self.assertEqual(err.exception.code, 'KEY_REQUIRED')
        self.assertTrue(other.save(self.api)['configured'])
        self.assertNotEqual(other.target(), saved_target)
        with patch('opendesk_worker.ai.reply_http', return_value='hello') as http:
            other.reply(messages, seen.append, cancel)
            base, key, body, *_ = http.call_args.args
            self.assertEqual((base, key), (self.api['baseUrl'], 'fixture-secret'))
            self.assertEqual(json.loads(body), {'model': 'fixture', 'messages': messages, 'stream': True})
        for view in (self.ai.public(), (self.path / 'settings.json').read_text('utf8')):
            self.assertNotIn('fixture-secret', str(view))

    def test_agent_installation_directories_are_independent_and_used_only_for_the_chosen_agent(self):
        cursor_dir = str(self.path / 'Cursor Agent')
        codex_dir = str(self.path / 'Codex')
        self.ai.save({'provider': 'cursor', 'directory': cursor_dir})
        self.ai.save({'provider': 'codex', 'directory': codex_dir})
        view = self.ai.save({'provider': 'cursor'})
        self.assertEqual(view['agentDirectories'], {'cursor': cursor_dir, 'codex': codex_dir})
        messages, cancel = [{'role': 'user', 'content': 'hi'}], threading.Event()
        with patch('opendesk_worker.ai.ai_acp.reply_acp') as reply:
            self.ai.reply(messages, print, cancel)
            reply.assert_called_once_with('cursor', messages, print, cancel, directory=cursor_dir)
        for invalid in ('relative', '//remote/share', 1):
            with self.assertRaises(AiError):
                self.ai.save({'provider': 'cursor', 'directory': invalid})
        cleared = self.ai.save({'provider': 'cursor', 'directory': ' '})
        self.assertEqual(cleared['agentDirectories'], {'cursor': '', 'codex': codex_dir})

    def test_proxy_probe_is_a_draft_and_saved_route_is_used_by_other_workers(self):
        self.ai.save(dict(self.api, apiKey='fixture-secret'))
        metadata = self.path / 'settings.json'
        previous = metadata.read_bytes()
        self.assertEqual(json.loads(previous)['schemaVersion'], 1)
        self.assertNotIn('proxyUrl', json.loads(previous))
        target = self.ai.target()
        proxy = 'http://127.0.0.1:7890'
        draft = {'baseUrl': self.api['baseUrl'], 'proxyUrl': proxy + '/'}
        with patch('opendesk_worker.ai.list_models_http', return_value=['fixture']) as catalog:
            self.assertTrue(self.ai.test_api(draft)['ok'])
            self.assertEqual(catalog.call_args.kwargs['proxy_url'], proxy)
            self.assertEqual(catalog.call_args.args[1], 'fixture-secret')
            self.assertEqual(metadata.read_bytes(), previous)
            self.assertEqual(self.ai.public()['proxyUrl'], '')
            saved = self.ai.save(dict(draft, provider='api'))
            self.assertEqual(saved['proxyUrl'], proxy)
            self.assertEqual(saved['model'], 'fixture')
            self.assertEqual(json.loads(metadata.read_bytes())['schemaVersion'], 2)
            self.assertNotEqual(self.ai.target(), target)
            self.assertEqual(len(self.vault.keys), 1)
            other = SharedAI(self.path, vault=self.vault)
            self.assertEqual(other.api_snapshot().proxy_url, proxy)
            self.assertNotIn('fixture-secret', repr(other.api_snapshot()))
            self.assertEqual(other.list_models(), ['fixture'])
            self.assertEqual(catalog.call_args.kwargs['proxy_url'], proxy)
            other.test_api({'baseUrl': self.api['baseUrl'], 'proxyUrl': ''})
            self.assertEqual(catalog.call_args.kwargs['proxy_url'], '')
            self.assertEqual(other.public()['proxyUrl'], proxy)
        with patch('opendesk_worker.ai.reply_http', return_value='ok') as reply:
            messages = [{'role': 'user', 'content': 'hello'}]
            with self.assertRaises(AiError) as stale:
                other.reply(messages, print, threading.Event(), expected_target=target)
            self.assertEqual(stale.exception.code, 'CONNECTION_CHANGED')
            reply.assert_not_called()
            other.reply(messages, print, threading.Event())
            self.assertEqual(reply.call_args.kwargs['proxy_url'], proxy)
            self.assertNotIn(proxy.encode(), reply.call_args.args[2])
        self.ai.save({'provider': 'cursor'})
        with self.assertRaises(AiError):
            other.api_snapshot()
        self.assertEqual(self.ai.save(self.api)['proxyUrl'], proxy)
        self.ai.save(dict(self.api, proxyUrl=''))
        direct = json.loads(metadata.read_bytes())
        self.assertNotIn('proxyUrl', direct)
        self.assertEqual(direct['schemaVersion'], 1)
        self.assertEqual(direct['credentialRef'], json.loads(previous)['credentialRef'])

    def test_proxy_validation_precedes_key_rotation_and_malformed_routes_never_fall_back(self):
        self.ai.save(dict(self.api, apiKey='old', proxyUrl='socks5://localhost:1080'))
        metadata = self.path / 'settings.json'
        old, keys = metadata.read_bytes(), self.vault.keys.copy()
        with patch('opendesk_worker.ai.list_models_http') as request:
            for url in ('http://user:password@host:8080', None, 'https://bad/path', '  '):
                for action, params in ((self.ai.save, self.api), (self.ai.test_api, {'baseUrl': self.api['baseUrl']})):
                    with self.assertRaises(AiError) as bad:
                        action(dict(params, proxyUrl=url, apiKey='new'))
                    self.assertEqual(bad.exception.code, 'INVALID_PROXY')
                    self.assertNotIn('password', str(bad.exception))
            self.assertEqual(metadata.read_bytes(), old)
            self.assertEqual(self.vault.keys, keys)
            for invalid in ({'proxyUrl': ''}, {'proxyUrl': 'not-a-proxy'}, {'schemaVersion': 1}):
                metadata.write_text(json.dumps({**json.loads(old), **invalid}), encoding='utf8')
                with self.assertRaises(AiError) as bad:
                    self.ai.list_models()
                self.assertEqual(bad.exception.code, 'CONFIG_FORMAT')
            request.assert_not_called()

    def test_failed_rotation_and_future_format_cannot_replace_a_working_secret(self):
        self.ai.save(dict(self.api, apiKey='first'))
        metadata = self.path / 'settings.json'
        before, keys = metadata.read_bytes(), self.vault.keys.copy()
        with patch('opendesk_worker.ai_storage.os.replace', side_effect=OSError), self.assertRaises(AiError):
            self.ai.save(dict(self.api, apiKey='second'))
        self.assertEqual(metadata.read_bytes(), before)
        self.assertEqual(self.vault.keys, keys)
        for invalid in (b'null', b'{"schemaVersion":99}', b'{"schemaVersion":1,"schemaVersion":2}'):
            metadata.write_bytes(invalid)
            with self.assertRaises(AiError) as err:
                self.ai.save(dict(self.api, apiKey='second'))
            self.assertEqual(err.exception.code, 'CONFIG_FORMAT')
            self.assertEqual(metadata.read_bytes(), invalid)
            self.assertEqual(self.vault.keys, keys)

    def test_host_stdio_exposes_only_named_settings_operations(self):
        requests = [('ai.settings.get', {}), ('ai.settings.save', {'provider': 'codex'}),
                    ('ai.settings.save', {'provider': 'cursor', 'executable': 'private-path'}),
                    ('ai.settings.test', {'baseUrl': 'https://model.invalid/v1', 'apiKey': 'private-token', 'extra': 'bad'}),
                    ('ai.settings.get', {}), ('ai.reply', {'apiKey': 'private-token'})]
        run = host_rpc(self.path, requests)
        result = [json.loads(line) for line in run.stdout.splitlines()]
        self.assertEqual(result[0]['result']['provider'], 'api')
        self.assertEqual(result[1]['result']['provider'], 'codex')
        self.assertEqual(result[2]['error']['code'], 'INVALID_PARAMS')
        self.assertEqual(result[3]['error']['code'], 'INVALID_PARAMS')
        self.assertEqual(result[4]['result'], result[1]['result'])
        self.assertEqual(result[5]['error']['code'], 'METHOD_NOT_FOUND')
        self.assertNotIn(b'private-', run.stdout + run.stderr)

    def test_api_connection_without_model_supports_listing_and_per_consumer_model_selection(self):
        received = []

        class ModelCatalogServer(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                if self.path == '/v1/models' and self.headers.get('Authorization') == 'Bearer catalog-secret':
                    body = json.dumps({'data': [{'id': 'deepseek-chat'}, {'id': 'gpt-4.1-mini'}]}).encode('utf-8')
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path != '/v1/models':
                    self.send_response(404)
                    self.end_headers()
                else:
                    self.send_response(401)
                    self.end_headers()
                    self.wfile.write(b'{"error":"leaked-upstream-secret-detail"}')

            def do_POST(self):
                received.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.end_headers()
                self.wfile.write(b'data: {"choices":[{"index":0,"delta":{"content":"Hi"},"finish_reason":"stop"}]}\n\n'
                                 b'data: [DONE]\n\n')

        with ThreadingHTTPServer(('127.0.0.1', 0), ModelCatalogServer) as server:
            worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .02})
            worker.start()
            try:
                base = f'http://127.0.0.1:{server.server_port}/v1'
                # Pre-save probe verifies draft key without saving it or leaking secrets
                with self.assertRaises(AiError) as bad_key:
                    self.ai.test_api({'baseUrl': base, 'apiKey': 'wrong-key'})
                self.assertEqual(bad_key.exception.code, 'API_HTTP')
                self.assertIn('401', bad_key.exception.message)
                self.assertNotIn('leaked-upstream-secret-detail', bad_key.exception.message)
                self.assertFalse(self.ai.public()['configured'])

                with self.assertRaises(AiError) as bad_path:
                    self.ai.test_api({'baseUrl': f'http://127.0.0.1:{server.server_port}/bad', 'apiKey': 'catalog-secret'})
                self.assertEqual(bad_path.exception.code, 'API_HTTP')
                self.assertIn('404', bad_path.exception.message)

                probe = self.ai.test_api({'baseUrl': base, 'apiKey': 'catalog-secret'})
                self.assertTrue(probe['ok'])
                self.assertEqual(probe['modelCount'], 2)
                self.assertEqual(probe['sampleModels'], ['deepseek-chat', 'gpt-4.1-mini'])
                self.assertFalse(self.ai.public()['configured'])  # test_api never persists draft key

                saved = self.ai.save({'provider': 'api', 'baseUrl': base, 'apiKey': 'catalog-secret'})
                self.assertTrue(saved['configured'])
                self.assertEqual(saved['model'], '')
                # Post-save probe reuses saved DPAPI key when apiKey is omitted for same baseUrl
                reprobe = self.ai.test_api({'baseUrl': base})
                self.assertEqual(reprobe['modelCount'], 2)
                self.assertEqual(self.ai.list_models(), ['deepseek-chat', 'gpt-4.1-mini'])
                with self.assertRaises(AiError) as missing:
                    self.ai.reply([{'role': 'user', 'content': 'ping'}], lambda _: None, threading.Event())
                self.assertEqual(missing.exception.code, 'MODEL_REQUIRED')
                answer = self.ai.reply([{'role': 'user', 'content': 'ping'}], lambda _: None, threading.Event(), model='deepseek-chat')
                self.assertEqual(answer, 'Hi')
                self.assertEqual(received[0]['model'], 'deepseek-chat')
            finally:
                server.shutdown()
                worker.join(2)

    @unittest.skipUnless(os.name == 'nt', 'Uses the real Windows DPAPI credential store')
    def test_consumers_read_one_host_saved_secret_but_send_only_their_own_messages(self):
        received = []

        class Model(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                received.append((self.path, self.headers['Authorization'],
                                 json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.end_headers()
                self.wfile.write(b'data: {"choices":[{"index":0,"delta":{"content":"OK"},"finish_reason":"stop"}]}\n\n'
                                 b'data: [DONE]\n\n')

        with ThreadingHTTPServer(('127.0.0.1', 0), Model) as server:
            worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .02})
            worker.start()
            try:
                params = dict(self.api, baseUrl=f'http://127.0.0.1:{server.server_port}/v1', apiKey='synthetic-key')
                rpc = host_rpc(self.path, [('ai.settings.save', params)])
                self.assertTrue(json.loads(rpc.stdout)['result']['configured'])
                self.assertNotIn(b'synthetic-key', rpc.stdout + rpc.stderr)
                for text in ('consumer-one', 'consumer-two'):
                    deltas = []
                    answer = SharedAI(self.path).reply([{'role': 'user', 'content': text}],
                                                       deltas.append, threading.Event())
                    self.assertEqual((answer, deltas), ('OK', ['OK']))
                self.assertEqual(len(received), 2)
                for (path, key, body), text in zip(received, ('consumer-one', 'consumer-two')):
                    self.assertEqual((path, key), ('/v1/chat/completions', 'Bearer synthetic-key'))
                    self.assertEqual(body['messages'], [{'role': 'user', 'content': text}])
                for file in self.path.rglob('*'):
                    if file.is_file():
                        self.assertNotIn(b'synthetic-key', file.read_bytes())
            finally:
                server.shutdown()
                worker.join(2)
