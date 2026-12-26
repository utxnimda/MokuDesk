import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from opendesk_worker.protocol import ProtocolError, Request
from opendesk_worker.registry import MethodRegistry

from apps.features.game_assets.backend import catalog, library, service


class ServiceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / 'state'
        self.source = Path(tmp.name) / 'Demo'
        self.source.mkdir()
        with patch.object(library, 'discover', return_value=[]):
            self.api = service.Assets(self.data)
        self.key = self.api.call('add', {'path': str(self.source)})['id']

    def listing(self, **kwargs):
        params = dict(root=self.key, folder='', search='', category='', offset=0, mode='live')
        return self.api.call('list', {**params, **kwargs})

    def file_call(self, op, rel, **kwargs):
        return self.api.call(op, dict(root=self.key, path=rel, **kwargs))

    def test_registration_is_lazy_and_has_exact_manifest_methods(self):
        reg = MethodRegistry()
        with patch.dict(os.environ, {'OPENDESK_MODULE_DATA_DIR': ''}):
            service.register(reg)
        manifest = json.loads((Path(__file__).resolve().parents[1] / 'manifest.json').read_text(encoding='utf8'))
        self.assertEqual(reg.capabilities, sorted(manifest['methods']))
        with patch.dict(os.environ, {'OPENDESK_MODULE_DATA_DIR': str(self.data)}):
            roots = reg.dispatch(Request('req1', 'gameassets.roots', {})).value
            self.assertEqual(roots[0]['id'], self.key)
            with self.assertRaises(ProtocolError) as raised:
                reg.dispatch(Request('req2', 'gameassets.roots', {'unexpected': True}))
            self.assertEqual(raised.exception.request_id, 'req2')

    def test_live_search_categories_pagination_and_meta(self):
        for i in range(52):
            (self.source / f'Icon_{i:02}.PNG').touch()
        (self.source / '角色').mkdir()
        (self.source / '.svn').mkdir()
        (self.source / '跳转.lnk').touch()
        (self.source / 'walk@idle.fbx').touch()
        item = self.source / '技能.prefab'
        item.write_text('%YAML 1.1\n--- !u!1 &0\nGameObject:\n  m_Name: Skill\n')
        guid = 'abcd' * 8
        (self.source / '技能.prefab.meta').write_text(f'fileFormatVersion: 2\nguid: {guid}\n')
        listing = self.listing()
        self.assertEqual(listing['total'], 56)
        self.assertEqual(listing['entries'][0]['path'], '角色')
        self.assertEqual(listing['counts'], dict(folder=1, animation=1, prefab=1, image=52, meta=1))
        self.assertEqual(listing['skipped'], 2)
        self.assertEqual(len(self.listing(offset=48)['entries']), 8)
        self.assertEqual(self.listing(search='ICON_0', category='image')['total'], 10)
        detail = self.file_call('preview', item.name)
        self.assertEqual(detail['entry']['guid'], guid)
        self.assertEqual(detail['content']['facts']['名称'], 'Skill')
        self.assertEqual(catalog.classify('Motions/Rig.fbx'), 'animation')
        self.assertEqual(catalog.classify('Models/Rig.fbx'), 'model')

    def test_single_series_links_go_to_real_project_directories(self):
        for child in ('North', 'South', 'Shared', '.svn'):
            (self.source / 'Series' / child).mkdir(parents=True)
        listing = self.listing()
        self.assertEqual(listing['total'], 1)
        self.assertEqual(listing['shortcuts'], ['Series/North', 'Series/Shared', 'Series/South'])
        self.assertEqual(self.listing(search='Series')['shortcuts'], [])
        self.assertEqual(self.listing(folder='Series')['total'], 3)

    def test_junction_is_a_jump_only_to_another_registered_physical_folder(self):
        target = self.source.parent / 'Shared'
        (target / 'Meshes').mkdir(parents=True)
        (self.source / 'Alias').mkdir()
        with patch.object(catalog, '_junction', return_value=True), patch.object(
                catalog.os, 'readlink', return_value=str(target / 'Meshes')):
            row = self.listing()['entries'][0]
            self.assertTrue(row['junction'])
            with self.assertRaises(ProtocolError) as error:
                self.file_call('destination', 'Alias')
            self.assertEqual(error.exception.code, 'UNKNOWN_DESTINATION')
            shared = self.api.call('add', {'path': str(target)})
            self.assertEqual(self.file_call('destination', 'Alias'), {'root': shared['id'], 'folder': 'Meshes'})
            with patch.object(catalog.os, 'readlink', return_value=r'\\network\share\Meshes'):
                with self.assertRaises(ProtocolError):
                    self.file_call('destination', 'Alias')
        with self.assertRaises(ProtocolError):
            self.file_call('destination', 'Alias')

    def test_rejects_unregistered_unsafe_or_ambiguous_paths(self):
        for text in ('', '.', '..', 'x/../a', '/a', 'C:/data', 'NUL.png', 'a.txt:x', 'file.',
                     '\\\\remote\\share\\file', 'a\\b', 'dir//file', 'temp/secret.txt', '.svn/wc.db'):
            with self.subTest(text=text), self.assertRaises(ProtocolError):
                self.file_call('preview', text)
        for value in ('', '..', str(self.source.anchor), str(self.source), str(self.data), str(self.data.parent)):
            with self.subTest(value=value), self.assertRaises(ProtocolError):
                self.api.call('add', {'path': value})
        for invalid in (dict(root='other'), dict(search=[]), dict(offset=True), dict(category={}),
                        dict(mode='full'), dict(category='invalid'), dict(folder='../outside')):
            with self.assertRaises(ProtocolError):
                self.listing(**invalid)
        (self.source / 'escape.lnk').touch()
        with self.assertRaises(ProtocolError):
            self.file_call('reveal', 'escape.lnk')
        with patch.object(catalog, 'is_link', return_value=True):
            with self.assertRaises(ProtocolError):
                self.listing()
        self.assertTrue(catalog.is_link(type('Info', (), {'st_mode': stat.S_IFDIR,
                                                         'st_file_attributes': stat.FILE_ATTRIBUTE_REPARSE_POINT})))

    def test_star_persistence_stale_files_and_remove_only_forgets_location(self):
        folder = self.source / 'maps'
        folder.mkdir()
        (folder / 'area.umap').write_bytes(b'data')
        self.file_call('star', 'maps', enabled=True)
        self.file_call('star', 'maps/area.umap', enabled=True)
        self.api = service.Assets(self.data)
        self.assertEqual(self.listing(mode='stars')['total'], 2)
        folder.rename(self.source / 'renamed')
        self.assertTrue(all(x['missing'] for x in self.listing(mode='stars')['entries']))
        self.file_call('star', 'maps', enabled=False)
        self.assertEqual(self.listing(mode='stars')['total'], 1)
        self.assertEqual(self.api.call('remove', dict(root=self.key)), [])
        self.assertEqual((self.source / 'renamed/area.umap').read_bytes(), b'data')
        self.assertEqual(service.Assets(self.data).call('roots', {}), [])

    def test_corrupt_or_future_config_never_reset(self):
        for text in ('{}', 'bad', '{"schemaVersion":2,"roots":[]}', '{"schemaVersion":1,"roots":[null]}'):
            file = self.data / 'library.json'
            file.write_text(text)
            with self.assertRaises(ProtocolError):
                service.Assets(self.data)
            self.assertEqual(file.read_text(), text)

    def test_broken_write_does_not_change_favourites(self):
        (self.source / 'x.png').touch()
        with patch.object(library, 'write_json', side_effect=library.AiError('CONFIG_SAVE', 'fail')):
            with self.assertRaises(ProtocolError):
                self.file_call('star', 'x.png', enabled=True)
        self.assertEqual(self.api.call('roots', {})[0]['stars'], [])
