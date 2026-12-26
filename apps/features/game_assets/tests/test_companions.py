from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from opendesk_worker.protocol import ProtocolError

from apps.features.game_assets.backend import catalog
from apps.features.game_assets.backend.companions import companions


class CompanionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def write(self, rel: str, data: str = '') -> str:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data, encoding='utf-8')
        return rel

    def test_skin_variants_and_action_resolve_each_other_by_family(self):
        model = self.write('角色/King@Skin.FBX')
        extra = self.write('角色/King@skin_02.fbx')
        run = self.write('角色/King@Run.fbx')
        walk = self.write('角色/Animation/King@Walk.FBX')
        self.write('角色/Other@Skin.fbx')
        self.write('角色/Other@Run.fbx')
        self.assertEqual(catalog.classify(model), 'model')
        self.assertEqual(catalog.classify(extra), 'model')
        self.assertEqual(catalog.classify('King@SkinAttack.fbx'), 'animation')
        self.assertEqual(catalog.classify(run), 'animation')
        for asset in (model, run, walk):
            result = companions(self.root, asset)
            self.assertEqual(result['models'], [model, extra])
            self.assertEqual(set(result['motions']), {run, walk})
        self.assertEqual(companions(self.root, extra)['models'][0], extra)

    def test_clip_prefers_a_skin_over_a_static_prop_or_separate_weapon(self):
        prop = self.write('角色/A.obj')
        self.write('角色/Hero@Skin_asWeapon.fbx')
        hero = self.write('角色/Hero@Skin.fbx')
        clip = self.write('角色/Animation/Idle.anim')
        self.assertEqual(companions(self.root, clip)['models'][0], hero)
        self.assertEqual(companions(self.root, prop)['models'][0], prop)

    def test_raw_model_and_prefab_animation_pair_across_project_folders_only(self):
        model = self.write('Demo/RawRes/Character/Monster/Crab/Crab.FBX')
        attack = self.write('Demo/PrefabRes/Monster/SingleAvatar/Base/Crab/Animation/Attack.anim')
        self.write('Test/RawRes/Character/Monster/Crab/Crab.FBX')
        self.write('Demo/PrefabRes/Monster/SingleAvatar/Base/Dog/Animation/Bark.anim')
        self.assertEqual(companions(self.root, model)['motions'], [attack])
        self.assertEqual(companions(self.root, attack)['models'], [model])
        narrower_root = self.root / 'Demo/RawRes'
        self.assertEqual(companions(narrower_root, 'Character/Monster/Crab/Crab.FBX')['motions'], [])

    def test_hero_costume_reuses_base_and_extra_actions_within_same_role(self):
        model = self.write('RawRes/Character/Hero/Scout_Style1/Scout.FBX')
        skin = self.write('RawRes/Character/Hero/Scout_Style3/Scout_Style3@Skin_G2.FBX')
        run = self.write('RawRes/Character/Hero/Scout_Style1/Scout@Run.FBX')
        extra = self.write('RawRes/Character/Hero_ExAnim/Scout/Scout@Wave.FBX')
        attack = self.write('PrefabRes/Hero/Base/Scout/Animation/Attack.anim')
        self.assertEqual(catalog.classify(skin), 'model')
        result = companions(self.root, skin)
        self.assertEqual(result['models'], [skin])
        self.assertEqual(set(result['motions']), {run, extra, attack})
        self.assertEqual(companions(self.root, extra)['models'], [model])
        self.assertEqual(companions(self.root, attack)['models'], [model])

    def test_renamed_unity_texture_is_explicitly_marked_as_inferred(self):
        model = self.write('Crate.FBX')
        self.write('Materials/Crate.mat', f'- _MainTex:\n  m_Texture: {{guid: {"f"*32}}}')
        texture = self.write('Materials/txt_Crate.tga')
        result = companions(self.root, model)
        self.assertEqual(result['materials'][0]['main'], texture)
        self.assertIn('推测', result['warnings'][0])

    def test_unity_importer_aliases_colors_and_paired_texture_guids(self):
        model = self.write('Oak.FBX')
        self.write('Oak.FBX.meta', f'''ModelImporter:
  externalObjects:
  - first:
      type: UnityEngine:Material
      name: Material #34
    second: {{fileID: 2100000, guid: {'a'*32}, type: 2}}
''')
        mat = self.write('Materials/Bark.mat', f'''Material:
  m_Name: Oak brown
  m_SavedProperties:
    m_TexEnvs:
    - _MainTex:
        m_Texture: {{guid: {'b'*32}}}
    - _BumpMap:
        m_Texture: {{guid: {'c'*32}}}
    - _EmissionMap:
        m_Texture: {{guid: {'d'*32}}}
    m_Colors:
    - _Color: {{r: 0.15, g: 1.2, b: 0, a: 0.8}}
''')
        self.write(mat + '.meta', 'guid: ' + 'a'*32)
        for k in 'bcd':
            rel = self.write(f'Textures/{k}.tga')
            self.write(rel + '.meta', 'guid: ' + k*32)
        result = companions(self.root, model)
        self.assertEqual(result['warnings'], [])
        self.assertEqual(result['materials'], [{
            'name': 'Oak brown', 'aliases': ['Bark', 'Oak brown', 'Material #34'],
            'color': [0.15, 1., 0., 0.8], 'main': 'Textures/b.tga',
            'normal': 'Textures/c.tga', 'emissive': 'Textures/d.tga',
        }])
        self.write('Textures/duplicate.png')
        self.write('Textures/duplicate.png.meta', 'guid: ' + 'b'*32)
        duplicate = companions(self.root, model)
        self.assertNotIn('main', duplicate['materials'][0])
        self.assertTrue(duplicate['warnings'])

    def test_obj_named_library_including_spaces_and_unsafe_references(self):
        model = self.write('Tree/Oak.obj', 'mtllib ./Materials/Oak colors.mtl\nmtllib ../outside.mtl')
        self.write('outside.mtl', 'newmtl unwanted\nKd 1 1 1')
        self.write('Tree/Materials/Oak colors.mtl', '''newmtl Leaves
Kd 0.4 0.5 0.1
Tr 0.25
map_Kd Textures/leaf color.png
map_Ke https://example.invalid/leaf.png
map_Bump ../normal.png
newmtl Bark
Kd nan inf 0.1
d 1
''')
        image = self.write('Tree/Textures/leaf color.png')
        self.write('Tree/Textures/leaf.png')
        self.write('Tree/Textures/normal.png')
        result = companions(self.root, model)
        self.assertEqual(result['materials'], [
            dict(name='Leaves', aliases=['Leaves'], color=[0.4, 0.5, 0.1, 1.], main=image, opacity=.75),
            dict(name='Bark', aliases=['Bark'], opacity=1.),
        ])
        self.assertTrue(result['warnings'])
        json.dumps(result, allow_nan=False)

    def test_no_escape_through_invalid_segments_or_reparse_directories(self):
        model = self.write('Oak.obj')
        self.write('Oak.mtl', 'newmtl Oak\nmap_Kd hidden.png')
        self.write('Materials/hidden.png')
        for bad in ('../Oak.obj', 'X:/Oak.obj', '.svn/Oak.obj', 'Oak.mtl'):
            with self.assertRaises(ProtocolError):
                companions(self.root, bad)
        linked = (self.root / 'Materials').lstat()
        original = catalog.is_link
        with patch.object(catalog, 'is_link', side_effect=lambda st: original(st) or os.path.samestat(st, linked)):
            result = companions(self.root, model)
        self.assertEqual(result['textures'], [])
        self.assertNotIn('main', result['materials'][0])
        self.assertTrue(result['warnings'])

    def test_large_folders_have_bounded_results(self):
        selected = self.write('Robot@Skin.fbx')
        for i in range(130):
            self.write(f'Robot@Walk{i}.fbx')
        result = companions(self.root, selected)
        self.assertEqual(len(result['motions']), 128)
        self.assertTrue(result['warnings'])
