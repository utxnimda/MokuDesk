import os
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from opendesk_worker.protocol import ProtocolError

from apps.features.game_assets.backend import index


class IndexTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name) / 'data'
        self.root = Path(temp.name) / 'game'
        self.root.mkdir()
        self.key = uuid4().hex
        self.store = index.Index(self.data)

    def write(self, rel):
        path = self.root / rel
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(b'asset')
        return path

    def wait(self, expected='done', key=None):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            state = self.store.status(key or self.key)
            if state['phase'] not in ('running', 'cancelling'):
                self.assertEqual(state['phase'], expected, state)
                return state
            time.sleep(.01)
        self.fail('Index task did not finish')

    def query(self, folder='', search='', category='', offset=0, limit=20):
        return self.store.query(self.key, folder, search, category, offset, limit)

    def test_snapshot_scope_counts_search_and_paging(self):
        self.assertEqual(self.store.status(self.key)['phase'], 'idle')
        with self.assertRaises(ProtocolError):
            self.query()
        self.write('模型/hero_1.PNG')
        self.write('模型/动作/Hero_2.fbx')
        self.write('模型/动作/Hero_2.fbx.meta')
        self.write('模型/heroX1.png')
        self.write('模型二/hero_1.png')
        self.write('.svn/a.png')
        self.write('Library/hero.png')
        self.write('bad.lnk')
        self.store.start(self.key, self.root)
        state = self.wait()
        self.assertEqual((state['count'], state['skipped']), (5, 3))
        self.assertGreater(state['indexedAt'], 0)
        self.store = index.Index(self.data)
        self.assertEqual(self.store.status(self.key), state)
        self.assertEqual(self.query()['counts'], {'image': 3, 'animation': 1, 'meta': 1})
        self.assertEqual(self.query('模型')['total'], 4)
        filtered = self.query('模型', 'HERO_', 'animation')
        self.assertEqual(filtered['total'], 1)
        self.assertEqual(filtered['counts'], {'image': 1, 'animation': 1, 'meta': 1})
        self.assertEqual(filtered['entries'][0]['path'], '模型/动作/Hero_2.fbx')
        self.assertEqual(filtered['entries'][0]['size'], 5)
        self.assertEqual(self.query(search='模型')['total'], 0)
        self.assertEqual(self.query(search='%')['total'], 0)
        first = self.query(limit=2)
        second = self.query(offset=2)
        self.assertEqual(first['entries'] + second['entries'], self.query()['entries'])
        self.assertEqual(self.query(offset=6)['entries'], [])

    def test_cancellation_and_failure_keep_previous_snapshot(self):
        self.write('a.png')
        self.store.start(self.key, self.root)
        previous = self.wait()
        self.write('b.png')
        gate, ready = threading.Event(), threading.Event()
        original = index.classify

        def slow(rel):
            ready.set()
            gate.wait(5)
            return original(rel)

        with patch.object(index, 'classify', slow):
            self.store.start(self.key, self.root)
            try:
                self.assertTrue(ready.wait(3))
                self.assertEqual(self.query()['total'], 1)
                with self.assertRaises(ProtocolError):
                    self.store.start(self.key, self.root)
                with self.assertRaises(ProtocolError):
                    self.store.remove(self.key)
                self.assertEqual(self.store.cancel(self.key)['phase'], 'cancelling')
            finally:
                gate.set()
            self.wait('cancelled')
        self.store.start(self.key, self.root / 'missing')
        failed = self.wait('failed')
        self.assertEqual(failed['indexedAt'], previous['indexedAt'])
        self.assertEqual(self.query()['total'], 1)
        self.store.start(self.key, self.root)
        self.assertEqual(self.wait()['indexedCount'], 2)
        self.store.remove(self.key)
        self.assertEqual(self.store.status(self.key)['phase'], 'idle')
        self.assertEqual((self.root / 'a.png').read_bytes(), b'asset')
        self.assertEqual(list(self.data.iterdir()), [])

    def test_unreadable_subtree_is_reported_and_hard_links_keep_distinct_paths(self):
        source = self.write('a.png')
        os.link(source, self.root / 'b.png')
        self.write('locked/a.png')
        real_scan = os.scandir

        def restricted(path):
            if path == self.root / 'locked':
                raise PermissionError
            return real_scan(path)

        with patch.object(index.os, 'scandir', restricted):
            self.store.start(self.key, self.root)
            state = self.wait()
        self.assertEqual((state['count'], state['skipped']), (2, 1))
        self.assertIn('1 项读取失败', state['message'])
        self.assertEqual({x['path'] for x in self.query()['entries']}, {'a.png', 'b.png'})

    def test_concurrent_roots_are_bounded_and_cancel_independently(self):
        a, b, c = (uuid4().hex for _ in range(3))
        self.write('a.png')
        gate = threading.Event()

        def wait_for_release(_):
            gate.wait(5)
            return 'image'

        with patch.object(index, 'classify', wait_for_release):
            self.store.start(a, self.root)
            self.store.start(b, self.root)
            try:
                with self.assertRaises(ProtocolError) as busy:
                    self.store.start(c, self.root)
                self.assertEqual(busy.exception.code, 'INDEX_BUSY')
                self.store.cancel(a)
            finally:
                gate.set()
            self.wait('cancelled', a)
            self.wait('done', b)
        self.store.start(c, self.root)
        self.wait('done', c)
        self.assertEqual(self.store.status(a)['indexedAt'], 0)
        self.assertEqual(self.store.status(b)['indexedCount'], 1)

    def test_empty_root_interrupted_scan_schema_and_invalid_id(self):
        self.store.start(self.key, self.root)
        self.wait()
        self.assertEqual(self.query(), {'entries': [], 'total': 0, 'counts': {}})
        with self.assertRaises(ProtocolError):
            self.store.remove('../unsafe')
        db = next(self.data.glob('*.sqlite'))
        db.with_suffix('.partial').touch()
        self.assertEqual(index.Index(self.data).status(self.key)['phase'], 'failed')
        with closing(sqlite3.connect(db)) as conn:
            conn.execute('PRAGMA user_version=2')
        with self.assertRaises(ProtocolError):
            index.Index(self.data).start(self.key, self.root)
        with self.assertRaises(ProtocolError):
            self.query()
