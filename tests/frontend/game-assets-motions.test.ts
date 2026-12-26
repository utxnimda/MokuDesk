import { describe, expect, it, vi } from 'vitest';
import { AnimationClip, Bone, Group, VectorKeyframeTrack } from 'three';
import type { LimitedHost } from '../../apps/framework/module-sdk/src/index';
import { discoverMotions, fileChoice, useMotions } from '../../apps/features/game_assets/frontend/viewer/motions';
import { skinColor } from '../../apps/features/game_assets/frontend/viewer/model';
import { Player } from '../../apps/features/game_assets/frontend/viewer/player';

const source = { root: 'one', path: 'Fox@Skin.fbx' };
const host = (callWorker: ReturnType<typeof vi.fn>) => ({ callWorker } as unknown as LimitedHost);
const item = (path: string) => ({ path, reason: '同目录' });
const page = (...paths: string[]) => ({ items: paths.map(item), warnings: [], next: null, total: paths.length });

function deferred() {
  let resolve!: (value: unknown) => void, reject!: (err: Error) => void;
  const promise = new Promise((ok, fail) => { resolve = ok; reject = fail; });
  return { promise, resolve, reject };
}

function rig() {
  const tree = new Group(), bone = new Bone();
  bone.name = 'Limb';
  tree.add(bone);
  tree.animations.push(new AnimationClip('Run', 1, [
    new VectorKeyframeTrack('Limb.position', [0, 1], [0, 0, 0, 5, 2, 0]),
  ]));
  return tree;
}

describe('automatic motion catalog', () => {
  it('fetches subsequent pages as metadata and preserves same-name sources', async () => {
    const call = vi.fn().mockResolvedValueOnce({ ...page('Fox@Run.FBX'), next: 1, total: 3 })
      .mockResolvedValueOnce({ ...page('Run.anim', 'Animations/Run.anim'), total: 3 });
    const session = useMotions(host(call), vi.fn());
    session.start(source, rig());
    await vi.waitFor(() => expect(session.listing.value).toBe(false));
    expect(call.mock.calls).toEqual([['gameassets.scene.motions', { ...source, offset: 0 }],
      ['gameassets.scene.motions', { ...source, offset: 1 }]]);
    expect(session.choices.value.map(c => c.format)).toEqual(['内置', 'FBX', 'Unity', 'Unity']);
    expect(session.choices.value.every(c => c.name === 'Run')).toBe(true);
    expect(new Set(session.choices.value.map(c => c.id)).size).toBe(4);
    expect(fileChoice({ ...source, path: 'Animations/Fly.fbx' }, 'UE Skeleton').format).toBe('UE · FBX');
    session.reset();
  });

  it('stops on invalid cursors, a changing directory or duplicate rows', async () => {
    for (const last of [{ ...page('Run.anim'), next: 0 }, page('Run.anim'), { ...page('Idle.anim'), total: 2 }]) {
      const call = vi.fn().mockResolvedValueOnce({ ...page('Idle.anim'), next: 1, total: 2 })
        .mockResolvedValueOnce(last);
      const append = vi.fn();
      await expect(discoverMotions(host(call), source, new AbortController().signal, append)).rejects.toThrow(/目录/);
      expect(append).toHaveBeenCalledTimes(1);
    }
  });

  it('does not append a previous model’s late result or issue another page after disposal', async () => {
    const first = deferred();
    const call = vi.fn().mockReturnValueOnce(first.promise).mockResolvedValueOnce(page('New.anim'));
    const session = useMotions(host(call), vi.fn());
    session.start(source, rig());
    session.start({ ...source, path: 'New.fbx' }, new Group());
    first.resolve({ ...page('Old.anim'), next: 1, total: 2 });
    await vi.waitFor(() => expect(session.listing.value).toBe(false));
    expect(session.choices.value.map(c => c.name)).toEqual(['New']);
    expect(call).toHaveBeenCalledTimes(2);
    session.reset();
    expect(session.choices.value).toHaveLength(0);
  });

  it('keeps the playing clip after failed binding and ignores superseded I/O', async () => {
    const late = deferred();
    const call = vi.fn().mockResolvedValueOnce(page('Broken.anim', 'Late.anim'))
      .mockRejectedValueOnce(new Error('文件损坏')).mockReturnValueOnce(late.promise);
    const tree = rig(), player = new Player(tree);
    const apply = vi.fn((clip) => player.select(clip?.clip));
    const session = useMotions(host(call), apply);
    session.start(source, tree);
    await session.select('internal:0');
    player.seek(.5);
    expect(tree.children[0].position.x).toBe(2.5);
    await session.select('one/Broken.anim');
    expect(session.problem.value).toContain('文件损坏');
    expect(session.selected.value).toBe('internal:0');
    expect(player.playing).toBe(true);
    expect(player.time).toBe(.5);
    const pending = session.select('one/Late.anim');
    expect(session.pending.value).toBe('one/Late.anim');
    await session.select('');
    late.reject(new Error('过期'));
    await pending;
    expect(session.problem.value).toBe('');
    expect(player.playing).toBe(false);
    expect(tree.children[0].position.x).toBe(0);
    expect(apply).toHaveBeenCalledTimes(2);
    session.reset();
    player.dispose();
  });

  it('matches only explicitly referenced albedo variants for the same skin and meshes', () => {
    const body = 'Fox_Style2_X_A_def.png', other = 'Fox_Style2_X_B_def.png';
    const assets = { textures: [body, other], models: [], motions: [], warnings: [], materials: [] };
    const match = (refs: string[], meshes = ['Fox_Style2_X_Head', 'Fox_Style2_X_Body']) =>
      skinColor(assets, new Set(refs), 'Fox_Style2_X@Skin.fbx', meshes);
    expect(match([body, 'Fox_Style2_X_A_ramp.png'])).toBe(body);
    expect(match([])).toBeUndefined();
    expect(match([body], ['Fox_Weapon'])).toBeUndefined();
    expect(match([body, other])).toBeUndefined();
  });
});
