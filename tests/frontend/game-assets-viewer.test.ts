import { describe, expect, it, vi } from 'vitest';
import { AnimationClip, Bone, Float32BufferAttribute, Group, Mesh, MeshPhongMaterial, Texture, VectorKeyframeTrack } from 'three';
import type { LimitedHost } from '../../apps/framework/module-sdk/src/index';
import { Player } from '../../apps/features/game_assets/frontend/viewer/player';
import { matchColor, matchSurface, loadModel, neutralizeEmptyFbxTint } from '../../apps/features/game_assets/frontend/viewer/model';
import { readScene, type Nearby } from '../../apps/features/game_assets/frontend/viewer/source';

function actor() {
  const model = new Group(), bone = new Bone();
  bone.position.x = 7;
  model.add(bone);
  const clip = new AnimationClip('Move', 1, [
    new VectorKeyframeTrack(bone.uuid + '.position', [0, 1], [0, 0, 0, 2, 0, 0]),
  ]);
  const player = new Player(model);
  player.select(clip);
  return { bone, player, clip };
}

describe('scene player', () => {
  it('samples exact endpoints even when looping and restores the original pose', () => {
    const { player, bone } = actor();
    player.seek(1);
    expect(bone.position.x).toBe(2);
    player.advance(.25);
    expect(bone.position.x).toBeCloseTo(.5);
    player.select();
    expect(bone.position.x).toBe(7);
    expect(player.playing).toBe(false);
    expect(player.duration).toBe(0);
  });

  it('handles pause, rate, one-shot playback, restart and dispose', () => {
    const { player, bone, clip } = actor();
    player.select(clip, false);
    player.speed = 2;
    player.advance(.25);
    player.toggle();
    player.advance(10);
    expect(player.time).toBe(.5);
    player.toggle();
    player.advance(1);
    expect(player.playing).toBe(false);
    expect(bone.position.x).toBe(2);
    player.toggle();
    expect(player.time).toBe(0);
    expect(player.playing).toBe(true);
    player.dispose();
    expect(bone.position.x).toBe(7);
  });
});

const asset = { root: 'root', path: 'Hero.obj' };
const files: Nearby = {
  models: [], motions: [], textures: ['Textures/body.png', 'hair.tga', 'Textures/hair.tga'],
  materials: [{ name: 'Body', aliases: ['Body', 'Material 1'], main: 'Textures/body.png' }], warnings: [],
};

describe('viewer data', () => {
  it('keeps a diffuse texture visible on a mesh with an empty FBX vertex color channel', () => {
    const mat = new MeshPhongMaterial({ map: new Texture(), vertexColors: true });
    const mesh = new Mesh(undefined, mat);
    const rgb = new Float32BufferAttribute([0, 0, 0, 0, 0, 0], 3);
    mesh.geometry.setAttribute('uv', new Float32BufferAttribute([0, 0, 1, 1], 2));
    mesh.geometry.setAttribute('color', rgb);
    neutralizeEmptyFbxTint(mesh);
    expect([...rgb.array]).toEqual([1, 1, 1, 1, 1, 1]);
    expect(mat.vertexColors).toBe(true);
    rgb.setXYZ(0, 0, 0, 0);
    rgb.setXYZ(1, 0, 0, 0.25);
    neutralizeEmptyFbxTint(mesh);
    expect([...rgb.array]).toEqual([0, 0, 0, 0, 0, 0.25]);
    mat.map = null;
    rgb.setXYZ(1, 0, 0, 0);
    neutralizeEmptyFbxTint(mesh);
    expect([...rgb.array]).toEqual([0, 0, 0, 0, 0, 0]);
  });

  it('uses material aliases and unique texture stems, rejecting ambiguous matches', () => {
    expect(matchSurface(files, 'material 1', '')).toEqual(files.materials[0]);
    expect(matchSurface(files, '', 'BODY.tga')).toEqual(files.materials[0]);
    expect(matchColor(files, '', 'BODY.dds', 'hero@Skin.fbx')).toBe('Textures/body.png');
    expect(matchColor(files, '', 'hair.tga', 'hero@Skin.fbx')).toBeUndefined();
  });

  it('parses OBJ locally with material color and opacity, without fetching its mtllib', async () => {
    const raw = 'mtllib ../ignored.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nusemtl Blue\nf 1 2 3\n';
    const callWorker = vi.fn().mockResolvedValue({ data: btoa(raw), size: raw.length, stamp: 'v1' });
    const model = await loadModel({ callWorker } as unknown as LimitedHost, asset, {
      ...files, materials: [{ name: 'Blue', aliases: ['Blue'], color: [0, 0, 1, .6] }],
    }, new AbortController().signal);
    expect(callWorker).toHaveBeenCalledOnce();
    expect(model.triangles).toBe(1);
    expect(model.materials[0].color.getHex()).toBe(0x0000ff);
    expect(model.materials[0].opacity).toBeCloseTo(.6);
    expect(model.materials[0].transparent).toBe(true);
    const cleanup = vi.spyOn(model.materials[0], 'dispose');
    model.dispose();
    expect(cleanup).toHaveBeenCalledOnce();
  });

  it('reassembles the same version and rejects changed or truncated packets', async () => {
    const block = 768 * 1024, size = block + 1;
    const first = { data: btoa('a'.repeat(block)), size, stamp: 'v1' };
    const last = { data: btoa('b'), size, stamp: 'v1' };
    const callWorker = vi.fn();
    const read = () => readScene({ callWorker } as unknown as LimitedHost, asset, new AbortController().signal);
    callWorker.mockResolvedValueOnce(first).mockResolvedValueOnce(last);
    expect(new Uint8Array(await read())[block]).toBe(98);
    expect(callWorker).toHaveBeenLastCalledWith('gameassets.scene.chunk', { ...asset, stamp: 'v1', offset: block });
    callWorker.mockResolvedValueOnce(first).mockResolvedValueOnce({ ...last, stamp: 'v2' });
    await expect(read()).rejects.toThrow(/版本/);
    callWorker.mockResolvedValueOnce(last);
    await expect(read()).rejects.toThrow(/长度/);
  });

  it('stops reading on a closed preview', async () => {
    const controller = new AbortController();
    const callWorker = vi.fn().mockImplementation(async () => {
      controller.abort();
      return { size: 1, data: btoa('v'), stamp: 'v1' };
    });
    const host = { callWorker } as unknown as LimitedHost;
    await expect(readScene(host, asset, controller.signal)).rejects.toMatchObject({ name: 'AbortError' });
    await expect(readScene(host, asset, controller.signal)).rejects.toMatchObject({ name: 'AbortError' });
    expect(callWorker).toHaveBeenCalledOnce();
  });
});
