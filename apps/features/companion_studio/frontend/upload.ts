import { errorMessage, type LimitedHost } from '../../../framework/module-sdk/src/index';
import { masterSize, uploadLimitMiB, type UploadKind } from './quality';

interface UploadOptions {
  host: Pick<LimitedHost, 'callWorker'>;
  kind: UploadKind;
  file: File;
  canvas: number;
  disposed: () => boolean;
  progress?: (percent: number) => void;
}

// Keep each Base64 frame below the 64 KiB RPC limit and read no more than ~1 MiB at once.
export async function withUpload<T>(
  { host, kind, file, canvas, disposed, progress }: UploadOptions,
  take: (uploadId: string) => Promise<T>,
): Promise<T> {
  const limit = uploadLimitMiB(kind, canvas);
  if (!file.size || file.size > limit * 1024 * 1024) throw new Error(`请选择非空且不超过 ${limit} MiB 的文件。`);
  const checkActive = () => {
    if (disposed()) throw new Error('工坊已关闭，停止传输。');
  };
  checkActive();
  const { uploadId } = await host.callWorker<{ uploadId: string }>('studio.upload.begin', {
    kind, fileName: file.name, totalBytes: file.size,
    ...(kind === 'video' && canvas === masterSize ? { canvasSize: canvas } : {}),
  });
  const chunkSize = 33 * 1024;
  const blockSize = 32 * chunkSize;
  try {
    for (let start = 0; start < file.size; start += blockSize) {
      checkActive();
      const bytes = new Uint8Array(await file.slice(start, start + blockSize).arrayBuffer());
      if (bytes.length !== Math.min(blockSize, file.size - start)) throw new Error('文件读取不完整，请重新选择。');
      for (let offset = 0; offset < bytes.length; offset += chunkSize) {
        checkActive();
        const slice = bytes.subarray(offset, offset + chunkSize);
        const ack = await host.callWorker<{ uploadId: string; written: number }>('studio.upload.chunk', {
          uploadId, dataBase64: btoa(String.fromCharCode(...slice)),
        });
        if (ack.uploadId !== uploadId || ack.written !== start + offset + slice.length) {
          throw new Error('上传分片回执不匹配，请重新上传。');
        }
      }
      progress?.(Math.floor((start + bytes.length) * 100 / file.size));
    }
    checkActive();
    const done = await host.callWorker<{ uploadId: string; kind: string; bytes: number }>('studio.upload.finish', { uploadId });
    if (done.uploadId !== uploadId || done.bytes !== file.size || done.kind !== kind) {
      throw new Error('上传完成回执不匹配，请重新上传。');
    }
    checkActive();
    return await take(uploadId);
  } catch (cause) {
    try {
      await host.callWorker('studio.upload.abort', { uploadId });
    } catch (cleanup) {
      throw new Error(`${errorMessage(cause)} 无法确认临时文件清理状态，重试前请核对任务进度。${errorMessage(cleanup)}`);
    }
    throw cause;
  }
}
