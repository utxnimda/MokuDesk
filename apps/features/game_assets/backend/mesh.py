"""Read local-space geometry only. Never load materials, linked files or scripts."""
from __future__ import annotations

import math
import struct
import sys
import zlib
from array import array
from pathlib import Path
from typing import BinaryIO

MAX_LINES = 8000
MAX_VERTICES = 300_000
MAX_INDICES = 1_500_000
FBX_SIGNATURE = b'Kaydara FBX Binary  \x00\x1a\x00'


class PreviewLimit(Exception):
    """The file may be valid, but exceeds the interactive preview budget."""


def _wireframe(vertices: array, indices: array, facts: dict) -> list[float]:
    # OBJ and FBX share zero-based indices with the last index of each polygon
    # bitwise complemented. Sample around the whole mesh, including closing edges.
    count = len(vertices) // 3
    if len(vertices) % 3 or any(not math.isfinite(v) or abs(v) > 1e30 for v in vertices):
        raise ValueError
    points = []
    first = faces = 0
    stride = max(1, math.ceil(len(indices) / MAX_LINES))
    for i, raw in enumerate(indices):
        index = raw if raw >= 0 else ~raw
        if index >= count:
            raise ValueError
        if i % stride == 0:
            other = indices[first if raw < 0 else i + 1]
            other = other if other >= 0 else ~other
            points.extend(vertices[3 * index:3 * index + 3])
            points.extend(vertices[3 * other:3 * other + 3])
        if raw < 0:
            if i - first < 2:
                raise ValueError
            first = i + 1
            faces += 1
    if first != len(indices):
        raise ValueError
    facts.update({'顶点': f'{count:,}', '多边形': f'{faces:,}'})
    if stride > 1:
        facts['显示'] = f'每 {stride} 条边抽取 1 条'
    return points


def _obj(file: BinaryIO, facts: dict) -> list[float]:
    vertices, indices = array('d'), array('i')
    rows = total = 0
    while line := file.readline(65537):
        rows += 1
        total += len(line)
        if rows > 1_000_000 or len(line) > 65536 or total > 24 * 1024 * 1024:
            raise PreviewLimit('OBJ 预览上限为 24 MiB、100 万行，单行最多 64 KiB。')
        tokens = line.partition(b'#')[0].split()
        if not tokens:
            continue
        if tokens[0] == b'v':
            if len(tokens) < 4:
                raise ValueError
            vertices.extend(map(float, tokens[1:4]))
        elif tokens[0] == b'f':
            if len(tokens) < 4:
                raise ValueError
            for token in tokens[1:]:
                index = int(token.partition(b'/')[0])
                index = index - 1 if index > 0 else len(vertices) // 3 + index
                if not 0 <= index < len(vertices) // 3:
                    raise ValueError
                indices.append(index)
            indices[-1] = ~indices[-1]
        if len(vertices) > 3 * MAX_VERTICES or len(indices) > MAX_INDICES:
            raise PreviewLimit('OBJ 超过 30 万顶点或 150 万面索引，建议用建模工具打开。')
    return _wireframe(vertices, indices, facts)


def _array(file: BinaryIO, prop: tuple[int, int], types: bytes, limit: int) -> array:
    start, size = prop
    file.seek(start)
    tag, count, encoding, length = struct.unpack('<cIII', file.read(13))
    if tag not in types or encoding not in (0, 1) or length != size - 13:
        raise ValueError
    if count > limit or length > 10 * 1024 * 1024:
        raise PreviewLimit('FBX 网格超过预览上限，建议用建模工具打开。')
    result = array(tag.decode('ascii'))
    expected = count * result.itemsize
    data = file.read(length)
    if encoding:
        decoder = zlib.decompressobj()
        data = decoder.decompress(data, expected + 1)
        if not decoder.eof or decoder.unused_data:
            raise ValueError
    if len(data) != expected:
        raise ValueError
    result.frombytes(data)
    if sys.byteorder != 'little':
        result.byteswap()
    return result


def _skeleton(bones: dict, parents: dict) -> list[float]:
    """Approximate default node positions, without evaluating animation curves."""
    def position(key):
        point = [0.0, 0.0, 0.0]
        depth = 0
        while key in bones:
            depth += 1
            if depth > 128:
                raise PreviewLimit('骨骼层级过深或存在循环，无法显示默认姿态。')
            props = bones[key]
            if b'Lcl Scaling' in props:
                point = [value * scale for value, scale in zip(point, props[b'Lcl Scaling'])]
            for name in (b'Lcl Rotation', b'PreRotation'):
                for axis, degrees in enumerate(props.get(name, ())):
                    angle = math.radians(degrees)
                    a, b = (axis + 1) % 3, (axis + 2) % 3
                    x, y = point[a], point[b]
                    point[a] = x * math.cos(angle) - y * math.sin(angle)
                    point[b] = x * math.sin(angle) + y * math.cos(angle)
            if b'Lcl Translation' in props:
                point = [value + offset for value, offset in zip(point, props[b'Lcl Translation'])]
            key = parents.get(key)
        if any(not math.isfinite(value) or abs(value) > 1e30 for value in point):
            raise ValueError
        return point

    positions = {key: position(key) for key in bones}
    lines = []
    for key, parent in parents.items():
        if key in positions and parent in positions and positions[key] != positions[parent]:
            lines.extend(positions[key])
            lines.extend(positions[parent])
    return lines


def _bone_lines(file: BinaryIO, children, bones: dict, connections: tuple[int, int]) -> list[float]:
    transforms, parents = {}, {}
    for key, bounds in bones.items():
        transforms[key] = {}
        for tag, (offset, length), end in children(*bounds):
            if tag != b'Properties70':
                continue
            for name, (start, size), _ in children(offset + length, end):
                if name != b'P' or not 32 <= size <= 512:
                    continue
                file.seek(start)
                data = file.read(size)
                if data[:1] != b'S' or data[-27::9] != b'DDD':
                    continue
                field_length, = struct.unpack_from('<I', data, 1)
                field = data[5:5 + field_length]
                if field in (b'Lcl Translation', b'Lcl Rotation', b'PreRotation', b'Lcl Scaling'):
                    transforms[key][field] = struct.unpack('<xdxdxd', data[-27:])

    # A bone may also be linked to an object collection. Only retain limb pairs.
    for name, (offset, size), _ in children(*connections):
        if name == b'C' and size == 25:
            file.seek(offset)
            data = file.read(size)
            if data.startswith(b'S\x02\x00\x00\x00OOL') and data[16:17] == b'L':
                child, parent = struct.unpack('<8xqxq', data)
                if child in bones and parent in bones:
                    parents[child] = parent
    return _skeleton(transforms, parents)


def _fbx(file: BinaryIO, facts: dict) -> list[float]:
    if file.read(len(FBX_SIGNATURE)) != FBX_SIGNATURE:
        raise PreviewLimit('仅支持二进制 FBX 7.x，请用建模工具检查文本或其他格式。')
    version, = struct.unpack('<I', file.read(4))
    facts['版本'] = str(version)
    if not 7000 <= version < 8000:
        raise PreviewLimit('仅支持二进制 FBX 7.x。')
    header = struct.Struct('<QQQB' if version >= 7500 else '<IIIB')
    end_of_file = file.seek(0, 2)
    visited = 0

    def children(start: int, end: int):
        nonlocal visited
        while start < end:
            visited += 1
            if visited > 50_000:
                raise PreviewLimit('FBX 节点过多，建议用建模工具打开。')
            file.seek(start)
            stop, _, size, name_size = header.unpack(file.read(header.size))
            if not stop:
                return
            name = file.read(name_size)
            offset = file.tell()
            if offset + size > stop or stop > end:
                raise ValueError
            yield name, (offset, size), stop
            start = stop

    # Skip unrelated payloads by end offset, including textures and keyframes.
    # Independent nodes have different local transforms, so do not overlay them.
    meshes = stacks = curves = 0
    bones = {}
    connections = None
    best = None
    best_count = 0
    for group, (start, length), end in children(27, end_of_file):
        if group == b'Connections':
            connections = (start + length, end)
        if group != b'Objects':
            continue
        for name, (offset, size), stop in children(start + length, end):
            if name == b'Model':
                file.seek(offset + max(0, size - 13))
                if file.read(min(size, 13)) == b'S\x08\x00\x00\x00LimbNode':
                    file.seek(offset)
                    node_id, = struct.unpack('<xq', file.read(9))
                    bones[node_id] = (offset + size, stop)
            elif name == b'AnimationStack':
                stacks += 1
            elif name == b'AnimationCurve':
                curves += 1
            elif name == b'Geometry':
                fields = {key: data for key, data, _ in children(offset + size, stop)
                          if key in (b'Vertices', b'PolygonVertexIndex')}
                if len(fields) == 2:
                    meshes += 1
                    file.seek(fields[b'Vertices'][0] + 1)
                    count, = struct.unpack('<I', file.read(4))
                    if count > best_count:
                        best = fields
                        best_count = count
    facts.update({'网格': str(meshes), '骨骼节点': str(len(bones)),
                  '动画栈': str(stacks), '动画曲线': str(curves)})
    if not best:
        if len(bones) > 1024:
            raise PreviewLimit('骨骼超过 1,024 个，仅显示节点统计。')
        if connections and len(bones) > 1:
            return _bone_lines(file, children, bones, connections)
        return []
    vertices = _array(file, best[b'Vertices'], b'df', MAX_VERTICES * 3)
    indices = _array(file, best[b'PolygonVertexIndex'], b'i', MAX_INDICES)
    return _wireframe(vertices, indices, facts)


def mesh_preview(path: Path) -> dict:
    """The caller validates the root, relative path and file before dispatch."""
    suffix = path.suffix.lower()
    facts = {'格式': suffix[1:].upper()}
    lines = []
    try:
        if suffix not in ('.fbx', '.obj'):
            raise PreviewLimit('此模型格式暂不支持线框预览。')
        with path.open('rb') as file:
            lines = (_fbx if suffix == '.fbx' else _obj)(file, facts)
        if not lines:
            message = '未找到可显示的多边形网格。纯动画文件可查看节点统计。'
        elif facts.get('网格') == '0':
            message = '骨架示意图根据默认位置和 XYZ 旋转估算，未播放动画。'
        elif suffix == '.fbx':
            message = '显示顶点最多的网格局部线框，不应用材质、蒙皮或动画。'
        else:
            message = '显示原始多边形线框，不加载外部材质。'
    except PreviewLimit as error:
        message = str(error)
    except (ValueError, OverflowError, IndexError, struct.error, zlib.error):
        message = '无法解析网格，请检查文件是否完整或用原工具打开。'
    return {'kind': 'mesh', 'lines': lines, 'facts': facts, 'message': message}
