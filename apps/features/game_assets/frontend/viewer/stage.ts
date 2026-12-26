import {
  Box3, DirectionalLight, GridHelper, HemisphereLight, PerspectiveCamera, Scene, SkeletonHelper,
  Vector3, WebGLRenderer,
} from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import type { ModuleVisibilityClient } from '../../../../framework/module-sdk/src/index';
import type { Model } from './model';
import { Player } from './player';

export type View = 'front' | 'side' | 'top';

export function createStage(
  mount: HTMLElement, model: Model, visibility: ModuleVisibilityClient | undefined,
  sync: (player: Player) => void, fail: (message: string) => void,
) {
  model.tree.updateMatrixWorld(true);
  const box = new Box3().setFromObject(model.tree, true);
  const center = box.getCenter(new Vector3());
  const size = box.getSize(new Vector3());
  const span = Math.max(size.x, size.y, size.z);
  if (!Number.isFinite(span + center.length()) || span <= 0) throw new Error('网格的坐标或尺寸无效。');

  const canvas = document.createElement('canvas');
  canvas.setAttribute('aria-label', '三维模型，左键旋转，滚轮缩放，右键平移');
  const context = canvas.getContext('webgl2', { alpha: true, antialias: true });
  if (!context) throw new Error('当前系统无法启用 WebGL 2，请检查显卡驱动与硬件加速。');
  const renderer = new WebGLRenderer({ canvas, context, alpha: true, antialias: true });
  const scene = new Scene();
  const camera = new PerspectiveCamera(34, 1, span / 1000, span * 100);
  const controls = new OrbitControls(camera, canvas);
  controls.minDistance = span * 0.025;
  controls.maxDistance = span * 40;
  const player = new Player(model.tree);
  const key = new DirectionalLight(0xfff5e8, 1.85);
  const fill = new DirectionalLight(0xd6e9ff, 0.85);
  const rim = new DirectionalLight(0xc9e1ff, 1.6);
  key.position.set(3, 5, 4);
  fill.position.set(-4, 1, 2);
  rim.position.set(0, 3, -4);
  const grid = new GridHelper(span * 2.5, 20, 0x6688aa, 0x7f93a8);
  grid.position.set(center.x, box.min.y - span * 0.002, center.z);
  grid.material.transparent = true;
  grid.material.opacity = 0.34;
  const bones = new SkeletonHelper(model.tree);
  bones.visible = false;
  for (const material of [bones.material].flat()) {
    material.depthTest = false;
    material.transparent = true;
  }
  bones.renderOrder = 10;
  scene.add(model.tree, new HemisphereLight(0xfffcf6, 0xb3bacc, 1.75), key, fill, rim, grid, bones);
  mount.append(canvas);

  let frame = 0, previous = 0;
  let suspended = false, closed = false;
  let view: View = 'front', manual = false;
  function draw(now: number) {
    frame = 0;
    if (closed || suspended) return;
    try {
      if (player.playing) {
        if (previous) player.advance((now - previous) / 1000);
        sync(player);
      }
      previous = player.playing ? now : 0;
      renderer.render(scene, camera);
      if (player.playing) invalidate();
    } catch {
      fail('绘制模型失败，请检查显卡或重新选择模型。');
    }
  }
  function invalidate() {
    if (!frame && !closed && !suspended) frame = requestAnimationFrame(draw);
  }
  function refresh() {
    previous = 0;
    sync(player);
    invalidate();
  }
  function orient(next: View = 'front') {
    view = next;
    manual = false;
    const width = next === 'side' ? size.z : size.x;
    const height = next === 'top' ? size.z : size.y;
    const depth = next === 'top' ? size.y : next === 'side' ? size.x : size.z;
    const distance = Math.max(height, width / camera.aspect, span * .18) * .6 /
      Math.tan(camera.fov * Math.PI / 360) + depth * .5;
    controls.target.copy(center);
    if (next === 'side') camera.position.set(1, .08, 0);
    else if (next === 'top') camera.position.set(0, 1, .001);
    else camera.position.set(0, .08, 1);
    camera.position.normalize().multiplyScalar(distance).add(center);
    controls.update();
    invalidate();
  }
  function resize() {
    const width = mount.clientWidth, height = mount.clientHeight;
    if (!width || !height) return;
    renderer.setPixelRatio(Math.min(devicePixelRatio, 2, 3072 / Math.max(width, height)));
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    if (!manual) orient(view);
    invalidate();
  }
  function visible() {
    suspended = document.hidden || visibility?.visible === false;
    if (frame) cancelAnimationFrame(frame);
    frame = previous = 0;
    if (!suspended) { resize(); invalidate(); }
  }
  function contextLost() { fail('图形上下文已丢失，请重新打开模型。'); }
  const observer = new ResizeObserver(resize);
  observer.observe(mount);
  canvas.addEventListener('webglcontextlost', contextLost);
  controls.addEventListener('start', () => { manual = true; });
  controls.addEventListener('change', invalidate);
  document.addEventListener('visibilitychange', visible);
  const unsubscribe = visibility?.onChange(visible);
  visible();
  return {
    player, orient, refresh, invalidate,
    skeleton(show: boolean) { bones.visible = show; invalidate(); },
    wireframe(show: boolean) {
      for (const material of model.materials) material.wireframe = show;
      invalidate();
    },
    dispose() {
      closed = true;
      cancelAnimationFrame(frame);
      unsubscribe?.();
      document.removeEventListener('visibilitychange', visible);
      canvas.removeEventListener('webglcontextlost', contextLost);
      observer.disconnect();
      player.dispose();
      controls.dispose();
      bones.dispose();
      grid.dispose();
      model.dispose();
      renderer.dispose();
      renderer.forceContextLoss();
      canvas.remove();
    },
  };
}
