import { createPoolPreviews, PoolCover } from "./pool-covers.js?v=217";

// This view never stores authoritative counts, scan cursors or write plans on disk.
// Re-entering the tab or completing a plan always fetches a fresh workspace snapshot.
const kinds = { pool: "Pool", post: "Post" };
const tabs = { overview: "概览", pool: "图集 Pool", post: "图片 Post", progress: "收集进度", pending: "待处理", history: "操作记录" };
const states = {
  registered: "已登记", unknown: "待核对", complete: "已收齐", partial: "部分收集", missing: "缺失",
  unavailable: "不可用", offline: "本地离线", conflict: "冲突", unregistered: "待登记", failed: "检查失败",
};
const imageStates = {
  ...states, present: "已核验", registered_missing: "已登记但缺失", duplicate: "内容重复", unverified: "未核验",
  variant_missing: "有其他版本", elsewhere: "其他版本已收",
};
const decisions = { undecided: "未决定", collect: "想收集", follow: "持续关注", later: "暂缓", ignore: "忽略" };
const actions = {
  scan: "联网核对", decision: "收集意愿", mark_checked: "标记已检查", reset_checked: "撤销人工标记",
  import_legacy: "导入旧台账", rebuild_index: "重建索引", sync: "补收原图", variants: "同图多版本",
};
const planStates = {
  ready: "待确认", no_changes: "没有需要保存的变更", blocked: "有异常，请先核对明细",
  needs_target: "需要指定收集版本", applied: "已保存", no_matches: "没有匹配的同图版本",
};
const itemActions = { skip: "跳过", download: "下载", register: "补登记", defer: "待下批" };
const maxId = 2147483647;

function route(tab = "overview", kind = "pool", params = {}) {
  return { tab, kind: Object.hasOwn(kinds, tab) ? tab : kind, page: 1, ...params };
}

function inputId(id) {
  if (!/^\d+$/.test(String(id)) || Number(id) < 1 || Number(id) > maxId) {
    throw new Error("请输入 1 至 2147483647 的整数编号。");
  }
  return Number(id);
}

function requestFor(current) {
  const { tab, ...options } = current;
  if (tab === "overview") return { view: tab };
  return { view: Object.hasOwn(kinds, tab) ? "resources" : tab, ...options };
}

function range(start, end, limit) {
  const first = inputId(start), last = inputId(end || start);
  if (last < first || last - first >= limit) throw new Error("结束编号须不小于起始编号，单次最多 " + limit + " 个编号。");
  return first === last ? { number: first } : { start_id: first, end_id: last };
}

function labelFor(row) {
  if (row.undownloaded) return "未下载";
  if (row.unlinked_pool || row.local_record === false) return "未登记 · 待核对";
  if (row.state && row.state !== "unknown") return states[row.state] || row.state;
  return row.checked ? "已检查" : states.unknown;
}

function numberText(value) {
  return value == null || value === "" ? "—" : Number(value).toLocaleString("zh-CN");
}

function formattedTime(value) {
  if (!value) return "暂无记录";
  const date = new Date(value);
  if (Number.isNaN(date.valueOf())) return value;
  return date.toLocaleString("sv-SE", { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function coverOf(item) {
  const url = item?.cover_url;
  if (typeof url !== "string") return "";
  if (/^\/api\/catalog-library\/assets\/[0-9a-f]{64}\.(?:jpg|png)$/.test(url)) return url;
  const thumb = /^\/api\/site-collection\/thumbnail\/(pool|post)\/([1-9]\d{0,9})$/.exec(url);
  if (!thumb || Number(thumb[2]) > maxId) return "";
  if (item.kind != null && item.kind !== thumb[1]) return "";
  if (item.number != null && item.number !== Number(thumb[2])) return "";
  return url;
}

const transferStates = {
  idle: "暂无下载", running: "下载中", pausing: "正在暂停", paused: "已暂停", failed: "下载中断", completed: "下载结束",
};

// A pasted source is only a shortcut for the numeric selector. The worker
// chooses the actual network and filesystem targets.
function downloadTarget(value, kind) {
  const text = String(value ?? "").trim();
  if (/^#?\d+$/.test(text)) return { kind, number: inputId(text.replace(/^#/, "")) };
  const match = /^https?:\/\/(?:www\.)?yande\.re\/(pool|post)\/show\/(\d+)(?:\/[^?#\s]*)?(?:[?#]\S*)?$/i.exec(text);
  if (!match) throw new Error("请输入编号，或粘贴 yande.re 的 Pool / Post 详情链接。");
  return { kind: match[1].toLowerCase(), number: inputId(match[2]) };
}

function downloadScope(draft) {
  if (draft.ids) {
    if (!validIds(draft.ids)) throw new Error("请重新选择 1 至 100 个不重复的编号。");
    return { kind: draft.kind, ids: [...draft.ids] };
  }
  const { kind, number: first } = downloadTarget(draft.start, draft.kind);
  const last = draft.mode === "single" ? first : draft.mode === "all" ? 1 : inputId(draft.end);
  if (last > first) throw new Error("按编号从大到小下载，结束编号不能大于起始编号。");
  return { kind, start_id: first, end_id: last };
}

function validIds(ids) {
  return Array.isArray(ids) && ids.length > 0 && ids.length <= 100 &&
    ids.every((id, i) => Number.isInteger(id) && id > 0 && id <= maxId && (!i || ids[i - 1] > id));
}

const blockStart = (number, size) => Math.floor(number / size) * size;
const hundred = number => Math.max(1, blockStart(number, 100));
const blocks = (start, size) => Array.from({ length: 10 }, (_, i) => start + i * size)
  .filter(n => n <= maxId).map(n => ({ from: Math.max(1, n), to: Math.min(maxId, n + size - 1) }));

function bytes(value) {
  if (!Number.isFinite(value) || value < 0) return "—";
  if (value < 1024) return value + " B";
  const scale = Math.min(3, Math.floor(Math.log2(value) / 10));
  return (value / (1024 ** scale)).toFixed(1) + " " + ["B", "KiB", "MiB", "GiB"][scale];
}

// Poll only the currently mounted panel. A control command invalidates an older status
// request, and an interrupted control is never replayed automatically.
const DownloadPanel = {
  name: "SiteDownloadPanel",
  props: ["post", "kind", "initialRequest"],
  emits: ["settled", "accepted"],
  data() {
    return { kinds, transferStates, task: null, draft: null, control: "", fault: "", hint: "" };
  },
  computed: {
    state() { return this.task?.state; },
    running() { return this.state === "running" || this.state === "pausing"; },
    resumable() { return this.state === "paused" || this.state === "failed"; },
    showTask() { return this.task && this.state !== "idle" && !(this.draft && this.state === "completed"); },
    roots() { return this.task?.roots || []; },
    scope() {
      if (!this.draft?.ids && (!this.draft?.start || (this.draft.mode === "range" && !this.draft.end))) return null;
      try { return downloadScope(this.draft); }
      catch (error) { return { error: error.message }; }
    },
  },
  mounted() {
    document.addEventListener("visibilitychange", this.visibility);
    this._pendingOpen = this.initialRequest;
    this.update();
  },
  beforeUnmount() {
    document.removeEventListener("visibilitychange", this.visibility);
    this._disposed = true;
    clearTimeout(this._timer);
  },
  methods: {
    bytes, numberText, formattedTime,
    visibility() {
      clearTimeout(this._timer);
      if (!document.hidden && !this.control) this.update();
    },
    async update(payload = { action: "status" }) {
      if (this.control || this._disposed) return;
      const ticket = this._ticket = (this._ticket || 0) + 1;
      clearTimeout(this._timer);
      const writing = payload.action !== "status";
      if (writing) this.control = payload.action;
      const priorActive = this.running;
      try {
        let data;
        if (writing) data = await this.post("download", payload);
        else {
          // A progress snapshot is not a new operation. Avoid one operation-log entry per second.
          const response = await fetch("/api/site-collection/download-status", { cache: "no-store", signal: AbortSignal.timeout(15000) });
          data = await response.json();
          if (!response.ok || data?.ok !== true) throw new Error(data?.error || "下载状态读取失败。");
        }
        if (this._disposed || this._ticket !== ticket) return;
        if (!data || !Object.hasOwn(transferStates, data.state) || !Array.isArray(data.roots) ||
            !data.roots.every(root => typeof root === "string") ||
            (data.state !== "idle" && (!Object.hasOwn(kinds, data.kind) ||
              !Number.isInteger(data.total) || !Number.isInteger(data.done) || data.total < 1 || data.done < 0 ||
              data.done > data.total || (data.state === "completed") !== (data.done === data.total)))) {
          throw new Error("下载进度不完整，请重新读取。");
        }
        if (data.ids !== undefined && (!validIds(data.ids) || data.total !== data.ids.length ||
            data.start_id !== data.ids[0] || data.end_id !== data.ids.at(-1))) {
          throw new Error("下载清单不完整，请重新读取。");
        }
        this.task = data;
        this.fault = "";
        if (this.running || writing) this.draft = null;
        if (payload.action === "start" && payload.ids) this.$emit("accepted", payload.kind, payload.ids);
        const requested = this._pendingOpen;
        this._pendingOpen = null;
        if (requested && !writing && (requested.number || requested.ids || (!this.running && !this.resumable))) this.open(requested);
        if ((priorActive || writing) && !this.running) this.$emit("settled");
      } catch (error) {
        if (this._disposed || this._ticket !== ticket) return;
        this.fault = error.message + (writing ? " 请先刷新下载状态再操作。" : this.task ? " 当前显示上次进度。" : "");
      } finally {
        if (!this._disposed && this._ticket === ticket) {
          this.control = "";
          if (this.running && !globalThis.document?.hidden) {
            this._timer = setTimeout(() => this.update(), this.fault ? 5000 : 1250);
          }
        }
      }
    },
    open(row) {
      if (this.control) return;
      if (!this.task || this.fault) {
        this._pendingOpen = row || { kind: this.kind };
        if (this.fault) this.update();
      } else if (!this.running) {
        this.draft = { kind: row?.kind || this.kind, mode: row?.end_id ? "range" : "single",
          ids: row?.ids ? [...row.ids] : null,
          start: row?.number || "", end: row?.end_id || "",
          root: this.roots.includes(this.task.root) ? this.task.root : this.roots[0] || "", replace: false };
        this.hint = "";
      } else if (this.running) this.hint = "已有任务在运行。请先暂停当前下载，再设置新任务。";
      this.$nextTick(() => {
        this.$el.scrollIntoView?.({ block: "nearest" });
        this.$refs.start?.focus({ preventScroll: true });
      });
    },
    invalidateSelection(kind) {
      if (this._pendingOpen?.ids && this._pendingOpen.kind === kind) this._pendingOpen = null;
      if (this.draft?.ids && this.draft.kind === kind && !this.control) this.draft = null;
    },
    readSource() {
      this.hint = "";
      if (!this.draft.start || /^\d+$/.test(this.draft.start)) return;
      try {
        const target = downloadTarget(this.draft.start, this.draft.kind);
        if (target.kind !== this.draft.kind) this.draft.end = "";
        this.draft.kind = target.kind;
        this.draft.start = String(target.number);
      } catch (error) { this.hint = error.message; }
    },
    launch() {
      if (!this.draft || this.control || this.running || this.fault) return;
      const { root, replace } = this.draft;
      this.hint = "";
      try {
        if (!this.roots.includes(root)) throw new Error("请选择可用的收藏根目录。");
        this.readSource();
        const scope = downloadScope(this.draft);
        if (this.resumable && !replace) throw new Error("请确认是否替换上次下载进度。");
        return this.update({ action: "start", root, ...scope,
          ...(this.resumable ? { replace: true } : {}) });
      } catch (error) { this.hint = error.message; }
    },
  },
  template: `
    <section class="sc-panel sc-transfer" aria-label="yande.re 资源下载">
      <div class="sc-line">
        <div class="sc-actions">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v12m-5-5 5 5 5-5M4 15v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4"/></svg>
          <h2>资源下载</h2>
          <span class="sc-sub" v-if="!task">{{ fault ? '状态未知' : '正在读取下载状态…' }}</span>
          <span v-else-if="!showTask && !draft" class="sc-sub">输入 Pool、Post 编号或粘贴详情链接</span>
          <span v-else-if="!showTask" class="sc-sub">yande.re · 原图下载与登记</span>
          <template v-else>
            <strong role="status">{{ state==='completed' && task.failed ? '已结束，存在失败记录' : transferStates[state] }}</strong>
            <span v-if="task.ids" class="sc-sub">{{ kinds[task.kind] }} · 自选 {{ task.ids.length }} 个编号</span>
            <span v-else class="sc-sub">{{ kinds[task.kind] }} #{{ task.start_id }}<template v-if="task.start_id!==task.end_id"> → #{{ task.end_id }}</template></span>
          </template>
        </div>
        <div class="sc-actions">
          <button v-if="fault" type="button" :disabled="!!control" @click="update()">刷新下载状态</button>
          <button v-else-if="running" type="button" :disabled="!!control || state==='pausing'" @click="update({action:'pause'})">
            {{ control==='pause' || state==='pausing' ? '正在暂停…' : '暂停下载' }}
          </button>
          <template v-else-if="task && !draft">
            <button v-if="resumable" type="button" class="is-primary" :disabled="!!control" @click="update({action:'resume'})">继续下载</button>
            <button type="button" :class="{'is-primary':!resumable}" :disabled="!!control" @click="open()">新建下载</button>
          </template>
        </div>
      </div>
      <p class="sc-error" v-if="fault" role="alert">{{ fault }}</p>
      <p class="sc-sub" v-if="running && hint && !draft" role="status">{{ hint }}</p>
      <div v-if="showTask" class="sc-meter">
        <details v-if="task.ids"><summary>查看任务编号</summary>{{ task.ids.join(' · ') }}</details>
        <div class="sc-line">
          <b>{{ numberText(task.done) }} / {{ numberText(task.total) }} 个编号</b>
          <span class="sc-sub">下载 {{ numberText(task.downloaded) }} 张　跳过 {{ numberText(task.skipped) }}　失败 {{ numberText(task.failed) }}</span>
        </div>
        <progress aria-label="编号处理进度" :max="Math.max(task.total,1)" :value="task.done"></progress>
        <div class="sc-line" v-if="task.current_id || task.file_id">
          <span v-if="task.current_id">{{ kinds[task.kind] }} #{{ task.current_id }}<template v-if="task.title && task.title !== kinds[task.kind] + ' #' + task.current_id"> · {{ task.title }}</template></span>
          <span class="sc-sub" v-if="task.file_id"><template v-if="task.kind==='pool'">Post #{{ task.file_id }} · </template>{{ bytes(task.file_bytes) }} / {{ task.file_total ? bytes(task.file_total) : '大小未知' }}</span>
        </div>
        <progress v-if="task.file_id" aria-label="单图下载进度" :max="task.file_total || 1"
          :value="task.file_total ? task.file_bytes : undefined"></progress>
        <small>{{ task.directory || task.root }}</small>
        <div class="sc-line sc-sub"><span :class="{'sc-error':state==='failed'}">{{ task.message }}</span>
          <time :title="task.root">{{ formattedTime(task.updated_at) }}</time>
        </div>
      </div>
      <form v-if="draft" @submit.prevent="launch" class="sc-row">
        <fieldset :disabled="!!control || !!fault">
          <div class="sc-download-fields">
            <div class="sc-pick-preview" v-if="draft.ids">
              <b>{{ kinds[draft.kind] }} · 仅下载下列 {{ draft.ids.length }} 个编号</b>
              <p>{{ draft.ids.join(' · ') }}</p>
            </div>
            <template v-else>
            <label>资源类型<select aria-label="下载类型" v-model="draft.kind" @change="draft.start=draft.end='';hint=''">
              <option value="pool">图集 Pool</option><option value="post">图片 Post</option>
            </select></label>
            <label>下载范围<select aria-label="下载范围" v-model="draft.mode" @change="hint=''">
              <option value="single">单个编号</option><option value="range">指定范围 ↓</option><option value="all">从指定编号到 1 ↓</option>
            </select></label>
            <label class="sc-source-input">{{ draft.mode==='single'?'编号或详情链接':'起始编号或详情链接' }}
              <input ref="start" v-model.trim="draft.start" placeholder="编号或 yande.re 链接" aria-label="下载起始编号"
                @input="hint=''" @change="readSource" maxlength="2048" autocomplete="off" required>
            </label>
            <label v-if="draft.mode==='range'">结束编号<input v-model.trim="draft.end" aria-label="下载结束编号" @input="hint=''" placeholder="含此编号" inputmode="numeric" maxlength="10" required></label>
            </template>
            <label class="sc-root-input" v-if="roots.length">收藏根目录<select v-model="draft.root" aria-label="收藏根目录" :title="draft.root">
              <option v-for="root in roots" :key="root" :value="root">{{ root }}</option>
            </select></label>
          </div>
          <p v-if="!roots.length" class="sc-error">没有可用的图库目录。请检查磁盘，或先在作品库登记 Albums 或 Packages 下的图集，再刷新。</p>
          <small>
            {{ draft.kind === 'post' ? 'Post 按编号归入散图。要补到特定图集，请在站点详情选择版本并预览补收。' : 'Pool 优先补到已关联的单一版本，新图集先标记为待核实。' }}
            仅收录站点标为安全的原图，跳过已核验的图片。
          </small>
          <label v-if="resumable"><input type="checkbox" v-model="draft.replace"> 替换上次任务的续传进度，保留已收录的图片</label>
          <span v-if="hint || scope?.error" class="sc-error" role="alert">{{ hint || scope.error }}</span>
          <div class="sc-actions sc-download-confirm">
            <strong v-if="scope && !scope.error && !scope.ids" role="status">{{ kinds[scope.kind] }} #{{ scope.start_id }}<template v-if="scope.start_id !== scope.end_id"> → #{{ scope.end_id }} · 共 {{ numberText(scope.start_id - scope.end_id + 1) }} 个编号</template></strong>
            <button type="button" @click="draft=null;hint=''">取消</button>
            <button type="submit" class="is-primary" :disabled="!roots.length || !scope || !!scope.error || (resumable && !draft.replace)">{{ control==='start'?'正在启动…':'开始下载并登记' }}</button>
          </div>
        </fieldset>
      </form>
    </section>`,
};

const SectionPager = {
  props: ["response", "busy"], emits: ["turn"],
  computed: { count() { return Math.ceil(this.response.total / this.response.page_size); } },
  methods: {
    jump(event) {
      const page = Number(event.target.value);
      if (Number.isInteger(page) && page >= 1 && page <= this.count && page !== this.response.page) this.$emit("turn", page);
      else event.target.value = this.response.page;
    },
  },
  template: `
    <div class="sc-pager" v-if="count > 1">
      <button type="button" :disabled="busy || response.page <= 1" @click="$emit('turn',response.page - 1)">上一页</button>
      <span>第 <input aria-label="跳转页码" :value="response.page" inputmode="numeric" :disabled="busy" @change="jump" @keydown.enter.prevent="$event.target.blur()"> / {{ count }} 页 · {{ response.total }} 项</span>
      <button type="button" :disabled="busy || response.page >= count" @click="$emit('turn',response.page + 1)">下一页</button>
    </div>`,
};

const dimensions = [
  { cols: 4, rows: 3 }, { cols: 5, rows: 4 }, { cols: 6, rows: 4 }, { cols: 6, rows: 5 },
];

export default {
  name: "SiteCollectionView",
  components: { SectionPager, DownloadPanel, PoolCover },
  data() {
    return {
      kinds, tabs, states, decisions, actions, imageStates, planStates, itemActions, maxId,
      active: false, current: route(), parents: [], filters: {}, result: null, busy: false, error: "", notice: "",
      form: null, preview: null, modalError: "", version: "", position: "", coverErrors: {}, selection: null,
      dimensions, tiles: true, density: 1, rows: 20, descending: true, session: 0, downloadRequest: null,
      directory: null, directoryBusy: false, directoryError: "", directoryPage: 1,
      localCovers: false, directoryCovers: false,
      picked: { pool: [], post: [] }, pickMode: false, focusNumber: null, pickError: "",
    };
  },
  computed: {
    tab() { return this.current.tab; },
    kind() { return this.current.kind; },
    stats() { return this.result?.stats || {}; },
    progress() { return this.result?.progress?.[this.kind] || {}; },
    record() {
      const row = this.result?.resource;
      if (!row || row.kind !== "pool" || row.title) return row;
      const source = this.directory?.items.find(entry => entry.number === row.number);
      return source ? { ...row, ...source } : row;
    },
    versions() {
      return (this.record?.albums || []).flatMap(album =>
        album.variants.map(variant => ({ ...variant, album_id: album.album_id, title: album.title,
          label: this._ctx?.albumFeature?.describe?.(variant.label, this._ctx.albumLanguage?.()) || variant.label })));
    },
    isSync() { return ["sync", "variants"].includes(this.form?.action); },
    canApply() {
      return this.preview?.status === "ready" && !!this.preview.plan_id && !!this.preview.summary &&
        (!this.isSync || (!!this.preview.directory && this.preview.album_id === this.versions[this.version]?.album_id &&
          this.preview.variant_index === this.versions[this.version]?.variant_index));
    },
    limit() {
      if (this.form.action === "scan") return this.form.kind === "pool" ? 1 : 100;
      return this.form.action === "decision" ? 100 : 1000000;
    },
    listView() { return ["pool", "post", "pending"].includes(this.tab); },
    online() { return this.tab === "pool" && !!this.current.directory; },
    previewEnabled() { return this.online ? this.directoryCovers : this.localCovers; },
    previews() {
      // Tied to this tab session, never shared between workspaces.
      return this.active && this.session ? createPoolPreviews() : null;
    },
    thousand() { return blockStart(this.result?.start_id || 1, 1000); },
    segments() { return blocks(this.thousand, 100); },
    cells() {
      const first = this.result?.start_id || 1;
      return (this.result?.items || []).filter(row => row.number <= blockStart(first, 100) + 99);
    },
    segmentEnd() { return Math.min(maxId, blockStart(this.result?.start_id || 1, 100) + 99); },
    mapCounts() {
      const counts = {};
      for (const cell of this.cells) {
        const key = this.markOf(cell);
        counts[key] = (counts[key] || 0) + 1;
      }
      return counts;
    },
    selectedIds() { return this.picked[this.kind]; },
    poolFilters() {
      return [
        { key: "", label: this.online ? "整页" : "全部记录" },
        { key: "undownloaded", label: "未下载", count: this.online ? null : this.stats.undownloaded_pools },
        { key: "unlinked_pool", label: "未登记待核对", count: this.online ? null : this.stats.unlinked_pools },
      ];
    },
    pageIds() {
      return (this.tab === "progress" ? this.cells : this.result?.items || []).map(row => row.number);
    },
    pagePicked() { return this.pageIds.length > 0 && this.pageIds.every(n => this.selectedIds.includes(n)); },
    missingIds() { return this.cells.filter(row => this.markOf(row) === "missing").map(row => row.number); },
    grid() { return dimensions[this.density]; },
    pageSize() { return this.tiles ? this.grid.cols * this.grid.rows : this.rows; },
    navTab() { return this.parents[0]?.current.tab || this.tab; },
  },
  methods: {
    labelFor, numberText, formattedTime, coverOf,
    localCover(row) { return coverOf(row) && !this.coverErrors[row.cover_url]; },
    previewPool(row) {
      return this.active && this.listView && this.tiles && this.previewEnabled && this.kind === "pool" &&
        row.kind === "pool" && row.directory_total !== 0 && !this.localCover(row);
    },
    togglePreviews() {
      if (this.online) this.directoryCovers = !this.directoryCovers;
      else this.localCovers = !this.localCovers;
    },
    closePreviews() {
      this.previews?.dispose();
      this.localCovers = this.directoryCovers = false;
    },
    changes(row) {
      return [["新增", row.added], ["移出", row.removed], ["原图更换", row.changed]]
        .filter(([, count]) => count > 0).map(([label, count]) => label + " " + count).join(" · ");
    },
    feature() {
      const load = ctx => {
        if (this.active) this.closePreviews();
        this._ctx = ctx;
        this.session++;
        this.active = true;
        this.downloadRequest = this._downloadRequest || null;
        this._downloadRequest = null;
        if (this.downloadRequest) {
          this.parents = [];
          return this.reload(route("overview", this.downloadRequest.kind), 0);
        }
        if (this._request) {
          const { kind, number } = this._request;
          this._request = null;
          if (this.tab !== "detail" || this.kind !== kind || this.current.number !== number) {
            this.parents = [];
            this.current = route(kind);
            return this.detail({ kind, number });
          }
        }
        if (!this.busy) return this.reload(this.current, this._scroll || 0, this.notice);
      };
      return {
        requestRecord: (kind, number) => { this._request = { kind, number }; },
        requestDownload: (kind = "pool", number) => {
          if (!Object.hasOwn(kinds, kind)) throw new Error("请选择 Pool 或 Post。");
          this._downloadRequest = { kind, number: number == null ? null : inputId(number) };
        },
        activate: load,
        refreshAfterConfig: load,
        deactivate: () => {
          this.closePreviews();
          this._scroll = globalThis.scrollY || 0;
          this.active = false;
          this.directoryBusy = false;
          this._directoryTicket = null;
          this.closeForm();
        },
        dispose: () => {
          this.closePreviews();
          this.active = false;
          this._ctx = null;
          this.closeForm();
        },
      };
    },
    async post(endpoint, payload) {
      const { res, data } = await this._ctx.fetchJson("/api/site-collection/" + endpoint, {
        operationSnapshot: endpoint === "inspect" || endpoint === "plan",
        method: "POST", headers: { "Content-Type": "application/json" },
        operationTitle: "站点收集 · " + (actions[payload.action] || ({
          download: { start: "启动下载", pause: "暂停下载", resume: "继续下载" }[payload.action],
          inspect: "读取记录", "pool-directory": "联网读取 Pool 目录", plan: "查看明细", apply: "保存核对结果", "sync-preview": "预览补收", "sync-apply": "补收原图",
        })[endpoint]),
        body: JSON.stringify(payload),
      });
      if (!res.ok || data?.ok !== true || !(endpoint === "download" ? data.state : data.status)) {
        throw new Error(data?.error || "站点收集请求失败（HTTP " + res.status + "），请刷新后重试。");
      }
      return data;
    },
    inspectPayload() {
      if (this.online) {
        const numbers = this.directory.items.map(item => item.number);
        return numbers.length ? { view: "resources", kind: "pool", numbers, page_size: 20 } : { view: "overview" };
      }
      const payload = requestFor(this.current);
      if (this.listView) {
        payload.page_size = this.pageSize;
        if (this.descending) payload.order = "desc";
      }
      return payload;
    },
    async browseDirectory(page) {
      if (this.directoryBusy || this.busy || !this.active) return;
      const ticket = this._directoryTicket = Symbol();
      this.directoryBusy = true;
      this.directoryError = "";
      try {
        page = inputId(page);
        const data = await this.post("pool-directory", { page });
        if (ticket !== this._directoryTicket || !this.active) return;
        if (data.status !== "ok" || data.page !== page || !Array.isArray(data.items) ||
            data.items.length > 20 || typeof data.has_more !== "boolean" ||
            data.items.some(item => item.kind !== "pool" || inputId(item.number) !== item.number)) {
          throw new Error("Pool 目录响应不完整。");
        }
        // Keep only the requested page of metadata, never a second collection ledger.
        this.directory = { page, has_more: data.has_more, items: data.items.map(
          ({ number, title, directory_total }) => ({ number, title, directory_total })) };
        this.directoryPage = page;
        if (!this.online) this.directoryCovers = true;
        const state = this.online ? this.current.state : "";
        await this.go("pool", "pool", { directory: true, state });
      } catch (error) {
        if (this._directoryTicket === ticket && this.active) this.directoryError = error.message;
      } finally {
        if (this._directoryTicket === ticket) this.directoryBusy = false;
      }
    },
    async readSnapshot() {
      const current = this.current, directory = this.online && this.directory;
      const result = await this.post("inspect", this.inspectPayload());
      if (!directory || current !== this.current) return result;
      const known = new Map(result.items.map(item => [item.number, item]));
      let items = directory.items.map(source => {
        const local = known.get(source.number);
        return { kind: "pool", state: "unknown", decision: "undecided", registered: false,
          ...local, ...source, local_record: !!local };
      });
      if (current.state === "unlinked_pool") items = items.filter(row => row.unlinked_pool || !row.local_record);
      if (current.state === "undownloaded") items = items.filter(row => row.undownloaded);
      if (!this.descending) items.reverse();
      const start = (current.page - 1) * this.pageSize;
      return { ...result, items: items.slice(start, start + this.pageSize), total: items.length,
        page: current.page, page_size: this.pageSize };
    },
    async settled() {
      if (!this.active || this.busy || this.form || !this.result) return;
      const ticket = this._ticket;
      try {
        const result = await this.readSnapshot();
        if (this.active && this._ticket === ticket && !this.form) {
          if (!Array.isArray(result.items) || !result.stats || !result.progress) throw new Error("站点记录不完整。");
          if (this.current.page > 1 && !result.items.length) return this.reload({ ...this.current, page: 1 });
          this.coverErrors = {};
          this.result = result;
        }
      } catch (error) {
        if (this.active && this._ticket === ticket) this.error = error.message;
      }
    },
    changeLayout(tiles = this.tiles) {
      const previous = this.result;
      this.tiles = tiles;
      if (previous.page_size === this.pageSize) return;
      const page = 1 + Math.floor((previous.page - 1) * previous.page_size / this.pageSize);
      return this.reload({ ...this.current, page });
    },
    refresh() {
      this.coverErrors = {};
      this.$refs.downloads?.update();
      return this.reload();
    },
    siteLink(row) {
      if (!Object.hasOwn(kinds, row.kind) || !Number.isInteger(row.number) || row.number < 1 || row.number > maxId) return "";
      return "https://yande.re/" + row.kind + "/show/" + row.number;
    },
    async reload(next = this.current, scroll = globalThis.scrollY || 0, notice = "") {
      const ticket = this._ticket = (this._ticket || 0) + 1;
      this._directoryTicket = null;
      this.directoryBusy = false;
      this.directoryError = this.pickError = "";
      this.busy = true;
      this.error = "";
      this.notice = notice;
      this.current = next;
      this.selection = this._drag = null;
      this.filters = { query: next.query || "", state: next.state || "", decision: next.decision || "",
        start_id: next.start_id || "", end_id: next.end_id || "" };
      this.result = null;
      try {
        const result = await this.readSnapshot();
        if (ticket !== this._ticket || !this._ctx) return;
        if (result.status !== "ok" || !Array.isArray(result.items) || !result.stats || !result.progress ||
            (next.tab === "detail" && !result.resource)) {
          throw new Error("站点记录不完整，请刷新后重试。");
        }
        if (next.page > 1 && !result.items.length) return this.reload({ ...next, page: 1 }, 0, notice);
        this.result = result;
        this.position = next.tab === "progress" && this.focusNumber && hundred(this.focusNumber) === result.start_id
          ? this.focusNumber : result.start_id || 1;
        this.version = this.versions.length === 1 ? 0 : "";
        await this.$nextTick();
        if (this.active && ticket === this._ticket) {
          if (next.tab === "progress" && !scroll) {
            this.$refs.kindSelector?.scrollIntoView({ block: "start" });
            this.$refs.focusCell?.[0]?.scrollIntoView({ block: "nearest" });
          } else globalThis.scrollTo?.(0, scroll);
        }
      } catch (error) {
        if (ticket === this._ticket) this.error = error.message;
      } finally {
        if (ticket === this._ticket) this.busy = false;
      }
    },
    go(tab, kind = this.kind, params = {}) {
      this.parents = [];
      if (tab === "progress") {
        const progress = this.result?.progress?.[kind] || {};
        this.focusNumber = params.start_id || progress.last || progress.first || 1;
        params = { ...params, start_id: hundred(this.focusNumber) };
      }
      return this.reload(route(tab, kind, params), 0);
    },
    filterPool(state) {
      if (this.online) return this.go("pool", "pool", { directory: true, state });
      const { page, tab, kind, ...filters } = this.current;
      if (state) filters.state = state;
      else delete filters.state;
      return this.go("pool", "pool", filters);
    },
    detail(row) {
      this.parents.push({ current: this.current, scroll: globalThis.scrollY || 0 });
      return this.reload(route("detail", row.kind || this.kind, { number: row.number }), 0);
    },
    back() {
      const parent = this.parents.pop();
      return parent ? this.reload(parent.current, parent.scroll) : this.go(this.kind);
    },
    showAlbum(id) {
      try { this._ctx.openSiteAlbum(id); }
      catch (error) { this.error = error.message; }
    },
    search() {
      try {
        const params = {};
        for (const key of ["query", "state", "decision"]) {
          const value = this.filters[key].trim();
          if (value) params[key] = value;
        }
        for (const key of ["start_id", "end_id"]) {
          if (this.filters[key]) params[key] = inputId(this.filters[key]);
        }
        if (params.start_id > params.end_id) throw new Error("结束编号须不小于起始编号。");
        return this.go(this.tab, this.kind, params);
      } catch (error) { this.error = error.message; }
    },
    jump(start) {
      try { return this.go("progress", this.kind, { start_id: inputId(start) }); }
      catch (error) { this.error = error.message; }
    },
    toggleIds(ids) {
      const selected = new Set(this.selectedIds);
      const remove = ids.every(n => selected.has(n));
      for (const n of ids) {
        if (remove) selected.delete(n);
        else selected.add(n);
      }
      if (selected.size > 100) {
        this.pickError = "一次最多选择 100 个编号。请先取消部分选择或分批处理。";
        return;
      }
      this.pickError = "";
      this.$refs.downloads?.invalidateSelection(this.kind);
      this.picked[this.kind] = [...selected].sort((a, b) => b - a);
      this.selection = null;
    },
    accepted(kind, ids) {
      this.picked[kind] = this.picked[kind].filter(id => !ids.includes(id));
      if (this.kind === kind) this.pickError = "";
    },
    addRange() {
      const { number, end } = this.selection;
      const ids = this.cells.map(cell => cell.number).filter(n => n >= number && n <= end);
      this.toggleIds(ids.filter(n => !this.selectedIds.includes(n)));
    },
    clearPicks() {
      this.$refs.downloads?.invalidateSelection(this.kind);
      this.picked[this.kind] = [];
      this.pickError = "";
    },
    startDrag(event, row) {
      if (event.button !== 0) return;
      this._drag = event.shiftKey ? null : row.number;
    },
    extendDrag(event, row) {
      if (event.buttons === 1 && this._drag) this.selectRange(this._drag, row.number);
      else this._drag = null;
    },
    endDrag() { this._drag = null; },
    selectRange(a, b) {
      this.selection = { number: Math.min(a,b), end: Math.max(a,b) };
    },
    selectCell(event, row) {
      const start = this._drag;
      this._drag = null;
      if (event.shiftKey) return this.selectRange(this.selection?.number || this.result.start_id, row.number);
      if (event.detail && start && start !== row.number) return this.selectRange(start, row.number);
      if (this.pickMode || event.ctrlKey || event.metaKey) return this.toggleIds([row.number]);
      return this.detail(row);
    },
    markOf(row) {
      if (row.decision === "ignore" || row.decision === "later") return "ignored";
      if (["failed", "offline", "conflict", "unavailable"].includes(row.state)) return "abnormal";
      if (row.undownloaded) return "missing";
      if (["partial", "missing", "unregistered"].includes(row.state)) return "partial";
      if (row.state === "complete") return "complete";
      if (row.checked) return "checked";
      return row.registered ? "registered" : "unknown";
    },
    openForm(action, kind = this.kind, row = null) {
      if (this.busy || !this.result) return;
      this.modalError = "";
      this.preview = null;
      const number = row?.number || this.result.progress[kind]?.next || "";
      this.form = { action, kind, number, end: row?.end || "", decision: row?.decision || "undecided", note: row?.note || "" };
      this.$refs.dialog.showModal();
      this.$nextTick(() => this.$refs.dialog?.querySelector("input")?.focus());
    },
    changeKind() {
      this.form.number = this.result.progress[this.form.kind]?.next || "";
      this.form.end = "";
      this.form.decision = "undecided";
      this.form.note = "";
    },
    closeForm() {
      this.$refs.dialog?.close();
      this.modalError = "";
      this.form = this.preview = null;
    },
    buildPayload() {
      const { action, kind, number, end, decision, note } = this.form;
      if (this.isSync) {
        const version = this.versions[this.version];
        if (!version) throw new Error("请选择已有的本地收集版本。");
        const id = inputId(number);
        const selector = action === "variants" ? { variant_of: id } :
          kind === "pool" ? { pool_id: id } : { post_ids: [id] };
        return { ...selector, album_id: version.album_id, variant_index: version.variant_index };
      }
      if (["import_legacy", "rebuild_index"].includes(action)) return { action };
      const body = { action, kind, ...range(number, this.limit === 1 ? "" : end, this.limit) };
      if (action === "decision") Object.assign(body, { decision, note: note.trim() });
      return body;
    },
    async inspectPlan(page = 1) {
      if (!this.form || this.busy) return;
      this.busy = true;
      this.modalError = "";
      const original = this.form;
      try {
        const data = this.preview ?
          await this.post("plan", { plan_id: this.preview.plan_id, page }) :
          await this.post(this.isSync ? "sync-preview" : "preview", this.buildPayload());
        if (this.form !== original) return;
        if (!Object.hasOwn(planStates, data.status) || !Array.isArray(data.items) ||
            (data.status === "ready" && !(data.plan_id && data.summary)) ||
            (this.preview && (this.preview.plan_id !== data.plan_id || this.preview.summary !== data.summary))) {
          throw new Error("计划信息已变更，请重新预览。");
        }
        if (this.isSync && data.status === "ready") {
          const version = this.versions[this.version];
          if (!version || data.album_id !== version.album_id || data.variant_index !== version.variant_index ||
              !data.directory || !Array.isArray(data.new_entries) || !Number.isInteger(data.download_bytes)) {
            throw new Error("补收目标或下载明细不完整，请核对收集版本后重试。");
          }
        }
        this.preview = data;
        this.$refs.dialog.scrollTop = 0;
      } catch (error) {
        this.preview = null;
        this.modalError = error.message;
      } finally { this.busy = false; }
    },
    async applyPlan() {
      if (!this.canApply || this.busy) return;
      const { plan_id, summary } = this.preview;
      const sync = this.isSync;
      this.busy = true;
      this.modalError = "";
      try {
        const result = await this.post(sync ? "sync-apply" : "apply", { plan_id, summary });
        if (!["applied", "no_matches"].includes(result.status)) throw new Error("未收到成功回执。");
        this.closeForm();
        const message = sync ? "新增 " + result.downloaded_ids.length + " 张，核验 " + result.verified_ids.length +
          " 张，排除 " + (result.rejected || []).length + " 张。请重新联网核对以更新收集状态。" : result.summary || "已保存";
        if (this._ctx) return await this.reload(this.current, globalThis.scrollY || 0, message);
      } catch (error) {
        this.preview = null;
        const message = error.message + " 请先核对执行结果，再重新预览。";
        if (this.form) this.modalError = message;
        else this.error = message;
      } finally {
        this.busy = false;
      }
    },
  },
  template: `
    <main class="sc" v-if="active" :aria-busy="busy || directoryBusy">
      <header class="sc-top">
        <slot name="sites"><h1>yande.re</h1></slot>
        <div class="sc-actions">
          <button type="button" :disabled="busy" @click="refresh">刷新</button>
          <button type="button" :disabled="busy || !result" @click="openForm('import_legacy')">导入旧台账</button>
          <button type="button" :disabled="busy || !result" @click="openForm('rebuild_index')">重建索引</button>
          <button type="button" class="is-primary" :disabled="busy || !result"
            @click="openForm('scan',kind,record)">{{ record ? '核对当前编号' : '继续核对' }} →</button>
        </div>
      </header>
      <DownloadPanel :key="session" ref="downloads" :initial-request="downloadRequest" :kind="kind" :post="post"
        @accepted="accepted" @settled="settled" />
      <nav class="sc-tabs" aria-label="站点收集分区">
        <button v-for="(label,key) in tabs" :key="key" type="button" data-ui-custom
          :aria-current="navTab === key ? 'page' : undefined" @click="go(key)">
          {{ label }} <span v-if="key === 'pending' && stats.pending">{{ numberText(stats.pending) }}</span>
        </button>
      </nav>
      <div v-if="error" class="sc-message sc-error" role="alert">{{ error }} <button type="button" @click="reload()">重新加载</button></div>
      <div v-if="notice" class="sc-message" role="status">{{ notice }}</div>
      <p v-if="directoryBusy" class="sc-message" role="status">正在联网读取 Pool 目录，仅获取标题、编号和图片数量…</p>
      <p v-if="directoryError" class="sc-message sc-error" role="alert">{{ directoryError }} 本地台账未更改。</p>
      <p v-if="busy && !result" class="sc-empty" role="status">正在读取站点记录…</p>
      <template v-if="result">
        <template v-if="tab === 'overview'">
          <section class="sc-summary" aria-label="本地登记统计">
            <div><span>已关联 Pool</span><strong>{{ numberText(stats.pools) }}</strong></div>
            <div><span>唯一 Post</span><strong>{{ numberText(stats.unique_posts) }}</strong></div>
            <div><span>登记图片文件</span><strong>{{ numberText(stats.files) }}</strong></div>
            <div><span>跨版本重复编号</span><strong>{{ numberText(stats.duplicate_ids) }}</strong></div>
          </section>
          <section class="sc-pool-entry sc-line" aria-label="Pool 收集">
            <div class="sc-actions">
              <h2>图集 Pool</h2>
              <button type="button" data-ui-custom class="sc-link" @click="go('pool','pool',{state:'undownloaded'})">未下载 {{ numberText(stats.undownloaded_pools) }} ›</button>
              <button type="button" data-ui-custom class="sc-link" @click="go('pool','pool',{state:'unlinked_pool'})">未登记待核对 {{ numberText(stats.unlinked_pools) }} ›</button>
            </div>
            <div class="sc-actions">
              <button type="button" @click="go('progress','pool')">按编号选择</button>
              <button type="button" :disabled="directoryBusy" @click="browseDirectory(1)">联网浏览最新 Pool</button>
            </div>
          </section>
          <div class="sc-message sc-line" v-if="stats.updates">
            <strong>最近两次核对间有变化的记录 · {{ numberText(stats.updates) }}</strong>
            <div class="sc-actions">
              <button v-for="(label,key) in kinds" :key="key" type="button" @click="go(key,key,{state:'updated'})">查看 {{ label }}</button>
            </div>
          </div>
          <div class="sc-columns">
            <section class="sc-panel">
              <h2>收集进度</h2>
              <div class="sc-row sc-track" v-for="(label,key) in kinds" :key="key">
                <div class="sc-line">
                  <h3>{{ key === 'pool' ? '图集' : '图片' }} <span>{{ label }}</span></h3>
                  <button type="button" class="sc-link" data-ui-custom @click="go('progress',key)">查看分布 →</button>
                </div>
                <dl class="sc-values">
                  <div><dt>已检查</dt><dd>{{ numberText(result.progress[key].checked) }}</dd></div>
                  <div><dt>连续检查至</dt><dd>{{ numberText(result.progress[key].continuous) }}</dd></div>
                  <div><dt>下一编号</dt><dd>{{ numberText(result.progress[key].next) }}</dd></div>
                </dl>
                <div class="sc-line">
                  <span class="sc-sub">{{ result.progress[key].latest ? '上次核对 ' + formattedTime(result.progress[key].latest) : '尚未建立检查进度' }}</span>
                  <button type="button" @click="openForm('scan',key)">核对 {{ label }}</button>
                </div>
              </div>
              <p class="sc-sub">已登记的最高 Post 为 {{ numberText(stats.highest_recorded_post) }}。只有已完成的核对计入检查进度。</p>
            </section>
            <section class="sc-panel sc-review">
              <div class="sc-line"><h2>待处理</h2><button type="button" class="sc-link" data-ui-custom @click="go('pending')">查看全部 →</button></div>
              <button type="button" class="sc-jump sc-row" data-ui-custom @click="go('pool','pool',{state:'legacy_only'})">
                仅旧台账记录<span>{{ numberText(stats.legacy_only) }}　›</span>
              </button>
              <div class="sc-row sc-line">
                <span>版本候选线索 · {{ numberText(stats.variants) }}</span>
                <div class="sc-actions">
                  <button v-for="(label,key) in kinds" :key="key" type="button" class="sc-link" data-ui-custom
                    @click="go(key,key,{state:'variants'})">{{ label }} ›</button>
                </div>
              </div>
              <dl class="sc-counts">
                <div><dt>检查失败</dt><dd>{{ numberText(stats.failed) }}</dd></div>
                <div><dt>未关联 Pool 的图集</dt><dd>{{ numberText(stats.unlinked) }}</dd></div>
                <div><dt>已导入台账记录</dt><dd>{{ numberText(stats.legacy) }}</dd></div>
              </dl>
              <p v-if="!stats.legacy" class="sc-sub">可从工作区导入历史记录。只登记编号的条目会保留待核对状态。</p>
            </section>
          </div>
        </template>

        <section class="sc-panel" v-if="['history','overview'].includes(tab)">
          <div class="sc-line"><h2>{{ tab === 'history' ? '操作记录' : '最近操作' }}</h2>
            <button v-if="tab === 'overview'" class="sc-link" type="button" data-ui-custom @click="go('history')">全部记录 →</button>
          </div>
          <div v-for="(row,i) in result.items" :key="i" class="sc-history sc-row">
            <time>{{ formattedTime(row.time) }}</time>
            <strong>{{ actions[row.action] || row.action }}</strong>
            <span>{{ row.summary }}</span>
          </div>
          <p class="sc-empty" v-if="!result.items.length">暂无操作记录。保存收集意愿或核对结果后，可在此查看。</p>
        </section>

        <template v-if="listView || tab === 'progress'">
          <div class="sc-tools" ref="kindSelector" v-if="['progress','pending'].includes(tab)">
            <button type="button" v-for="(name,key) in kinds" :key="key" :aria-pressed="kind === key" @click="go(tab,key)">{{ name }}</button>
            <span class="sc-sub">{{ tab === 'progress' ? '按编号展示检查与收集情况' : kinds[kind] + ' 待处理 ' + numberText(result.total) + ' 项' }}</span>
          </div>
          <template v-if="listView">
            <div v-if="tab==='pool'" class="sc-line sc-pool-tools">
              <div class="sc-mode" role="group" aria-label="Pool 收集筛选">
                <button v-for="filter in poolFilters" :key="filter.key" type="button" data-ui-custom
                  :aria-pressed="(current.state || '') === filter.key" @click="filterPool(filter.key)">
                  {{ filter.label }}<span v-if="filter.count != null">{{ numberText(filter.count) }}</span>
                </button>
              </div>
              <div class="sc-actions">
                <button v-if="online" type="button" @click="go('pool')">返回本地台账</button>
                <button type="button" @click="go('progress','pool',{start_id:result.items[0]?.number})">按编号选择</button>
                <button v-if="!online" type="button" :disabled="directoryBusy" @click="browseDirectory(1)">联网浏览最新 Pool</button>
              </div>
            </div>
            <form v-if="online" class="sc-directory sc-line" @submit.prevent="browseDirectory(directoryPage)">
              <div><strong>yande.re 目录 · 第 {{ directory.page }} 页</strong>
                <p class="sc-sub">本页 {{ directory.items.length }} 个 Pool。翻页会联网读取目录，{{ tiles && previewEnabled ? '缺少本地封面时仅加载在线缩略图。' : '在线封面已关闭。' }}</p>
              </div>
              <div class="sc-actions">
                <button type="button" :disabled="directoryBusy || directory.page<=1" @click="browseDirectory(directory.page-1)">上一页目录</button>
                <input aria-label="站点目录页码" v-model.trim="directoryPage" inputmode="numeric" maxlength="9" required>
                <button type="submit" :disabled="directoryBusy">联网读取</button>
                <button type="button" :disabled="directoryBusy || !directory.has_more" @click="browseDirectory(directory.page+1)">下一页目录</button>
              </div>
            </form>
            <form v-else class="sc-tools sc-search" @submit.prevent="search">
              <input v-model="filters.query" type="search" placeholder="搜索标题或编号" aria-label="搜索标题或编号" maxlength="100">
              <select v-model="filters.state" aria-label="收集状态">
                <option value="">全部状态</option>
                <option v-if="kind==='pool'" value="undownloaded">已核对未下载</option>
                <option v-if="kind==='pool'" value="unlinked_pool">未登记待核对</option>
                <option v-for="(label,key) in states" :key="key" :value="key">{{ label }}</option>
                <option value="unchecked">未检查</option>
                <option v-if="kind === 'pool'" value="legacy_only">仅旧台账</option>
                <option value="variants">有版本候选</option>
                <option value="updated">站点有变化</option>
              </select>
              <select v-model="filters.decision" aria-label="收集意愿">
                <option value="">全部意愿</option>
                <option v-for="(label,key) in decisions" :key="key" :value="key">{{ label }}</option>
              </select>
              <span class="sc-range">
                <input v-model="filters.start_id" aria-label="起始编号" inputmode="numeric" placeholder="起始编号" maxlength="10">
                至
                <input v-model="filters.end_id" aria-label="结束编号" inputmode="numeric" placeholder="结束编号" maxlength="10">
              </span>
              <button type="submit">筛选</button><button type="button" @click="go(tab)">清空</button>
            </form>
            <p v-if="current.state==='undownloaded'" class="sc-sub">仅显示上次核对全部缺失、尚未登记的 Pool。要发现台账外的新条目，请联网浏览目录。</p>
            <p v-else-if="current.state==='unlinked_pool'" class="sc-sub">这些 Pool 尚无作品库关联和核对结果。可先核对编号，再决定是否下载。</p>
            <div class="sc-line sc-tools">
              <div class="sc-actions">
                <strong>{{ kinds[kind] }} · {{ numberText(result.total) }}</strong>
                <button type="button" v-if="pageIds.length" @click="toggleIds(pageIds)">{{ pagePicked ? '取消本页' : '全选本页' }}</button>
                <button type="button" class="sc-link" data-ui-custom @click="openForm('decision')">按区间设置意愿</button>
              </div>
              <div class="sc-actions">
                <button v-if="tiles && kind==='pool'" type="button" class="sc-preview-toggle" :aria-pressed="previewEnabled"
                  title="优先使用本地封面，缺少时联网加载安全缩略图，不下载原图" @click="togglePreviews">
                  <span aria-hidden="true"></span>在线封面
                </button>
                <button type="button" @click="descending=!descending;reload({...current,page:1})">{{ descending ? '编号 ↓' : '编号 ↑' }}</button>
                <span class="sc-mode" role="group" aria-label="显示方式">
                  <button type="button" data-ui-custom :aria-pressed="!tiles" @click="changeLayout(false)">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 5h2m4 0h12M3 12h2m4 0h12M3 19h2m4 0h12"/></svg>列表
                  </button>
                  <button type="button" data-ui-custom :aria-pressed="tiles" @click="changeLayout(true)">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z"/></svg>封面
                  </button>
                </span>
                <select v-if="tiles" aria-label="封面网格列数与行数" v-model="density" @change="changeLayout()">
                  <option v-for="(size,i) in dimensions" :value="i" :key="i">{{ size.cols }} × {{ size.rows }}</option>
                </select>
                <select v-else aria-label="列表每页行数" v-model="rows" @change="changeLayout()">
                  <option v-for="n in [10,20,30]" :key="n" :value="n">每页 {{ n }} 条</option>
                </select>
              </div>
            </div>
            <section :class="tiles ? 'sc-thumbs' : 'sc-panel sc-list'" :style="{'--sc-cols':grid.cols}" aria-label="资源列表">
              <div v-if="!tiles" class="sc-list-row sc-head"><span>作品名称</span><span>{{ kinds[kind] }} ID ↗</span><span>收集情况</span><span>意愿</span><span>最近核对</span><span>操作</span></div>
              <article v-for="row in result.items" :key="row.number"
                :class="[tiles ? 'sc-tile' : 'sc-list-row', {'sc-picked':selectedIds.includes(row.number)}]">
                <input class="sc-pick" type="checkbox" :aria-label="'选择 '+kinds[kind]+' #'+row.number"
                  :checked="selectedIds.includes(row.number)" @change="toggleIds([row.number]); $event.target.checked=selectedIds.includes(row.number)">
                <button type="button" data-ui-custom class="sc-record" @click="detail(row)">
                  <img v-if="localCover(row)" :src="row.cover_url" alt="" loading="lazy" decoding="async"
                    :title="kind==='post'?'Post 图片':'图集封面'" @error="coverErrors[row.cover_url]=true">
                  <PoolCover v-else-if="previewPool(row)" :number="row.number" :previews="previews" />
                  <span v-else class="sc-code" :data-tone="row.number % 4">
                    <template v-if="tiles">
                      <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="9" cy="9" r="2"/><path d="M4 18l5-5 3 3 4-5 5 6"/></svg>
                      <b>#{{ row.number }}</b>
                      <span>{{ row.directory_total != null ? '站点 · ' + row.directory_total + ' 张' : row.total ? '上次核对 · ' + row.total + ' 张' : '暂无本地封面' }}</span>
                    </template>
                    <template v-else>{{ row.kind === 'pool' ? '集' : '图' }}</template>
                  </span>
                  <span class="sc-name"><strong :title="row.title">{{ row.title || kinds[kind] + ' #' + row.number }}</strong>
                    <small v-if="!tiles && (row.legacy || row.variants)">{{ [row.legacy && '旧台账', row.variants && '有版本候选'].filter(Boolean).join(' · ') }}</small>
                  </span>
                </button>
                <a v-if="siteLink(row)" :href="siteLink(row)" class="sc-source" :title="siteLink(row)"
                  target="_blank" rel="noopener noreferrer">{{ kinds[kind] }} #{{ row.number }} ↗</a>
                <div class="sc-check"><span class="sc-pill" :data-mark="markOf(row)">{{ labelFor(row) }}</span>
                  <small v-if="row.total" :title="row.missing ? '上次核对缺少 ' + row.missing + ' 张' : ''">{{ row.verified }} / {{ row.total }} 已核验</small>
                  <small v-if="row.directory_total != null && (!tiles || localCover(row) || previewPool(row)) && row.directory_total !== row.total">站点 {{ row.directory_total }} 张</small>
                </div>
                <span v-if="!tiles || row.decision!=='undecided'" class="sc-wish">{{ decisions[row.decision] || '未决定' }}</span>
                <time v-if="!tiles">{{ formattedTime(row.checked_at) }}</time>
                <div class="sc-actions">
                  <button type="button" @click="openForm('decision',kind,row)">意愿</button>
                  <button type="button" @click="openForm('scan',kind,row)">核对</button>
                  <button type="button" :aria-label="'从 '+kinds[kind]+' #'+row.number+' 设置下载'" @click="$refs.downloads.open({ kind, number: row.number })">下载</button>
                </div>
                <p v-if="!tiles && (row.reason || row.note || changes(row))" class="sc-row-note">{{ [changes(row),row.reason,row.note].filter(Boolean).join(' · ') }}</p>
              </article>
              <p class="sc-empty" v-if="!result.items.length">{{ online ? '这页没有符合条件的 Pool。可切换筛选或查看其他目录页。' : tab === 'pending' ? '当前筛选下没有待处理事项。' : '没有符合条件的记录，可清空筛选或按编号核对。' }}</p>
            </section>
          </template>
          <section class="sc-panel sc-map" v-else>
            <div class="sc-line">
              <h2>{{ kinds[kind] }} 编号地图</h2>
              <div class="sc-actions">
                <button type="button" @click="openForm('mark_checked',kind,{number:result.start_id,end:segmentEnd})">标记本段已检查</button>
                <button type="button" @click="openForm('reset_checked',kind,{number:result.start_id,end:segmentEnd})">撤销本段人工标记</button>
              </div>
            </div>
            <div class="sc-line sc-block-nav">
              <div class="sc-actions">
                <button type="button" :disabled="thousand===0" @click="jump(Math.max(1,thousand-1000))" aria-label="上一千号段">‹</button>
                <strong>#{{ Math.max(1,thousand) }} – {{ Math.min(maxId,thousand+999) }}</strong>
                <button type="button" :disabled="thousand+1000>maxId" @click="jump(thousand+1000)" aria-label="下一千号段">›</button>
              </div>
              <form class="sc-tools" @submit.prevent="jump(position)">
                <input v-model.trim="position" aria-label="定位编号" inputmode="numeric" maxlength="10" required>
                <button type="submit">定位</button>
                <button type="button" v-if="progress.last" @click="jump(progress.last)">上次 #{{ progress.last }}</button>
                <button type="button" v-if="progress.next" @click="jump(progress.next)">下一个未检查 #{{ progress.next }}</button>
              </form>
            </div>
            <nav class="sc-blocks" aria-label="百号段">
              <button type="button" data-ui-custom v-for="block in segments" :key="block.from"
                :aria-current="result.start_id===block.from ? 'page' : undefined"
                :aria-label="'编号 '+block.from+' 至 '+block.to" :title="block.from+' – '+block.to" @click="jump(block.from)">
                {{ block.from }}<small>– {{ block.to }}</small>
              </button>
            </nav>
            <div class="sc-line sc-map-actions">
              <div class="sc-actions">
                <button type="button" :disabled="result.start_id<=1" @click="jump(Math.max(1,result.start_id-100))">上一段</button>
                <button type="button" :disabled="segmentEnd>=maxId" @click="jump(segmentEnd+1)">下一段</button>
                <button type="button" data-ui-custom class="sc-link" @click="go(kind,kind,{start_id:result.start_id,end_id:segmentEnd})">查看本段记录 ›</button>
              </div>
              <div class="sc-actions">
                <button type="button" @click="toggleIds(pageIds)">{{ pagePicked ? '取消本段' : '全选本段' }}</button>
                <button type="button" v-if="missingIds.length" @click="toggleIds(missingIds)">
                  {{ missingIds.every(n=>selectedIds.includes(n)) ? '取消未下载' : '选取未下载' }} {{ missingIds.length }}
                </button>
                <button type="button" :aria-pressed="pickMode" @click="pickMode=!pickMode;selection=null">{{ pickMode ? '退出多选' : '多选编号' }}</button>
              </div>
            </div>
            <div class="sc-selection sc-line" v-if="selection">
              <span>区间 #{{ selection.number }} — #{{ selection.end }} · {{ selection.end - selection.number + 1 }} 个</span>
              <div class="sc-actions">
                <button type="button" @click="selection=null">撤销区间</button>
                <button type="button" @click="addRange">加入多选</button>
                <button type="button" @click="openForm('decision',kind,selection)">收集意愿</button>
                <button type="button" @click="openForm('mark_checked',kind,selection)">标记所选</button>
                <button type="button" @click="openForm('reset_checked',kind,selection)">撤销标记</button>
                <button type="button" @click="$refs.downloads.open({ kind, number: selection.end, end_id: selection.end === selection.number ? null : selection.number })">下载此区间</button>
                <button v-if="kind === 'post' || selection.number === selection.end" type="button"
                  @click="openForm('scan',kind,selection)">核对所选</button>
              </div>
            </div>
            <p v-else class="sc-selection sc-sub">{{ pickMode ? '点击编号可加入或移出清单，翻页保留选择。' : '点击查看详情，Ctrl + 点击多选，拖动选择连续区间。' }} 空白编号尚未核对。</p>
            <div class="sc-grid" @mouseleave="endDrag">
              <span v-if="result.start_id===1" aria-hidden="true"></span>
              <button type="button" data-ui-custom v-for="row in cells" :key="row.number"
                :ref="row.number===focusNumber ? 'focusCell' : null"
                :data-mark="markOf(row)" :title="kinds[kind] + ' #' + row.number + ' · ' + labelFor(row) + ' · ' + decisions[row.decision]"
                :aria-pressed="selectedIds.includes(row.number)" :aria-label="kinds[kind]+' #'+row.number+' · '+labelFor(row)"
                :class="{ 'sc-selected': selection && row.number >= selection.number && row.number <= selection.end,
                  'sc-focused':row.number===focusNumber, 'sc-picked':selectedIds.includes(row.number) }"
                @mousedown="startDrag($event,row)" @mouseenter="extendDrag($event,row)"
                @click="selectCell($event,row)">{{ row.number }}</button>
            </div>
            <div class="sc-legend">
              <template v-for="(label,key) in {unknown:'待核对',registered:'已登记',checked:'已检查',complete:'已收齐',missing:'未下载',partial:'待补收',abnormal:'异常',ignored:'忽略或暂缓'}" :key="key">
                <span v-if="mapCounts[key]"><i :data-mark="key"></i>{{ label }} {{ mapCounts[key] }}</span>
              </template>
            </div>
            <p class="sc-sub">起始编号 {{ progress.first || '—' }}　连续检查至 {{ progress.continuous || '—' }}</p>
          </section>
        </template>

        <section v-if="record" class="sc-panel">
          <div class="sc-line">
            <button type="button" data-ui-custom class="sc-link" @click="back">← 返回{{ tabs[parents.at(-1)?.current.tab] || '上一页' }}</button>
            <div class="sc-actions">
              <button type="button" @click="$refs.downloads.open(record)">下载此 {{ kinds[kind] }}</button>
              <a v-if="siteLink(record)" :href="siteLink(record)" target="_blank" rel="noopener noreferrer">打开站点 ↗</a>
            </div>
          </div>
          <header class="sc-detail sc-row">
            <img v-if="coverOf(record) && !coverErrors[record.cover_url]" :src="record.cover_url" alt="" @error="coverErrors[record.cover_url]=true">
            <div>
              <span class="sc-sub">{{ kinds[kind] }} #{{ record.number }}　{{ formattedTime(record.checked_at) }}</span>
              <h2>{{ record.title || '暂无标题' }}</h2>
              <div class="sc-actions">
                <span class="sc-pill" :data-mark="markOf(record)">{{ labelFor(record) }}</span>
                <span>{{ decisions[record.decision] }}</span>
                <button type="button" @click="openForm('decision',kind,record)">修改意愿</button>
              </div>
              <p v-if="changes(record)" class="sc-sub">较前次核对　{{ changes(record) }}</p>
              <p v-if="record.reason || record.note" class="sc-sub">{{ [record.reason,record.note].filter(Boolean).join(' · ') }}</p>
            </div>
          </header>
          <div class="sc-row">
            <div class="sc-line"><h3>本地关联</h3>
              <button v-for="album in record.albums" :key="album.album_id" type="button" @click="showAlbum(album.album_id)">
                打开图集 · {{ album.title }} ↗
              </button>
            </div>
            <div v-if="versions.length" class="sc-tools">
              <select v-model="version" aria-label="目标收集版本">
                <option value="" disabled>选择收集版本</option>
                <option v-for="(v,index) in versions" :key="index" :value="index">{{ v.title }} · {{ v.variant_index + 1 }} · {{ v.label }}</option>
              </select>
              <button type="button" :disabled="version === ''" @click="openForm('sync',kind,record)">预览补收</button>
              <button v-if="kind === 'post'" type="button" :disabled="version === ''" @click="openForm('variants',kind,record)">核对同图版本</button>
            </div>
            <p v-else class="sc-sub">尚无关联版本。可在作品库手动关联，或使用上方下载按钮按编号收集。</p>
          </div>
          <div class="sc-line sc-row">
            <h3>最近核对明细</h3>
            <span class="sc-sub">仅显示上次核对结果，补收后请重新核对。</span>
            <span class="sc-sub" v-if="record.total">已核验 {{ record.verified }} / {{ record.total }} · 缺失 {{ record.missing }}</span>
          </div>
          <div v-for="row in result.items" :key="row.post_id" class="sc-member">
            <button v-if="kind === 'pool'" type="button" data-ui-custom class="sc-link" @click="detail({kind:'post',number:row.post_id})">Post #{{ row.post_id }}</button>
            <span v-else>Post #{{ row.post_id }}</span>
            <span>{{ imageStates[row.status] || row.status }}</span>
            <span class="sc-sub">{{ row.width ? row.width + ' × ' + row.height : '' }} {{ row.format }} {{ row.reason }}</span>
            <button type="button" v-if="kind === 'pool' && versions.length && row.status === 'present'"
              :disabled="version === ''" @click="openForm('variants','post',{number:row.post_id})">核对同图版本</button>
          </div>
          <p v-if="!result.items.length" class="sc-empty">暂无明细。点击「核对当前编号」可查询站点信息并对照本地记录。</p>
        </section>
        <SectionPager v-if="!['overview','progress'].includes(tab)" :response="result" :busy="busy"
          @turn="page => reload({...current,page},0)" />
        <aside v-if="(listView || tab==='progress') && (selectedIds.length || pickError)" class="sc-basket" aria-label="所选编号">
          <div class="sc-line">
            <strong>{{ kinds[kind] }} · 已选 {{ selectedIds.length }} / 100</strong>
            <div class="sc-actions">
              <button type="button" @click="clearPicks">清空所选</button>
              <button type="button" class="is-primary" :disabled="!selectedIds.length" @click="$refs.downloads.open({kind, ids:selectedIds})">下载所选</button>
            </div>
          </div>
          <p v-if="pickError" class="sc-error" role="alert">{{ pickError }}</p>
          <div class="sc-basket-items">
            <button v-for="id in selectedIds" :key="id" type="button" data-ui-custom :aria-label="'移除 #'+id" @click="toggleIds([id])">#{{ id }} ×</button>
          </div>
        </aside>
      </template>

      <dialog ref="dialog" aria-labelledby="sc-plan-heading" class="sc-dialog" @cancel.prevent="!busy && closeForm()">
        <form v-if="form" @submit.prevent="!preview && inspectPlan()">
          <div class="sc-line">
            <h2 id="sc-plan-heading">{{ actions[form.action] }}</h2>
            <button type="button" :disabled="busy" aria-label="关闭" @click="closeForm">关闭</button>
          </div>
          <p v-if="modalError" class="sc-error" role="alert">{{ modalError }}</p>
          <template v-if="!preview">
            <p v-if="form.action === 'import_legacy'">从当前工作区读取 yande.re 旧台账，先预览编号和标题。保留原文件，不将过去的登记视为已经收齐。</p>
            <p v-else-if="form.action === 'rebuild_index'">从正式收集记录重新生成本地查询索引。不会更改收集决定或图片文件。</p>
            <template v-else-if="isSync">
              <p>{{ kinds[form.kind] }} #{{ form.number }} · {{ versions[version]?.title }} · {{ versions[version]?.label }}</p>
              <p>{{ form.action === 'variants' ? '查询关联的同图候选。确认后下载比对，仅保留匹配版本。' : '先联网检查原图及现有文件。确认后下载缺图或补登记已有文件。' }}</p>
            </template>
            <fieldset v-else :disabled="busy">
              <div class="sc-tools">
                <label>类型<select v-model="form.kind" @change="changeKind"><option v-for="(label,key) in kinds" :key="key" :value="key">{{ label }}</option></select></label>
                <label>{{ limit === 1 ? '编号' : '起始编号' }}<input v-model="form.number" inputmode="numeric" required maxlength="10"></label>
                <label v-if="limit > 1">结束编号<input v-model="form.end" inputmode="numeric" placeholder="留空仅处理一项" maxlength="10"></label>
              </div>
              <p v-if="form.action === 'scan'" class="sc-sub">本次仅联网核对，保存后更新检查进度。每次最多 1 个 Pool 或 100 个 Post，不下载图片。</p>
              <template v-else-if="form.action === 'decision'">
                <label>收集意愿<select v-model="form.decision"><option v-for="(label,key) in decisions" :key="key" :value="key">{{ label }}</option></select></label>
                <label>备注<input v-model="form.note" maxlength="200" placeholder="可选，最多 200 字"></label>
                <p class="sc-sub">最多 100 个编号，保存后将替换所选编号的意愿和备注。</p>
              </template>
              <p class="sc-sub" v-else>仅调整人工检查进度，保留联网核对结果。此操作不会更改图片文件或标记已收齐。</p>
            </fieldset>
          </template>
          <template v-else>
            <p class="sc-plan-status">{{ planStates[preview.status] }} · {{ preview.total }} 条明细</p>
            <p v-if="preview.summary">{{ preview.summary }}</p>
            <div class="sc-summary-text" v-if="isSync">
              <p v-if="!preview.summary?.includes(preview.directory)">目标 {{ preview.directory || '未指定' }}</p>
              <p>下载 {{ preview.downloads }} 张（{{ numberText(preview.download_bytes) }} 字节） · 补登记 {{ preview.register_only }} 张 · 延后 {{ preview.deferred }} 张</p>
              <p>新增条目　{{ preview.new_entries?.join('、') || '无' }}</p>
              <p v-if="preview.create_directory">将新建目标目录</p>
              <p v-if="preview.version_only_ids?.length">仅登记在版本中　{{ preview.version_only_ids.join('、') }}</p>
            </div>
            <div class="sc-plan-items" v-if="preview.items.length">
              <div v-for="(row,i) in preview.items" :key="i">
                <strong>#{{ row.post_id || row.number }}</strong>
                <span>{{ row.title }} {{ row.state ? labelFor(row) : imageStates[row.status] || row.status }}
                  {{ row.width ? row.width + ' × ' + row.height : '' }} {{ row.format }}
                  {{ changes(row) }} {{ row.reason }} {{ decisions[row.decision] }}
                  {{ form.action === 'import_legacy' ? (row.registered ? '已关联' : '待确认') : '' }}</span>
                <b>{{ itemActions[row.action] }}</b>
              </div>
            </div>
            <SectionPager :response="preview" :busy="busy" @turn="inspectPlan" />
          </template>
          <div class="sc-actions sc-confirm">
            <span v-if="busy" role="status">处理中，请稍候…</span>
            <button type="button" v-if="preview" :disabled="busy" @click="preview=null">返回设置</button>
            <button type="submit" v-if="!preview" :disabled="busy" class="is-primary">{{ form.action === 'scan' || isSync ? '联网预览' : '预览' }}</button>
            <button type="button" v-if="canApply" :disabled="busy" class="is-primary" @click="applyPlan">
              {{ isSync ? '确认补收并登记' : '确认保存' }}
            </button>
          </div>
        </form>
      </dialog>
    </main>`,
};
