import type { CompanionCatalog } from '../../framework/frontend/src/companions/contracts';
import amuLoop from '../../features/companion/assets/amu-01/loop.png';
import amuStill from '../../features/companion/assets/amu-01/still.png';
import amuThinking from '../../features/companion/assets/amu-01/thinking.webm';

export const companions: CompanionCatalog = Object.freeze({
  defaultId: 'amu-01',
  models: Object.freeze([
    Object.freeze({
      id: 'amu-01',
      label: '阿沐',
      description: '骑行时陪伴你，也可以在电脑前托腮思考片刻。',
      assets: Object.freeze({ idle: amuLoop, still: amuStill, thinking: amuThinking }),
      actionMediaTypes: Object.freeze({ thinking: 'video' }),
      videoFrames: Object.freeze({ thinking: Object.freeze({ count: 145, fps: 24 }) }),
      actionDurationsMs: Object.freeze({ thinking: 6042 }),
      primaryAction: 'thinking',
    }),
  ]),
});
