import type { CompanionCatalog } from '../../framework/frontend/src/companions/contracts';
import amuStill from '../../features/companion/assets/amu-moon/still.png';
import amuIdle from '../../features/companion/assets/amu-moon/idle.png';
import amuWave from '../../features/companion/assets/amu-moon/wave.png';
import amuWorking from '../../features/companion/assets/amu-moon/thinking.png';

export const companions: CompanionCatalog = Object.freeze({
  defaultId: 'amu-moon',
  models: Object.freeze([
    Object.freeze({
      id: 'amu-moon',
      label: '星月 阿沐',
      description: '待机呼吸歪头、点击挥手打招呼，还可在电脑前专注使用 AI 工作。',
      assets: Object.freeze({
        idle: amuIdle,
        still: amuStill,
        wave: amuWave,
        thinking: amuWorking,
      }),
      actionDurationsMs: Object.freeze({ wave: 2158, thinking: 4000 }),
      actionLabels: Object.freeze({ thinking: 'AI 工作' }),
      primaryAction: 'wave',
    }),
  ]),
});
