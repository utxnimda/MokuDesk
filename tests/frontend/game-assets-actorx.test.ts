import { describe, expect, it, vi } from 'vitest';
import { SkinnedMesh, Vector3 } from 'three';
import type { LimitedHost } from '../../apps/framework/module-sdk/src/index';
import { parsePsa, parsePsk } from '../../apps/features/game_assets/frontend/viewer/actorx';
import { bindFbx } from '../../apps/features/game_assets/frontend/viewer/animation';
import { loadModel } from '../../apps/features/game_assets/frontend/viewer/model';
import { useMotions } from '../../apps/features/game_assets/frontend/viewer/motions';
import { Player } from '../../apps/features/game_assets/frontend/viewer/player';

// Synthetic, uncompressed ActorX files. No engine or game data required.
function actorXFixture(wedgeSize = 16) {
  const chunk = (id: string, size = 0, count = 0) => {
    const raw = Buffer.alloc(32 + size * count);
    raw.write(id);
    raw.writeUInt32LE(1999801, 20);
    raw.writeUInt32LE(size, 24);
    raw.writeUInt32LE(count, 28);
    return raw;
  };
  const join = (...parts: Buffer[]) => Uint8Array.from(Buffer.concat(parts)).buffer;
  const rig = (id: string) => {
    const raw = chunk(id, 120, 2);
    raw.write('Root', 32);
    raw.write('Top Joint', 152);
    raw.writeInt32LE(1, 32 + 68);
    if (id === 'REFSKELT') {
      raw.writeFloatLE(1, 32 + 88);
      raw.writeFloatLE(1, 152 + 88);
      raw.writeFloatLE(1, 152 + 100);
    }
    return raw;
  };
  const points = chunk('PNTS0000', 12, 3);
  const wedges = chunk('VTXW0000', wedgeSize, 3);
  const faces = chunk('FACE0000', 12, 1);
  const materials = chunk('MATT0000', 88, 1);
  materials.write('Cloth', 32);
  const weights = chunk('RAWWEIGHTS', 12, 3);
  for (let i = 0; i < 3; i++) {
    points.writeFloatLE(i - 1, 36 + i * 12);
    points.writeFloatLE(i === 1 ? 2 : 0, 40 + i * 12);
    const base = 32 + i * wedgeSize;
    const u = base + (wedgeSize === 16 ? 4 : 2);
    wedges.writeUInt16LE(i, base);
    wedges.writeFloatLE(i / 2, u);
    wedges.writeFloatLE(i === 1 ? 0 : 1, u + 4);
    faces.writeUInt16LE(i, 32 + i * 2);
    weights.writeFloatLE(.8, 32 + i * 12);
    weights.writeInt32LE(i, 36 + i * 12);
    weights.writeInt32LE(i === 1 ? 1 : 0, 40 + i * 12);
  }
  const reference = rig('REFSKELT');
  const sequences = chunk('ANIMINFO', 168, 2), keys = chunk('ANIMKEYS', 32, 8);
  for (let i = 0; i < 2; i++) {
    const info = 32 + 168 * i;
    sequences.write(i ? 'Root motion' : 'Swing', info);
    sequences.writeInt32LE(2, info + 128);
    sequences.writeFloatLE(2, info + 152);
    sequences.writeInt32LE(i * 2, info + 160);
    sequences.writeInt32LE(2, info + 164);
  }
  for (let i = 0; i < 8; i++) {
    const k = 32 + 32 * i;
    const rotate = i === 3 || i === 6;
    keys.writeFloatLE(i === 6 ? 1 : 0, k + 4);
    keys.writeFloatLE(i % 2, k + 8);
    keys.writeFloatLE(rotate ? Math.SQRT1_2 : 0, k + 12);
    keys.writeFloatLE(rotate ? Math.SQRT1_2 : 1, k + 24);
    keys.writeFloatLE(.5, k + 28);
  }
  return {
    psk: () => join(chunk('ACTRHEAD'), points, wedges, faces, materials, reference, weights),
    psa: () => join(chunk('ANIMHEAD'), rig('BONENAMES'), sequences, keys),
    points, wedges, faces, reference, weights, sequences, keys,
  };
}

describe('Unreal ActorX', () => {
  it('loads the selected PSA only on demand and switches takes without reloading the model', async () => {
    const data = actorXFixture();
    const packet = (bytes: ArrayBuffer) => ({
      size: bytes.byteLength, stamp: 'v1', data: Buffer.from(bytes).toString('base64'),
    });
    const callWorker = vi.fn().mockResolvedValueOnce(packet(data.psk()))
      .mockResolvedValueOnce({ total: 1, next: null, warnings: [], items: [{ path: 'Hero.psa', reason: '同角色' }] })
      .mockResolvedValueOnce(packet(data.psa()));
    const host = { callWorker } as unknown as LimitedHost;
    const file = { root: 'r', path: 'Hero.psk' };
    const model = await loadModel(host, file, {
      models: [], motions: [], warnings: [], textures: [], materials: [],
    }, new AbortController().signal);
    const player = new Player(model.tree);
    const motions = useMotions(host, clip => player.select(clip?.clip));
    motions.start(file, model.tree);
    await vi.waitFor(() => expect(motions.listing.value).toBe(false));
    expect(motions.choices.value).toMatchObject([{ name: 'Hero', format: 'PSA' }]);
    expect(callWorker).toHaveBeenCalledTimes(2);
    await motions.select(motions.choices.value[0].id);
    expect(motions.takeNames.value).toEqual(['Swing', 'Root motion']);
    expect(player.playing).toBe(true);
    motions.chooseTake(1);
    player.advance(.5);
    expect(model.tree.getObjectByName('Root')!.position.x).toBeCloseTo(1);
    expect(callWorker).toHaveBeenCalledTimes(3);
    motions.reset();
    player.dispose();
    model.dispose();
  });

  it.each([12, 16])('maps %i-byte wedges, materials, normals and skin weights', size => {
    const tree = parsePsk(actorXFixture(size).psk());
    const mesh = tree.getObjectByProperty('isSkinnedMesh', true) as SkinnedMesh;
    expect(mesh.skeleton.bones.map(b => b.name)).toEqual(['Root', 'Top_Joint']);
    expect(mesh.skeleton.bones[1].parent).toBe(mesh.skeleton.bones[0]);
    expect(mesh.material).toMatchObject([{ name: 'Cloth' }]);
    expect(mesh.geometry.groups).toEqual([{ start: 0, count: 3, materialIndex: 0 }]);
    expect(mesh.geometry.getAttribute('normal').getZ(0)).toBeCloseTo(1);
    expect([...mesh.geometry.getAttribute('uv').array]).toEqual([0, 0, .5, 1, 1, 0]);
    expect(mesh.geometry.getAttribute('skinWeight').getX(1)).toBeCloseTo(1);
    expect(mesh.geometry.getAttribute('skinIndex').getX(1)).toBe(1);
  });

  it('switches PSA sequences and moves a skinned vertex with child and root rotations', () => {
    const fixture = actorXFixture();
    const target = parsePsk(fixture.psk()), source = parsePsa(fixture.psa());
    const mesh = target.getObjectByProperty('isSkinnedMesh', true) as SkinnedMesh;
    const player = new Player(target);
    const vertex = () => {
      target.updateMatrixWorld(true);
      return mesh.getVertexPosition(1, new Vector3());
    };
    expect(source.animations.map(c => c.name)).toEqual(['Swing', 'Root motion']);
    expect(vertex().toArray()).toEqual([0, 2, 0]);
    for (const [i, x] of [1, -1].entries()) {
      const bound = bindFbx(target, source.animations[i], source);
      expect(bound).toMatchObject({ matched: 4, total: 4, fps: 2, warnings: [] });
      player.select(bound.clip);
      expect(vertex().toArray()).toEqual([0, 2, 0]);
      player.advance(.5);
      expect(vertex().x).toBeCloseTo(x);
      expect(vertex().y).toBeCloseTo(i === 0 ? 1 : 0);
    }
    player.dispose();
    expect(vertex().toArray()).toEqual([0, 2, 0]);
  });

  it('rejects bad index, weights, coordinates and bone hierarchy', () => {
    for (const mutate of [
      ({ points }: ReturnType<typeof actorXFixture>) => points.writeFloatLE(NaN, 32),
      ({ wedges }: ReturnType<typeof actorXFixture>) => wedges.writeUInt16LE(3, 32),
      ({ faces }: ReturnType<typeof actorXFixture>) => faces.writeUInt16LE(3, 32),
      ({ faces }: ReturnType<typeof actorXFixture>) => faces.writeUInt8(1, 38),
      ({ reference }: ReturnType<typeof actorXFixture>) => reference.writeInt32LE(1, 152 + 72),
      ({ weights }: ReturnType<typeof actorXFixture>) => weights.writeInt32LE(2, 40),
      ({ weights }: ReturnType<typeof actorXFixture>) => weights.writeFloatLE(0, 32),
    ]) {
      const fixture = actorXFixture();
      mutate(fixture);
      expect(() => parsePsk(fixture.psk())).toThrow('ActorX');
    }
  });

  it('bounds all sections, frame offsets, clip rates and quaternion data', () => {
    const { psk, psa, sequences, keys } = actorXFixture();
    expect(() => parsePsk(psa())).toThrow('文件头');
    expect(() => parsePsa(psk())).toThrow('文件头');
    expect(() => parsePsa(psa().slice(0, -1))).toThrow('长度越界');
    sequences.writeUInt32LE(0xffffffff, 32 + 160);
    expect(() => parsePsa(psa())).toThrow('帧范围');
    sequences.writeUInt32LE(0, 32 + 160);
    sequences.writeFloatLE(0, 32 + 152);
    expect(() => parsePsa(psa())).toThrow('采样率');
    sequences.writeFloatLE(30, 32 + 152);
    keys.writeFloatLE(0, 32 + 24);
    expect(() => parsePsa(psa())).toThrow('四元数');
    keys.writeUInt32LE(0xffffffff, 28);
    expect(() => parsePsa(psa())).toThrow('区块');
  });
});
