import {
  AnimationClip, Bone, BufferAttribute, BufferGeometry, Group, MeshPhongMaterial, PropertyBinding,
  Quaternion, QuaternionKeyframeTrack, Skeleton, SkinnedMesh, Vector3, VectorKeyframeTrack,
  type KeyframeTrack,
} from 'three';

// Classic little-endian ActorX chunks. No references in a mesh or clip become URLs.
type Section = { start: number; count: number; size: number };
const invalid = (reason: string): never => { throw new Error('ActorX 数据无效或不受支持 · ' + reason); };
const names = new TextDecoder('windows-1252');

class ActorX {
  private readonly sections = new Map<string, Section>();
  readonly view: DataView;

  constructor(bytes: ArrayBuffer, expected: 'ACTRHEAD' | 'ANIMHEAD') {
    if (bytes.byteLength < 32 || bytes.byteLength > 32 * 1024 ** 2) invalid('文件为空或超过 32 MiB');
    this.view = new DataView(bytes);
    for (let offset = 0; offset < bytes.byteLength;) {
      if (this.sections.size >= 64 || offset + 32 > bytes.byteLength) invalid('区块过多或头部不完整');
      const id = this.text(offset, 20);
      const size = this.view.getUint32(offset + 24, true);
      const count = this.view.getUint32(offset + 28, true);
      if (!offset && (id !== expected || count !== 0)) invalid('文件头与类型不符');
      const start = offset + 32;
      if (!id || this.sections.has(id) || (count && (!size || count > (bytes.byteLength - start) / size))) {
        invalid('区块重复或长度越界');
      }
      this.sections.set(id, { start, count, size });
      offset = start + count * size;
    }
    if (this.sections.get('SCALEKEYS')?.count) invalid('请导出不带扩展缩放轨道的标准 PSA');
  }

  section(id: string, max: number, ...sizes: number[]) {
    const part = this.sections.get(id);
    if (!part || !part.count || part.count > max || !sizes.includes(part.size)) {
      return invalid(id + ' 缺失、记录宽度不符或数量超限');
    }
    return part;
  }

  text(offset: number, length = 64) {
    const bytes = new Uint8Array(this.view.buffer, offset, length);
    const zero = bytes.indexOf(0);
    return names.decode(zero < 0 ? bytes : bytes.subarray(0, zero)).trim();
  }

  float(offset: number) {
    const n = this.view.getFloat32(offset, true);
    if (!Number.isFinite(n) || Math.abs(n) > 1e9) invalid('数值超限');
    return n;
  }

  // ActorX stores the pre-mirrored, Z-up authoring coordinates. Map forward X to
  // viewer +Z and up Z to +Y. Only child bones store inverse local rotations.
  position(out: Vector3, offset: number) {
    return out.set(this.float(offset + 4), this.float(offset + 8), this.float(offset));
  }

  rotation(out: Quaternion, offset: number, root: boolean) {
    out.set(this.float(offset + 4), this.float(offset + 8), this.float(offset), this.float(offset + 12));
    if (out.lengthSq() < 1e-12) invalid('零长度四元数');
    if (!root) out.conjugate();
    return out.normalize();
  }

  rig(reference: boolean) {
    const part = this.section(reference ? 'REFSKELT' : 'BONENAMES', 1024, 120);
    const tree = new Group(), bones: Bone[] = [];
    const depths: number[] = [], lengths: number[] = [];
    const seen = new Set<string>();
    for (let i = 0; i < part.count; ++i) {
      const p = part.start + i * part.size;
      const parent = this.view.getInt32(p + 72, true);
      if (i ? parent < 0 || parent >= i : parent !== 0 && parent !== -1) invalid('父骨骼索引越界或存在循环');
      const bone = new Bone();
      bone.name = PropertyBinding.sanitizeNodeName(this.text(p));
      if (!bone.name || seen.has(bone.name)) invalid('骨骼名称为空或重复');
      seen.add(bone.name);
      depths.push(i ? depths[parent] + 1 : 1);
      lengths.push((i ? lengths[parent] + 1 : 0) + bone.name.length);
      if (depths[i] > 128 || lengths[i] > 2048) invalid('骨骼层级超限');
      // A PSA's BONENAMES may contain zeroed transforms. The ANIMKEYS are authoritative.
      if (reference) {
        this.position(bone.position, p + 92);
        this.rotation(bone.quaternion, p + 76, i === 0);
      }
      (i ? bones[parent] : tree).add(bone);
      bones.push(bone);
    }
    return { tree, bones };
  }
}

/** Keep only the four strongest influences per point, independently of file order. */
function influences(file: ActorX, points: number, bones: number) {
  const raw = file.section('RAWWEIGHTS', 1_000_000, 12);
  const weights = new Float32Array(points * 4);
  const indices = new Uint16Array(points * 4);
  for (let i = 0; i < raw.count; ++i) {
    const p = raw.start + i * raw.size;
    const weight = file.float(p);
    const point = file.view.getUint32(p + 4, true);
    const bone = file.view.getUint32(p + 8, true);
    if (point >= points || bone >= bones || weight < 0 || weight > 1.0001) invalid('蒙皮权重或索引越界');
    const slot = point * 4;
    if (weight <= weights[slot + 3]) continue;
    let j = slot + 3;
    while (j > slot && weight > weights[j - 1]) {
      weights[j] = weights[j - 1];
      indices[j] = indices[j - 1];
      --j;
    }
    weights[j] = weight;
    indices[j] = bone;
  }
  return { weights, indices };
}

/** One indexed vertex per wedge. UV seams share point weights but can have different UVs. */
export function parsePsk(bytes: ArrayBuffer): Group {
  const file = new ActorX(bytes, 'ACTRHEAD');
  const { tree, bones } = file.rig(true);
  const points = file.section('PNTS0000', 65536, 12);
  const wedges = file.section('VTXW0000', 65536, 12, 16);
  const faces = file.section('FACE0000', 500_000, 12);
  const slots = file.section('MATT0000', 128, 88);
  const { weights, indices } = influences(file, points.count, bones.length);
  const position = new Float32Array(wedges.count * 3), uv = new Float32Array(wedges.count * 2);
  const skinIndex = new Uint16Array(wedges.count * 4), skinWeight = new Float32Array(wedges.count * 4);
  const xyz = new Vector3();
  for (let i = 0; i < wedges.count; ++i) {
    const p = wedges.start + i * wedges.size;
    const point = file.view.getUint16(p, true);
    if (point >= points.count || !weights[point * 4]) invalid('顶点缺少有效的蒙皮权重或索引');
    file.position(xyz, points.start + point * points.size).toArray(position, i * 3);
    const u = p + (wedges.size === 16 ? 4 : 2);
    uv[i * 2] = file.float(u);
    uv[i * 2 + 1] = 1 - file.float(u + 4);
    skinIndex.set(indices.subarray(point * 4, point * 4 + 4), i * 4);
    skinWeight.set(weights.subarray(point * 4, point * 4 + 4), i * 4);
  }

  // Partition triangles by material to bound the number of draw calls.
  const cursor = new Uint32Array(slots.count);
  for (let i = 0; i < faces.count; ++i) {
    const slot = file.view.getUint8(faces.start + i * faces.size + 6);
    if (slot >= slots.count) invalid('三角面材质索引越界');
    cursor[slot] += 3;
  }
  const geometry = new BufferGeometry();
  let start = 0;
  for (let i = 0; i < slots.count; ++i) {
    const count = cursor[i];
    if (count) geometry.addGroup(start, count, i);
    cursor[i] = start;
    start += count;
  }
  // WebGL2 reserves the largest unsigned index of each type for primitive restart.
  const triangles = wedges.count > 65535 ? new Uint32Array(faces.count * 3) : new Uint16Array(faces.count * 3);
  for (let i = 0; i < faces.count; ++i) {
    const p = faces.start + i * faces.size;
    const slot = file.view.getUint8(p + 6);
    for (let j = 2; j >= 0; --j) {
      const wedge = file.view.getUint16(p + j * 2, true);
      if (wedge >= wedges.count) invalid('三角面顶点索引越界');
      triangles[cursor[slot]++] = wedge;
    }
  }
  geometry.setIndex(new BufferAttribute(triangles, 1));
  geometry.setAttribute('position', new BufferAttribute(position, 3));
  geometry.setAttribute('uv', new BufferAttribute(uv, 2));
  geometry.setAttribute('skinIndex', new BufferAttribute(skinIndex, 4));
  geometry.setAttribute('skinWeight', new BufferAttribute(skinWeight, 4));
  geometry.computeVertexNormals();
  const materials = Array.from({ length: slots.count }, (_, i) =>
    new MeshPhongMaterial({ name: file.text(slots.start + i * slots.size) || '材质 ' + (i + 1) }));
  const mesh = new SkinnedMesh(geometry, materials);
  tree.add(mesh);
  tree.updateMatrixWorld(true);
  mesh.normalizeSkinWeights();
  mesh.bind(new Skeleton(bones), mesh.matrixWorld);
  return tree;
}

/** PSA keys are frame-major, one position and quaternion per bone in each frame. */
export function parsePsa(bytes: ArrayBuffer): Group {
  const file = new ActorX(bytes, 'ANIMHEAD');
  const { tree, bones } = file.rig(false);
  const clips = file.section('ANIMINFO', 512, 168);
  const keys = file.section('ANIMKEYS', 800_000, 32);
  const xyz = new Vector3(), q = new Quaternion();
  let remaining = 800_000;
  if (clips.count * bones.length > 16_384) invalid('片段轨道总数超限');
  for (let i = 0; i < clips.count; ++i) {
    const p = clips.start + i * clips.size;
    const fps = file.float(p + 152);
    const start = file.view.getUint32(p + 160, true);
    const frames = file.view.getUint32(p + 164, true);
    if (file.view.getUint32(p + 128, true) !== bones.length || file.view.getUint32(p + 156, true)) {
      invalid('只支持完整骨架的 PSA 片段');
    }
    if (!frames || fps <= 0 || fps > 240 || frames / fps > 7200 || (start + frames) * bones.length > keys.count) {
      invalid('片段帧范围或采样率超限');
    }
    const count = frames * bones.length;
    if (count > 100_000 || count > remaining) invalid('动作关键帧数量超限');
    remaining -= count;
    const times = Float32Array.from({ length: frames }, (_, f) => f / fps);
    const tracks: KeyframeTrack[] = [];
    for (let b = 0; b < bones.length; ++b) {
      const translations = new Float32Array(frames * 3), rotations = new Float32Array(frames * 4);
      for (let f = 0; f < frames; ++f) {
        const k = keys.start + ((start + f) * bones.length + b) * keys.size;
        file.position(xyz, k).toArray(translations, f * 3);
        file.rotation(q, k + 12, b === 0).toArray(rotations, f * 4);
      }
      tracks.push(new VectorKeyframeTrack(bones[b].uuid + '.position', times, translations),
        new QuaternionKeyframeTrack(bones[b].uuid + '.quaternion', times, rotations));
    }
    tree.animations.push(new AnimationClip(file.text(p) || '片段 ' + (i + 1), frames / fps, tracks));
  }
  return tree;
}
