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
  check(["other", "pool", "post", "album", "gallery", "book"].includes(row.kind));
  return row;
}

function variant(input) {
  const row = fields(input, ["label", "path", "format", "resolution", "sourceUrl", "notes", "variantId", "contentId"]);
  for (const key of ["sizeBytes", "imageCount", "fileCount"]) {
    const value = input[key] ?? null;
    check(value === null || (Number.isSafeInteger(value) && value >= 0), "图片数和字节数只能是非负整数或留空。");
    row[key] = value;
  }
  row.yandePostIds = strings(input.yandePostIds);
  if (input.fileNames !== undefined) row.fileNames = strings(input.fileNames);
  check(Array.isArray(input.sources ?? []) && Array.isArray(input.replicas ?? []));
  row.sources = (input.sources ?? []).map(source);
  row.replicas = (input.replicas ?? []).map(item => fields(item, ["label", "path", "notes"]));
  return row;
}

function album(input) {
  const row = fields(input, ["id", "title", "originalTitle", "code", "artist", "publisher", "releaseDate", "notes",
    "directory", "yearLink", "circle", "event", "series", "issue", "isbn", "jan", "archiveState", "legacyCode",
    "credit", "openQuestion"]);
  row.coverUrl = typeof input.coverUrl === "string" && /^\/api\/catalog-library\/assets\/[0-9a-f]{64}\.(?:jpg|png)$/.test(input.coverUrl) ? input.coverUrl : "";
  row.tags = strings(input.tags);
  row.evidence = strings(input.evidence);
  check(Array.isArray(input.sources ?? []) && Array.isArray(input.variants ?? []));
  row.sources = (input.sources ?? []).map(source);
  row.variants = (input.variants ?? []).map(variant);
  return bindSources(row);
}

// Draft versions reference their album's source objects. Correcting a URL or
// platform then updates every reference without matching by editable labels.
function bindSources(row) {
  const index = new Map();
  function register(item) {
    for (const key of sourceKeys(item)) index.set(key, item);
  }
  function lookup(item) {
    for (const key of sourceKeys(item)) if (index.has(key)) return index.get(key);
  }
  row.sources.forEach(register);
  for (const version of row.variants) {
    version.sources = version.sources.map(item => {
      const found = lookup(item);
      if (found) return found;
      row.sources.push(item);
      register(item);
      return item;
    });
    if (version.sourceUrl) {
      const prior = lookup(source({ url: version.sourceUrl }));
      if (prior) {
        if (!version.sources.includes(prior)) version.sources.push(prior);
        version.sourceUrl = "";
      }
    }
  }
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
    record.directory = record.yearLink = record.legacyCode = record.archiveState = "";
    for (const version of record.variants) {
      version.variantId = version.contentId = "";
      version.fileCount = null;
      delete version.fileNames;
      version.replicas = [];
    }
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
  // A shared folder identifies no single album. Only its source may match.
  return [...row.variants.flatMap(item => item.fileNames ? [] : [pathKey(item.path), ...item.replicas.map(copy => pathKey(copy.path))]),
    ...row.sources.flatMap(sourceKeys)];
}

function sharedAlbum(row) {
  return !!row?.variants.some(item => item.fileNames);
}

function findSource(list, item) {
  const ids = sourceKeys(item);
  return list.find(prior => sourceKeys(prior).some(id => ids.includes(id)));
}

function samePath(version, other) {
  const key = pathKey(other.path);
  return pathKey(version.path) === key || version.replicas.some(copy => pathKey(copy.path) === key);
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
    const prior = findSource(result.sources, row);
    if (prior) fill(prior, row);
    else result.sources.push(source(row));
  }
  for (const row of incoming.variants) {
    const prior = result.variants.find(item => samePath(item, row));
    if (prior) {
      fill(prior, row);
      prior.yandePostIds = [...new Set([...prior.yandePostIds, ...row.yandePostIds])];
      for (const item of row.sources) if (!findSource(prior.sources, item)) prior.sources.push(source(item));
    } else result.variants.push(variant(row));
  }
  return bindSources(result);
}

function issueLabel(row) {
  return /^\d+$/.test(row.issue) ? "#" + row.issue : row.issue;
}

function searchable(row) {
  return [row.title, row.displayTitle, row.postRange, row.platforms,
    row.archiveState === "Loose" ? "Singles 散图" : "Album 图集",
    row.originalTitle, row.artist, row.code, row.publisher, row.releaseDate, row.notes, ...row.tags,
    ...row.tags.map(tag => describe(tag, "en")),
    row.credit, row.circle, row.event, row.series, issueLabel(row), row.isbn, row.jan, row.legacyCode,
    row.directory, row.yearLink, row.openQuestion, ...row.evidence,
    ...row.sources.flatMap(item => [item.platform, item.externalId, item.url]),
    ...row.variants.flatMap(item => [item.label, item.path, item.format, item.resolution, item.sourceUrl, item.notes,
      item.variantId, item.contentId, ...item.replicas.flatMap(copy => [copy.label, copy.path]), ...item.yandePostIds])
  ].join("\n").toLowerCase();
}

function formatsOf(item) {
  return item.format.split("+").map(value => value.trim().toUpperCase()).filter(Boolean);
}

const PAGE_SIZE = 24;
const SIZES = { small: "小", medium: "中", large: "大", auto: "自动" };
const PANELS = { overview: "图集资料", resources: "收集版本", sources: "收集来源" };
const STATUS = { collected: "已收集", pending: "待收集" };
const STATES = { Archived: "已归档", Unidentified: "待核实", Conflict: "有冲突", Incomplete: "不完整", External: "外部同步", Loose: "散图" };
const KINDS = { pool: "Pool", post: "Post", album: "图集", gallery: "画廊", book: "书目" };
const LANGUAGE_KEY = "nimda.catalog-library.album-language";
const ENGLISH = new Map(Object.entries({
  图集: "Album", 散图: "Singles", 画廊: "Gallery", 书目: "Book", 已归档: "Archived", 待核实: "Pending review",
  有冲突: "Conflict", 不完整: "Incomplete", 外部同步: "External", 已收集: "Collected", 待收集: "Missing",
  画集: "Art book", 同人画集: "Doujin art book", 同人志: "Doujinshi", 插画集: "Illustrations", 设定集: "Design book",
  原画集: "Original art", 设定与画集: "Design & art book", 展览图集: "Exhibition catalog", 壁纸: "Wallpaper",
  年历: "Annual calendar", 日历: "Calendar", 杂志: "Magazine", 期刊: "Periodical", 海报: "Poster", 合著: "Co-authored",
  大图: "Large", 小图: "Small", 常规尺寸: "Medium", 动图: "Animated", "GIF 动图": "Animated GIF",
  书目已核实: "Verified", 资料待核实: "Pending review", 本地散图: "Local singles", 混合格式: "Mixed formats",
  版本差异: "Edition differences", 设计素材: "Design assets", 年份待定: "Unknown year",
  "yande.re 原图": "yande.re original", 本地版: "Local copy", 本地主版: "Local master",
  "iTunes 本地版": "iTunes copy", 社团: "Circle", 作者: "Artist", 曾用名: "Former title",
  "iTunes 副本": "iTunes copy", "Pool 已核实": "Verified pool", "Pool 占位待核": "Unverified pool",
  "来源标注（待核）": "Source credit (unverified)", 展会图集: "Event catalog", 待修复: "Needs repair",
  待判定: "Unclassified", 原图截断: "Truncated original", 自定义: "Custom", 多版本: "Multiple versions",
  有重复副本: "Duplicate copies", 跨目录归属: "Multiple folders", 番号待补: "Missing ID",
  数字艺术企划: "Digital art project", 用途待核实: "Purpose unverified",
}));

// Translate generated metadata only. Do not change titles, names, free text or edit payloads.
function describe(value, language) {
  if (!value || language === "zh") return value;
  const [prefix, ...rest] = value.split(" · ");
  if (ENGLISH.has(prefix)) return [ENGLISH.get(prefix), ...rest].join(" · ");
  return value.replace(/^最大\s*(\d+\s*[×xX]\s*\d+)$/, "Max $1")
    .replace(/^本版本含 (\d+) 种尺寸。$/, "$1 image sizes");
}

function language() {
  return globalThis.NimdaCommon?.readPreference?.(LANGUAGE_KEY) === "zh" ? "zh" : "en";
}

function setLanguage(value) {
  return ["en", "zh"].includes(value) && globalThis.NimdaCommon.writePreference(LANGUAGE_KEY, value);
}

// The visible leaf can be shared. Keep the full Post range in the detail and tooltip.
function shortRange(range) {
  return range?.replace(/^(\d+)000-\d+999$/, "$1xxx");
}

function displayTitle(row) {
  return row.displayTitle || row.title;
}

function versionName(item, index) {
  return describe(item.label, this.language) || (this.language === "zh" ? "版本 " : "Version ") + (index + 1);
}

function yearOf(row) {
  return row.releaseDate.match(/^([0-9]{4})(?:[-./]?[0-9]{2}){0,2}$/)?.[1] || "年份待定";
}
const byName = new Intl.Collator("zh-Hans", { numeric: true, sensitivity: "base" });

// Large loose collections can have a separate source for every single image.
// Only render the current slice. The draft keeps the full, shared references.
const SourcePage = {
  props: { items: { required: true, type: Array }, limit: { type: Number, default: 24 } },
  data() { return { page: 1 }; },
  computed: {
    pages() { return Math.max(1, Math.ceil(this.items.length / this.limit)); },
    offset() { return (this.page - 1) * this.limit; },
  },
  watch: {
    "items.length"(after, before) {
      this.page = after > before ? this.pages : Math.min(this.page, this.pages);
    },
  },
  template: `
    <div v-if="pages > 1" class="im-line im-source-pages">
      <button type="button" :disabled="page === 1" @click="page--">上一组</button>
      <span>{{ offset + 1 }}–{{ Math.min(items.length, offset + limit) }} / {{ items.length }}</span>
      <button type="button" :disabled="page === pages" @click="page++">下一组</button>
    </div>
    <slot :items="items.slice(offset, offset + limit)" :offset="offset" />
  `,
};

const AlbumCover = {
  props: { record: { type: Object, required: true }, language: String },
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
      <img v-if="cover" :key="cover" :src="cover" :alt="(record.displayTitle || record.title) + ' 封面'" loading="lazy" @error="failed = record.coverUrl">
      <div v-else class="library-cover-placeholder im-paper" :data-tone="tone">
        <span class="im-paper-code">{{ record.code || (record.archiveState === 'Loose' ?
          (language === 'zh' ? '散图' : 'Singles') : (language === 'zh' ? '图集' : 'Album')) }}</span>
        <svg viewBox="0 0 96 62" aria-hidden="true">
          <circle cx="66" cy="19" r="12" fill="currentColor" opacity=".35" />
          <path d="M0 48 24 22 49 44 67 32 96 54V62H0Z" fill="currentColor" opacity=".15" />
          <path d="M0 48 24 22 49 44 67 32 96 54M0 56 26 33 54 57 71 45 96 61" fill="none" stroke="currentColor" stroke-width="1.5" />
        </svg>
        <strong>{{ record.displayTitle || record.title || '未命名图集' }}</strong>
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
  return {
    key, name: row.name, imageUrl: row.imageUrl, thumbnailUrl: row.thumbnailUrl, previewOnly: row.previewOnly === true,
    md5: typeof row.md5 === "string" && /^[a-f0-9]{32}$/i.test(row.md5) ? row.md5 : "",
    format: typeof row.format === "string" ? row.format : "",
    width: Number.isSafeInteger(row.width) && row.width > 0 ? row.width : 0,
    height: Number.isSafeInteger(row.height) && row.height > 0 ? row.height : 0,
    sameImageAs: typeof row.sameImageAs === "string" && /^[1-9]\d*$/.test(row.sameImageAs) ? row.sameImageAs : "",
  };
}

const AlbumReader = {
  props: ["record", "start", "requestPages", "busy", "notice", "language"],
  emits: ["exit", "cover"],
  data() {
    return {
      version: this.start, pages: [], at: 0, loading: false, ready: false, failed: false,
      problem: "", fit: "window", zoom: 100, width: 0, height: 0, strip: true, showInfo: false,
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
    versionName,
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
    <dialog class="im-reader" ref="dialog" aria-label="图集阅读器" @keydown.stop="keydown" @cancel.prevent="showInfo ? showInfo = false : $emit('exit')">
      <header class="im-reader-head">
        <button type="button" aria-label="返回详情" title="返回详情 (Esc)" @click="$emit('exit')">← 返回</button>
        <strong class="im-clamp" :title="record.displayTitle || record.title">{{ record.displayTitle || record.title }}{{ record.postRange ? ' · ' + record.postRange : '' }}</strong>
        <select v-if="record.variants.length > 1" aria-label="阅读版本" :value="version" :disabled="busy"
          @change="load(Number($event.target.value))">
          <option v-for="(item, i) in record.variants" :key="i" :value="i">{{ versionName(item, i) }}</option>
        </select>
        <button type="button" v-if="page" aria-label="当前页信息" :aria-expanded="showInfo"
          @click="showInfo = !showInfo">信息</button>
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
        <aside v-if="page && showInfo" class="im-page-info" aria-label="当前页资料">
          <strong>{{ page.name }}</strong>
          <p>{{ page.format }} <span v-if="page.width && page.height">{{ page.width }} × {{ page.height }}</span>
            <span v-else-if="ready">{{ page.previewOnly ? '预览' : '' }} {{ width }} × {{ height }}</span>
          </p>
          <p v-if="page.md5">MD5　<code>{{ page.md5 }}</code></p>
          <p v-if="page.sameImageAs">同图参照　Post #{{ page.sameImageAs }}</p>
        </aside>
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
  props: { dataMode: Boolean },
  emits: ["album-library-change"],
  components: { AlbumCover, AlbumReader, SourcePage },
  mounted() {
    if (this.dataMode) return;
    this._narrowQuery = globalThis.matchMedia?.("(max-width: 760px)");
    this._narrowQuery?.addEventListener("change", this.restoreDisplay);
  },
  beforeUnmount() {
    this.releaseTable();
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
      year: "", state: "", language: "en", evidenceText: "",
      sort: "name", mode: "cards", cardSize: "medium", sizes: SIZES, collapsed: false, narrow: false,
      panel: "overview", panels: PANELS,
      workDomains: [], fromWorks: false, postLimits: {},
    };
  },
  computed: {
    busy() { return this.loading || this.saving || this.importing; },
    // Inventory candidates have no persisted IDs. Preview them as cards without
    // changing the preferred view of the actual library.
    displayMode() { return this.preview && this.mode === "table" ? "cards" : this.mode; },
    tableScope() {
      if (this.dataMode || !this.active || this.displayMode !== "table" || this.inDetail || !this.revision) return null;
      return { kind: "albums", ids: this.filtered.map(row => row.key), rows: this._albumRows, sort: this.sort };
    },
    prefix() { return this.dataMode ? "im-data-" : "im-"; },
    missingCovers() { return this.filtered.map(row => row.album).filter(row => row.variants.length && !row.coverUrl); },
    library() { return this.albums.map(album => ({ key: album.id, album })); },
    rows() { return this.preview ? this.candidates : this.library; },
    collected() { return this.albums.filter(item => item.variants.length).length; },
    variantCount() { return this.albums.reduce((count, item) => count + item.variants.length, 0); },
    platforms() { return [...new Set(this.rows.flatMap(row => row.album.sources.map(item => item.platform)).filter(Boolean))].sort(); },
    formats() { return [...new Set(this.rows.flatMap(row => row.album.variants.flatMap(formatsOf)))].sort(); },
    years() { return [...new Set(this.rows.map(row => yearOf(row.album)))].sort((a, b) => byName.compare(b, a)); },
    tags() { return [...new Set(this.rows.flatMap(row => row.album.tags))].sort(byName.compare); },
    statuses() { return this.preview ? MATCHES : this.labels(STATUS); },
    states() { return this.labels(STATES); },
    filters() {
      return [["query", "搜索", this.query], ["status", this.preview ? "匹配" : "收集", this.statuses[this.status]],
        ["tag", "标签", this.describe(this.tag)], ["platform", "来源", this.platform], ["format", "格式", this.format],
        ["year", "发行年份", this.describe(this.year)], ["state", "归档", this.states[this.state]]]
        .filter(([, , value]) => value);
    },
    savedByKey() {
      const index = new Map();
      for (const row of this.albums) for (const key of keys(row)) index.set(key, row);
      return index;
    },
    sharedFolders() {
      return new Set(this.albums.flatMap(row => row.variants.filter(v => v.fileNames).map(v => pathKey(v.path))));
    },
    sharedDraft() { return sharedAlbum(this.draft); },
    filtered() {
      const query = this.query.trim().toLowerCase();
      const rows = this.rows.filter(({ album: row, match }) =>
        (!this.year || yearOf(row) === this.year) &&
        (!this.state || row.archiveState === this.state) &&
        (!this.platform || row.sources.some(item => item.platform === this.platform)) &&
        (!this.format || row.variants.some(item => formatsOf(item).includes(this.format) &&
          (!this.platform || (item.sources.length ? item.sources.some(s => s.platform === this.platform)
            : row.variants.length === 1)))) &&
        (!this.tag || row.tags.includes(this.tag)) &&
        (!this.status || (this.preview ? match === this.status : (this.status === "collected") === Boolean(row.variants.length))) &&
        (!query || searchable(row).includes(query)));
      if (this.sort === "inventory") return rows;
      const field = this.sort === "name" ? "title" : this.sort === "code" ? "code" : "releaseDate";
      return rows.sort(({ album: a }, { album: b }) => {
        if (Boolean(a[field]) !== Boolean(b[field])) return a[field] ? -1 : 1;
        const order = field === "title" ? byName.compare(displayTitle(a), displayTitle(b)) :
          byName.compare(a[field], b[field]) * (this.sort === "date_desc" ? -1 : 1);
        if (order || field !== "title") return order;
        const stamp = row => row.releaseDate ? row.releaseDate.replace(/[-./]/g, "").padEnd(8, "0") : "99999999";
        return stamp(a).localeCompare(stamp(b)) || byName.compare(a.issue, b.issue) || byName.compare(a.postRange || "", b.postRange || "");
      });
    },
    pages() { return Math.max(1, Math.ceil(this.filtered.length / PAGE_SIZE)); },
    pageNumbers() {
      const numbers = new Set([1, this.pages]);
      for (let n = Math.max(1, this.page - 2); n <= Math.min(this.pages, this.page + 2); n++) numbers.add(n);
      return [...numbers].sort((a, b) => a - b);
    },
    visible() { return this.filtered.slice((this.page - 1) * PAGE_SIZE, this.page * PAGE_SIZE); },
    current() {
      if (this.dataMode) {
        const album = this.albums.find(item => item.id === this.selected);
        return album && { key: album.id, album };
      }
      return this.visible.find(item => item.key === this.selected) || this.visible[0];
    },
    detail() { return this.current?.album; },
    siteRecords() {
      if (!this.detail || this.preview) return [];
      const records = this.detail.sources.filter(item => item.platform === "yande.re" &&
        ["pool", "post"].includes(item.kind) && this.siteId(item.externalId));
      if (!records.length) {
        const first = this.detail.variants.find(version => version.yandePostIds.some(this.siteId));
        if (first) records.push({ kind: "post", externalId: first.yandePostIds.find(this.siteId) });
      }
      return records;
    },
    inDetail() { return !!this.selected && this.current?.key === this.selected; },
    matches() {
      if (!this.preview || !this.detail) return [];
      return [...new Set(keys(this.detail).map(key => this.savedByKey.get(key)).filter(Boolean))];
    },
    sharedReview() {
      return this.preview && !!this.detail && (this.matches.some(sharedAlbum) ||
        this.detail.variants.some(v => this.sharedFolders.has(pathKey(v.path))));
    },
    suggestions() {
      const text = this.existingQuery.trim().toLowerCase();
      return text ? this.albums.filter(row => !sharedAlbum(row) && searchable(row).includes(text)).slice(0, 12) : [];
    },
  },
  watch: {
    tableScope: {
      flush: "post",
      handler(scope) {
        if (!scope) return this.releaseTable();
        this._context.collectionTable.show(this.$refs.sheet, scope);
        this._tableAttached = true;
      },
    },
  },
  methods: {
    releaseTable() {
      if (!this._tableAttached) return;
      this._tableAttached = false;
      this._context.collectionTable.hide(this.$refs.sheet);
    },
    applyLibraryChange({ albums, albumRows, revision }) {
      this._albumRows = albumRows;
      this.albums = albums;
      this.revision = revision;
      if (!this.dataMode) this.page = Math.min(this.page, this.pages);
    },
    feature() {
      return {
        language, setLanguage, describe, shortRange,
        activate: ctx => {
          this.language = ctx.albumLanguage?.() || language();
          this.active = true;
          this._context = ctx;
          this._backToWorks = ctx.backToWorks;
          if (this.dataMode && this.draft) {
            return this.$nextTick().then(() => {
              if (this.active && this.draft && !this.$refs.editor.open) this.$refs.editor.showModal();
            });
          }
          this._requestedId = ctx.openAlbumId || "";
          if (this.dataMode) {
            this.panel = ctx.openAlbumVersions ? "resources" : "overview";
            return this.reload();
          }
          this.workDomains = ctx.workDomains || [];
          this.fromWorks = !!this._requestedId;
          if (this.fromWorks) this.showPreview(false);
          this.restoreDisplay();
          return this.reload();
        },
        refreshAfterConfig: ctx => { this.closeReading(); this._context = ctx; this.reload(); },
        deactivate: () => {
          this.releaseTable();
          this.closeReading();
          if (this.dataMode && this.draft) this.$refs.editor.close();
          this.active = false;
        },
        dispose: () => { this.releaseTable(); this.closeReading(); this.active = false; this._context = this._backToWorks = this._returnFocus = null; },
      };
    },
    safeLink,
    siteId(value) {
      return /^[0-9]+$/.test(value) && Number(value) > 0 && Number(value) <= 2147483647;
    },
    openSite(record) {
      this._context.openSiteRecord(record.kind, Number(record.externalId));
    },
    selectWorkDomain(value) {
      return this._context.selectWorkDomain(value);
    },
    restoreDisplay() {
      const read = key => globalThis.NimdaCommon?.readPreference?.("nimda.catalog-library." + key);
      const mode = read("view");
      this.mode = mode === "table" && this._context?.collectionTable ? "table" : mode === "list" ? "list" : "cards";
      const size = read("card-size");
      this.cardSize = Object.hasOwn(SIZES, size) ? size : "medium";
      this.restoreSidebar(read);
    },
    restoreSidebar(read) {
      this.narrow = !!this._narrowQuery?.matches;
      const value = read(this.sidebarKey());
      this.collapsed = value == null ? this.narrow : value === "true";
    },
    sidebarKey() {
      return this.narrow ? "sidebar-collapsed.narrow" : "sidebar-collapsed";
    },
    display(field, value) {
      const key = field === "mode" ? "view" : field === "cardSize" ? "card-size" :
        this.sidebarKey();
      this[field] = value;
      globalThis.NimdaCommon?.writePreference?.("nimda.catalog-library." + key, String(value));
    },
    displayTitle,
    versionName,
    imageCount(n) { return this.language === "zh" ? n + " 张" : n + (n === 1 ? " image" : " images"); },
    describe(value) { return describe(value, this.language); },
    labels(items) { return Object.fromEntries(Object.entries(items).map(([key, value]) => [key, this.describe(value)])); },
    cardInfo(row) {
      if (row.archiveState === "Loose") return [this.describe("散图"), row.platforms, shortRange(row.postRange)].filter(Boolean);
      const year = yearOf(row);
      const date = /^(\d{4})[-./]?(0[1-9]|1[012])(?:[-./]?(\d{2}))?$/.exec(row.releaseDate);
      const period = date && (row.issue || !date[3] || date[3] === "00") ? date[1] + "-" + date[2] :
        year === "年份待定" ? "" : year;
      const issue = issueLabel(row);
      const author = issue && period ? "" : row.credit || row.artist || row.circle;
      return [author, [period, issue].filter(Boolean).join(" "), this.describe("图集")].filter(Boolean);
    },
    async openDetail(key, trigger) {
      this.selected = key;
      if (!this.dataMode) this.panel = "overview";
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
      if ((this.dataMode || this.fromWorks) && this._backToWorks) {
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
      if (!this.dataMode) {
        if (this.preview || !this.filtered.some(row => row.key === id)) this.showPreview(false);
        this.page = 1 + Math.floor(this.filtered.findIndex(row => row.key === id) / PAGE_SIZE);
      }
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
      return [item.platform, this.describe(KINDS[item.kind]), item.externalId].filter(Boolean).join(" · ") || item.url || "来源链接";
    },
    sourceSummary(items) {
      if (items.length <= 2) return items.map(this.sourceName).join(" / ");
      const platforms = [...new Set(items.map(s => s.platform).filter(Boolean))].slice(0, 2);
      return [...platforms, items.length + (this.language === "zh" ? " 个来源" : " sources")].join(" · ");
    },
    sourceVersions(record, item) {
      return record.variants.flatMap((v, i) => v.sources.includes(item) ? [this.versionName(v, i)] : []);
    },
    setSource(version, item, selected) {
      const index = version.sources.indexOf(item);
      if (selected && index < 0) version.sources.push(item);
      if (!selected && index >= 0) version.sources.splice(index, 1);
    },
    removeSource(item) {
      const index = this.draft.sources.indexOf(item);
      if (index >= 0 && !this.sourceVersions(this.draft, item).length) this.draft.sources.splice(index, 1);
    },
    versionInfo(item) {
      return [this.describe(item.label), item.label?.endsWith(" · " + item.format) ? "" : item.format,
        this.describe(item.resolution), item.imageCount !== null ? this.imageCount(item.imageCount) : ""]
        .filter(Boolean).join(" · ") || "未标注版本";
    },
    reset() {
      this.searchDraft = this.query = this.platform = this.format = this.status = this.tag = this.year = this.state = "";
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
            if (this.dataMode && result.changed) {
              this.$emit("album-library-change", { albums: this.albums, albumRows: this._albumRows, revision: this.revision });
            }
            if (result.changed) changed++;
          } catch (error) {
            if (!batch) throw error;
            this.coverFailures.push("《" + displayTitle(row) + "》 " + error.message);
            // Never retry a stale revision or advance on an uncertain write.
            if (error.httpStatus !== 400 || /刷新|变更|版本冲突/.test(error.message)) throw error;
          }
          if (batch) this.batch.done++;
        }
        if (batch) {
          const state = this.batch.done < this.batch.total ? "已停止" : "处理完成";
          this.message = state + " · 已补齐 " + changed + " 部，失败 " + this.coverFailures.length + " 部";
        } else {
          this.message = changed ? "已更新《" + displayTitle(rows[0]) + "》的封面" : "封面未改变";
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
      // Reuse the sheet projection. album() only accepts stored fields when editing or saving.
      const summaries = new Map((data.album_rows || []).map(row => [row.album_id, row]));
      const albums = data.albums.map(input => {
        const row = album(input);
        const summary = summaries.get(row.id);
        if (summary) {
          row.displayTitle = summary.name;
          row.postRange = summary.album_post_range;
          row.platforms = summary.album_source_label;
        }
        return row;
      });
      return { revision: data.revision, albums, albumRows: data.album_rows };
    },
    async reload() {
      if (this.busy || this.draft || !this.active) return;
      if (this.dataMode) this.selected = "";
      this.loading = true;
      this.error = this.message = "";
      try {
        check(!this.dataMode || this._requestedId, "缺少图集编号，请返回表格重新选择。");
        const result = await this.request("list", {});
        if (!this._context) return;
        this.applyLibraryChange(result);
        if (this.active && this._requestedId) {
          const id = this._requestedId;
          if (this.albums.some(item => item.id === id)) {
            if (!this.dataMode) this._requestedId = "";
            this.openSaved(id);
          } else this.error = this.dataMode ? "未找到这部图集，请返回表格刷新本地列表。" : "未找到这部图集，请返回作品库刷新本地列表。";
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
      if (review && (this.sharedReview || sharedAlbum(target))) {
        this.error = "共享散图目录按文件清单登记，请在图集库中核对相应记录。";
        return;
      }
      this.review = review;
      this.draft = review && target ? merge(target, review.album) : album(target || review?.album || {});
      if (target?.displayTitle && target.archiveState === "Loose") this.draft.title = target.displayTitle;
      this.tagsText = this.draft.tags.join("\n");
      this.evidenceText = this.draft.evidence.join("\n");
      this.coverChange = null;
      this.readingCover = false;
      this.editError = "";
      await this.$nextTick();
      if (this.active && this.draft) this.$refs.editor.showModal();
    },
    addSource(yande) {
      const item = source(yande ? { platform: "yande.re", kind: "pool" } : {});
      this.draft.sources.push(item);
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
          evidence: this.evidenceText.split(/\r?\n/).map(value => value.trim()).filter(Boolean),
          variants: this.draft.variants.map(item => ({
            ...item,
            imageCount: item.imageCount === "" ? null : item.imageCount,
            sizeBytes: item.sizeBytes === "" ? null : item.sizeBytes,
          })),
        });
        check(row.title.trim(), "请填写图集名。");
        // A metadata-only edit must not replace the original thousand-range title with a shared directory.
        const existing = this.albums.find(item => item.id === row.id);
        if (existing?.archiveState === "Loose" && row.title === existing.displayTitle) row.title = existing.title;
        check(row.variants.every(item => item.path.trim()), "请填写每个版本的文件或目录绝对路径。");
        const previous = new Set(this.albums.map(item => item.id));
        for (const version of row.variants) {
          if (!version.sourceUrl) version.sourceUrl = version.sources.find(item => item.url)?.url || "";
        }
        const payload = { revision: this.revision, album: row };
        if (this.coverChange !== null) payload.coverDataUrl = this.coverChange;
        const result = await this.request("save", payload);
        if (!this._context) return;
        const index = result.albums.findIndex(item => row.id ? row.id === item.id : !previous.has(item.id));
        check(index >= 0, "保存结果中缺少该图集，请刷新核对。");
        const saved = result.albums[index];
        this.applyLibraryChange(result);
        if (this.review) this.review.savedId = saved.id;
        else this.openSaved(saved.id);
        this.message = "已保存《" + displayTitle(saved) + "》";
        this.saving = false;
        this.closeEditor();
        try {
          if (this.dataMode) this.$emit("album-library-change", result);
          await this._context.onAlbumsChanged?.(result.albumRows);
        } catch (error) {
          this.error = "图集已保存，表格刷新失败，请刷新本地列表。" + error.message;
        }
      } catch (error) {
        this.editError = error.message;
      } finally { this.saving = false; }
    },
  },
  template: `
    <section :id="dataMode ? 'album-collection-view' : 'image-manager-view'" class="catalog-library-view im-view"
      :class="{ 'im-data': dataMode }" :hidden="!active"
      @keydown.esc="!reader && !prompt && !draft && (inDetail || dataMode) && back()">
      <input v-if="!dataMode" type="file" ref="file" hidden accept=".json,application/json" @change="loadFile($event.target)">
      <div v-if="dataMode && !inDetail" class="library-detail-toolbar">
        <button type="button" class="library-button" @click="back">← 返回表格</button>
        <span v-if="loading" class="library-meta" role="status">正在读取图集…</span>
        <button v-else-if="error" type="button" class="library-button" @click="reload">重新读取</button>
      </div>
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
      <section v-if="!dataMode" v-show="!inDetail" class="library-browse" :data-view-mode="displayMode">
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
          <button type="button" class="library-button" aria-pressed="true" @click="showPreview(false)">{{ language === 'zh' ? '图集' : 'Albums' }} {{ albums.length }}</button>
        </nav>
        <div v-if="preview || candidates.length" class="library-actions im-preview">
          <button type="button" :aria-pressed="!preview" @click="showPreview(false)">{{ language === 'zh' ? '图集库' : 'Albums' }} · {{ albums.length }}</button>
          <button type="button" :aria-pressed="preview" @click="showPreview(true)">盘点预览 · {{ candidates.length }}</button>
          <span v-if="preview" class="library-meta">{{ root }}　逐条核对后保存，原文件保持不动。</span>
        </div>
        <form class="library-filters" role="search" @submit.prevent="search">
          <div class="library-search-control">
            <label class="library-field">
              <span class="library-label">搜索图集</span>
              <input type="search" ref="search" placeholder="图集名、作者、社团、编号、路径或版本指纹…" v-model="searchDraft">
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
              <span class="library-total">{{ filtered.length }} {{ preview ? '项候选' : language === 'zh' ? '部图集' : filtered.length === 1 ? 'album' : 'albums' }}</span>
              <label class="library-field">
                <span class="library-label">排序</span>
                <select v-model="sort" @change="choosePage(1)">
                  <option v-if="preview" value="inventory">盘点顺序</option>
                  <option value="name">名称</option><option value="code">图集番号</option>
                  <option value="date_desc">日期从新到旧</option><option value="date_asc">日期从旧到新</option>
                </select>
              </label>
              <div class="library-view-modes" role="group" aria-label="展示方式">
                <button type="button" class="library-button" :aria-pressed="displayMode === 'cards'" @click="display('mode', 'cards')">卡片</button>
                <button type="button" class="library-button" :aria-pressed="displayMode === 'list'" @click="display('mode', 'list')">列表</button>
                <button v-if="!preview" type="button" class="library-button" :aria-pressed="displayMode === 'table'" @click="display('mode', 'table')">表格</button>
              </div>
              <div v-if="displayMode === 'cards'" class="library-card-sizes" role="group" aria-label="卡片大小">
                <button v-for="(label, key) in sizes" :key="key" type="button" class="library-button"
                  :aria-label="key === 'auto' ? '自动适配卡片大小' : label + '号卡片'"
                  :aria-pressed="cardSize === key" @click="display('cardSize', key)">{{ label }}</button>
              </div>
            </div>
            <div ref="sheet" class="library-table-host" :hidden="!tableScope" :aria-busy="loading" :inert="loading"></div>
            <div v-if="!tableScope" ref="results" class="library-results" :aria-busy="loading">
              <div v-if="!visible.length || !revision && !preview" class="library-empty">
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
              <div v-else class="library-grid" :class="{ 'is-list': displayMode === 'list' }" :data-card-size="cardSize">
                <article v-for="row in visible" :key="row.key" class="library-card">
                  <button type="button" class="library-card-cover-link" data-ui-custom :aria-label="'查看' + (displayTitle(row.album) || '未命名图集') + ' ' + (row.album.postRange || '')"
                    @click="openDetail(row.key, $event.currentTarget)">
                    <AlbumCover :language="language" :record="row.album" />
                  </button>
                  <div class="library-card-info">
                    <h3><button type="button" class="library-card-link" :title="[displayTitle(row.album), row.album.platforms, row.album.postRange].filter(Boolean).join(' · ')"
                      @click="openDetail(row.key, $event.currentTarget)">{{ displayTitle(row.album) || '未命名图集' }}</button></h3>
                    <div class="library-meta library-card-facts">
                      <template v-for="(fact, i) in cardInfo(row.album)" :key="i">
                        <span v-if="i" class="library-card-dot" aria-hidden="true">·</span>
                        <span class="library-card-fact" :class="{ 'im-card-author': !i && (row.album.credit || row.album.artist || row.album.circle),
                            'im-card-issue': row.album.issue && fact !== describe('图集'), 'im-card-site': row.album.platforms === fact }"
                          :title="row.album.postRange && fact.endsWith('xxx') ? row.album.postRange : fact">{{ fact }}</span>
                      </template>
                    </div>
                    <div v-if="preview" class="library-meta">{{ row.savedId ? '已登记' : matchLabels[row.match] }}</div>
                    <p class="library-card-summary">{{ row.album.notes || row.album.originalTitle || row.album.variants[0]?.path }}</p>
                    <div class="library-badges">
                      <span v-for="(tag, i) in row.album.tags.slice(0, 6)" :key="i" class="library-badge">{{ describe(tag) }}</span>
                    </div>
                  </div>
                </article>
              </div>
            </div>
            <nav v-if="!tableScope && filtered.length" class="library-pagination" aria-label="图集分页">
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
            <div class="library-sidebar-content" :id="prefix + 'sidebar'" :hidden="collapsed" @change="choosePage(1)">
              <header class="library-sidebar-header">
                <h2 class="library-section-title">筛选图集</h2>
                <button type="button" class="library-button library-text-button" :disabled="!filters.length && !searchDraft" @click="reset">清除筛选</button>
              </header>
              <section class="library-sidebar-section">
                <h3 class="library-section-title">图集资料</h3>
                <label class="library-field">
                  <span class="library-label">发行年份</span>
                  <select v-model="year" :data-filter-active="!!year">
                    <option value="">全部年份</option><option v-for="item in years" :key="item" :value="item">{{ describe(item) }}</option>
                  </select>
                </label>
                <label v-if="!preview" class="library-field">
                  <span class="library-label">归档状态</span>
                  <select v-model="state" :data-filter-active="!!state">
                    <option value="">全部归档状态</option><option v-for="(label, key) in states" :key="key" :value="key">{{ label }}</option>
                  </select>
                </label>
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
                    <option value="">全部标签</option><option v-for="item in tags" :key="item" :value="item">{{ describe(item) }}</option>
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
              <button type="button" class="library-button library-sidebar-toggle" :aria-controls="prefix + 'sidebar'"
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
          <button type="button" class="library-button" @click="back">{{ preview ? '← 返回盘点预览' : dataMode || displayMode === 'table' && !fromWorks ? '← 返回表格' : '← 返回作品库' }}</button>
        </div>
        <header class="library-detail-hero">
          <div>
            <h1 ref="heading" tabindex="-1">{{ displayTitle(detail) || '未命名图集' }}</h1>
            <p class="library-meta">{{ [describe(detail.archiveState === 'Loose' ? '散图' : '图集'), detail.platforms, detail.postRange, detail.code, detail.releaseDate, detail.issue && (language === 'zh' ? '期号 ' : '#') + detail.issue].filter(Boolean).join(' · ') }}</p>
          </div>
          <div class="library-detail-actions">
            <button v-if="siteRecords.length" class="library-button" type="button" :disabled="busy"
              @click="openSite(siteRecords[0])">站点收集</button>
            <button v-if="!preview && detail.variants.length" type="button" class="library-button is-primary"
              @click="read(0)" :disabled="busy || !revision">开始阅读</button>
            <button v-if="!preview" type="button" class="library-button" @click="edit(detail)" :disabled="busy || !revision">编辑图集</button>
            <button v-else-if="current.savedId" type="button" class="library-button" @click="openSaved(current.savedId)">查看已登记图集</button>
            <button v-else type="button" class="library-button is-primary" @click="edit(matches[0], current)" :disabled="busy || !revision || sharedReview || matches.length > 1">
              {{ matches.length ? '核对并补充' : '核对并登记' }}
            </button>
          </div>
        </header>
        <div class="library-detail-layout">
          <aside class="library-detail-sidebar" aria-label="封面与图集资料">
            <AlbumCover :language="language" :record="detail" />
            <dl class="library-facts">
              <dt>图集番号</dt><dd>{{ detail.code || '待定' }}</dd>
              <dt>收集状态</dt><dd>{{ describe(detail.variants.length ? '已收集' : '待收集') }}</dd>
              <dt v-if="detail.archiveState">归档状态</dt><dd v-if="detail.archiveState">{{ states[detail.archiveState] }}</dd>
              <dt>收集版本</dt><dd>{{ detail.variants.length }}</dd>
              <dt>收集来源</dt><dd>{{ detail.sources.length }}</dd>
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
              <button type="button" v-for="(label, key) in panels" :key="key" :id="prefix + 'tab-' + key" class="library-button"
                role="tab" :aria-selected="panel === key" :tabindex="panel === key ? 0 : -1" :aria-controls="prefix + 'detail-panel'"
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
              <p v-else-if="sharedReview">此目录或来源涉及共享散图，请在图集库按文件清单核对，不能整目录合并。</p>
              <p v-else-if="matches.length > 1" class="im-error">路径或来源分别对应多个图集，请在图集库逐项核对。{{ matches.map(displayTitle).join('、') }}</p>
              <p v-else-if="matches.length === 1">路径或来源已登记在《{{ displayTitle(matches[0]) }}》，可保留原资料并补充空缺字段与版本。</p>
              <details v-else>
                <summary>已有这部图集？查找并补充到已有记录</summary>
                <input type="search" v-model="existingQuery" aria-label="查找库内图集" placeholder="输入图集名或番号">
                <p v-if="existingQuery.trim() && !suggestions.length">没有找到对应图集。</p>
                <div class="im-line">
                  <button type="button" v-for="row in suggestions" :key="row.id" :disabled="busy || !revision"
                    @click="edit(row, current)">补充到《{{ displayTitle(row) }}》 {{ row.code }} {{ row.artist }}</button>
                </div>
              </details>
            </section>
            <section class="library-detail-panel" :id="prefix + 'detail-panel'" role="tabpanel" tabindex="0" :aria-labelledby="prefix + 'tab-' + panel">
              <template v-if="panel === 'overview'">
                <h2 class="library-section-title">图集资料</h2>
                <dl class="library-facts">
                  <dt>原名</dt><dd>{{ detail.originalTitle || displayTitle(detail) || '未填写' }}</dd>
                  <dt>作者</dt><dd>{{ detail.artist || detail.credit || '未填写' }}</dd>
                  <template v-if="detail.credit && detail.credit !== detail.artist"><dt>正式署名</dt><dd>{{ detail.credit }}</dd></template>
                  <template v-if="detail.circle"><dt>社团</dt><dd>{{ detail.circle }}</dd></template>
                  <dt>发行方</dt><dd>{{ detail.publisher || '未填写' }}</dd>
                  <dt>发行日期</dt><dd>{{ detail.releaseDate || '未填写' }}</dd>
                  <template v-if="detail.event"><dt>展会</dt><dd>{{ detail.event }}</dd></template>
                  <template v-if="detail.series || detail.issue"><dt>系列 / 期号</dt><dd>{{ [detail.series, detail.issue].filter(Boolean).join(' · ') }}</dd></template>
                  <template v-if="detail.isbn"><dt>ISBN</dt><dd>{{ detail.isbn }}</dd></template>
                  <template v-if="detail.jan"><dt>JAN</dt><dd>{{ detail.jan }}</dd></template>
                  <template v-if="detail.directory"><dt>图集目录</dt><dd class="library-path">{{ detail.directory }}</dd></template>
                  <template v-if="detail.yearLink"><dt>年份索引</dt><dd class="library-path">{{ detail.yearLink }}</dd></template>
                  <template v-if="detail.openQuestion"><dt>待核实</dt><dd>{{ detail.openQuestion }}</dd></template>
                  <template v-if="detail.evidence.length">
                    <dt>核实参考</dt>
                    <dd><div v-for="(url, i) in detail.evidence" :key="i">
                      <a v-if="safeLink(url)" :href="safeLink(url)" class="library-source-link" target="_blank" rel="noopener noreferrer">{{ url }}</a>
                      <span v-else>{{ url }}</span>
                    </div></dd>
                  </template>
                  <template v-if="detail.tags.length">
                    <dt>标签</dt>
                    <dd class="library-badges"><span v-for="(tag, i) in detail.tags" :key="i" class="library-badge">{{ describe(tag) }}</span></dd>
                  </template>
                  <template v-if="detail.variants.length">
                    <dt>收集版本</dt><dd>{{ detail.variants.map(versionInfo).join(' / ') }}</dd>
                  </template>
                  <template v-if="detail.sources.length">
                    <dt>来源</dt><dd>{{ sourceSummary(detail.sources) }}</dd>
                  </template>
                </dl>
                <p v-if="detail.notes" class="library-summary">{{ detail.notes }}</p>
              </template>
              <template v-else-if="panel === 'resources'">
                <h2 class="library-section-title">收集版本 · {{ detail.variants.length }}</h2>
                <p v-if="!detail.variants.length" class="library-empty">待收集，尚未登记本地文件。</p>
                <section v-for="(item, i) in detail.variants" :key="i" class="library-resource">
                  <div class="im-line">
                    <h3>{{ versionName(item, i) }}</h3>
                    <button v-if="!preview" type="button" class="library-button" :disabled="busy || !revision" @click="read(i)">阅读此版本</button>
                  </div>
                  <div class="library-badges">
                    <span v-if="item.format" class="library-badge">{{ item.format }}</span>
                    <span v-if="item.resolution">{{ describe(item.resolution) }}</span>
                    <span v-if="item.imageCount !== null">{{ imageCount(item.imageCount) }}</span>
                    <span v-if="item.sizeBytes !== null" :title="item.sizeBytes + ' 字节'">{{ size(item.sizeBytes) }}</span>
                  </div>
                  <p class="library-path">{{ item.path }}</p>
                  <div v-for="copy in item.replicas" :key="copy.path">
                    <p class="library-path">{{ describe(copy.label) || '其它位置' }}　{{ copy.path }}</p>
                    <p v-if="copy.notes" class="library-meta">{{ copy.notes }}</p>
                  </div>
                  <div class="im-version-sources">
                    <span class="library-meta">版本来源</span>
                    <span v-if="!item.sources.length && !item.sourceUrl">待核实</span>
                    <SourcePage :items="item.sources" v-slot="{ items }">
                    <template v-for="(source, n) in items" :key="n">
                      <a v-if="safeLink(source.url)" :href="safeLink(source.url)" class="library-source-link"
                        target="_blank" rel="noopener noreferrer">{{ sourceName(source) }}</a>
                      <span v-else>{{ sourceName(source) }}</span>
                    </template>
                    </SourcePage>
                  </div>
                  <a class="library-source-link" v-if="safeLink(item.sourceUrl)" :href="safeLink(item.sourceUrl)" target="_blank" rel="noopener noreferrer">{{ item.sourceUrl }}</a>
                  <span v-else-if="item.sourceUrl">{{ item.sourceUrl }}</span>
                  <details v-if="item.contentId">
                    <summary>版本指纹<span v-if="item.fileCount !== null"> · {{ item.fileCount }} 张</span></summary>
                    <code class="library-path">{{ item.contentId }}</code>
                  </details>
                  <details v-if="item.yandePostIds.length" @toggle="postLimits[i] = $event.target.open ? 100 : 0">
                    <summary>识别到 {{ item.yandePostIds.length }} 个 yande.re Post</summary>
                    <p class="im-posts" v-if="preview">{{ item.yandePostIds.join(' · ') }}</p>
                    <p class="im-posts" v-else-if="postLimits[i]">
                      <button v-for="post in item.yandePostIds.slice(0,postLimits[i])" :key="post" type="button" data-ui-custom
                        class="im-site-post" :disabled="busy || !siteId(post)" :title="'查看 Post #' + post + ' 收集情况'"
                        @click="openSite({kind:'post',externalId:post})">{{ post }}</button>
                      <button type="button" v-if="postLimits[i] < item.yandePostIds.length" @click="postLimits[i] += 100">显示更多</button>
                    </p>
                  </details>
                  <p v-if="item.notes" class="library-summary">{{ describe(item.notes) }}</p>
                </section>
              </template>
              <template v-else>
                <h2 class="library-section-title">收集来源 · {{ detail.sources.length }}</h2>
                <p v-if="!detail.sources.length" class="library-empty">尚未登记来源。</p>
                <SourcePage :items="detail.sources" v-slot="{ items }">
                <section v-for="(item, i) in items" class="library-resource library-source-card" :key="i">
                  <h3>{{ sourceName(item) }}</h3>
                  <p class="library-meta">{{ sourceVersions(detail, item).join(' / ') || '仅关联图集，未指定版本' }}</p>
                  <button v-if="siteRecords.includes(item)" type="button" :disabled="busy"
                    @click="openSite(item)">查看站点收集</button>
                  <a class="library-source-link" v-if="safeLink(item.url)" :href="safeLink(item.url)" target="_blank" rel="noopener noreferrer">{{ item.url }}</a>
                  <span v-else>{{ item.url }}</span>
                </section>
                </SourcePage>
              </template>
            </section>
          </div>
        </div>
      </article>
      <AlbumReader v-if="reader" :language="language" :record="reader.record" :start="reader.start" :request-pages="requestPages"
        :busy="busy" :notice="readerNotice" @exit="closeReading" @cover="askCover('page', $event)" />
      <dialog class="im-editor im-confirm" ref="confirmCover" :aria-labelledby="prefix + 'confirm-title'" @cancel.prevent="dismissCover">
        <template v-if="prompt">
          <header>
            <h2 :id="prefix + 'confirm-title'">{{ prompt.batch ? '补齐图集封面' : '替换当前封面？' }}</h2>
          </header>
          <p v-if="prompt.batch">将从当前筛选结果中为 {{ prompt.rows.length }} 部图集自动选取封面。已有封面和本地原图全部保留。</p>
          <p v-else>将{{ prompt.page ? '使用当前页' : '从本地版本自动选取图片' }}替换《{{ displayTitle(prompt.rows[0]) }}》的已有封面。原图保持不变。</p>
          <footer class="im-line">
            <button type="button" @click="dismissCover" autofocus>取消</button>
            <button type="button" class="library-button is-primary" @click="generate">{{ prompt.batch ? '开始补齐' : '替换封面' }}</button>
          </footer>
        </template>
      </dialog>
      <dialog ref="editor" class="im-editor" :aria-labelledby="prefix + 'edit-title'" @cancel.prevent="closeEditor">
        <form v-if="draft" @submit.prevent="save" @keydown.enter="preventImplicitSave">
          <header class="im-line">
            <h2 :id="prefix + 'edit-title'">{{ draft.id ? (review ? '补充已有图集' : '编辑图集') : '新增图集' }}</h2>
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
              <label class="im-wide">图集名 *<input v-model="draft.title" type="text" autofocus required maxlength="512" placeholder="只填图集名，作者、社团和期号分别填写"></label>
              <label>原名 / 来源标题<input v-model="draft.originalTitle" type="text" maxlength="512"></label>
              <label>图集番号<input v-model="draft.code" type="text" maxlength="512" placeholder="出版或发行编号，Pool ID 在来源填写"></label>
              <label>作者<input v-model="draft.artist" type="text" maxlength="512"></label>
              <label>正式署名<input v-model="draft.credit" type="text" maxlength="512"></label>
              <label>社团<input v-model="draft.circle" type="text" maxlength="512"></label>
              <label>发行方<input v-model="draft.publisher" type="text" maxlength="512"></label>
              <label>发行日期<input v-model="draft.releaseDate" type="text" maxlength="512" placeholder="可只填年份"></label>
              <label>展会<input v-model="draft.event" type="text" maxlength="512"></label>
              <label>系列<input v-model="draft.series" type="text" maxlength="512"></label>
              <label>期号<input v-model="draft.issue" type="text" maxlength="512"></label>
              <label class="im-wide">图集根目录<input v-model="draft.directory" :readonly="sharedDraft" type="text" maxlength="4096" placeholder="图集快捷方式的目标。留空时从 Albums 下的版本路径识别，不移动文件"></label>
              <label>ISBN<input v-model="draft.isbn" type="text" maxlength="512"></label>
              <label>JAN<input v-model="draft.jan" type="text" maxlength="512"></label>
              <label>归档状态<select v-model="draft.archiveState" :disabled="sharedDraft">
                <option value="">待归类</option>
                <option v-for="(label, key) in states" :key="key" :value="key">{{ label }}</option>
              </select></label>
              <label>待核实问题<textarea v-model="draft.openQuestion" rows="2"></textarea></label>
              <label class="im-wide">核实参考链接（每行一个）<textarea v-model="evidenceText" rows="2"></textarea></label>
              <label class="im-wide">标签（每行一个）
                <textarea v-model="tagsText" rows="3" placeholder="自定义 · 收藏精选&#10;分类 · 设定集&#10;商店 · BOOTH"></textarea>
                <small class="im-muted">在「索引目录」中按标签生成快捷方式。可填「自定义 · 收藏精选」「分类 · 设定集」「商店 · BOOTH」，也支持作者、画师、社团、系列、展会和刊物。</small>
              </label>
              <label class="im-wide">备注<textarea v-model="draft.notes" rows="2" maxlength="16384"></textarea></label>
            </div>
            <div class="im-line im-section">
              <h3>收集来源</h3>
              <button type="button" @click="addSource(true)">＋ yande.re</button>
              <button type="button" @click="addSource(false)">＋ 其他来源</button>
            </div>
            <p class="im-muted">每个来源只需登记一次，可在下方关联到一个或多个收集版本。</p>
            <SourcePage :items="draft.sources" :limit="4" v-slot="{ items, offset }">
            <div class="im-edit-row" v-for="(row, i) in items" :key="i + offset">
              <div class="im-line">
                <strong>来源 {{ i + offset + 1 }}</strong>
                <span class="im-muted" v-if="sourceVersions(draft, row).length">移除前请取消对应的版本勾选</span>
                <button type="button" @click="removeSource(row)" :disabled="!!sourceVersions(draft, row).length">移除来源</button>
              </div>
              <div class="im-grid">
                <label>平台<input type="text" v-model="row.platform" placeholder="可由链接识别"></label>
                <label>类型<select v-model="row.kind"><option value="other">通用 / 自动识别</option>
                  <option value="pool">Pool</option><option value="post">Post</option>
                  <option value="album">图集</option><option value="gallery">画廊</option><option value="book">书目</option></select></label>
                <label>来源编号<input type="text" v-model="row.externalId" placeholder="平台上的编号"></label>
                <label>来源链接<input type="url" v-model="row.url" maxlength="4096" placeholder="https://"></label>
              </div>
              <p class="im-muted" v-if="row.platform === 'yande.re'">yande.re 编号和链接任选一项，保存时自动补全。</p>
            </div>
            </SourcePage>
            <div class="im-line im-section">
              <h3>收集版本</h3>
              <button v-if="!sharedDraft" type="button" @click="addVariant">＋ 添加版本</button>
            </div>
            <p v-if="sharedDraft" class="im-muted">此散图册与其他记录共用目录，按已登记的文件清单读取。编辑资料时保留目录和文件清单。</p>
            <p v-else class="im-muted">不添加版本会列为待收集。移除版本只修改登记信息，磁盘文件不变。</p>
            <div class="im-edit-row" v-for="(row, i) in draft.variants" :key="i">
              <div class="im-line">
                <strong>版本 {{ i + 1 }}</strong>
                <button v-if="!sharedDraft" type="button" @click="draft.variants.splice(i, 1)">移除版本</button>
              </div>
              <div class="im-grid">
                <label class="im-wide">本地路径 *<input type="text" required v-model="row.path" :readonly="sharedDraft" maxlength="4096" placeholder="文件或目录绝对路径"></label>
                <label>版本名称<input type="text" v-model="row.label" placeholder="如扫描版、修订版"></label>
                <label>格式<input type="text" v-model="row.format" placeholder="PNG + JPG"></label>
                <label>分辨率<input type="text" v-model="row.resolution" placeholder="例如 2560 × 3840"></label>
                <label>图片数<input v-model.number="row.imageCount" :readonly="sharedDraft" type="number" min="0" step="1" max="9007199254740991"></label>
                <label>文件大小（字节）<input v-model.number="row.sizeBytes" :readonly="sharedDraft" type="number" min="0" step="1" max="9007199254740991"></label>
                <label v-if="row.sourceUrl" class="im-wide">旧版来源链接<input type="url" v-model="row.sourceUrl" maxlength="4096" placeholder="https://"></label>
                <label class="im-wide">版本备注<textarea v-model="row.notes" rows="2" maxlength="16384"></textarea></label>
              </div>
              <fieldset v-if="draft.sources.length" class="im-select-sources">
                <legend>版本 {{ i + 1 }} 的来源 · 已选 {{ row.sources.length }} 项</legend>
                <SourcePage :items="draft.sources" v-slot="{ items, offset }">
                <label v-for="(option, n) in items" :key="n + offset">
                  <input type="checkbox" :checked="row.sources.includes(option)" @change="setSource(row, option, $event.target.checked)">
                  <span>{{ n + offset + 1 }}　{{ sourceName(option) }}</span>
                </label>
                </SourcePage>
              </fieldset>
              <p v-for="copy in row.replicas" :key="copy.path" class="im-muted">{{ copy.label || '其它位置' }}　{{ copy.path }}</p>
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
    </section>
  `,
};
