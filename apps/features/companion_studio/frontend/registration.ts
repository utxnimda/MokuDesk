import type { LimitedHost } from '../../../framework/module-sdk/src/index';

export async function registerProject(
  host: Pick<LimitedHost, 'callWorker' | 'companions'>,
  projectId: string,
  andSelect: boolean,
) {
  if (!host.companions) throw new Error('当前宿主尚不支持注册自定义桌宠，请升级 MokuDesk。');
  const exported = await host.callWorker<{ exportId: string }>('studio.pet.export', { projectId });
  const registered = await host.companions.install(exported.exportId);
  if (andSelect) await host.companions.select(registered.id);
  return registered;
}
