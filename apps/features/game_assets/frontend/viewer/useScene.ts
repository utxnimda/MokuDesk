import { computed, onBeforeUnmount, onMounted, ref, shallowRef, type Ref } from 'vue';
import { Mesh, SRGBColorSpace, Texture } from 'three';
import { errorMessage, type LimitedHost } from '../../../../framework/module-sdk/src/index';
import { leaf, type Preview } from '../assets';
import type { BoundClip } from './animation';
import { loadModel, neutralizeEmptyFbxTint, type Model } from './model';
import { useMotions } from './motions';
import { nearby, readImage, type Asset, type Nearby } from './source';
import { createStage } from './stage';
import type { Player } from './player';

type Stage = ReturnType<typeof createStage>;
type Picker = 'model' | 'texture' | 'motion';
const same = (a: Asset, b: Asset) => a.root === b.root && a.path === b.path;

/** One inspector session owns one GPU scene and, at most, one separate motion source. */
export function useScene(
  host: LimitedHost, asset: Asset, mount: Ref<HTMLElement | undefined>,
  info: (data: Preview['entry']) => void, fallback: () => void,
) {
  const controller = new AbortController();
  const { signal } = controller;
  const stage = shallowRef<Stage>();
  const model = shallowRef<Model>();
  const modelFile = ref<Asset>();
  const busy = ref('正在查找模型与动作…'), issue = ref('');
  const motions = useMotions(host, setClip);
  const bound = shallowRef<BoundClip>();
  const playing = ref(false), time = ref(0), loop = ref(true), speed = ref(1);
  const wire = ref(false), skeleton = ref(false);
  const picker = ref<Picker>(), slot = ref(0);
  const materials = ref<{ name: string; tint: string; main: string; preview?: string; extra: string }[]>([]);
  const warnings = computed(() => [...(model.value?.warnings ?? []), ...(bound.value?.warnings ?? [])]);
  let requested: Asset | undefined;
  function sync(player: Player) {
    time.value = player.time;
    playing.value = player.playing;
    loop.value = player.loop;
  }
  function updateMaterials() {
    materials.value = model.value?.materials.map((m, i) => ({
      name: m.name || '材质 ' + (i + 1), tint: '#' + m.color.getHexString(),
      main: m.map?.name || '',
      preview: m.map?.image instanceof HTMLImageElement && m.map.image.src.startsWith('data:image/webp;base64,')
        ? m.map.image.src : undefined,
      extra: [m.normalMap && '法线', m.emissiveMap && '自发光', m.alphaMap && '透明度',
        m.specularMap && '高光', m.bumpMap && '凹凸'].filter(Boolean).join(' · '),
    })) ?? [];
  }
  function release() {
    motions.reset();
    stage.value?.dispose();
    model.value = stage.value = bound.value = undefined;
    skeleton.value = wire.value = false;
    playing.value = false;
    time.value = 0;
    updateMaterials();
  }
  function failed(error: unknown) {
    if (signal.aborted) return;
    issue.value = errorMessage(error);
    if (!model.value) fallback();
  }
  function setClip(clip?: BoundClip) {
    const view = stage.value!;
    view.player.select(clip?.clip, clip?.loop);
    bound.value = clip;
    view.refresh();
  }
  async function show(file: Asset, found?: Nearby) {
    busy.value = '正在载入模型与贴图…';
    issue.value = '';
    try {
      const files = found ?? await nearby(host, file);
      if (/\.uasset$/i.test(file.path) && files.scene) file = { ...file, path: files.scene };
      const next = await loadModel(host, file, files, signal);
      if (signal.aborted) { next.dispose(); return; }
      let view: Stage;
      try {
        view = createStage(mount.value!, next, host.visibility, sync, message => {
          if (view === stage.value) { release(); failed(new Error(message)); }
        });
      } catch (e) { next.dispose(); throw e; }
      release();
      stage.value = view;
      view.player.speed = speed.value;
      model.value = next;
      modelFile.value = file;
      updateMaterials();
      motions.start(file, next.tree);
      busy.value = '';
      const initial = requested;
      requested = undefined;
      if (initial && !same(file, initial)) {
        await motions.open(initial, '已打开');
        if (motions.problem.value && !signal.aborted && stage.value === view) {
          requested = initial;
          fallback();
        }
      } else if (initial && next.tree.animations.length) await motions.select('internal:0');
    } catch (e) {
      if (!model.value && /\.fbx$/i.test(asset.path)) requested = asset;
      failed(e);
    } finally { busy.value = ''; }
  }
  async function init() {
    try {
      const files = await nearby(host, asset);
      if (signal.aborted) return;
      info(files.entry);
      const motion = /\.(anim|psa)$/i.test(asset.path) || files.motions.includes(asset.path);
      if (motion) requested = asset;
      if (motion && files.models.length) {
        await show({ root: asset.root, path: files.models[0] }, files);
      } else if (/\.(anim|psa)$/i.test(asset.path)) {
        throw new Error('未找到配套模型，请选择带有相同骨骼的模型。');
      } else await show(asset, files);
    } catch (e) { busy.value = ''; failed(e); }
  }
  async function replaceColor(file: Asset) {
    busy.value = '正在读取贴图…';
    issue.value = '';
    try {
      const image = await readImage(host, file, signal);
      if (signal.aborted || !model.value) return;
      const mat = model.value.materials[slot.value];
      const original = mat.map;
      const texture = new Texture(image);
      if (original) {
        texture.offset.copy(original.offset);
        texture.repeat.copy(original.repeat);
        texture.wrapS = original.wrapS;
        texture.wrapT = original.wrapT;
      }
      texture.colorSpace = SRGBColorSpace;
      texture.name = leaf(file.path);
      texture.needsUpdate = true;
      mat.map = texture;
      if (!original && modelFile.value && /\.fbx$/i.test(modelFile.value.path)) {
        model.value.tree.traverse(node => {
          if (node instanceof Mesh && [node.material].flat().includes(mat)) neutralizeEmptyFbxTint(node);
        });
      }
      if (original && !model.value.materials.some(m => Object.values(m).includes(original))) original.dispose();
      mat.color.setScalar(1);
      if (!mat.transparent) mat.alphaTest = .12;
      mat.needsUpdate = true;
      updateMaterials();
      stage.value!.invalidate();
    } catch (e) { failed(e); }
    finally { busy.value = ''; }
  }
  function pick(file: Asset) {
    const kind = picker.value;
    picker.value = undefined;
    if (busy.value) return;
    if (kind === 'model') void show(file);
    else if (kind === 'texture') void replaceColor(file);
    else if (kind === 'motion') void motions.open(file);
  }
  function seek(value: number) {
    const view = stage.value!;
    view.player.playing = false;
    view.player.seek(value);
    view.refresh();
  }
  function toggle() {
    const view = stage.value!;
    view.player.toggle();
    view.refresh();
  }
  onMounted(init);
  onBeforeUnmount(() => { controller.abort(); release(); });
  return { stage, model, modelFile, busy, issue, motions, bound, playing, time,
    loop, speed, skeleton, wire, picker, slot, materials, warnings, pick, seek, toggle };
}
