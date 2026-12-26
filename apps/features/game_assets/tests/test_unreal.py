import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from opendesk_worker.protocol import ProtocolError

from apps.features.game_assets.backend import catalog, library, service
from apps.features.game_assets.backend.motions import motions
from apps.features.game_assets.backend.unreal import resolve_export, validate_motion
from apps.features.game_assets.tools import export_unreal


class _Asset:
    def __init__(self, package: str, skeleton: str):
        self.package_name = package
        self.rig = skeleton

    def get_path_name(self):
        return self.package_name + '.' + self.package_name.split('/')[-1]

    def get_editor_property(self, key):
        assert key == 'skeleton'
        return SimpleNamespace(get_path_name=lambda: self.rig)

    def get_tag_value(self, key):
        assert key == 'Skeleton'
        return f"/Script/Engine.Skeleton'{self.rig}'"

    def get_asset(self):
        return self


class _Mesh(_Asset):
    pass


class _Clip(_Asset):
    pass


class UnrealTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / 'Demo'
        self.model = 'Demo/Content/角色/SK_Mage.uasset'
        self.output = 'Demo/Saved/MokuDesk/UE/角色/SK_Mage/SK_Mage.fbx'
        self.folder = (self.root / self.output).parent
        self.manifest = self.folder / 'MokuDesk.ue.json'
        rig = '/Game/Rig/SK.SK'
        self.mesh = _Mesh('/Game/角色/SK_Mage', rig)
        self.clips = [_Clip('/Game/Act/A_Run', rig), _Clip('/Game/Old/A_Run', rig),
                      _Clip('/Game/Other/Hero_Idle', rig), _Clip('/Game/Mage/A_Attack', '/Game/R.R'),
                      _Clip('/Plugin/Unused', rig)]
        for asset in [self.mesh, *self.clips[:-1]]:
            path = self.project / 'Content' / (asset.package_name[6:] + '.uasset')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'saved source')
        ue = self.ue = MagicMock()
        ue.Paths.convert_relative_path_to_full.return_value = str(self.project)
        ue.SkeletalMesh = _Mesh
        ue.AnimSequence = _Clip
        ue.EditorUtilityLibrary.get_selected_assets.return_value = [self.mesh]
        ue.AssetRegistryHelpers.get_asset_registry().get_assets_by_class.return_value = self.clips
        ue.AssetExportTask.side_effect = lambda: SimpleNamespace(errors=[])
        ue.ScopedSlowTask.return_value.__enter__.return_value.should_cancel.return_value = False

        def export(task):
            self.assertFalse(task.replace_identical)
            self.assertTrue(task.automated)
            self.assertFalse(task.prompt)
            Path(task.filename).write_bytes(b'FBXHeaderExtension: {\nFBXVersion: 7400\n}\n'
                                            + task.object.get_path_name().encode('utf-8'))
            return True

        ue.Exporter.run_asset_export_task.side_effect = export

    def test_service_reaches_export_from_source_and_rechecks_before_reading(self):
        export_unreal.run(self.ue)
        with patch.object(library, 'discover', return_value=[]):
            api = service.Assets(self.root / 'state')
        key = api.call('add', {'path': str(self.project)})['id']
        scene = api.call('scene.files', dict(root=key, path=self.model.removeprefix('Demo/')))
        self.assertEqual(scene['entry']['path'], self.model.removeprefix('Demo/'))
        self.assertEqual(scene['scene'], self.output.removeprefix('Demo/'))
        listing = api.call('scene.motions', dict(root=key, path=scene['scene'], offset=0))
        self.assertEqual(listing['total'], 3)
        clip = next(row['path'] for row in listing['items'] if row['path'].endswith('Hero_Idle.fbx'))
        params = dict(root=key, path=clip, stamp='', offset=0)
        self.assertGreater(api.call('scene.chunk', params)['size'], 0)
        (self.project / 'Content/Other/Hero_Idle.uasset').write_bytes(b'changed')
        with self.assertRaisesRegex(ProtocolError, '动作或预览已变化'):
            api.call('scene.chunk', params)

    def test_project_skeleton_identity_and_duplicate_names(self):
        self.clips[0].get_tag_value = lambda name: ''
        self.clips[3].get_tag_value = lambda name: self.clips[1].get_tag_value(name)  # Stale tag.
        export_unreal.run(self.ue)
        self.assertEqual(resolve_export(self.root, self.model), self.output)
        record = json.loads(self.manifest.read_text(encoding='utf-8'))
        rows = record['motions']
        self.assertEqual({r['package'] for r in rows}, {x.package_name for x in self.clips[:3]})
        self.assertEqual(len(list(self.folder.glob('Animations/*/A_Run.fbx'))), 2)
        self.assertTrue((self.folder / 'Animations/Hero_Idle.fbx').is_file())
        self.assertEqual(self.ue.Exporter.run_asset_export_task.call_count, 4)
        self.assertEqual(self.ue.AnimSequenceExporterFBX.call_count, 3)
        self.assertEqual(self.ue.SkeletalMeshExporterFBX.call_count, 1)
        listing = motions(self.root, self.output, 0)
        self.assertEqual(listing['total'], 3)
        for item in listing['items']:
            self.assertEqual(item['reason'], 'UE Skeleton')
            validate_motion(self.root, item['path'])

    def test_stale_clips_checked_only_when_selected(self):
        export_unreal.run(self.ue)
        output = (self.folder / 'Animations/Hero_Idle.fbx').relative_to(self.root).as_posix()
        validate_motion(self.root, output)
        (self.project / 'Content/Other/Hero_Idle.uasset').write_bytes(b'changed')
        self.assertEqual(resolve_export(self.root, self.model), self.output)
        with self.assertRaisesRegex(ProtocolError, '动作或预览已变化'):
            validate_motion(self.root, output)
        validate_motion(self.folder, 'Animations/Hero_Idle.fbx')
        validate_motion(self.root, self.output)
        validate_motion(self.root, 'Other/Animations/Run.fbx')
        export_unreal.run(self.ue)
        (self.root / output).write_bytes(b'changed')
        with self.assertRaisesRegex(ProtocolError, '动作或预览已变化'):
            validate_motion(self.root, output)

    def test_clip_source_cannot_escape_or_point_to_non_packages(self):
        export_unreal.run(self.ue)
        output = (self.folder / 'Animations/Hero_Idle.fbx').relative_to(self.root).as_posix()
        record = json.loads(self.manifest.read_text(encoding='utf-8'))
        entry = next(row for row in record['motions'] if row['output'].endswith('Hero_Idle.fbx'))
        for package in ('/Game/../../Other/Hero_Idle', '/Game/C:/Hero_Idle', '/Game//Hero_Idle',
                        '/Game/Hero_Idle.txt', '/Game/Another', '/Engine/Hero_Idle'):
            entry['package'] = package
            self.manifest.write_text(json.dumps(record), encoding='utf-8')
            with self.assertRaises(ProtocolError):
                validate_motion(self.root, output)
        entry['package'] = self.clips[2].package_name
        record['motions'].append(entry)
        self.manifest.write_text(json.dumps(record), encoding='utf-8')
        with self.assertRaisesRegex(ProtocolError, '清单'):
            validate_motion(self.root, output)

    def test_reexport_keeps_the_old_snapshot_and_removes_obsolete_clips_from_discovery(self):
        export_unreal.run(self.ue)
        del self.clips[1:]
        export_unreal.run(self.ue)
        self.assertEqual(resolve_export(self.root, self.model), self.output)
        self.assertEqual(list(self.folder.glob('Animations/**/*.fbx')), [self.folder / 'Animations/A_Run.fbx'])
        history = self.project / 'Saved/MokuDesk/History'
        self.assertEqual(len(list(history.glob('*/Animations/**/*.fbx'))), 3)

    def test_export_failure_cancellation_and_foreign_files_leave_previous_result_intact(self):
        export_unreal.run(self.ue)
        previous = self.manifest.read_bytes()
        extra = self.folder / 'keep.txt'
        extra.write_text('user file')
        with self.assertRaises(ValueError):
            export_unreal.run(self.ue)
        self.assertEqual(extra.read_text(), 'user file')
        progress = self.ue.ScopedSlowTask.return_value.__enter__.return_value
        progress.should_cancel.return_value = True
        with self.assertRaisesRegex(RuntimeError, '取消'):
            export_unreal.run(self.ue)
        self.ue.Exporter.run_asset_export_task.side_effect = lambda task: False
        with self.assertRaisesRegex(RuntimeError, '导出失败'):
            export_unreal.run(self.ue)
        self.assertEqual(self.manifest.read_bytes(), previous)
        self.assertEqual(resolve_export(self.root, self.model), self.output)

    def test_dirty_assets_foreign_mounts_and_bad_names_are_rejected(self):
        self.ue.EditorLoadingAndSavingUtils.get_dirty_content_packages.return_value = [
            SimpleNamespace(get_path_name=lambda: self.clips[0].package_name)]
        with self.assertRaisesRegex(ValueError, '保存'):
            export_unreal.run(self.ue)
        self.assertFalse(self.folder.exists())
        for name in ('/Game/../Escape', '/Engine/Other', '/Game//tmp', '/Game/CON', '/Game/C:/bad'):
            with self.assertRaises(ValueError):
                export_unreal._package_path(name)

    def test_rejects_stale_source_or_output(self):
        export_unreal.run(self.ue)
        (self.root / self.model).write_bytes(b'changed')
        with self.assertRaisesRegex(ProtocolError, '变化'):
            resolve_export(self.root, self.model)
        export_unreal.run(self.ue)
        (self.root / self.output).write_bytes(b'tampered')
        with self.assertRaisesRegex(ProtocolError, '变化'):
            resolve_export(self.root, self.model)

    def test_malformed_manifest_missing_export_and_traversal(self):
        for bad in (self.model, '../Other.uasset', 'Other.uasset', self.model + '.fbx'):
            with self.assertRaises(ProtocolError):
                resolve_export(self.root, bad)
        export_unreal.run(self.ue)
        with self.assertRaises(ProtocolError):
            resolve_export(self.project / 'Content', '角色/SK_Mage.uasset')
        record = json.loads(self.manifest.read_text(encoding='utf-8'))
        for field, value in [('schemaVersion', True), ('schemaVersion', 2), ('package', '/Game/Another'),
                             ('output', '../../Outside.fbx')]:
            self.manifest.write_text(json.dumps({**record, field: value}), encoding='utf-8')
            with self.assertRaisesRegex(ProtocolError, '清单'):
                resolve_export(self.root, self.model)
        for data in (b'{', bytes(4 * 1024**2 + 1)):
            self.manifest.write_bytes(data)
            with self.assertRaisesRegex(ProtocolError, '清单'):
                resolve_export(self.root, self.model)

    def test_ignores_reparse_points_along_every_path(self):
        export_unreal.run(self.ue)
        original = catalog.is_link
        for path in (self.project / 'Content', self.project / 'Saved', self.manifest, self.root / self.output):
            expected = path.lstat()
            with patch.object(catalog, 'is_link', side_effect=lambda st: original(st) or os.path.samestat(st, expected)):
                with self.assertRaisesRegex(ProtocolError, '链接'):
                    resolve_export(self.root, self.model)
