import { describe, expect, it } from 'vitest';
import {
  AnimationClip, AnimationMixer, Bone, Group, NumberKeyframeTrack, QuaternionKeyframeTrack, VectorKeyframeTrack,
} from 'three';
import { bindFbx, bindUnity } from '../../apps/features/game_assets/frontend/viewer/animation';

function skeleton() {
  const model = new Group(), left = new Bone(), right = new Bone(), tip = new Bone(), other = new Bone();
  left.name = 'Left';
  right.name = 'Right';
  tip.name = other.name = 'Hand_End';
  model.add(left, right);
  left.add(tip);
  right.add(other);
  return { model, left, right, tip, other };
}

const header = '%YAML 1.1\n--- !u!74 &7400000\nAnimationClip:\n  m_Name: Sample\n';
const settings = [
  '  m_SampleRate: 30', '  m_WrapMode: 2', '  m_AnimationClipSettings:',
  '    m_StartTime: 0', '    m_StopTime: 1', '    m_LoopTime: 0', '  m_Events: []',
].join('\n');

function curve(kind: string, path: string, value: string, end = value) {
  return [
    '  m_' + kind + 'Curves:', '  - curve:', '      serializedVersion: 2', '      m_Curve:',
    '      - serializedVersion: 3', '        time: 0', '        value: ' + value,
    '      - serializedVersion: 3', '        time: 1', '        value: ' + end, '    path: ' + path, '',
  ].join('\n');
}

const zero = '{x: 0, y: 0, z: 0}';
const translation = '{x: 1.2, y: 2, z: 3}';

describe('Unity text AnimationClip', () => {
  it('resolves wrapped hierarchy paths despite duplicate leaf names, and animates a real mixer', () => {
    const { model, tip, other } = skeleton();
    const text = header + curve('Position', 'Left/Hand\n      End', zero, translation) + settings;
    const result = bindUnity(model, text.replaceAll('\n', '\r\n'));
    expect(result).toMatchObject({ matched: 1, total: 1, fps: 30, loop: true, warnings: [] });
    expect(result.clip.tracks[0].name).toBe(tip.uuid + '.position');
    const mixer = new AnimationMixer(model);
    mixer.clipAction(result.clip).play();
    mixer.setTime(0.5);
    expect(tip.position.toArray()).toEqual([-60, 100, 150]);
    expect(other.position.toArray()).toEqual([0, 0, 0]);
  });

  it('keeps signed scale, normalizes reflected quaternion and respects model units', () => {
    const { model, left } = skeleton();
    model.userData.unitScaleFactor = 100;
    const r = bindUnity(model, header
      + curve('Rotation', 'Left', '{x: 1, y: 1, z: 1,\n          w: 1}')
      + curve('Scale', 'Left', '{x: -1, y: -1, z: -1}')
      + curve('Position', 'Left', translation) + settings);
    const mix = new AnimationMixer(model);
    mix.clipAction(r.clip).play();
    mix.setTime(0);
    expect(left.scale.toArray()).toEqual([-1, -1, -1]);
    expect(left.quaternion.toArray()).toEqual([0.5, -0.5, -0.5, 0.5]);
    expect(left.position.x).toBeCloseTo(-1.2);
  });

  it('samples sparse Hermite spans and applies an empty path to the root', () => {
    const { model } = skeleton();
    const data = curve('Position', '', zero, zero)
      .replace('        time: 0', '        time: 0\n        outSlope: {x: 4, y: 0, z: 0}')
      .replace('        time: 1', '        time: 1\n        inSlope: ' + zero);
    const result = bindUnity(model, header + data + settings);
    const track = result.clip.tracks[0];
    expect(track.name).toBe(model.uuid + '.position');
    expect(track.times).toHaveLength(31);
    expect(track.values[15 * 3]).toBe(-50);
  });

  it('handles wrapped tangent components and equivalent quaternion signs without collapsing', () => {
    const { model } = skeleton();
    const slope = '{x: 0, y: 0, z: 0,\n          w: 0}';
    const text = curve('Rotation', 'Left', '{x: 0, y: 0, z: 0, w: 1}', '{x: 0, y: 0, z: 0, w: -1}')
      .replace('        time: 0', '        time: 0\n        outSlope: ' + slope)
      .replace('        time: 1', '        time: 1\n        inSlope: ' + slope);
    const track = bindUnity(model, header + text + settings).clip.tracks[0];
    expect(track.values[15 * 4 + 3]).toBe(1);
  });

  it('preserves unmatched nodes and warns about ignored properties', () => {
    const { model } = skeleton();
    const result = bindUnity(model, header + curve('Position', 'Extra/Left', zero)
      + curve('Scale', 'Hand End', translation)
      + '  m_FloatCurves:\n  - curve:\n    attribute: m_CustomField\n' + settings);
    expect(result).toMatchObject({ matched: 1, total: 2 });
    expect(result.warnings).toHaveLength(2);
    expect(() => bindUnity(model, header + curve('Position', 'Unknown', zero) + settings)).toThrow(/没有匹配/);
  });

  it('rejects binary, empty, compressed, invalid or excessive curve data', () => {
    const { model } = skeleton();
    const text = header + curve('Position', 'Left', zero) + settings;
    for (const data of [
      '\0binary', header + settings, header + '  m_CompressedRotationCurves:\n' + settings,
      text.replace('x: 0', 'x: NaN'), text.replace('time: 1', 'time: 0'), text.replace('time: 1', 'time: 1e50'),
      header + curve('Rotation', 'Left', '{x: 0, y: 0, z: 0, w: 0}') + settings,
    ]) expect(() => bindUnity(model, data)).toThrow();
  });
});

describe('FBX animation binding', () => {
  it('transfers a source UUID to the correct target hierarchy, adjusts units and ignores arbitrary properties', () => {
    const source = skeleton(), target = skeleton();
    source.model.userData.unitScaleFactor = 100;
    const original = new VectorKeyframeTrack(source.tip.uuid + '.position', [0, 1 / 24], [1, 2, 3, 4, 5, 6]);
    const clip = new AnimationClip('Walk', 1, [original, new NumberKeyframeTrack('Left.visible', [0], [0])]);
    const result = bindFbx(target.model, clip, source.model);
    expect(result).toMatchObject({ total: 1, matched: 1, fps: 24 });
    expect(result.warnings).toHaveLength(1);
    expect(result.clip.tracks[0].name).toBe(target.tip.uuid + '.position');
    expect(result.clip.tracks[0].values[0]).toBe(100);
    expect(original.values[0]).toBe(1);
  });

  it('normalizes embedded quaternions without mutating the original clip', () => {
    const { model, left } = skeleton();
    const key = new QuaternionKeyframeTrack('Left.quaternion', [0], [0, 0, 0, 2]);
    const result = bindFbx(model, new AnimationClip('Pose', 1, [key]), model);
    expect(result.clip.tracks[0].name).toBe(left.uuid + '.quaternion');
    expect(result.clip.tracks[0].values[3]).toBe(1);
    expect(key.values[3]).toBe(2);
  });

  it('corrects out-of-order identical rotations and true duplicates without changing the source', () => {
    const { model } = skeleton();
    const same = [0, 0, 0, 1], next = [0, 1, 0, 0];
    const track = new QuaternionKeyframeTrack('Left.quaternion', [.025, 0, .5, .5, 1],
      [...same, ...same, ...next, ...next, ...same]);
    const clip = new AnimationClip('Action', 1, [track]);
    const result = bindFbx(model, clip, model);
    expect(result.clip.tracks[0].times).toEqual(new Float32Array([0, .025, .5, 1]));
    expect(result.clip.tracks[0].values).toEqual(new Float32Array([...same, ...same, ...next, ...same]));
    expect(track.times).toEqual(new Float32Array([.025, 0, .5, .5, 1]));
    expect(result.warnings).toHaveLength(1);
    track.values[0] = .1;
    expect(() => bindFbx(model, clip, model)).toThrow();
  });

  it('rejects ambiguous or missing source nodes and invalid times', () => {
    const { model } = skeleton();
    for (const [key, times] of [['Hand_End', [0, 1]], ['Other', [0, 1]], ['Left', [1, 0]]] as const) {
      const track = new VectorKeyframeTrack(key + '.position', times, [0, 0, 0, 0, 1, 0]);
      expect(() => bindFbx(model, new AnimationClip('Bad', 1, [track]), model)).toThrow();
    }
  });
});
