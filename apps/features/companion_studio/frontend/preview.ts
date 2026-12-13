import { onScopeDispose, ref, shallowRef, watch, type Ref } from 'vue';
import { errorMessage, type LimitedHost } from '../../../framework/module-sdk/src/index';
import type { ActionId, ActionPreview, ActionPreviewPayload, JobResult, StudioProject } from './types';

interface PreviewChunk {
  data: string;
  nextOffset: number;
  total: number;
}

export function useActionPreview(
  host: Pick<LimitedHost, 'callWorker'>,
  project: Ref<StudioProject | null>,
  action: Ref<ActionId>,
) {
  const preview = shallowRef<ActionPreview | null>(null);
  const loading = ref(false);
  const failure = ref('');
  let revision = 0;
  let objectUrl = '';

  function clear() {
    revision++;
    if (objectUrl) URL.revokeObjectURL(objectUrl);
    objectUrl = '';
    preview.value = null;
    loading.value = false;
    failure.value = '';
  }

  async function load(result?: JobResult) {
    const projectId = project.value?.id;
    const actionId = action.value;
    if (result && (result.project.id !== projectId || result.actionId !== actionId)) return;
    clear();
    if (!projectId || !project.value?.actions[actionId]) return;
    const request = revision;
    loading.value = true;
    try {
      const source = result ?? await host.callWorker<ActionPreviewPayload>('studio.action.preview', { projectId, actionId });
      if (request !== revision) return;
      const { previewUrl, stillUrl, frameThumbs, previewBytes, previewRevision } = source;
      preview.value = { actionId, previewUrl, stillUrl, frameThumbs };
      if (previewUrl) return;
      if (!previewRevision || !previewBytes || !Number.isSafeInteger(previewBytes) || previewBytes < 1 || previewBytes > 32 * 1024 * 1024) {
        throw new Error('动画预览的版本或文件大小异常。');
      }
      // Keep showing the still while transferring large APNGs within the worker's message limit.
      const bytes = new Uint8Array(previewBytes);
      for (let offset = 0; offset < previewBytes;) {
        const { data, nextOffset, total } = await host.callWorker<PreviewChunk>('studio.action.preview.chunk', {
          projectId, actionId, offset, revision: previewRevision,
        });
        if (request !== revision) return;
        const chunk = atob(data);
        if (total !== previewBytes || !chunk.length || nextOffset !== offset + chunk.length || nextOffset > total) {
          throw new Error('动画分片不完整，或文件在加载期间发生变化。');
        }
        for (let i = 0; i < chunk.length; i++) bytes[offset + i] = chunk.charCodeAt(i);
        offset = nextOffset;
      }
      objectUrl = URL.createObjectURL(new Blob([bytes], { type: 'image/png' }));
      preview.value = { actionId, previewUrl: objectUrl, stillUrl, frameThumbs };
    } catch (cause) {
      if (request === revision) failure.value = errorMessage(cause);
    } finally {
      if (request === revision) loading.value = false;
    }
  }

  watch([() => project.value?.id, action], () => void load());
  onScopeDispose(clear);
  return { preview, loading, failure, load, clear };
}
