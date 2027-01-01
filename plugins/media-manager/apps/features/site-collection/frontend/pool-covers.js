// The webview sends only a Pool ID to the local worker. Never put a site-supplied
// URL in the DOM or pass one through the authenticated session bridge.
async function fetchCover(number, signal) {
  if (!Number.isInteger(number) || number < 1 || number > 2147483647) throw new Error("Pool 编号无效");
  const response = await fetch("/api/site-collection/pool-cover", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pool_id: number }), cache: "no-store", redirect: "error", signal,
  });
  if (response.status === 204) return null;
  if (response.status !== 200 || response.headers.get("content-type")?.split(";")[0] !== "image/jpeg") {
    throw new Error("在线封面加载失败（HTTP " + response.status + "）");
  }
  const blob = await response.blob();
  if (!blob.size || blob.size > 256 * 1024) throw new Error("预览大小异常");
  return blob;
}

// One observer and a bounded, in-memory cache per active site. Each mounted
// card owns its blob URL, so eviction cannot break another visible card.
export function createPoolPreviews() {
  const cache = new Map(), cards = new Map(), pending = new Set();
  let observer, running = 0;
  function pump() {
    if (!pending.size || document.hidden) return;
    while (pending.size && running < 2) {
      const job = pending.values().next().value;
      pending.delete(job);
      job.started = true;
      observer.unobserve(job.element);
      running++;
      load(job).finally(() => { running--; pump(); });
    }
  }
  async function load(job) {
    const { number, done, controller } = job;
    const timer = setTimeout(() => controller.abort(), 45000);
    try {
      const blob = await fetchCover(number, controller.signal);
      if (job.removed) return;
      if (cache.size >= 60) cache.delete(cache.keys().next().value);
      cache.set(number, blob);
      done(blob);
    } catch (error) {
      if (!job.removed) done(null, controller.signal.aborted ? "在线封面请求超时" : error.message);
    } finally { clearTimeout(timer); }
  }
  function remove(job) {
    job.removed = true;
    pending.delete(job);
    job.controller.abort();
    observer?.unobserve(job.element);
    cards.delete(job.element);
  }
  function watch(element, number, done) {
    if (cache.has(number)) {
      done(cache.get(number));
      return;
    }
    if (!observer) {
      observer = new IntersectionObserver(entries => {
        for (const entry of entries) {
          const job = cards.get(entry.target);
          if (!job || job.started) continue;
          if (entry.isIntersecting) pending.add(job);
          else pending.delete(job);
        }
        pump();
      });
      document.addEventListener("visibilitychange", pump);
    }
    const job = { element, number, done, controller: new AbortController() };
    cards.set(element, job);
    observer.observe(element);
    return () => remove(job);
  }
  return {
    watch,
    forget(number) { cache.delete(number); },
    dispose() {
      for (const job of cards.values()) remove(job);
      observer?.disconnect();
      if (observer) document.removeEventListener("visibilitychange", pump);
      observer = null;
      cache.clear();
    },
  };
}

export const PoolCover = {
  name: "PoolCover",
  props: ["number", "previews"],
  data() { return { url: "", phase: "loading", error: "" }; },
  mounted() { this.start(); },
  beforeUnmount() { this.release(); },
  methods: {
    release() {
      this._stop?.();
      this._stop = null;
      if (this.url) URL.revokeObjectURL(this.url);
      this.url = "";
    },
    start() {
      this.release();
      this.phase = "loading";
      this.error = "";
      this._stop = this.previews.watch(this.$el, this.number, (blob, error) => {
        if (error) { this.fail(error); return; }
        if (blob) this.url = URL.createObjectURL(blob);
        else this.phase = "empty";
      });
    },
    fail(message) {
      this.previews.forget(this.number);
      this.release();
      this.error = message;
      this.phase = "failed";
    },
  },
  template: `
    <span class="sc-remote-cover" :aria-busy="phase==='loading'" :title="error || 'yande.re 在线缩略图'">
      <img v-if="url" :src="url" alt="在线封面" decoding="async"
        @load="phase='ready'" @error="fail('无法显示在线封面')">
      <small v-if="phase==='ready'" class="sc-online-badge">在线</small>
      <span v-else class="sc-cover-status">
        <b>#{{ number }}</b>
        <span v-if="phase==='loading'">加载封面中…</span>
        <span v-else-if="phase==='empty'">暂无安全预览</span>
        <span v-else>加载失败，请刷新重试</span>
      </span>
    </span>`,
};
