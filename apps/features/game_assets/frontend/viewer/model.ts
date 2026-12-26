import {
  DoubleSide, Group, LoadingManager, Material, Mesh, MeshLambertMaterial, MeshPhongMaterial, SkinnedMesh, SRGBColorSpace,
  Texture, TextureLoader, TextureSource,
} from 'three';
import { FBXLoader } from 'three/addons/loaders/FBXLoader.js';
import { OBJLoader } from 'three/addons/loaders/OBJLoader.js';
import { errorMessage, type LimitedHost } from '../../../../framework/module-sdk/src/index';
import { leaf } from '../assets';
import { parsePsa, parsePsk } from './actorx';
import { decodeImage, readImage, readScene, type Asset, type Nearby, type Surface } from './source';

type SurfaceMaterial = MeshPhongMaterial | MeshLambertMaterial;
export interface Model {
  tree: Group;
  materials: SurfaceMaterial[];
  meshes: number;
  triangles: number;
  bones: number;
  warnings: string[];
  dispose(): void;
}

// FBX links are labels, never URLs to load. The add-on synchronously creates
// textures, then we fill each referenced map from an approved local asset.
class LocalMaps extends TextureLoader {
  readonly blobs = new Set<string>();
  readonly references = new Set<string>();
  override load(url: string) {
    const texture = new Texture<HTMLImageElement>();
    if (url.startsWith('blob:' + location.origin + '/')) {
      this.blobs.add(url);
      texture.userData.embedded = url;
    } else if (/^data:image\/(png|jpeg|webp|bmp);base64,/i.test(url)) {
      texture.userData.embedded = url;
    } else {
      texture.userData.reference = leaf(url.replaceAll('\\', '/'));
      this.references.add(texture.userData.reference);
    }
    return texture;
  }
  release() {
    for (const url of this.blobs) URL.revokeObjectURL(url);
    this.blobs.clear();
  }
}

function parse(bytes: ArrayBuffer, path: string) {
  const manager = new LoadingManager();
  manager.setURLModifier(() => { throw new Error('模型不能直接加载外部地址。'); });
  const maps = new LocalMaps(manager);
  manager.addHandler(/.*/, maps);
  const fbx = new FBXLoader(manager);
  fbx.trimAnimationClips = true;
  try {
    const tree = /\.psa$/i.test(path) ? parsePsa(bytes)
      : /\.psk$/i.test(path) ? parsePsk(bytes)
      : /\.obj$/i.test(path)
      ? new OBJLoader(manager).parse(new TextDecoder().decode(bytes))
      : fbx.parse(bytes, '');
    return { tree, maps };
  } catch (error) {
    maps.release();
    throw new Error('模型解析失败，请检查文件版本与完整性。' + errorMessage(error).slice(0, 160));
  }
}

function disposeTree(tree: Group) {
  const materials = new Set<Material>();
  tree.traverse(node => {
    if ('geometry' in node && node.geometry) (node as Mesh).geometry.dispose();
    if ('material' in node && node.material) {
      for (const material of [node.material].flat() as Material[]) materials.add(material);
    }
    if (node instanceof SkinnedMesh) node.skeleton?.dispose();
  });
  for (const material of materials) {
    for (const field of Object.values(material)) if (field instanceof Texture) field.dispose();
    material.dispose();
  }
  tree.removeFromParent();
}

export async function loadMotion(host: LimitedHost, source: Asset, signal: AbortSignal) {
  const data = await readScene(host, source, signal);
  signal.throwIfAborted();
  if (/\.anim$/i.test(source.path)) return new TextDecoder('utf-8', { fatal: true }).decode(data);
  const { tree, maps } = parse(data, source.path);
  maps.release();
  return { tree, dispose: () => disposeTree(tree) };
}

const label = (s: string) => s.toLowerCase().trim();
const stem = (s: string) => label(leaf(s)).replace(/\.[^.]+$/, '');
function unique<T>(items: T[], matches: (item: T) => boolean) {
  const found = items.filter(matches);
  return found.length === 1 ? found[0] : undefined;
}

export function matchSurface(files: Nearby, name: string, reference: string): Surface | undefined {
  const alias = unique(files.materials, file => file.aliases.some(key => label(key) === label(name)));
  if (alias) return alias;
  if (reference) {
    return unique(files.materials, file => !!file.main && stem(file.main) === stem(reference))
      ?? unique(files.materials, file => label(file.name) === stem(reference));
  }
  return undefined;
}

export function matchColor(files: Nearby, name: string, reference: string, model: string) {
  const find = (key: string) => unique(files.textures, path => stem(path) === key);
  if (reference) {
    const exact = unique(files.textures, path => label(leaf(path)) === label(reference));
    if (exact) return exact;
    const other = find(stem(reference));
    if (other) return other;
  }
  const base = stem(model).split('@')[0];
  return find(label(name)) ?? find(base + '_diffuse') ?? find(base + '_albedo') ?? find(base);
}

// Some 3ds Max exports reference an albedo via a custom shader slot that FBXLoader
// skips. Use only a unique referenced diffuse variant for meshes of this skin.
// Separate weapon / accessory meshes may have different UVs and textures.
export function skinColor(files: Nearby, references: Set<string>, model: string, meshes: string[]) {
  const base = stem(model).split('@')[0];
  if (!/@skin/i.test(leaf(model)) || !meshes.length || !base ||
    !meshes.every(name => label(name).startsWith(base + '_'))) return;
  const candidates = [...references].filter(name => {
    const key = stem(name);
    return key.startsWith(base + '_') && /_(def|diffuse|albedo)$/.test(key);
  });
  if (candidates.length !== 1) return;
  return unique(files.textures, path => label(leaf(path)) === label(candidates[0]));
}

const channels = ['map', 'normalMap', 'emissiveMap', 'alphaMap', 'specularMap', 'bumpMap'] as const;
type Channel = typeof channels[number];

// Some game FBXs export an unused mask as an all-zero RGB stream. FBXLoader
// enables vertex tint whenever the stream exists, erasing the diffuse texture.
// Neutralize only that stream on the in-memory mesh. Materials may be shared
// with other meshes that do use authored vertex colors.
export function neutralizeEmptyFbxTint(mesh: Mesh) {
  const rgb = mesh.geometry.getAttribute('color');
  if (!rgb || rgb.itemSize !== 3 || !rgb.count || !mesh.geometry.hasAttribute('uv')) return;
  if (![mesh.material].flat().some(m => m.vertexColors && 'map' in m && m.map instanceof Texture)) return;
  for (let i = 0; i < rgb.count; i++) {
    if (rgb.getX(i) !== 0 || rgb.getY(i) !== 0 || rgb.getZ(i) !== 0) return;
  }
  for (let i = 0; i < rgb.count; i++) rgb.setXYZ(i, 1, 1, 1);
  rgb.needsUpdate = true;
}

export async function loadModel(host: LimitedHost, asset: Asset, files: Nearby, signal: AbortSignal): Promise<Model> {
  const data = await readScene(host, asset, signal);
  signal.throwIfAborted();
  const { tree, maps } = parse(data, asset.path);
  const warnings = new Set(files.warnings);
  const meshNames = new Map<SurfaceMaterial, string[]>();
  const images = new Map<string, Promise<HTMLImageElement>>();
  const bones = new Set<string>();
  let meshes = 0, triangles = 0;
  try {
    tree.traverse(node => {
      if ('isLight' in node || 'isCamera' in node) node.visible = false;
      if ('isBone' in node) bones.add(node.uuid);
      if (!(node instanceof Mesh)) return;
      meshes++;
      triangles += Math.floor((node.geometry.index?.count ?? node.geometry.getAttribute('position')?.count ?? 0) / 3);
      if (node instanceof SkinnedMesh) node.frustumCulled = false;
      if (!node.geometry.hasAttribute('normal')) node.geometry.computeVertexNormals();
      for (const material of [node.material].flat()) {
        if (material instanceof MeshPhongMaterial || material instanceof MeshLambertMaterial) {
          if (!meshNames.has(material)) meshNames.set(material, []);
          meshNames.get(material)!.push(node.name);
        }
      }
    });
    if (!meshes || !triangles) throw new Error('文件中没有可绘制的网格。请选择与此动作配套的模型。');
    if (meshes > 2000 || triangles > 2_000_000 || meshNames.size > 128) {
      throw new Error('模型超过交互预览的网格、三角形或材质上限。');
    }
    for (const [material, names] of meshNames) {
      const ref = material.map?.userData.reference ?? '';
      const surface = matchSurface(files, material.name, ref);
      material.side = DoubleSide;
      if (surface?.color) {
        material.color.fromArray(surface.color);
        if (surface.color.length === 4) material.opacity = surface.color[3];
      }
      if (surface?.opacity !== undefined) material.opacity = surface.opacity;
      const paths: Partial<Record<Channel, string>> = {
        map: surface?.main ?? (material.map?.userData.embedded ? undefined : matchColor(files, material.name, ref, asset.path)),
        normalMap: surface?.normal, emissiveMap: surface?.emissive,
      };
      const inferred = !paths.map && !material.map ? skinColor(files, maps.references, asset.path, names) : undefined;
      if (inferred) paths.map = inferred;
      for (const slot of channels) {
        const initial = material[slot];
        const file = paths[slot] ?? (initial?.userData.reference
          ? unique(files.textures, path => label(leaf(path)) === label(initial.userData.reference)) : undefined);
        const embedded: string | undefined = initial?.userData.embedded;
        const key = file || embedded;
        if (!key) {
          if (initial) {
            warnings.add('部分贴图未找到，可在材质中手动指定主贴图。');
            material[slot] = null;
          }
          continue;
        }
        signal.throwIfAborted();
        try {
          if (!images.has(key)) {
            if (images.size >= 24) throw new Error('最多同时预览 24 张贴图。');
            images.set(key, file ? readImage(host, { root: asset.root, path: file }, signal) : decodeImage(key, signal));
          }
          const image = await images.get(key)!;
          // A shared FBX map may resolve to different Unity textures per material.
          const texture = initial?.clone() ?? new Texture();
          texture.source = new TextureSource(image);
          texture.userData = {};
          texture.name = file ? leaf(file) : '内嵌贴图';
          if (slot === 'map' || slot === 'emissiveMap') texture.colorSpace = SRGBColorSpace;
          texture.needsUpdate = true;
          material[slot] = texture;
          if (slot === 'emissiveMap' && !material.emissive.getHex()) material.emissive.setScalar(1);
        } catch (error) {
          signal.throwIfAborted();
          material[slot] = null;
          warnings.add((file ? leaf(file) : '内嵌贴图') + ' 加载失败 · ' + errorMessage(error));
        }
      }
      if (material.map && !surface?.color) material.color.setScalar(1);
      if (material.map && inferred) {
        // Custom skin shaders use vertex data as masks. Show the referenced
        // albedo unmodulated, without rewriting the original vertex stream.
        material.vertexColors = false;
        warnings.add('换装模型使用自定义材质，按引用的主贴图预览，未叠加顶点色。');
      }
      if (material.opacity < 1 || material.alphaMap) material.transparent = true;
      if (material.map && !material.transparent) material.alphaTest = 0.12;
      material.needsUpdate = true;
    }
    if (/\.fbx$/i.test(asset.path)) tree.traverse(node => {
      if (node instanceof Mesh) neutralizeEmptyFbxTint(node);
    });
    return { tree, materials: [...meshNames.keys()], meshes, triangles, bones: bones.size,
      warnings: [...warnings], dispose: () => disposeTree(tree) };
  } catch (error) {
    disposeTree(tree);
    throw error;
  } finally {
    maps.release();
  }
}
