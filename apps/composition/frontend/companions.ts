import type { CompanionCatalog } from '../../framework/frontend/src/companions/contracts';
import amuStill from '../../features/companion/assets/amu-moon/still.png';
import amuIdle from '../../features/companion/assets/amu-moon/idle.png';
import amuWave from '../../features/companion/assets/amu-moon/wave.png';
import amuWorking from '../../features/companion/assets/amu-moon/thinking.png';
import amuEat from '../../features/companion/assets/amu-moon/eat.png';

export const companions: CompanionCatalog = Object.freeze({
  defaultId: 'amu-moon',
  models: Object.freeze([
    Object.freeze({
      id: 'amu-moon',
      label: '星月 阿沐',
      description: '待机呼吸歪头、点击挥手打招呼，还有 3D 质感用电脑工作与开心吃饭动作。',
      assets: Object.freeze({
        idle: amuIdle,
        still: amuStill,
        wave: amuWave,
        thinking: amuWorking,
        eat: amuEat,
      }),
      enhanceLines: true,
      actionDurationsMs: Object.freeze({ wave: 2158, thinking: 3984, eat: 3984 }),
      loopingImages: Object.freeze(['wave', 'thinking', 'eat'] as const),
      actionLabels: Object.freeze({ thinking: '用电脑', eat: '吃饭' }),
      primaryAction: 'wave',
    }),
  ]),
});
