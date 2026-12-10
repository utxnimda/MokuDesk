"""ACP v1 checks against a local stdio agent; no account or model is needed."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'apps/framework/worker'))
from opendesk_worker import ai_acp as acp


FIXTURE = r"""
import json, os, sys, time
from pathlib import Path
log, action = Path(sys.argv[1]), sys.argv[2]
def send(**fields):
    print(json.dumps({'jsonrpc': '2.0', **fields}), flush=True)
def notify(session, **update):
    send(method='session/update', params={'sessionId': session, 'update': update})
for line in sys.stdin:
    req = json.loads(line)
    with log.open('a') as file:
        file.write(json.dumps(req) + '\n')
    method, i = req['method'], req.get('id')
    if method == 'initialize':
        if action == 'auth':
            send(id=i, error={'code': -32000, 'message': 'private-diagnostic'})
        elif action == 'stall':
            time.sleep(30)
        else:
            send(id=i, result={'protocolVersion': 1})
    elif method == 'session/new':
        send(id=i, result={'sessionId': 'new-session'})
    elif method == 'session/set_mode':
        send(id=i, result={})
    elif method == 'session/prompt':
        if action == 'permission':
            send(id=149, method='session/request_permission', params={'sessionId': 'new-session'})
        elif action in ('tool', 'wrong-session'):
            notify('wrong' if action == 'wrong-session' else 'new-session', sessionUpdate='tool_call')
        else:
            notify('new-session', sessionUpdate='agent_message_chunk', content={'type':'text','text':'hello'})
            if action == 'cancel':
                time.sleep(30)
            elif action == 'eof':
                break
            else:
                notify('new-session', sessionUpdate='agent_message_chunk', content={'type':'text','text':'!'})
                send(id=i, result={'stopReason':'end_turn'})
"""


class AcpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.fixture = self.root / 'fixture.py'
        self.fixture.write_text(FIXTURE, encoding='utf-8')
        self.log = self.root / 'requests.jsonl'
        self.cancel = threading.Event()
        self.parts = []

    def request(self, action, agent='cursor'):
        def delta(text):
            self.parts.append(text)
            if action == 'cancel':
                self.cancel.set()
        command = (sys.executable, '-I', '-u', str(self.fixture), str(self.log), action)
        with patch.object(acp, '_launch', return_value=acp._Launch(command)):
            return acp.reply_acp(agent, [{'role': 'system', 'content': 'rules'},
                                         {'role': 'user', 'content': '/latest'}], delta, self.cancel)

    def test_only_new_sessions_in_empty_workspaces_without_client_tools(self):
        for agent, mode in [('cursor', 'ask'), ('codex', 'read-only')]:
            with self.subTest(agent=agent):
                self.assertEqual(self.request('normal', agent), 'hello!')
                frames = [json.loads(line) for line in self.log.read_text().splitlines()]
                self.assertEqual([v['method'] for v in frames],
                                 ['initialize', 'session/new', 'session/set_mode', 'session/prompt'])
                self.assertEqual(frames[0]['params']['clientCapabilities'], {})
                new = frames[1]['params']
                self.assertFalse(Path(new['cwd']).exists())
                self.assertEqual(new['mcpServers'], [])
                self.assertEqual(frames[2]['params']['modeId'], mode)
                prompt = frames[3]['params']['prompt'][0]['text']
                self.assertFalse(prompt.startswith('/'))
                self.assertIn('/latest', prompt)
                self.log.unlink()
        self.assertEqual(self.parts, ['hello', '!', 'hello', '!'])

    def test_errors_cancellation_and_early_eof_are_final_failures(self):
        for action, code in [('permission', 'ACP_TOOL_DENIED'), ('tool', 'ACP_TOOL_DENIED'),
                             ('wrong-session', 'ACP_PROTOCOL'), ('auth', 'ACP_AUTH'),
                             ('eof', 'ACP_DISCONNECTED'), ('cancel', 'CANCELLED')]:
            with self.subTest(action=action), self.assertRaises(acp.AiError) as failure:
                self.request(action)
            self.assertEqual(failure.exception.code, code)
            self.assertNotIn('private-diagnostic', str(failure.exception))

    def test_timeout_covers_handshake(self):
        with patch.object(acp, 'TIMEOUT', .25), self.assertRaises(acp.AiError) as failure:
            self.request('stall')
        self.assertEqual(failure.exception.code, 'API_TIMEOUT')

    def test_no_cli_launch_for_invalid_provider_or_context(self):
        with self.assertRaises(acp.AiError):
            acp.acp_available('other')
        with patch.object(acp, '_launch') as launch, self.assertRaises(acp.AiError):
            acp.reply_acp('cursor', [{'role': 'tool', 'content': 'invalid'}], self.parts.append, self.cancel)
        launch.assert_not_called()

    @unittest.skipUnless(os.name == 'nt', 'Windows installer layouts')
    def test_discovery_uses_package_files_and_real_runtimes(self):
        with patch.dict(os.environ, {'APPDATA': str(self.root), 'LOCALAPPDATA': str(self.root),
                                     'ProgramFiles': str(self.root)}, clear=True):
            # A launcher alone or an arbitrary executable on PATH is insufficient.
            folder = self.root / 'cursor-agent'
            folder.mkdir()
            (folder / 'agent.cmd').touch()
            self.assertFalse(acp.acp_available('cursor'))
            version = folder / 'versions/2026.11.30-0fa42'
            version.mkdir(parents=True)
            for file in ('node.exe', 'index.js'):
                (version / file).touch()
            self.assertEqual(acp._launch('cursor').command[:2], (str(version/'node.exe'), str(version/'index.js')))
            self.assertTrue(acp.acp_available('cursor', str(version)))
            self.assertFalse(acp.acp_available('cursor', str(version / 'missing')))
            node = self.root / 'nodejs/node.exe'
            node.parent.mkdir()
            node.touch()
            entry = self.root / 'npm/node_modules/@agentclientprotocol/codex-acp/dist/index.js'
            entry.parent.mkdir(parents=True)
            entry.touch()
            self.assertEqual(acp._launch('codex').command, (str(node), str(entry)))
            self.assertTrue(acp.acp_available('codex', str(entry.parents[1])))
            self.assertFalse(acp.acp_available('codex', 'relative-path'))
            custom = self.root / 'custom'
            custom.mkdir()
            exe, cli = custom / 'codex-acp-x64-windows.exe', custom / 'codex.exe'
            exe.touch()
            self.assertFalse(acp.acp_available('codex', str(custom)))
            cli.touch()
            self.assertEqual(acp._launch('codex', str(custom)), acp._Launch((str(exe),), str(cli)))
