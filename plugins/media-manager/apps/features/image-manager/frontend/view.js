// Inventory files are untrusted local previews. Only the explicitly reviewed
// record is sent to the workspace, and an import can never supply a stored ID.
function check(ok, message = "盘点文件格式不正确，请重新生成 JSON 文件。") {
  if (!ok) throw new Error(message);
}

function strings(value = []) {
  check(Array.isArray(value) && value.every(item => typeof item === "string"));
  return [...value];
}

function fields(input, names) {
  check(input && typeof input === "object" && !Array.isArray(input));
  const result = {};
  for (const name of names) {
    const value = input[name] === undefined ? "" : input[name];
    check(typeof value === "string");
    result[name] = value;
  }
  return result;
}

function source(input) {
  const row = fields(input, ["platform", "kind", "externalId", "url"]);
  row.kind ||= "other";
  check(["other", "pool", "post"].includes(row.kind));
  return row;
}

function variant(input) {
  const row = fields(input, ["label", "path", "format", "resolution", "sourceUrl", "notes"]);
  for (const key of ["sizeBytes", "imageCount"]) {
    const value = input[key] ?? null;
    check(value === null || (Number.isSafeInteger(value) && value >= 0), "图片数和字节数只能是非负整数或留空。");
    row[key] = value;
  }
  row.yandePostIds = strings(input.yandePostIds);
  return row;
}

function album(input) {
  const row = fields(input, ["id", "title", "originalTitle", "code", "artist", "publisher", "releaseDate", "notes"]);
  row.coverUrl = typeof input.coverUrl === "string" && /^\/api\/catalog-library\/assets\/[0-9a-f]{64}\.(?:jpg|png)$/.test(input.coverUrl) ? input.coverUrl : "";
  row.tags = strings(input.tags);
  check(Array.isArray(input.sources ?? []) && Array.isArray(input.variants ?? []));
  row.sources = (input.sources ?? []).map(source);
  row.variants = (input.variants ?? []).map(variant);
  return row;
}

const MATCHES = { id: "明确编号", title: "标题推测", unmatched: "编号待定", ledger: "仅旧台账" };
function inventory(file) {
  check(file?.kind === "image-inventory" && file.schemaVersion === 1 && Array.isArray(file.candidates)
    && typeof file.root === "string", "请选择第 1 版 Image 盘点 JSON 文件。");
  return file.candidates.map((item, index) => {
    check(["folder", "ledger"].includes(item?.origin));
    const record = album(item.album);
    record.id = "";
    record.coverUrl = "";
    const match = item.match ?? (item.origin === "ledger" ? "ledger" : "unmatched");
    check(typeof match === "string" && Object.hasOwn(MATCHES, match));
    const dimensions = Object.entries(item.dimensions || {}).filter(([, count]) => Number.isSafeInteger(count));
    const ledgerLine = Number.isSafeInteger(item.ledgerLine) ? item.ledgerLine : null;
    return { key: String(index), album: record, match, warnings: strings(item.warnings), dimensions, ledgerLine };
  });
}

async function coverPreview(file) {
  check(file.size <= 32 * 1024 * 1024, "请选择 32 MiB 以内的本地封面。");
  const bytes = new Uint8Array(await file.slice(0, 8).arrayBuffer());
  const png = [137, 80, 78, 71, 13, 10, 26, 10].every((value, i) => bytes[i] === value);
  check(png || (bytes[0] === 255 && bytes[1] === 216 && bytes[2] === 255), "请选择 PNG 或 JPEG 图片。");
  const bitmap = await createImageBitmap(file);
  try {
    const canvas = document.createElement("canvas");
    const scale = Math.min(1, 960 / Math.max(bitmap.width, bitmap.height));
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    const ctx = canvas.getContext("2d");
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    if (png) {
      const original = canvas.toDataURL("image/png");
      if (original.length < 1398100) return original;
    }
    ctx.globalCompositeOperation = "destination-over";
    ctx.fillStyle = "white";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    return canvas.toDataURL("image/jpeg", 0.88);
  } finally { bitmap.close(); }
}

function safeLink(value) {
  if (!/^https?:\/\/[^/\\\s]/i.test(value) || /[\s\\]/.test(value)) return "";
  try {
    const parsed = new URL(value);
    return parsed.username || parsed.password ? "" : parsed.href;
  } catch {
    return ""; // Keep invalid links visible as plain text during review.
  }
}

// Match paths lexically, without accessing local disks or network shares.
function pathKey(value) {
  let path = value.trim();
  if (!/^\/(?!\/)/.test(path)) path = path.toLowerCase().replaceAll("\\", "/");
  return "path:" + path.replace(/\/+/g, "/").replace(/\/\.(?=\/|$)/g, "").replace(/\/$/, "");
}

function sourceKeys(row) {
  const url = row.url.trim();
  const parsed = safeLink(url) ? new URL(url) : null;
  const platform = (row.platform.trim() || parsed?.hostname || "").toLowerCase();
  const id = row.externalId.trim();
  const yande = /^(www\.)?yande\.re$/;
  if (yande.test(platform) || yande.test(parsed?.hostname)) {
    const match = parsed?.pathname.match(/^\/(pool|post)\/show\/(\d+)(?:\/|$)/);
    return ["yande:" + (match?.[1] || row.kind) + ":" + (match?.[2] || id).replace(/^0+/, "")];
  }
  return [id && JSON.stringify([platform, row.kind, id]), url && "url:" + url].filter(Boolean);
}

function keys(row) {
  return [...row.variants.map(item => pathKey(item.path)), ...row.sources.flatMap(sourceKeys)];
}

function merge(existing, incoming) {
  const result = album(existing);
  function fill(target, extra) {
    for (const key of Object.keys(target)) {
      if (target[key] === "" || target[key] === null) target[key] = extra[key];
    }
  }
  fill(result, incoming);
  result.tags = [...new Set([...result.tags, ...incoming.tags])];
  for (const row of incoming.sources) {
    const ids = sourceKeys(row);
    const prior = result.sources.find(item => sourceKeys(item).some(key => ids.includes(key)));
    if (prior) fill(prior, row);
    else result.sources.push(source(row));
  }
  for (const row of incoming.variants) {
    const prior = result.variants.find(item => pathKey(item.path) === pathKey(row.path));
    if (prior) {
      fill(prior, row);
      prior.yandePostIds = [...new Set([...prior.yandePostIds, ...row.yandePostIds])];
    } else result.variants.push(variant(row));
  }
  return result;
}

function searchable(row) {
  return [row.title, row.originalTitle, row.artist, row.code, row.publisher, row.releaseDate, row.notes, ...row.tags,
    ...row.sources.flatMap(item => [item.platform, item.externalId, item.url]),
    ...row.variants.flatMap(item => [item.label, item.path, item.format, item.resolution, item.sourceUrl, item.notes, ...item.yandePostIds])
  ].join("\n").toLowerCase();
}

function formatsOf(item) {
  return item.format.split("+").map(value => value.trim().toUpperCase()).filter(Boolean);
}

const PAGE_SIZE = 24;
const SIZES = { small: "小", medium: "中", large: "大", auto: "自动" };
const PANELS = { overview: "概览", resources: "资源", sources: "来源" };
const STATUS = { collected: "已收集", pending: "待收集" };
const byName = new Intl.Collator("zh-Hans", { numeric: true, sensitivity: "base" });

const AlbumCover = {
  props: { record: { type: Object, required: true } },
  data() { return { failed: "" }; },
  computed: {
    // Only album() supplies a validated local path. Failed assets fall back to paper.
    cover() {
      const url = this.record.coverUrl;
      return url && this.failed !== url ? url : "";
    },
    tone() {
      return [...(this.record.code || this.record.title)].reduce((sum, letter) => sum + letter.codePointAt(0), 0) % 4;
    },
  },
  template: `
    <div class="library-cover">
      <img v-if="cover" :key="cover" :src="cover" :alt="record.title + ' 封面'" loading="lazy" @error="failed = record.coverUrl">
      <div v-else class="library-cover-placeholder im-paper" :data-tone="tone">
        <span class="im-paper-code">{{ record.code || '图集' }}</span>
        <svg viewBox="0 0 96 62" aria-hidden="true">
          <circle cx="66" cy="19" r="12" fill="currentColor" opacity=".35" />
          <path d="M0 48 24 22 49 44 67 32 96 54V62H0Z" fill="currentColor" opacity=".15" />
          <path d="M0 48 24 22 49 44 67 32 96 54M0 56 26 33 54 57 71 45 96 61" fill="none" stroke="currentColor" stroke-width="1.5" />
        </svg>
        <strong>{{ record.title || '未命名图集' }}</strong>
        <span class="library-cover-caption">暂无封面</span>
      </div>
    </div>`,
};

// Only the server may resolve a registered version to files. Never turn paths
// from an inventory, a source link or user input into a reader URL.
function readerPage(row) {
  const key = typeof row?.imageUrl === "string" && /^\/api\/image-manager\/page\/([a-f0-9]{64})\/original$/.exec(row.imageUrl)?.[1];
  check(key && typeof row.name === "string" && row.thumbnailUrl === "/api/image-manager/page/" + key + "/thumb",
    "阅读服务返回的图片地址无效，请刷新图集。");
  return { key, name: row.name, imageUrl: row.imageUrl, thumbnailUrl: row.thumbnailUrl, previewOnly: row.previewOnly === true };
}

const AlbumReader = {
  props: ["record", "start", "requestPages", "busy", "notice"],
  emits: ["exit", "cover"],
  data() {
    return {
      version: this.start, pages: [], at: 0, loading: false, ready: false, failed: false,
      problem: "", fit: "window", zoom: 100, width: 0, height: 0, strip: true,
    };
  },
  computed: {
    page() { return this.pages[this.at]; },
    displayWidth() { return this.fit === "scale" ? Math.round(this.width * this.zoom / 100) + "px" : ""; },
  },
  watch: {
    busy(value) {
      if (value) this.$refs.canvas?.focus({ preventScroll: true });
    },
  },
  mounted() {
    this.$refs.dialog.showModal();
    this.load(this.start);
  },
  beforeUnmount() {
    this._fetch?.abort();
    this._thumbnails?.disconnect();
    this.$refs.dialog.close();
  },
  methods: {
    async load(version, at = 0) {
      this._fetch?.abort();
      this._thumbnails?.disconnect();
      this._thumbnails = null;
      const controller = this._fetch = new AbortController();
      this.loading = true;
      this.ready = this.failed = false;
      this.pages = [];
      this.problem = "";
      this.version = version;
      this.$refs.canvas?.focus({ preventScroll: true });
      try {
        const { pages } = await this.requestPages(this.record.id, version, controller.signal);
        if (controller.signal.aborted) return;
        check(Array.isArray(pages) && pages.length, "当前版本没有可阅读的图片。");
        this.pages = pages.map(readerPage);
        this.turn(at);
      } catch (error) {
        if (!controller.signal.aborted) this.problem = error.message;
      } finally {
        if (!controller.signal.aborted) this.loading = false;
      }
    },
    async centerThumb() {
      await this.$nextTick();
      const strip = this.$refs.strip;
      if (!strip) return;
      strip.querySelector('[aria-current="page"]')?.scrollIntoView({ block: "nearest", inline: "center" });
      if (this._thumbnails?.root === strip) return;
      // Leave the disk queue available for page turns during a cold-cache read.
      // Skip thumbnails that left the strip while the previous ones decoded.
      const pending = new Set();
      let running = 0;
      const pump = () => {
        if (this.$refs.strip !== strip) return;
        while (pending.size && running < 2) {
          const target = pending.values().next().value;
          pending.delete(target);
          this._thumbnails.unobserve(target);
          running++;
          const done = () => {
            target.removeEventListener("load", done);
            target.removeEventListener("error", done);
            running--;
            pump();
          };
          target.addEventListener("load", done);
          target.addEventListener("error", done);
          target.src = target.dataset.thumb;
        }
      };
      this._thumbnails = new IntersectionObserver((entries, observer) => {
        if (this.$refs.strip !== strip || observer !== this._thumbnails) return;
        for (const { target, isIntersecting } of entries) {
          if (isIntersecting) pending.add(target);
          else pending.delete(target);
        }
        pump();
      }, { root: strip, rootMargin: "0px 120px" });
      for (const image of strip.querySelectorAll("img")) this._thumbnails.observe(image);
    },
    toggleStrip() {
      this.strip = !this.strip;
      if (this.strip) this.centerThumb();
      else this._thumbnails?.disconnect();
    },
    turn(index) {
      if (!this.pages.length || !Number.isInteger(index)) return;
      const next = Math.max(0, Math.min(this.pages.length - 1, index));
      if (next === this.at && this.$refs.picture) return;
      // Keyboard navigation must survive the focused arrow becoming disabled.
      this.$refs.canvas?.focus({ preventScroll: true });
      this.at = next;
      this.ready = this.failed = false;
      this.width = this.height = 0;
      this.$refs.canvas?.scrollTo(0, 0);
      this.centerThumb();
    },
    jump(input) {
      if (input.value) this.turn(Number(input.value) - 1);
      input.value = this.at + 1;
      this.$refs.canvas?.focus({ preventScroll: true });
    },
    loaded(event) {
      const picture = event.target;
      if (picture !== this.$refs.picture) return;
      this.width = picture.naturalWidth;
      this.height = picture.naturalHeight;
      this.ready = true;
    },
    async scale(factor) {
      const { picture, canvas } = this.$refs;
      if (!picture || !canvas || !this.ready) return;
      const x = (canvas.scrollLeft + canvas.clientWidth / 2) / canvas.scrollWidth;
      const y = (canvas.scrollTop + canvas.clientHeight / 2) / canvas.scrollHeight;
      const ratio = this.fit === "window" ? Math.min(picture.clientWidth / this.width, picture.clientHeight / this.height) : picture.clientWidth / this.width;
      this.zoom = factor ? Math.max(1, Math.min(400, +(ratio * factor * 100).toFixed(1))) : 100;
      this.fit = "scale";
      await this.$nextTick();
      canvas.scrollTo(canvas.scrollWidth * x - canvas.clientWidth / 2, canvas.scrollHeight * y - canvas.clientHeight / 2);
    },
    keydown(event) {
      if (event.altKey || event.metaKey || event.ctrlKey || event.isComposing || ["INPUT", "SELECT"].includes(event.target.tagName)) return;
      const step = { ArrowRight: 1, PageDown: 1, ArrowLeft: -1, PageUp: -1 }[event.key];
      if (step) this.turn(this.at + step);
      else if (event.key === "Home" || event.key === "End") this.turn(event.key === "Home" ? 0 : this.pages.length - 1);
      else if (["+", "=", "-", "0"].includes(event.key)) this.scale(event.key === "0" ? 0 : event.key === "-" ? .8 : 1.25);
      else return;
      event.preventDefault();
    },
  },
  template: `
    <dialog class="im-reader" ref="dialog" aria-label="图集阅读器" @keydown.stop="keydown" @cancel.prevent="$emit('exit')">
      <header class="im-reader-head">
        <button type="button" aria-label="返回详情" title="返回详情 (Esc)" @click="$emit('exit')">← 返回</button>
        <strong class="im-clamp" :title="record.title">{{ record.title }}</strong>
        <select v-if="record.variants.length > 1" aria-label="阅读版本" :value="version" :disabled="busy"
          @change="load(Number($event.target.value))">
          <option v-for="(item, i) in record.variants" :key="i" :value="i">{{ item.label || '版本 ' + (i + 1) }}</option>
        </select>
        <button type="button" aria-label="设为封面" :disabled="busy || !ready || loading || !!problem"
          @click="$emit('cover', {variantIndex: version, pageKey: page.key})">设为封面</button>
      </header>
      <div class="im-reader-stage">
        <span class="im-preview-note im-label" v-if="page?.previewOnly">超大图 · 4K 预览</span>
        <div class="im-canvas" ref="canvas" :data-fit="fit" tabindex="0" aria-label="图片浏览，左右键翻页，加减键缩放">
          <img v-if="page && !failed" :key="page.key" ref="picture" class="im-page" :src="page.imageUrl" fetchpriority="high"
            :style="{width: displayWidth}" :alt="page.name" draggable="false" @load="loaded"
            @error="$event.target === $refs.picture && (failed = true)"
            @dblclick="fit === 'scale' ? fit = 'window' : scale(0)">
        </div>
        <div v-if="problem || failed" class="im-reader-alert" role="alert">
          <strong>{{ problem || '这一页加载失败' }}</strong>
          <span>请检查磁盘连接或图片文件，也可切换版本。</span>
          <button type="button" @click="load(version, at)">重新加载</button>
        </div>
        <span class="im-reader-toast" role="status" v-else-if="loading || !ready">{{ loading ? '正在读取图集…' : '正在加载图片…' }}</span>
        <span class="im-reader-toast" role="status" v-else-if="notice">{{ notice }}</span>
      </div>
      <nav v-if="page" class="im-reader-controls" aria-label="阅读工具">
        <div class="im-reader-tools">
          <button type="button" aria-label="缩略图" :aria-pressed="strip" @click="toggleStrip">
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true">
              <rect x="1" y="3" width="14" height="10" rx="1.5"/><path d="M6 3V13M10 3V13"/>
            </svg>缩略图
          </button>
          <span v-if="ready" :title="page.name" class="im-clamp">{{ width }} × {{ height }}</span>
        </div>
        <div class="im-reader-pager">
          <button type="button" aria-label="上一页" title="上一页 (←)" :disabled="!at" @click="turn(at - 1)">←</button>
          <input type="number" min="1" :max="pages.length" :value="at + 1" aria-label="页码"
            @focus="$event.target.select()" @keydown.enter.prevent="jump($event.target)" @change="jump($event.target)">
          <span>/ {{ pages.length }}</span>
          <button type="button" aria-label="下一页" title="下一页 (→)" :disabled="at === pages.length - 1" @click="turn(at + 1)">→</button>
        </div>
        <div class="im-reader-zoom">
          <button type="button" aria-label="适应窗口" :aria-pressed="fit === 'window'" @click="fit = 'window'">适窗</button>
          <button type="button" aria-label="适应宽度" :aria-pressed="fit === 'width'" @click="fit = 'width'">适宽</button>
          <button type="button" aria-label="缩小" :disabled="!ready" @click="scale(.8)">−</button>
          <button type="button" aria-label="原始大小" title="原始大小 (0)" :disabled="!ready" @click="scale(0)">{{ fit === 'scale' ? zoom + '%' : '原大' }}</button>
          <button type="button" aria-label="放大" :disabled="!ready" @click="scale(1.25)">＋</button>
        </div>
      </nav>
      <div v-if="page && strip" class="im-thumbs" ref="strip" aria-label="页面缩略图">
        <button type="button" v-for="(item, i) in pages" :key="item.key" data-ui-custom
          :title="item.name" :aria-label="'第 ' + (i + 1) + ' 页'" :aria-current="at === i ? 'page' : null" @click="turn(i)">
          <img :data-thumb="item.thumbnailUrl" alt="" fetchpriority="low" decoding="async" @error="$event.target.hidden = true">
          <span>{{ i + 1 }}</span>
        </button>
      </div>
    </dialog>`,
};

export default {
  name: "ImageManagerView",
  components: { AlbumCover, AlbumReader },
  mounted() {
    this._narrowQuery = globalThis.matchMedia?.("(max-width: 760px)");
    this._narrowQuery?.addEventListener("change", this.restoreDisplay);
  },
  beforeUnmount() {
    this.closeReading();
    this._narrowQuery?.removeEventListener("change", this.restoreDisplay);
  },
  data() {
    return {
      active: false, revision: "", albums: [], loading: false, saving: false, importing: false,
      message: "", error: "", editError: "", draft: null, tagsText: "", review: null,
      coverChange: null, readingCover: false,
      reader: null, readerNotice: "", prompt: null, batch: null, coverFailures: [],
      candidates: [], root: "", preview: false, selected: "", query: "", platform: "", format: "",
      status: "", page: 1, existingQuery: "", matchLabels: MATCHES, searchDraft: "", tag: "",
      sort: "name", mode: "cards", cardSize: "medium", sizes: SIZES, collapsed: false, narrow: false,
      panel: "overview", panels: PANELS,
      workDomains: [], fromWorks: false,
    };
  },
  computed: {
    busy() { return this.loading || this.saving || this.importing; },
    missingCovers() { return this.filtered.map(row => row.album).filter(row => row.variants.length && !row.coverUrl); },
    library() { return this.albums.map(album => ({ key: album.id, album })); },
    rows() { return this.preview ? this.candidates : this.library; },
    collected() { return this.albums.filter(item => item.variants.length).length; },
    variantCount() { return this.albums.reduce((count, item) => count + item.variants.length, 0); },
    platforms() { return [...new Set(this.rows.flatMap(row => row.album.sources.map(item => item.platform)).filter(Boolean))].sort(); },
    formats() { return [...new Set(this.rows.flatMap(row => row.album.variants.flatMap(formatsOf)))].sort(); },
    tags() { return [...new Set(this.rows.flatMap(row => row.album.tags))].sort(byName.compare); },
    statuses() { return this.preview ? MATCHES : STATUS; },
    filters() {
      return [["query", "搜索", this.query], ["status", this.preview ? "匹配" : "收集", this.statuses[this.status]],
        ["tag", "标签", this.tag], ["platform", "来源", this.platform], ["format", "格式", this.format]]
        .filter(([, , value]) => value);
    },
    savedByKey() {
      const index = new Map();
      for (const row of this.albums) for (const key of keys(row)) index.set(key, row);
      return index;
    },
    filtered() {
      const query = this.query.trim().toLowerCase();
      const rows = this.rows.filter(({ album: row, match }) =>
        (!this.platform || row.sources.some(item => item.platform === this.platform)) &&
        (!this.format || row.variants.some(item => formatsOf(item).includes(this.format))) &&
        (!this.tag || row.tags.includes(this.tag)) &&
        (!this.status || (this.preview ? match === this.status : (this.status === "collected") === Boolean(row.variants.length))) &&
        (!query || searchable(row).includes(query)));
      if (this.sort === "inventory") return rows;
      const field = this.sort === "name" ? "title" : this.sort === "code" ? "code" : "releaseDate";
      return rows.sort(({ album: a }, { album: b }) => {
        if (Boolean(a[field]) !== Boolean(b[field])) return a[field] ? -1 : 1;
        return byName.compare(a[field], b[field]) * (this.sort === "date_desc" ? -1 : 1);
      });
    },
    pages() { return Math.max(1, Math.ceil(this.filtered.length / PAGE_SIZE)); },
    pageNumbers() {
      const numbers = new Set([1, this.pages]);
      for (let n = Math.max(1, this.page - 2); n <= Math.min(this.pages, this.page + 2); n++) numbers.add(n);
      return [...numbers].sort((a, b) => a - b);
    },
    visible() { return this.filtered.slice((this.page - 1) * PAGE_SIZE, this.page * PAGE_SIZE); },
    current() { return this.visible.find(item => item.key === this.selected) || this.visible[0]; },
    detail() { return this.current?.album; },
    inDetail() { return !!this.selected && this.current?.key === this.selected; },
    matches() {
      if (!this.preview || !this.detail) return [];
      return [...new Set(keys(this.detail).map(key => this.savedByKey.get(key)).filter(Boolean))];
    },
    suggestions() {
      const text = this.existingQuery.trim().toLowerCase();
      return text ? this.albums.filter(row => searchable(row).includes(text)).slice(0, 12) : [];
    },
  },
  methods: {
    feature() {
      return {
        activate: ctx => {
          this.active = true;
          this._context = ctx;
          this.workDomains = ctx.workDomains || [];
          this._requestedId = ctx.openAlbumId || "";
          this.fromWorks = !!this._requestedId;
          this._backToWorks = ctx.backToWorks;
          if (this.fromWorks) this.showPreview(false);
          this.restoreDisplay();
          return this.reload();
        },
        refreshAfterConfig: ctx => { this.closeReading(); this._context = ctx; this.reload(); },
        deactivate: () => { this.closeReading(); this.active = false; },
        dispose: () => { this.closeReading(); this.active = false; this._context = this._backToWorks = this._returnFocus = null; },
      };
    },
    safeLink,
    selectWorkDomain(value) {
      return this._context.selectWorkDomain(value);
    },
    restoreDisplay() {
      const read = key => globalThis.NimdaCommon?.readPreference?.("nimda.catalog-library." + key);
      this.mode = read("view") === "list" ? "list" : "cards";
      const size = read("card-size");
      this.cardSize = Object.hasOwn(SIZES, size) ? size : "medium";
      this.restoreSidebar(read);
    },
    restoreSidebar(read) {
      this.narrow = !!this._narrowQuery?.matches;
      const value = read(this.narrow ? "sidebar-collapsed.narrow" : "sidebar-collapsed");
      this.collapsed = value == null ? this.narrow : value === "true";
    },
    display(field, value) {
      const key = field === "mode" ? "view" : field === "cardSize" ? "card-size" :
        this.narrow ? "sidebar-collapsed.narrow" : "sidebar-collapsed";
      this[field] = value;
      globalThis.NimdaCommon?.writePreference?.("nimda.catalog-library." + key, String(value));
    },
    cardInfo(row) {
      return [row.code, row.artist, row.releaseDate || row.sources[0]?.platform].filter(Boolean).join(" · ");
    },
    cardStatus(row) {
      if (this.preview) return row.savedId ? "已登记" : this.matchLabels[row.match];
      const versions = row.album.variants;
      if (!versions.length) return STATUS.pending;
      return [versions.length + " 版本", ...new Set(versions.flatMap(formatsOf))].join(" · ");
    },
    async openDetail(key, trigger) {
      this.selected = key;
      this.panel = "overview";
      this.existingQuery = "";
      this._returnFocus = trigger;
      this._returnY = globalThis.scrollY || 0;
      await this.$nextTick();
      if (!this.active || key !== this.selected) return;
      this.$refs.heading?.focus({ preventScroll: true });
      this.$refs.detail?.scrollIntoView({ block: "start" });
    },
    async back() {
      this.selected = this.existingQuery = "";
      if (this.fromWorks && this._backToWorks) {
        this.fromWorks = false;
        this._requestedId = "";
        return this._backToWorks();
      }
      await this.$nextTick();
      const target = this._returnFocus?.isConnected ? this._returnFocus : this.$refs.search;
      target?.focus({ preventScroll: true });
      globalThis.scrollTo?.(0, this._returnY || 0);
      this._returnFocus = null;
    },
    openSaved(id) {
      if (!this.albums.some(item => item.id === id)) {
        this.error = "已登记图集不在当前列表中，请刷新后重试。";
        return;
      }
      if (this.preview || !this.filtered.some(row => row.key === id)) this.showPreview(false);
      this.page = 1 + Math.floor(this.filtered.findIndex(row => row.key === id) / PAGE_SIZE);
      if (this.selected !== id) this.openDetail(id);
    },
    async changePanel(event) {
      const fields = Object.keys(PANELS);
      const index = fields.indexOf(this.panel);
      const next = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: fields.length - 1 }[event.key];
      if (next === undefined) return;
      event.preventDefault();
      this.panel = fields[(next + fields.length) % fields.length];
      await this.$nextTick();
      this.$refs.tablist.querySelector('[aria-selected="true"]').focus();
    },
    search() {
      this.query = this.searchDraft.trim();
      this.choosePage(1);
    },
    removeFilter(field) {
      if (field === "query") this.searchDraft = "";
      this[field] = "";
      this.choosePage(1);
    },
    size(bytes) {
      let value = bytes, unit = 0;
      while (value >= 1024 && unit < 5) { value /= 1024; unit++; }
      return Number(value.toFixed(2)) + " " + ["B", "KiB", "MiB", "GiB", "TiB", "PiB"][unit];
    },
    sourceName(item) {
      const kind = { pool: "Pool", post: "Post" }[item.kind];
      return [item.platform, kind, item.externalId].filter(Boolean).join(" · ") || "来源链接";
    },
    reset() {
      this.searchDraft = this.query = this.platform = this.format = this.status = this.tag = "";
      this.choosePage(1);
    },
    choosePage(page) {
      this.page = page;
      this.selected = this.existingQuery = "";
    },
    turnPage(page) {
      this.choosePage(page);
      this.$refs.results?.scrollIntoView({ block: "start" });
    },
    showPreview(value) {
      this.preview = value;
      this.sort = value ? "inventory" : "name";
      this.reset();
      this.message = "";
    },
    closeReading() {
      clearTimeout(this._noticeTimer);
      this.reader = null;
      this.prompt = null;
      this.$refs.confirmCover?.close();
      if (this.batch) this.batch.stop = true;
    },
    read(index) {
      if (!this.inDetail || this.preview || !this.revision || this.busy || !this.detail.variants[index]) return;
      this.error = this.message = this.readerNotice = "";
      this.reader = { record: this.detail, start: index };
    },
    requestPages(albumId, variantIndex, signal) {
      return this.post("reader", { albumId, variantIndex, revision: this.revision }, signal);
    },
    showReaderNotice(text) {
      if (!this.reader) return;
      clearTimeout(this._noticeTimer);
      this.readerNotice = text;
      this._noticeTimer = setTimeout(() => { this.readerNotice = ""; }, 2400);
    },
    async askCover(mode, page = null) {
      if (this.busy || this.prompt || this.preview || !this.revision) return;
      const batch = mode === "batch";
      const rows = batch ? this.missingCovers : [this.detail];
      if (!rows.length || !batch && !this.inDetail) return;
      this.prompt = { batch, rows, page, replace: !batch && !!rows[0].coverUrl };
      if (!batch && !this.prompt.replace) return this.generate();
      await this.$nextTick();
      if (this.prompt) this.$refs.confirmCover.showModal();
    },
    dismissCover() {
      this.$refs.confirmCover?.close();
      this.prompt = null;
    },
    async generate() {
      if (!this.prompt || this.busy || !this.active) return;
      const { batch, rows, page, replace } = this.prompt;
      this.dismissCover();
      this.saving = true;
      this.error = this.message = this.readerNotice = "";
      this.coverFailures = [];
      let changed = 0;
      if (batch) this.batch = { total: rows.length, done: 0, stop: false };
      try {
        for (const row of rows) {
          if (!this.active || this.batch?.stop) break;
          try {
            const payload = { albumId: row.id, revision: this.revision, ...page };
            if (replace) payload.replace = true;
            const result = await this.post("auto-cover", payload);
            check(result.albumId === row.id && typeof result.revision === "string" && result.revision &&
              typeof result.changed === "boolean" && album({ coverUrl: result.coverUrl }).coverUrl,
              "封面保存结果不完整，请刷新后核对。");
            this.revision = result.revision;
            row.coverUrl = result.coverUrl;
            if (result.changed) changed++;
          } catch (error) {
            if (!batch) throw error;
            this.coverFailures.push("《" + row.title + "》 " + error.message);
            // Never retry a stale revision or advance on an uncertain write.
            if (error.httpStatus !== 400 || /刷新|变更|版本冲突/.test(error.message)) throw error;
          }
          if (batch) this.batch.done++;
        }
        if (batch) {
          const state = this.batch.done < this.batch.total ? "已停止" : "处理完成";
          this.message = state + " · 已补齐 " + changed + " 部，失败 " + this.coverFailures.length + " 部";
        } else {
          this.message = changed ? "已更新《" + rows[0].title + "》的封面" : "封面未改变";
          this.showReaderNotice(changed ? "封面已更新" : this.message);
        }
      } catch (error) {
        this.error = (batch ? "已停止，已补齐 " + changed + " 部。" : "封面更新失败。") + error.message;
        this.showReaderNotice(this.error);
      } finally {
        this.saving = false;
        this.batch = null;
      }
    },
    async post(action, body, signal) {
      const { res, data } = await this._context.fetchJson("/api/image-manager/" + action, {
        method: "POST", headers: { "Content-Type": "application/json" }, signal,
        operationTitle: { list: "读取图集", save: "保存图集", reader: "打开图集", "auto-cover": "设置图集封面" }[action],
        body: JSON.stringify(body),
      });
      if (!res.ok || data?.ok !== true) {
        const error = new Error(data?.error || "请求失败（HTTP " + res.status + "），请检查服务后重试。");
        error.httpStatus = res.status;
        throw error;
      }
      return data;
    },
    async request(action, body) {
      const data = await this.post(action, body);
      check(typeof data.revision === "string" && data.revision && Array.isArray(data.albums)
        && data.albums.every(item => item?.id && item.title && Array.isArray(item.sources) && Array.isArray(item.variants)),
        "图集服务返回的数据不完整，请刷新核对。");
      return { revision: data.revision, albums: data.albums.map(album) };
    },
    async reload() {
      if (this.busy || this.draft || !this.active) return;
      this.loading = true;
      this.error = this.message = "";
      try {
        const result = await this.request("list", {});
        if (!this._context) return;
        Object.assign(this, result);
        this.page = Math.min(this.page, this.pages);
        if (this.active && this._requestedId) {
          const id = this._requestedId;
          if (this.albums.some(item => item.id === id)) {
            this._requestedId = "";
            this.openSaved(id);
          } else this.error = "未找到这部图集，请返回作品库刷新本地列表。";
        }
      } catch (error) {
        this.revision = "";
        this.error = error.message;
      } finally { this.loading = false; }
    },
    async loadFile(input) {
      const file = input.files?.[0];
      if (!file || this.busy) return;
      this.importing = true;
      this.error = this.message = "";
      try {
        check(file.size <= 64 * 1024 * 1024, "盘点文件大于 64 MiB，请按目录分别生成。");
        const data = JSON.parse((await file.text()).replace(/^\uFEFF/, ""));
        this.candidates = inventory(data);
        this.root = data.root;
        this.showPreview(true);
      } catch (error) {
        this.error = "载入失败，请检查盘点文件。" + error.message;
      } finally {
        input.value = "";
        this.importing = false;
      }
    },
    async chooseCover(input) {
      const file = input.files?.[0], draft = this.draft;
      input.value = "";
      if (!file || !draft || this.readingCover || this.saving) return;
      this.readingCover = true;
      this.editError = "";
      try {
        const data = await coverPreview(file);
        if (this.draft === draft) this.coverChange = data;
      } catch (error) {
        if (this.draft === draft) this.editError = "封面读取失败。" + error.message;
      } finally {
        if (this.draft === draft) this.readingCover = false;
      }
    },
    async edit(target = null, review = null) {
      if (!this.revision || this.busy || this.draft) return;
      this.review = review;
      this.draft = review && target ? merge(target, review.album) : album(target || review?.album || {});
      this.tagsText = this.draft.tags.join("\n");
      this.coverChange = null;
      this.readingCover = false;
      this.editError = "";
      await this.$nextTick();
      this.$refs.editor.showModal();
    },
    addSource(yande) {
      this.draft.sources.push(source(yande ? { platform: "yande.re", kind: "pool" } : {}));
    },
    addVariant() { this.draft.variants.push(variant({})); },
    preventImplicitSave(event) {
      if (event.target.tagName === "INPUT" && !event.isComposing) event.preventDefault();
    },
    closeEditor() {
      if (this.saving) return;
      this.$refs.editor.close();
      this.draft = this.review = null;
      this.coverChange = null;
    },
    async save() {
      if (!this.draft || this.busy || this.readingCover || !this.revision) return;
      this.saving = true;
      this.editError = "";
      try {
        const row = album({
          ...this.draft, tags: this.tagsText.split(/\r?\n/).map(tag => tag.trim()).filter(Boolean),
          variants: this.draft.variants.map(item => ({
            ...item,
            imageCount: item.imageCount === "" ? null : item.imageCount,
            sizeBytes: item.sizeBytes === "" ? null : item.sizeBytes,
          })),
        });
        check(row.title.trim(), "请填写图集名。");
        check(row.variants.every(item => item.path.trim()), "请填写每个版本的文件或目录绝对路径。");
        const previous = new Set(this.albums.map(item => item.id));
        const payload = { revision: this.revision, album: row };
        if (this.coverChange !== null) payload.coverDataUrl = this.coverChange;
        const result = await this.request("save", payload);
        if (!this._context) return;
        const index = result.albums.findIndex(item => row.id ? row.id === item.id : !previous.has(item.id));
        check(index >= 0, "保存结果中缺少该图集，请刷新核对。");
        const saved = result.albums[index];
        Object.assign(this, result);
        if (this.review) this.review.savedId = saved.id;
        else this.openSaved(saved.id);
        this.message = "已保存《" + saved.title + "》";
        this.saving = false;
        this.closeEditor();
      } catch (error) {
        this.editError = error.message;
      } finally { this.saving = false; }
    },
  },
  template: `
    <main id="image-manager-view" class="catalog-library-view im-view" :hidden="!active"
      @keydown.esc="!reader && !prompt && !draft && inDetail && back()">
      <input type="file" ref="file" hidden accept=".json,application/json" @change="loadFile($event.target)">
      <p v-if="error" class="library-error" role="alert">{{ error }}</p>
      <p v-if="message" class="library-meta" role="status">{{ message }}</p>
      <div v-if="batch" class="im-batch im-line" role="status">
        <progress :value="batch.done" :max="batch.total"></progress>
        {{ batch.stop ? '正在完成当前图集' : '正在补齐封面' }} · {{ batch.done }} / {{ batch.total }}
        <button type="button" :disabled="batch.stop" @click="batch.stop = true">停止补齐</button>
      </div>
      <details v-if="coverFailures.length" class="im-batch">
        <summary>查看封面处理失败记录 · {{ coverFailures.length }}</summary>
        <p v-for="(failure, i) in coverFailures" :key="i">{{ failure }}</p>
      </details>
      <section v-show="!inDetail" class="library-browse">
        <header class="library-header">
          <h1>我的作品库</h1>
          <div class="library-actions">
            <button v-if="fromWorks" type="button" class="library-button" @click="back">← 返回作品库</button>
            <button v-if="!preview && missingCovers.length" class="library-button" type="button" :disabled="busy || !revision"
              title="从当前筛选结果的本地版本中选择图片，保留已有封面" @click="askCover('batch')">补齐封面 · {{ missingCovers.length }}</button>
            <button type="button" class="library-button" @click="$refs.file.click()" :disabled="busy || !revision"
              title="选择离线盘点 JSON 文件，逐条核对后保存">{{ importing ? '载入中…' : '载入盘点' }}</button>
            <button type="button" class="library-button" @click="reload" :disabled="busy">{{ loading ? '读取中…' : '刷新本地列表' }}</button>
            <button type="button" class="library-button is-primary" @click="edit()" :disabled="busy || !revision">＋ 新增图集</button>
          </div>
        </header>
        <nav class="library-domain-nav" aria-label="作品品类">
          <button type="button" class="library-button" v-for="domain in workDomains" :key="domain.value"
            aria-pressed="false" @click="selectWorkDomain(domain.value)">{{ domain.label }}</button>
          <button type="button" class="library-button" aria-pressed="true" @click="showPreview(false)">图集 {{ albums.length }}</button>
        </nav>
        <div v-if="preview || candidates.length" class="library-actions im-preview">
          <button type="button" :aria-pressed="!preview" @click="showPreview(false)">图集库 · {{ albums.length }}</button>
          <button type="button" :aria-pressed="preview" @click="showPreview(true)">盘点预览 · {{ candidates.length }}</button>
          <span v-if="preview" class="library-meta">{{ root }}　逐条核对后保存，原文件保持不动。</span>
        </div>
        <form class="library-filters" role="search" @submit.prevent="search">
          <div class="library-search-control">
            <label class="library-field">
              <span class="library-label">搜索图集</span>
              <input type="search" ref="search" placeholder="搜索图集名、番号、作者、标签、Post 或路径…" v-model="searchDraft">
            </label>
            <button class="library-button library-search-submit" type="submit" aria-label="搜索" title="搜索图集">
              <span class="library-search-icon" aria-hidden="true"></span>
            </button>
          </div>
        </form>
        <div class="library-browse-layout" :data-sidebar-collapsed="collapsed">
          <div class="library-browse-main">
            <div class="library-active-filters" v-if="filters.length">
              <button v-for="[key, label, text] in filters" :key="key" type="button" class="library-button"
                :aria-label="'移除' + label + '筛选 ' + text" @click="removeFilter(key)">{{ label }} · {{ text }} ×</button>
            </div>
            <div class="library-layout-tools">
              <span class="library-total">{{ filtered.length }} {{ preview ? '项候选' : '部图集' }}</span>
              <label class="library-field">
                <span class="library-label">排序</span>
                <select v-model="sort" @change="choosePage(1)">
                  <option v-if="preview" value="inventory">盘点顺序</option>
                  <option value="name">名称</option><option value="code">图集番号</option>
                  <option value="date_desc">日期从新到旧</option><option value="date_asc">日期从旧到新</option>
                </select>
              </label>
              <div class="library-view-modes" role="group" aria-label="展示方式">
                <button type="button" class="library-button" :aria-pressed="mode === 'cards'" @click="display('mode', 'cards')">卡片</button>
                <button type="button" class="library-button" :aria-pressed="mode === 'list'" @click="display('mode', 'list')">列表</button>
              </div>
              <div v-if="mode === 'cards'" class="library-card-sizes" role="group" aria-label="卡片大小">
                <button v-for="(label, key) in sizes" :key="key" type="button" class="library-button"
                  :aria-label="key === 'auto' ? '自动适配卡片大小' : label + '号卡片'"
                  :aria-pressed="cardSize === key" @click="display('cardSize', key)">{{ label }}</button>
              </div>
            </div>
            <div ref="results" class="library-results" :aria-busy="loading">
              <div v-if="!visible.length" class="library-empty">
                <template v-if="loading">正在读取本地图集…</template>
                <template v-else-if="!revision">尚未读取图集，请刷新重试。</template>
                <template v-else-if="rows.length">
                  <p>没有符合筛选条件的图集。</p>
                  <button type="button" class="library-button" @click="reset">清除筛选</button>
                </template>
                <template v-else-if="preview">这份盘点里没有候选图集。</template>
                <template v-else>
                  <h2 class="library-section-title">本地作品库还没有图集</h2>
                  <p>载入盘点文件可逐条核对本地版本。也可以先登记图集名，加入待收集清单。</p>
                  <div class="library-actions">
                    <button type="button" class="library-button" @click="$refs.file.click()" :disabled="busy">载入盘点</button>
                    <button type="button" class="library-button is-primary" @click="edit()" :disabled="busy">＋ 新增图集</button>
                  </div>
                </template>
              </div>
              <div v-else class="library-grid" :class="{ 'is-list': mode === 'list' }" :data-card-size="cardSize">
                <article v-for="row in visible" :key="row.key" class="library-card">
                  <button type="button" class="library-card-cover-link" data-ui-custom :aria-label="'查看' + (row.album.title || '未命名图集')"
                    @click="openDetail(row.key, $event.currentTarget)">
                    <AlbumCover :record="row.album" />
                  </button>
                  <div class="library-card-info">
                    <h3><button type="button" class="library-card-link" :title="row.album.title"
                      @click="openDetail(row.key, $event.currentTarget)">{{ row.album.title || '未命名图集' }}</button></h3>
                    <p class="library-card-facts library-meta">
                      <span class="im-clamp" :title="cardInfo(row.album)">{{ cardInfo(row.album) || '图集' }}</span>
                    </p>
                    <div class="library-card-resources">
                      <span class="im-clamp library-meta" :title="cardStatus(row)">{{ cardStatus(row) }}</span>
                    </div>
                    <p class="library-card-summary">{{ row.album.notes || row.album.originalTitle || row.album.variants[0]?.path }}</p>
                    <div class="library-badges">
                      <span v-for="(tag, i) in row.album.tags.slice(0, 6)" :key="i" class="library-badge">{{ tag }}</span>
                    </div>
                  </div>
                </article>
              </div>
            </div>
            <nav v-if="filtered.length" class="library-pagination" aria-label="图集分页">
              <button type="button" class="library-button" :disabled="page === 1" @click="turnPage(page - 1)">‹ 上一页</button>
              <template v-for="(number, i) in pageNumbers" :key="number">
                <span v-if="i && number > pageNumbers[i - 1] + 1" class="library-page-gap">…</span>
                <button type="button" class="library-button" :aria-label="'第 ' + number + ' 页'" :disabled="page === number"
                  :aria-current="page === number ? 'page' : null" @click="turnPage(number)">{{ number }}</button>
              </template>
              <button type="button" class="library-button" :disabled="page === pages" @click="turnPage(page + 1)">下一页 ›</button>
            </nav>
          </div>
          <aside class="library-browse-sidebar" aria-label="筛选图集">
            <div class="library-sidebar-content" id="im-sidebar" :hidden="collapsed" @change="choosePage(1)">
              <header class="library-sidebar-header">
                <h2 class="library-section-title">筛选图集</h2>
                <button type="button" class="library-button library-text-button" :disabled="!filters.length && !searchDraft" @click="reset">清除筛选</button>
              </header>
              <section class="library-sidebar-section">
                <h3 class="library-section-title">图集资料</h3>
                <label class="library-field">
                  <span class="library-label">{{ preview ? '匹配状态' : '收集状态' }}</span>
                  <select v-model="status" :data-filter-active="!!status">
                    <option value="">全部状态</option>
                    <option v-for="(label, key) in statuses" :key="key" :value="key">{{ label }}</option>
                  </select>
                </label>
                <label class="library-field">
                  <span class="library-label">标签</span>
                  <select v-model="tag" :data-filter-active="!!tag">
                    <option value="">全部标签</option><option v-for="item in tags" :key="item">{{ item }}</option>
                  </select>
                </label>
              </section>
              <section class="library-sidebar-section">
                <h3 class="library-section-title">版本与来源</h3>
                <label class="library-field">
                  <span class="library-label">下载来源</span>
                  <select v-model="platform" :data-filter-active="!!platform">
                    <option value="">全部来源</option><option v-for="item in platforms" :key="item">{{ item }}</option>
                  </select>
                </label>
                <label class="library-field">
                  <span class="library-label">图片格式</span>
                  <select v-model="format" :data-filter-active="!!format">
                    <option value="">全部格式</option><option v-for="item in formats" :key="item">{{ item }}</option>
                  </select>
                </label>
              </section>
              <div v-if="!preview" class="library-meta">已收集 {{ collected }} 部 · 待收集 {{ albums.length - collected }} 部<br>共 {{ variantCount }} 个版本</div>
            </div>
            <div class="library-sidebar-rail">
              <button type="button" class="library-button library-sidebar-toggle" aria-controls="im-sidebar"
                :aria-label="collapsed ? '展开筛选栏' : '收起筛选栏'" :aria-expanded="!collapsed" :data-filter-active="!!filters.length"
                @click="display('collapsed', !collapsed)">
                <span class="library-sidebar-toggle-icon" aria-hidden="true">{{ narrow ? (collapsed ? '▾' : '▴') : (collapsed ? '‹' : '›') }}</span>
                <span class="library-sidebar-toggle-label">筛选</span>
                <span class="library-sidebar-filter-count" v-if="filters.length">{{ filters.length }}</span>
              </button>
            </div>
          </aside>
        </div>
      </section>
      <article v-if="inDetail" ref="detail" class="library-detail" :key="current.key">
        <div class="library-detail-toolbar">
          <button type="button" class="library-button" @click="back">{{ preview ? '← 返回盘点预览' : '← 返回作品库' }}</button>
        </div>
        <header class="library-detail-hero">
          <div>
            <h1 ref="heading" tabindex="-1">{{ detail.title || '未命名图集' }}</h1>
            <p class="library-meta">{{ ['图集', detail.code, detail.releaseDate].filter(Boolean).join(' · ') }}</p>
          </div>
          <div class="library-detail-actions">
            <button v-if="!preview && detail.variants.length" type="button" class="library-button is-primary"
              @click="read(0)" :disabled="busy || !revision">开始阅读</button>
            <button v-if="!preview" type="button" class="library-button" @click="edit(detail)" :disabled="busy || !revision">编辑图集</button>
            <button v-else-if="current.savedId" type="button" class="library-button" @click="openSaved(current.savedId)">查看已登记图集</button>
            <button v-else type="button" class="library-button is-primary" @click="edit(matches[0], current)" :disabled="busy || !revision || matches.length > 1">
              {{ matches.length ? '核对并补充' : '核对并登记' }}
            </button>
          </div>
        </header>
        <div class="library-detail-layout">
          <aside class="library-detail-sidebar" aria-label="封面与图集资料">
            <AlbumCover :record="detail" />
            <dl class="library-facts">
              <dt>图集番号</dt><dd>{{ detail.code || '待定' }}</dd>
              <dt>收集状态</dt><dd>{{ detail.variants.length ? '已收集' : '待收集' }}</dd>
              <dt>本地版本</dt><dd>{{ detail.variants.length }}</dd>
              <dt>下载来源</dt><dd>{{ detail.sources.length }}</dd>
            </dl>
            <div v-if="!preview" class="im-line">
              <button v-if="detail.variants.length" class="library-button library-cover-action" type="button" :disabled="busy || !revision"
                @click="askCover('auto')">{{ saving && !draft ? '正在选取…' : '自动选封面' }}</button>
              <button class="library-button library-cover-action" type="button" :disabled="busy || !revision"
                @click="edit(detail)">{{ detail.coverUrl ? '更换封面' : '添加封面' }}</button>
            </div>
          </aside>
          <div class="library-detail-content">
            <nav class="library-detail-tabs" ref="tablist" role="tablist" aria-label="图集详情分区" @keydown="changePanel">
              <button type="button" v-for="(label, key) in panels" :key="key" :id="'im-tab-' + key" class="library-button"
                role="tab" :aria-selected="panel === key" :tabindex="panel === key ? 0 : -1" aria-controls="im-detail-panel"
                @click="panel = key">{{ label }}</button>
            </nav>
            <section v-if="preview" class="im-review">
              <strong>{{ matchLabels[current.match] }}</strong>
              <span v-if="current.ledgerLine">　旧台账第 {{ current.ledgerLine }} 行</span>
              <p v-for="(warning, i) in current.warnings" :key="i">{{ warning }}</p>
              <details v-if="current.dimensions.length > 1">
                <summary>查看 {{ current.dimensions.length }} 种图片尺寸</summary>
                <div class="im-posts">
                  <p v-for="[size, count] in current.dimensions" :key="size">{{ size }}　{{ count }} 张</p>
                </div>
              </details>
              <p v-if="current.savedId">本次盘点已登记这条记录。后续修改请进入图集库。</p>
              <p v-else-if="matches.length > 1" class="im-error">路径或来源分别对应多个图集，请在图集库逐项核对。{{ matches.map(row => row.title).join('、') }}</p>
              <p v-else-if="matches.length === 1">路径或来源已登记在《{{ matches[0].title }}》，可保留原资料并补充空缺字段与版本。</p>
              <details v-else>
                <summary>已有这部图集？查找并补充到已有记录</summary>
                <input type="search" v-model="existingQuery" aria-label="查找库内图集" placeholder="输入图集名或番号">
                <p v-if="existingQuery.trim() && !suggestions.length">没有找到对应图集。</p>
                <div class="im-line">
                  <button type="button" v-for="row in suggestions" :key="row.id" :disabled="busy || !revision"
                    @click="edit(row, current)">补充到《{{ row.title }}》 {{ row.code }} {{ row.artist }}</button>
                </div>
              </details>
            </section>
            <section class="library-detail-panel" id="im-detail-panel" role="tabpanel" tabindex="0" :aria-labelledby="'im-tab-' + panel">
              <template v-if="panel === 'overview'">
                <h2 class="library-section-title">图集资料</h2>
                <dl class="library-facts">
                  <dt>原名</dt><dd>{{ detail.originalTitle || detail.title || '未填写' }}</dd>
                  <dt>作者 / 社团</dt><dd>{{ detail.artist || '未填写' }}</dd>
                  <dt>发行方</dt><dd>{{ detail.publisher || '未填写' }}</dd>
                  <dt>发行日期</dt><dd>{{ detail.releaseDate || '未填写' }}</dd>
                  <template v-if="detail.tags.length">
                    <dt>标签</dt>
                    <dd class="library-badges"><span v-for="(tag, i) in detail.tags" :key="i" class="library-badge">{{ tag }}</span></dd>
                  </template>
                  <template v-if="detail.variants.length">
                    <dt>资源</dt><dd>{{ detail.variants.map(row => [row.label, row.format, row.resolution].filter(Boolean).join(' · ') || row.path).join(' / ') }}</dd>
                  </template>
                  <template v-if="detail.sources.length">
                    <dt>来源</dt><dd>{{ detail.sources.map(sourceName).join(' / ') }}</dd>
                  </template>
                </dl>
                <p v-if="detail.notes" class="library-summary">{{ detail.notes }}</p>
              </template>
              <template v-else-if="panel === 'resources'">
                <h2 class="library-section-title">本地版本 · {{ detail.variants.length }}</h2>
                <p v-if="!detail.variants.length" class="library-empty">待收集，尚未登记本地文件。</p>
                <section v-for="(item, i) in detail.variants" :key="i" class="library-resource">
                  <div class="im-line">
                    <h3>{{ item.label || '版本 ' + (i + 1) }}</h3>
                    <button v-if="!preview" type="button" class="library-button" :disabled="busy || !revision" @click="read(i)">阅读此版本</button>
                  </div>
                  <div class="library-badges">
                    <span v-if="item.format" class="library-badge">{{ item.format }}</span>
                    <span v-if="item.resolution">{{ item.resolution }}</span>
                    <span v-if="item.imageCount !== null">{{ item.imageCount }} 张</span>
                    <span v-if="item.sizeBytes !== null" :title="item.sizeBytes + ' 字节'">{{ size(item.sizeBytes) }}</span>
                  </div>
                  <p class="library-path">{{ item.path }}</p>
                  <a class="library-source-link" v-if="safeLink(item.sourceUrl)" :href="safeLink(item.sourceUrl)" target="_blank" rel="noopener noreferrer">{{ item.sourceUrl }}</a>
                  <span v-else>{{ item.sourceUrl }}</span>
                  <details v-if="item.yandePostIds.length">
                    <summary>识别到 {{ item.yandePostIds.length }} 个 yande.re Post</summary>
                    <p class="im-posts">{{ item.yandePostIds.join(' · ') }}</p>
                  </details>
                  <p v-if="item.notes" class="library-summary">{{ item.notes }}</p>
                </section>
              </template>
              <template v-else>
                <h2 class="library-section-title">下载来源 · {{ detail.sources.length }}</h2>
                <p v-if="!detail.sources.length" class="library-empty">尚未登记来源。</p>
                <section v-for="(item, i) in detail.sources" class="library-resource library-source-card" :key="i">
                  <h3>{{ sourceName(item) }}</h3>
                  <a class="library-source-link" v-if="safeLink(item.url)" :href="safeLink(item.url)" target="_blank" rel="noopener noreferrer">{{ item.url }}</a>
                  <span v-else>{{ item.url }}</span>
                </section>
              </template>
            </section>
          </div>
        </div>
      </article>
      <AlbumReader v-if="reader" :record="reader.record" :start="reader.start" :request-pages="requestPages"
        :busy="busy" :notice="readerNotice" @exit="closeReading" @cover="askCover('page', $event)" />
      <dialog class="im-editor im-confirm" ref="confirmCover" aria-labelledby="im-confirm-title" @cancel.prevent="dismissCover">
        <template v-if="prompt">
          <header>
            <h2 id="im-confirm-title">{{ prompt.batch ? '补齐图集封面' : '替换当前封面？' }}</h2>
          </header>
          <p v-if="prompt.batch">将从当前筛选结果中为 {{ prompt.rows.length }} 部图集自动选取封面。已有封面和本地原图全部保留。</p>
          <p v-else>将{{ prompt.page ? '使用当前页' : '从本地版本自动选取图片' }}替换《{{ prompt.rows[0].title }}》的已有封面。原图保持不变。</p>
          <footer class="im-line">
            <button type="button" @click="dismissCover" autofocus>取消</button>
            <button type="button" class="library-button is-primary" @click="generate">{{ prompt.batch ? '开始补齐' : '替换封面' }}</button>
          </footer>
        </template>
      </dialog>
      <dialog ref="editor" class="im-editor" aria-labelledby="im-edit-title" @cancel.prevent="closeEditor">
        <form v-if="draft" @submit.prevent="save" @keydown.enter="preventImplicitSave">
          <header class="im-line">
            <h2 id="im-edit-title">{{ draft.id ? (review ? '补充已有图集' : '编辑图集') : '新增图集' }}</h2>
            <span class="im-label">{{ draft.variants.length ? '已收集' : '待收集' }}</span>
          </header>
          <div class="im-scroll">
          <fieldset :disabled="saving" class="im-fields">
            <template v-if="review">
              <p v-if="draft.id" class="im-review">从《{{ review.album.title }}》补充资料，原有内容优先。请核对下方合并结果。</p>
              <p v-for="(warning, i) in review.warnings" :key="i" class="im-review">{{ warning }}</p>
            </template>
            <div class="im-line im-cover-edit">
              <img v-if="coverChange ?? draft.coverUrl" :src="coverChange ?? draft.coverUrl" alt="图集封面预览"
                width="60" height="84" style="object-fit:contain;border-radius:var(--ui-radius)">
              <input hidden type="file" accept="image/jpeg,image/png" ref="coverInput" @change="chooseCover($event.target)">
              <button type="button" @click="$refs.coverInput.click()" :disabled="readingCover">{{ readingCover ? '读取中…' : '选择本地封面' }}</button>
              <button type="button" v-if="coverChange ?? draft.coverUrl" @click="coverChange = ''" :disabled="readingCover">移除封面</button>
              <button type="button" v-if="coverChange !== null" @click="coverChange = null" :disabled="readingCover">撤销封面修改</button>
              <span class="im-muted">JPEG / PNG · 保存时仅写入缩略图</span>
            </div>
            <div class="im-grid">
              <label class="im-wide">图集名 *<input v-model="draft.title" type="text" autofocus required maxlength="512"></label>
              <label>原名<input v-model="draft.originalTitle" type="text" maxlength="512"></label>
              <label>图集番号<input v-model="draft.code" type="text" maxlength="512" placeholder="保留原始编号"></label>
              <label>作者 / 社团<input v-model="draft.artist" type="text" maxlength="512"></label>
              <label>发行方<input v-model="draft.publisher" type="text" maxlength="512"></label>
              <label>发行日期<input v-model="draft.releaseDate" type="text" maxlength="512" placeholder="可只填年份"></label>
              <label>标签（每行一个）<textarea v-model="tagsText" rows="2"></textarea></label>
              <label class="im-wide">备注<textarea v-model="draft.notes" rows="2" maxlength="16384"></textarea></label>
            </div>
            <div class="im-line im-section">
              <h3>下载来源</h3>
              <button type="button" @click="addSource(true)">＋ yande.re</button>
              <button type="button" @click="addSource(false)">＋ 其他来源</button>
            </div>
            <div class="im-edit-row" v-for="(row, i) in draft.sources" :key="i">
              <div class="im-line">
                <strong>来源 {{ i + 1 }}</strong>
                <button type="button" @click="draft.sources.splice(i, 1)">移除来源</button>
              </div>
              <div class="im-grid">
                <label>平台<input type="text" v-model="row.platform" placeholder="可由链接识别"></label>
                <label>类型<select v-model="row.kind"><option value="other">通用 / 自动识别</option>
                  <option value="pool">yande.re 图集 Pool</option><option value="post">yande.re 单图 Post</option></select></label>
                <label>来源编号<input type="text" v-model="row.externalId" placeholder="平台上的编号"></label>
                <label>来源链接<input type="url" v-model="row.url" maxlength="4096" placeholder="https://"></label>
              </div>
              <p class="im-muted" v-if="row.kind !== 'other'">yande.re 编号和链接任选一项，保存时自动补全。</p>
            </div>
            <div class="im-line im-section">
              <h3>本地版本</h3>
              <button type="button" @click="addVariant">＋ 添加版本</button>
            </div>
            <p class="im-muted">不添加版本会列为待收集。移除版本只修改登记信息，磁盘文件不变。</p>
            <div class="im-edit-row" v-for="(row, i) in draft.variants" :key="i">
              <div class="im-line">
                <strong>版本 {{ i + 1 }}</strong>
                <button type="button" @click="draft.variants.splice(i, 1)">移除版本</button>
              </div>
              <div class="im-grid">
                <label class="im-wide">本地路径 *<input type="text" required v-model="row.path" maxlength="4096" placeholder="文件或目录绝对路径"></label>
                <label>版本名称<input type="text" v-model="row.label" placeholder="如扫描版、修订版"></label>
                <label>格式<input type="text" v-model="row.format" placeholder="PNG + JPG"></label>
                <label>分辨率<input type="text" v-model="row.resolution" placeholder="例如 2560 × 3840"></label>
                <label>图片数<input v-model.number="row.imageCount" type="number" min="0" step="1" max="9007199254740991"></label>
                <label>文件大小（字节）<input v-model.number="row.sizeBytes" type="number" min="0" step="1" max="9007199254740991"></label>
                <label>此版本来源链接<input type="url" v-model="row.sourceUrl" maxlength="4096" placeholder="https://"></label>
                <label class="im-wide">版本备注<textarea v-model="row.notes" rows="2" maxlength="16384"></textarea></label>
              </div>
              <details v-if="row.yandePostIds.length">
                <summary>保留 {{ row.yandePostIds.length }} 个 yande.re Post</summary>
                <p class="im-posts">{{ row.yandePostIds.join(' · ') }}</p>
              </details>
            </div>
          </fieldset>
          </div>
          <footer class="im-line">
            <span v-if="editError" class="im-error" role="alert">{{ editError }}</span>
            <button type="button" @click="closeEditor" :disabled="saving">取消</button>
            <button type="submit" class="ui-primary" :disabled="saving || readingCover">{{ saving ? '保存中…' : '保存图集' }}</button>
          </footer>
        </form>
      </dialog>
    </main>
  `,
};
