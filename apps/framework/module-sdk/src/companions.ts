/** Optional module SDK contract for registering and selecting custom desktop companions. */

export interface RegisteredCompanion {
  id: string;
  label: string;
  description: string;
  custom?: boolean;
  assets: Record<string, string>;
  primaryAction?: string;
}

export interface CompanionStudioClient {
  list(): Promise<RegisteredCompanion[]>;
  install(exportId: string): Promise<RegisteredCompanion>;
  select(modelId: string): Promise<void>;
}

export type CompanionOperation =
  | { action: 'list'; params: Record<string, never> }
  | { action: 'install'; params: { exportId: string } }
  | { action: 'select'; params: { modelId: string } };

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

const SLUG_RE = /^[a-z0-9][a-z0-9_-]{0,63}$/;
const MODEL_ID_RE = /^[a-z0-9][a-z0-9-]{0,63}$/;

export function parseCompanionOperation(action: unknown, params: unknown): CompanionOperation {
  if (!isRecord(params)) throw new Error('无效的桌宠注册参数。');
  if (action === 'list') {
    if (Object.keys(params).length !== 0) throw new Error('桌宠列表请求不接受额外参数。');
    return { action: 'list', params: {} as Record<string, never> };
  }
  if (action === 'install') {
    const exportId = params.exportId;
    if (typeof exportId !== 'string' || !SLUG_RE.test(exportId) || Object.keys(params).length !== 1) {
      throw new Error('无效的桌宠导出标识。');
    }
    return { action: 'install', params: { exportId } };
  }
  if (action === 'select') {
    const modelId = params.modelId;
    if (typeof modelId !== 'string' || !MODEL_ID_RE.test(modelId) || Object.keys(params).length !== 1) {
      throw new Error('无效的桌宠模型标识。');
    }
    return { action: 'select', params: { modelId } };
  }
  throw new Error('不支持的桌宠注册操作。');
}
