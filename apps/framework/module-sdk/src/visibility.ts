/** Negotiated on the owning page; legacy hosts do not expose this capability. */
export interface ModuleVisibilityClient {
  readonly visible: boolean;
  onChange(listener: (visible: boolean) => void): () => void;
}

/**
 * Schedule display reads after bootstrap, independently of background work.
 * A late result must check isCurrent() before applying state or requesting more data.
 */
export function startDisplayPolling(
  visibility: ModuleVisibilityClient | undefined,
  intervalMs: number,
  poll: (isCurrent: () => boolean) => Promise<void>,
): () => void {
  let timer: ReturnType<typeof setInterval> | undefined;
  let revision = 0;

  function stop() {
    revision++;
    if (timer !== undefined) clearInterval(timer);
    timer = undefined;
  }

  function start(refresh: boolean) {
    if (timer !== undefined) return;
    const version = revision;
    const isCurrent = () => version === revision;
    let pending = false;
    const tick = async () => {
      if (!isCurrent() || pending) return;
      pending = true;
      try { await poll(isCurrent); }
      finally { pending = false; }
    };
    timer = setInterval(tick, intervalMs);
    if (refresh) void tick();
  }

  if (visibility?.visible !== false) start(false);
  const unsubscribe = visibility?.onChange(visible => visible ? start(true) : stop());
  return () => { unsubscribe?.(); stop(); };
}
