import { ref } from 'vue';

export type FractalFunctionId = 'mandelbox' | 'menger' | 'apollonian' | 'mandelbrot' | 'julia' | 'newton';
export type FractalSpeed = 'slow' | 'normal' | 'fast';

export interface FractalFunctionMeta {
  readonly id: FractalFunctionId;
  readonly modeIndex: number;
  readonly label: string;
  readonly dimension: '3D' | '2D';
  readonly formula: string;
  readonly description: string;
}

export const FRACTAL_FUNCTIONS: readonly FractalFunctionMeta[] = Object.freeze([
  {
    id: 'mandelbox',
    modeIndex: 0,
    label: '曼德盒空间折叠',
    dimension: '3D',
    formula: 'BoxFold + SphereFold (KIFS)',
    description: '无限对称递归的 3D 科幻巨构建筑回廊，镜头持续向深渊穿越',
  },
  {
    id: 'menger',
    modeIndex: 1,
    label: '门格海绵回廊',
    dimension: '3D',
    formula: 'Menger Recursive Cross-Cut',
    description: '立方体逐级递归镂空的 3D 几何长廊，呈现无限深邃的结构层次',
  },
  {
    id: 'apollonian',
    modeIndex: 2,
    label: '阿波罗球体嵌套',
    dimension: '3D',
    formula: 'Sphere Inversion p → k·p / |p|²',
    description: '球面反演无限相切嵌套的星体水晶泡，穿梭于自相似空腔',
  },
  {
    id: 'mandelbrot',
    modeIndex: 3,
    label: '曼德博无限深潜',
    dimension: '2D',
    formula: 'zₙ₊₁ = zₙ² + c',
    description: '经典复平面分形持续向海马谷螺旋深潜，层层涌现迷你曼德博',
  },
  {
    id: 'julia',
    modeIndex: 4,
    label: '朱利亚星云',
    dimension: '2D',
    formula: 'zₙ₊₁ = zₙ² + c₀(t)',
    description: '参数沿边界连续演化并响应光标微调，化作呼吸的嵌套电光星云',
  },
  {
    id: 'newton',
    modeIndex: 5,
    label: '牛顿晶体分形',
    dimension: '2D',
    formula: 'zₙ₊₁ = zₙ − (zₙ⁶ − 1) / 6zₙ⁵',
    description: '六重对称星芒牛顿迭代收敛盆无限螺旋下潜，呈现上帝之眼晶体花瓣',
  },
]);

const STORAGE_KEY = 'mokudesk:fractal-prefs:v1';

function isFunctionId(value: unknown): value is FractalFunctionId {
  return FRACTAL_FUNCTIONS.some((item) => item.id === value);
}

function isSpeed(value: unknown): value is FractalSpeed {
  return value === 'slow' || value === 'normal' || value === 'fast';
}

function loadSaved(): { fn: FractalFunctionId; speed: FractalSpeed; paused: boolean } {
  try {
    if (typeof window === 'undefined' || !window.localStorage) {
      return { fn: 'mandelbrot', speed: 'normal', paused: false };
    }
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return { fn: 'mandelbrot', speed: 'normal', paused: false };
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    return {
      fn: isFunctionId(parsed.fn) ? parsed.fn : 'mandelbrot',
      speed: isSpeed(parsed.speed) ? parsed.speed : 'normal',
      paused: parsed.paused === true,
    };
  } catch {
    return { fn: 'mandelbrot', speed: 'normal', paused: false };
  }
}

const initial = loadSaved();
export const fractalFunction = ref<FractalFunctionId>(initial.fn);
export const fractalSpeed = ref<FractalSpeed>(initial.speed);
export const fractalPaused = ref<boolean>(initial.paused);

function persist() {
  try {
    if (typeof window !== 'undefined' && window.localStorage) {
      window.localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({
          fn: fractalFunction.value,
          speed: fractalSpeed.value,
          paused: fractalPaused.value,
        }),
      );
    }
  } catch {
    /* ignore storage quota / private mode errors */
  }
}

export function setFractalFunction(id: FractalFunctionId) {
  fractalFunction.value = id;
  persist();
}

export function setFractalSpeed(speed: FractalSpeed) {
  fractalSpeed.value = speed;
  persist();
}

export function toggleFractalPaused() {
  fractalPaused.value = !fractalPaused.value;
  persist();
}

export function fractalMeta(id: FractalFunctionId): FractalFunctionMeta {
  return FRACTAL_FUNCTIONS.find((item) => item.id === id) ?? FRACTAL_FUNCTIONS[0];
}
