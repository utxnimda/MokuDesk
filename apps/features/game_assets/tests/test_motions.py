from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from opendesk_worker.protocol import ProtocolError

from apps.features.game_assets.backend import catalog, companions
from apps.features.game_assets.backend.motions import motions


class MotionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def write(self, rel):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        return rel

    def check(self, model, *expected):
        result = motions(self.root, model, 0)
        self.assertEqual(result['warnings'], [])
        self.assertIsNone(result['next'])
        self.assertEqual(result['total'], len(expected))
        self.assertCountEqual([p['path'] for p in result['items']], expected)
        self.assertTrue(all(p['reason'] for p in result['items']))
        return result

    def test_multiple_characters_in_one_folder_keep_only_owned_sources(self):
        model = self.write('Wolf@Skin.FBX')
        run = self.write('Wolf@Run.fbx')
        idle = self.write('Animations/Wolf/Idle.anim')
        walk = self.write('Animations/AS_Wolf_Walk.FBX')
        pack = self.write('Wolf.psa')
        for path in ('Wolf@Skin_2.fbx', 'Wolf_2.FBX', 'Wolf_2@Run.FBX', 'Animations/Wolf_2_Run.anim',
                     'Animations/Wolf_2/Walk.anim', 'Wolf_2.psa', 'WolfKing@Attack.anim',
                     'Somebody@Attack.anim', 'Animations/Jump.anim'):
            self.write(path)
        self.check(model, run, idle, walk, pack)

    def test_distinct_formats_and_subtrees_keep_duplicate_clip_names(self):
        model = self.write('Pack/Meshes/SK_Frog.fbx')
        clips = [self.write(f'Pack/{path}') for path in (
            'Animations/Locomotion/FPP_Run.FBX', 'Animations/Combat/Attack.anim',
            'Animations/Combat/Hit/Attack.anim', 'Animations/Combat/Frog@Attack.fbx',
            'Meshes/Motion/Stand.anim', 'Clips/Frog.psa')]
        for path in ('Animations/Enemy@Attack.FBX', 'Animations/Frog@Skin.fbx',
                     'Animations/Main.controller', 'Animations/.svn/Bad.anim',
                     'Animations/Library/Nope.anim', 'Scripts/Attack.anim'):
            self.write('Pack/' + path)
        self.write('Animations/WrongProject.anim')
        self.check(model, *clips)

    def test_unreal_export_matches_skeleton_instead_of_file_prefix(self):
        base = 'Project/Saved/MokuDesk/UE/Mannequin/'
        model = self.write(base + 'SK_Manny.FBX')
        paths = [self.write(base + 'Animations/' + path)
                 for path in ('Walk.FBX', 'bc003/Walk.FBX', 'Other@Run.fbx', 'retarget/sub/Idle.FBX')]
        self.write(base + 'Animations/unrelated.anim')
        self.write(base + 'Motion/Unrelated.fbx')
        self.write('Project/Saved/MokuDesk/UE/Other/Animations/Attack.FBX')
        result = self.check(model, *paths)
        self.assertEqual({item['reason'] for item in result['items']}, {'UE Skeleton'})
        local = motions(self.root / base, 'SK_Manny.FBX', 0)
        self.assertEqual(local['total'], len(paths))

    def test_actorx_model_and_native_sequence_pack(self):
        model = self.write('Dog.psk')
        pack = self.write('Dog.PSA')
        idle = self.write('Animations/Idle.psa')
        self.check(model, pack, idle)
        self.assertEqual(companions.companions(self.root, pack, paged=True)['models'], [model])

    def test_bare_locomotion_names_only_when_a_single_family_is_present(self):
        hero = self.write('Hero.fbx')
        run = self.write('Run.fbx')
        idle = self.write('Idle.anim')
        self.check(hero, run, idle)
        self.write('Other@Skin.fbx')
        self.check(hero)

    def test_parallel_role_folders_and_prefixed_takes(self):
        model = self.write('Pack/Models/Raven/SK_Raven.FBX')
        pack = self.write('Pack/Animations/Raven/Fly.psa')
        walk = self.write('Pack/Animations/Raven/Ground/Walk.anim')
        idle = self.write('Pack/Animations/Raven@Idle.FBX')
        self.write('Pack/Animations/Frog/Jump.anim')
        self.write('Pack/Animations/Raven_2/Jump.anim')
        self.write('Pack/Animations/Jump.anim')
        self.check(model, pack, walk, idle)

    def test_prefab_and_raw_paths_scoped_to_same_game_and_root(self):
        prefix = 'Game/RawRes/Character/Monster/'
        model = self.write(prefix + 'Rat/Rat.FBX')
        attack = self.write(prefix + 'Rat/Rat@Attack.FBX')
        run = self.write(prefix + 'Rat/Rat_Run.FBX')
        clip = self.write('Game/PrefabRes/Monster/NoAvatar/Base/Rat/Animation/Attack.anim')
        self.write('Game/PrefabRes/Monster/SingleAvatar/Base/Mouse/Animation/Attack.anim')
        self.write('Other/PrefabRes/Monster/NoAvatar/Base/Rat/Animation/Attack.anim')
        self.check(model, attack, run, clip)
        self.assertEqual(companions.companions(self.root, clip, paged=True)['models'][0], model)
        self.assertEqual(motions(self.root / prefix, 'Rat/Rat.FBX', 0)['total'], 2)

    def test_costume_directory_alias_extra_and_hd_motion(self):
        model = self.write('RawRes/Character/Hero/H_Wolf_Style3/OldName_Style3_X@Skin.FBX')
        self.write('RawRes/Character/Hero/H_Wolf_Style1/Wolf.FBX')
        self.write('RawRes/Character/Hero/H_Wolf_Style1/Cat@Attack.FBX')
        self.write('RawRes/Character/Hero/H_Wolf_Style2/Wolf@OnlyOtherStyle.FBX')
        run = self.write('RawRes/Character/Hero/H_Wolf_Style1/Wolf@Run.FBX')
        walk = self.write('RawRes/Character/Hero_ExAnim/H_Wolf/H_Wolf@Walk.FBX')
        attack = self.write('PrefabRes/Hero/Base/H_Wolf/Animation/Attack.anim')
        intro = self.write('PrefabRes/HeroHD/H_Wolf/Animation/ComeIn.anim')
        self.check(model, run, walk, attack, intro)

    def test_extra_export_with_legacy_rig_name_needs_a_matching_unity_take(self):
        model = self.write('RawRes/Character/Hero/H_Bear_Style1/H_Bear_Style1@Skin.FBX')
        extra = 'RawRes/Character/Hero_ExAnim/H_Bear/'
        wave = self.write(extra + 'Wave.anim')
        source = self.write(extra + 'OldBear@Wave.FBX')
        self.write(extra + 'Other@Walk.FBX')
        self.check(model, wave, source)

    def test_player_variants_do_not_alias_an_unrelated_monster(self):
        area = 'RawRes/Character/Player/P_Wolf/'
        model = self.write(area + 'Wolf_1_Low@Skin.FBX')
        self.write(area + 'Wolf@Skin.FBX')
        self.write(area + 'M_Wolf_1@Attack.FBX')
        run = self.write(area + 'Wolf@Run.FBX')
        self.check(model, run)

    def test_two_different_skin_families_share_the_same_primary_directory(self):
        first = self.write('RawRes/Character/Hero/H_Wolf_Style1/H_Wolf_Style1@Skin.FBX')
        second = self.write('RawRes/Character/Hero/H_Wolf_Style1/Fox@Skin.FBX')
        walk = self.write('RawRes/Character/Hero/H_Wolf_Style1/Wolf@Walk.FBX')
        attack = self.write('RawRes/Character/Hero/H_Wolf_Style1/Fox@Attack.FBX')
        intro = self.write('PrefabRes/Hero/Base/H_Wolf/Animation/Intro.anim')
        self.check(first, walk, intro)
        self.check(second, attack)

    def test_more_than_128_clips_use_stable_pages_and_no_obsolete_warning(self):
        model = self.write('Robot@Skin.FBX')
        files = [self.write(f'Robot@Attack_{i}.fbx') for i in range(300)]
        self.assertFalse(companions.companions(self.root, model, paged=True)['warnings'])
        first = motions(self.root, model, 0)
        self.assertEqual(first['total'], 300)
        self.assertGreater(first['next'], 0)
        second = motions(self.root, model, first['next'])
        self.assertIsNone(second['next'])
        self.assertEqual([x['path'] for x in first['items'] + second['items']], sorted(files))
        self.assertLess(len(json.dumps(first)), 2 * 1024**2)
        self.assertEqual(motions(self.root, model, 300)['items'], [])

    def test_reject_invalid_arguments_and_skip_links_and_caches(self):
        model = self.write('Robot.FBX')
        self.write('Animations/Jump/Attack.anim')
        self.write('Animations/Temp/Idle.anim')
        for offset in (-1, '1', 1.5, True, 9999999999):
            with self.assertRaises(ProtocolError):
                motions(self.root, model, offset)
        for path in ('../Robot.FBX', 'C:/Robot.FBX', '.svn/Robot.FBX', 'Animations/Idle.anim'):
            with self.assertRaises(ProtocolError):
                motions(self.root, path, 0)
        linked = (self.root / 'Animations/Jump').lstat()
        original = catalog.is_link
        with patch.object(catalog, 'is_link', side_effect=lambda st: original(st) or os.path.samestat(st, linked)):
            result = motions(self.root, model, 0)
        self.assertEqual(result['items'], [])
        self.assertTrue(result['warnings'])

    def test_budget_cutoff_is_visible_to_user(self):
        model = self.write('Rig.FBX')
        self.write('Animations/Folder/Idle.anim')
        with patch('apps.features.game_assets.backend.motions._DEPTH', 0):
            result = motions(self.root, model, 0)
        self.assertEqual(result['items'], [])
        self.assertTrue(result['warnings'])
