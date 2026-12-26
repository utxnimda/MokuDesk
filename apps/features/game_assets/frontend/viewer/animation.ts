import {
  AnimationClip, Euler, PropertyBinding, Quaternion, QuaternionKeyframeTrack, VectorKeyframeTrack,
  type KeyframeTrack, type Object3D,
} from 'three';

export type BoundClip = {
  clip: AnimationClip;
  fps: number;
  loop: boolean;
  matched: number;
  total: number;
  warnings: string[];
};

type Property = 'position' | 'quaternion' | 'scale';
const MAX_KEYS = 200_000;
const MAX_TRACKS = 4096;
const INVALID = '动作关键帧无效，请检查时间、曲线维度及数值。';
const LIMIT = '动作数据超过预览上限，请在原工具中查看。';
const clean = PropertyBinding.sanitizeNodeName;

/** FBXLoader sanitizes names, but Unity stores the original hierarchy with spaces. */
function hierarchy(root: Object3D) {
  const paths = new Map<Object3D, string>();
  const byPath = new Map<string, Object3D | null>();
  const names = new Map<string, Object3D | null>();
  const ids = new Map<string, Object3D>();
  root.traverse(node => {
    const name = clean(node.name);
    const parent = node === root ? '' : paths.get(node.parent!);
    const path = node === root ? '' : (parent ? parent + '/' : '') + name;
    if (path.length > 2048 || paths.size >= 20_000) throw new Error(LIMIT);
    paths.set(node, path);
    ids.set(node.uuid, node);
    if (name) names.set(name, names.has(name) ? null : node);
    if (path) byPath.set(path, byPath.has(path) ? null : node);
  });
  function lookup(raw: string, nameOnly = false) {
    if (!raw) return root;
    if (raw.length > 2048) throw new Error(LIMIT);
    const path = raw.split('/').map(clean).join('/');
    if (!nameOnly && byPath.has(path)) return byPath.get(path);
    return names.get(path.slice(path.lastIndexOf('/') + 1));
  }
  return { paths, ids, lookup };
}

function unit(model: Object3D) {
  const value = Number(model.userData.unitScaleFactor ?? 1);
  if (!Number.isFinite(value) || value <= 0) throw new Error('FBX 长度单位无效。');
  return value;
}

/** Always bind a fresh, allowlisted track to a target UUID. Never replay raw binding expressions. */
class Binding {
  readonly tracks: KeyframeTrack[] = [];
  readonly warnings = new Set<string>();
  readonly properties = new Set<string>();
  total = 0;
  keys = 0;

  add(node: Object3D | null | undefined, property: Property, times: ArrayLike<number>, values: ArrayLike<number>) {
    if (++this.total > MAX_TRACKS || (this.keys += times.length) > MAX_KEYS) throw new Error(LIMIT);
    if (!node) return;
    const name = node.uuid + '.' + property;
    if (this.properties.has(name)) throw new Error('多条曲线指向同一节点属性，请核对动作和模型层级。');
    this.properties.add(name);
    const rotation = property === 'quaternion';
    if (!times.length || values.length !== times.length * (rotation ? 4 : 3)) throw new Error(INVALID);
    const track = rotation
      ? new QuaternionKeyframeTrack(name, times, values)
      : new VectorKeyframeTrack(name, times, values);
    if (track.times.some((t, i, a) => !Number.isFinite(t) || Math.abs(t) > 7200 || (i > 0 && t <= a[i - 1]))
      || track.values.some(v => !Number.isFinite(v) || Math.abs(v) > 1e12)) throw new Error(INVALID);
    if (rotation) {
      const q = new Quaternion();
      for (let i = 0; i < track.values.length; i += 4) {
        q.fromArray(track.values, i);
        if (q.lengthSq() < 1e-12) throw new Error(INVALID);
        q.normalize().toArray(track.values, i);
      }
    }
    this.tracks.push(track);
  }

  finish(name: string, duration: number, fps: number, loop: boolean): BoundClip {
    if (!this.total) throw new Error('没有可播放的变换曲线。暂不支持压缩动作、Humanoid 肌肉曲线或纯属性动画。');
    const matched = this.tracks.length;
    if (!matched) throw new Error('没有匹配的骨骼或节点，请选择同一角色的动作。');
    if (matched < this.total) this.warnings.add('部分节点缺失或重名，仅播放匹配的轨道。');
    const clip = new AnimationClip(name.slice(0, 160), duration, this.tracks);
    if (!Number.isFinite(clip.duration) || clip.duration <= 0 || clip.duration > 7200) {
      throw new Error('动作时长无效或超过 2 小时。');
    }
    return { clip, fps, loop, matched, total: this.total, warnings: [...this.warnings] };
  }
}

// Some FBX rotation tracks contain an extra constant sample before the zero
// key, or duplicate timestamps after float32 rounding. Correct only adjacent,
// exactly equal rotations. Other invalid times still fail in Binding.add.
function rotationKeys(track: KeyframeTrack, warnings: Set<string>) {
  const times = track.times.slice(), values = track.values.slice();
  if (values.length !== times.length * 4) throw new Error(INVALID);
  let used = 0;
  for (let i = 0; i < times.length; i++) {
    let time = times[i];
    if (used && time <= times[used - 1]) {
      for (let k = 0; k < 4; k++) {
        if (values[i * 4 + k] !== values[(used - 1) * 4 + k]) throw new Error(INVALID);
      }
      warnings.add('已整理 FBX 中姿态相同的重复或逆序旋转帧。');
      if (time === times[used - 1]) continue;
      const previous = times[used - 1];
      times[used - 1] = time;
      time = previous;
    }
    times[used] = time;
    if (used !== i) values.copyWithin(used * 4, i * 4, i * 4 + 4);
    used++;
  }
  return { times: times.subarray(0, used), values: values.subarray(0, used * 4) };
}

export function bindFbx(model: Object3D, clip: AnimationClip, source: Object3D): BoundClip {
  const target = hierarchy(model);
  const from = model === source ? target : hierarchy(source);
  const ratio = unit(source) / unit(model);
  const bound = new Binding();
  const rates = new Map<number, number>();
  if (clip.tracks.length > MAX_TRACKS) throw new Error(LIMIT);
  for (const track of clip.tracks) {
    const match = /^([^.]*)\.(position|quaternion|scale)$/.exec(track.name);
    if (!match) {
      bound.warnings.add('已跳过不属于节点变换的轨道。');
      continue;
    }
    const [, key, property] = match;
    const original = from.ids.get(key) ?? from.lookup(key, !key.includes('/'));
    const node = model === source || !original ? original : target.lookup(from.paths.get(original) || (key ? original.name : ''));
    if (track.times.length > MAX_KEYS || track.values.length > MAX_KEYS * 4) throw new Error(LIMIT);
    const { times, values } = property === 'quaternion' ? rotationKeys(track, bound.warnings) : track;
    const scaled = property === 'position' && ratio !== 1 ? values.map(v => v * ratio) : values;
    bound.add(node, property as Property, times, scaled);
    for (let i = 1; i < times.length; i++) {
      const rate = Math.round(1 / (times[i] - times[i - 1]));
      if (rate > 0 && rate <= 240) rates.set(rate, (rates.get(rate) ?? 0) + 1);
    }
  }
  const fps = [...rates].sort((a, b) => b[1] - a[1])[0]?.[0] ?? 30;
  return bound.finish(clip.name, clip.duration, fps, true);
}

type Key = { time: number; value?: number[]; incoming?: number[]; outgoing?: number[] };
type Curve = { kind: Property | 'euler'; path?: string; keys: Key[]; order?: number };
const sections = new Map<string, Curve['kind']>([
  ['m_PositionCurves', 'position'], ['m_RotationCurves', 'quaternion'],
  ['m_EulerCurves', 'euler'], ['m_ScaleCurves', 'scale'],
]);

function numeric(token: string) {
  const n = Number(token);
  if (!token.trim() || !Number.isFinite(n)) throw new Error(INVALID);
  return n;
}

function vector(token: string, dimensions: number) {
  if (token.length > 512 || !token.startsWith('{') || !token.endsWith('}')) throw new Error(INVALID);
  const fields = token.slice(1, -1).split(',');
  if (fields.length !== dimensions) throw new Error(INVALID);
  return fields.map((field, index) => {
    const [key, value] = field.split(':');
    if (key.trim() !== 'xyzw'[index] || !value) throw new Error(INVALID);
    return numeric(value);
  });
}

function scalar(token: string): string {
  if (token.startsWith("'") && token.endsWith("'")) return token.slice(1, -1).replaceAll("''", "'");
  if (token.startsWith('"') && token.endsWith('"')) {
    try { return JSON.parse(token); }
    catch { throw new Error('无法解析动作中的引号或转义字符。'); }
  }
  return token;
}

/** Read only Unity's text AnimationClip Transform layout. No YAML tags, events or script bindings. */
function unityCurves(text: string, warnings: Set<string>) {
  if (text.length > 16 * 1024 * 1024) throw new Error(LIMIT);
  if (!/^AnimationClip:\s*$/m.test(text.slice(0, 1024)) || text.includes('\0')) {
    throw new Error('仅支持 Unity 文本格式的 AnimationClip。');
  }
  let name = 'AnimationClip', fps = 30, loop = false, start = 0, stop = 0, count = 0;
  let section: Curve['kind'] | undefined;
  let curve: Curve | undefined;
  let key: Key | undefined;
  let continued = false, settings = false, lines = 0;
  const curves: Curve[] = [];
  // Unity wraps long inline vectors at component boundaries, including small tangent values.
  const unfolded = text.replace(/,\r?\n          (?=[xyzw]:)/g, ', ');
  for (const [line] of unfolded.matchAll(/[^\r\n]+/g)) {
    if (++lines > 1_000_000 || line.length > 65536) throw new Error(LIMIT);
    if (continued && curve && line.startsWith('      ')) {
      curve.path += ' ' + line.trim();
      if (curve.path!.length > 2048) throw new Error(LIMIT);
      continue;
    }
    continued = false;
    if (line.startsWith('  m_')) {
      const colon = line.indexOf(':');
      const field = line.slice(2, colon), value = line.slice(colon + 1).trim();
      section = sections.get(field);
      settings = field === 'm_AnimationClipSettings';
      curve = key = undefined;
      if (field === 'm_Name') name = scalar(value);
      if (field === 'm_SampleRate') fps = numeric(value);
      if (field === 'm_WrapMode' && value === '2') loop = true;
      if (field === 'm_CompressedRotationCurves' && value !== '[]') throw new Error('暂不支持 Unity 压缩旋转曲线。');
      if ((field === 'm_FloatCurves' || field === 'm_PPtrCurves') && value !== '[]') {
        warnings.add('仅播放变换曲线，已跳过其他属性。');
      }
    } else if (settings) {
      if (line.startsWith('    m_StartTime:')) start = numeric(line.split(':')[1]);
      if (line.startsWith('    m_StopTime:')) stop = numeric(line.split(':')[1]);
      if (line.trim() === 'm_LoopTime: 1') loop = true;
    } else if (section && line.startsWith('  - curve:')) {
      if (curves.length >= MAX_TRACKS) throw new Error(LIMIT);
      curve = { kind: section, keys: [] };
      curves.push(curve);
      key = undefined;
    } else if (curve) {
      if (line.startsWith('    path:')) {
        curve.path = line.slice(9).trim();
        continued = true;
      } else if (line.startsWith('      m_RotationOrder:')) {
        curve.order = numeric(line.split(':')[1]);
      } else if (line.startsWith('        time:')) {
        if (++count > MAX_KEYS) throw new Error(LIMIT);
        key = { time: numeric(line.slice(13)) };
        curve.keys.push(key);
      } else if (line.startsWith('        weightedMode:') && line.trim() !== 'weightedMode: 0') {
        warnings.add('带权切线按普通曲线近似。');
      } else if (key) {
        const parts = /^        (value|inSlope|outSlope): (.+)$/.exec(line);
        if (!parts) continue;
        const [, field, token] = parts;
        if (field !== 'value' && /inf/i.test(token)) {
          warnings.add('阶跃切线按相邻关键帧近似。');
          continue;
        }
        const v = vector(token.trim(), section === 'quaternion' ? 4 : 3);
        if (field === 'value') key.value = v;
        else if (field === 'inSlope') key.incoming = v;
        else key.outgoing = v;
      }
    }
  }
  if (fps <= 0 || fps > 240 || start < 0 || (stop && stop <= start)) throw new Error(INVALID);
  return { name, fps, loop, start, stop, curves };
}

// Three Euler orders describe intrinsic rotations. Unity's default extrinsic ZXY is YXZ here.
const orders = ['ZYX', 'YZX', 'ZXY', 'XZY', 'YXZ', 'XYZ'] as const;

export function bindUnity(model: Object3D, text: string): BoundClip {
  const target = hierarchy(model);
  const bound = new Binding();
  const { name, fps, loop, start, stop, curves } = unityCurves(text, bound.warnings);
  const scale = 100 / unit(model);
  const q = new Quaternion(), angles = new Euler();
  const radians = Math.PI / 180;
  for (const { kind, keys, path, order } of curves) {
    if (path === undefined || !keys.length) throw new Error(INVALID);
    const node = target.lookup(scalar(path));
    const times: number[] = [], values: number[] = [];
    function push(time: number, value: number[]) {
      if (times.length + bound.keys >= MAX_KEYS) throw new Error(LIMIT);
      const [x, y, z, w] = value;
      times.push(time - start);
      // Unity uses metres and the opposite X handedness. Local rotations already include FBX pre-rotation.
      if (kind === 'position') values.push(-x * scale, y * scale, z * scale);
      else if (kind === 'quaternion') values.push(x, -y, -z, w);
      else if (kind === 'scale') values.push(x, y, z);
      else {
        q.setFromEuler(angles.set(x * radians, y * radians, z * radians, orders[order ?? 4] ?? 'YXZ'));
        values.push(q.x, -q.y, -q.z, q.w);
      }
    }
    for (let i = 0; i < keys.length; i++) {
      const a = keys[i], b = keys[i + 1];
      if (!a.value) throw new Error(INVALID);
      push(a.time, a.value);
      if (!b?.value || !a.outgoing || !b.incoming) continue;
      if (kind === 'quaternion' && a.value.reduce((dot, v, j) => dot + v * b.value![j], 0) < 0) {
        // Keep equivalent signed rotations on one hemisphere before interpolating components.
        b.value = b.value.map(v => -v);
        b.incoming = b.incoming.map(v => -v);
        b.outgoing = b.outgoing?.map(v => -v);
      }
      // Bake sparse Unity Hermite spans at the recorded sample rate.
      const dt = b.time - a.time, steps = Math.ceil(dt * fps - 0.0001);
      if (dt <= 0 || steps > MAX_KEYS) throw new Error(INVALID);
      for (let s = 1; s < steps; s++) {
        const t = s / steps, u = 1 - t;
        push(a.time + dt * t, a.value.map((v, j) =>
          v * u * u * (1 + 2 * t) + b.value![j] * t * t * (1 + 2 * u)
          + dt * t * u * (u * a.outgoing![j] - t * b.incoming![j])));
      }
    }
    bound.add(node, kind === 'euler' ? 'quaternion' : kind, times, values);
  }
  return bound.finish(name, stop ? stop - start : -1, fps, loop);
}
