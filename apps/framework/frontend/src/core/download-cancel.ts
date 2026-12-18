import { reactive } from 'vue';
import { errorMessage } from './host';

// Only the original transfer can report the outcome. Once it settles, ignore
// a late acknowledgement from the separate cancellation command.
export function useDownloadCancellation() {
  const cancelStatus = reactive<Record<string, string>>({});
  const cancelPending = reactive(new Set<string>());
  function finishDownload(id: string) {
    delete cancelStatus[id];
    cancelPending.delete(id);
  }
  async function requestCancel(id: string, cancel: (id: string) => Promise<boolean>) {
    if (cancelPending.has(id)) return;
    cancelPending.add(id);
    cancelStatus[id] = '正在请求取消…';
    try {
      const accepted = await cancel(id);
      if (cancelStatus[id]) {
        cancelStatus[id] = accepted ? '已请求取消，等待下载结束…' : '取消未受理，等待最终结果…';
      }
    } catch (error) {
      cancelPending.delete(id);
      if (cancelStatus[id]) cancelStatus[id] = '取消请求失败，等待下载结果：' + errorMessage(error);
    }
  }
  return { cancelStatus, cancelPending, requestCancel, finishDownload };
}
