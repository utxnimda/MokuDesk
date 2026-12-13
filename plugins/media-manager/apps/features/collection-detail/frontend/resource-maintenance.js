// Paths and binding labels are workspace data. Only the static shell is HTML.
export function openDirectoryReview(fetchJson, selectedPath) {
  const dialog = document.createElement("dialog");
  dialog.className = "resource-review";
  dialog.setAttribute("aria-label", "目录核对");
  dialog.innerHTML = `
    <header>
      <h2>目录核对</h2>
      <button type="button" class="btn secondary sm" data-close>关闭</button>
    </header>
    <form>
      <label>历史标记<select name="history"><option value="">正在读取…</option></select></label>
      <span role="alert"></span>
      <label>实际目录
        <span class="resource-review-path">
          <input name="path" type="text" placeholder="输入完整路径，或从资源库目录树选取" required autofocus>
          <button type="submit" class="btn secondary sm">核对</button>
        </span>
      </label>
    </form>
    <div role="status"></div>
    <section hidden>
      <h3>关联收集</h3>
      <ul></ul>
    </section>
    <footer>
      <span>仅修改整理完成标记，保留文件和收集记录。</span>
      <button type="button" class="btn primary" data-toggle hidden></button>
    </footer>`;
  const form = dialog.querySelector("form");
  const { path, history } = form.elements;
  const status = dialog.querySelector('[role="status"]');
  const historyError = dialog.querySelector('[role="alert"]');
  const section = dialog.querySelector("section");
  const bindings = dialog.querySelector("ul");
  const close = dialog.querySelector("[data-close]");
  const toggle = dialog.querySelector("[data-toggle]");
  let snapshot = null;
  let revision = 0;
  let historyRevision = 0;
  let saving = false;

  async function request(body) {
    const { res, data } = await fetchJson("/api/collection-detail/resource-libraries/completion", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok || !data?.ok) throw new Error(data?.error || "读取目录标记失败，请重试。");
    return data;
  }

  async function loadHistory() {
    const current = ++historyRevision;
    history.disabled = true;
    historyError.textContent = "";
    try {
      const { items } = await request({});
      if (current !== historyRevision || !dialog.open) return;
      history.replaceChildren(new Option(items.length ? "选择曾标记的目录" : "暂无标记记录", ""));
      for (const item of items) {
        const name = item.path.split(/[\\/]/).pop();
        const label = (item.completion_marked ? "已完成 · " : "已解除 · ") + name + " — " + item.path;
        history.add(new Option(label, item.path));
      }
      history.disabled = !items.length;
      const match = items.find(item => item.path.toLowerCase() === path.value.toLowerCase());
      if (match) history.value = match.path;
    } catch (error) {
      if (current !== historyRevision || !dialog.open) return;
      history.replaceChildren(new Option("历史标记不可用", ""));
      historyError.textContent = error.message;
    }
  }

  function reset() {
    revision++;
    snapshot = null;
    section.hidden = toggle.hidden = true;
    status.textContent = "";
    status.classList.remove("is-error");
  }

  function show(data) {
    path.value = data.path;
    status.textContent = data.issue ? "暂无法核实完成状态 · " + data.issue :
      (data.completion_marked ? "已标记整理完成" : "未标记整理完成");
    const actual = document.createElement("strong");
    actual.textContent = data.path;
    status.prepend(actual);
    status.classList.toggle("is-error", Boolean(data.issue));
    bindings.replaceChildren();
    for (const row of data.bindings) {
      const li = document.createElement("li");
      const detail = document.createElement("span");
      li.textContent = [row.title, row.press_format, row.press_group].filter(Boolean).join(" · ");
      detail.textContent = row.press_path;
      li.append(detail);
      bindings.append(li);
    }
    section.querySelector("h3").textContent = data.bindings.length ? "关联收集" : "未找到关联收集";
    section.hidden = false;
    if (!data.issue && data.expected && (data.completion_marked ? data.can_unmark : data.can_mark)) {
      snapshot = data;
      toggle.textContent = data.completion_marked ? "解除完成标记" : "标记整理完成";
      toggle.hidden = false;
    }
  }

  async function review(change) {
    if (saving || !path.value.trim()) return;
    const body = { path: path.value.trim() };
    if (change) {
      if (!snapshot || path.value !== snapshot.path) return;
      body.completed = !snapshot.completion_marked;
      body.expected = snapshot.expected;
    }
    reset();
    const current = revision;
    status.textContent = change ? "正在保存标记…" : "正在核对目录…";
    if (change) {
      historyRevision++;
      saving = close.disabled = path.disabled = history.disabled = true;
    }
    try {
      const result = await request(body);
      if (current === revision && dialog.open) show(result);
    } catch (error) {
      if (current !== revision || !dialog.open) return;
      status.classList.add("is-error");
      status.textContent = error.message;
    } finally {
      if (change) {
        saving = close.disabled = path.disabled = false;
        if (dialog.open) loadHistory();
      }
    }
  }

  path.oninput = () => { reset(); history.value = ""; };
  history.onchange = () => {
    reset();
    path.value = history.value;
    if (path.value) review(false);
  };
  form.onsubmit = event => { event.preventDefault(); review(false); };
  toggle.onclick = () => review(true);
  close.onclick = () => dialog.close();
  dialog.oncancel = event => { if (saving) event.preventDefault(); };
  dialog.onclose = () => dialog.remove();
  document.body.append(dialog);
  dialog.showModal();
  path.value = selectedPath;
  loadHistory();
  if (selectedPath) review(false);
  return dialog;
}
