/* 推敲 Studio — a thin client over the Tuiqiao HTTP API.
 *
 * Everything the server sends is rendered with textContent (never innerHTML),
 * long runs stream as server-sent events read from fetch() (EventSource cannot
 * POST), and no state leaves the tab except the optional access token, kept in
 * sessionStorage.
 */
"use strict";

// ── tiny DOM helpers ────────────────────────────────────────────────
function h(tag, props, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k === "on") for (const [ev, fn] of Object.entries(v)) node.addEventListener(ev, fn);
    else if (k === "dataset") Object.assign(node.dataset, v);
    else node.setAttribute(k, v === true ? "" : String(v));
  }
  append(node, children);
  return node;
}
function append(node, children) {
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}
const $ = (sel, root = document) => root.querySelector(sel);
const clear = (node) => { while (node.firstChild) node.firstChild.remove(); return node; };
const pct = (x) => (x === null || x === undefined ? "—" : `${Math.round(x * 100)}`);

// ── API ─────────────────────────────────────────────────────────────
const TOKEN_KEY = "tuiqiao.token";
const api = {
  token: sessionStorage.getItem(TOKEN_KEY) || "",
  headers(extra) {
    const out = { "Content-Type": "application/json", ...(extra || {}) };
    if (this.token) out.Authorization = `Bearer ${this.token}`;
    return out;
  },
  async request(method, path, body) {
    const resp = await fetch(path, { method, headers: this.headers(), body: body ? JSON.stringify(body) : undefined });
    const data = await resp.json().catch(() => ({ error: { code: "BAD_RESPONSE", message: `HTTP ${resp.status}` } }));
    if (resp.status === 401) askToken();
    if (!resp.ok) throw apiError(data, resp.status);
    return data;
  },
  get(path) { return this.request("GET", path); },
  post(path, body) { return this.request("POST", path, body); },
  /** POST and read server-sent events; resolves with the `done` payload. */
  async stream(path, body, onEvent, signal) {
    const resp = await fetch(path, {
      method: "POST", body: JSON.stringify(body), signal,
      headers: this.headers({ Accept: "text/event-stream" }),
    });
    if (!resp.ok) {
      const data = await resp.json().catch(() => ({}));
      if (resp.status === 401) askToken();
      throw apiError(data, resp.status);
    }
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let cut;
      while ((cut = buffer.indexOf("\n\n")) >= 0) {
        const block = buffer.slice(0, cut);
        buffer = buffer.slice(cut + 2);
        let type = "message";
        const data = [];
        for (const line of block.split("\n")) {
          if (line.startsWith("event:")) type = line.slice(6).trim();
          else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
        }
        if (!data.length) continue;                    // keep-alive comment
        const payload = JSON.parse(data.join("\n"));
        if (type === "done") return payload;
        if (type === "failed") throw apiError(payload, payload.status || 500);
        onEvent(type, payload);
      }
    }
    throw new Error("连接在完成前中断");
  },
};
function apiError(data, status) {
  const err = (data && data.error) || {};
  const e = new Error(err.message || `HTTP ${status}`);
  e.code = err.code || String(status);
  e.status = status;
  return e;
}
function errorCard(err) {
  const hints = {
    BUSY: "服务器正忙（同时运行的创作已达上限），请稍后再试。",
    BUDGET_EXCEEDED: "已达本次花费上限。",
    LLM_UNAVAILABLE: "模型暂不可用，可稍后再试或改用离线引擎。",
    UNAUTHORIZED: "需要访问令牌。",
  };
  return h("div", { class: "card error-card", role: "alert" },
    h("strong", { text: `出错了 [${err.code || "ERROR"}]` }), " ", err.message || String(err),
    hints[err.code] ? h("p", { class: "muted", text: hints[err.code] }) : null);
}

// ── theme, token, tabs ──────────────────────────────────────────────
const THEME_KEY = "tuiqiao.theme";
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  $("#theme-toggle").textContent = theme === "dark" ? "昼读" : "夜读";
}
function initTheme() {
  const saved = localStorage.getItem(THEME_KEY);
  const dark = saved ? saved === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  applyTheme(dark ? "dark" : "light");
  $("#theme-toggle").addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    localStorage.setItem(THEME_KEY, next);
    applyTheme(next);
  });
}
function askToken() {
  const dialog = $("#token-dialog");
  if (dialog.open) return;
  $("#token-input").value = api.token;
  dialog.showModal();
}
function initToken() {
  $("#token-button").addEventListener("click", askToken);
  $("#token-dialog").addEventListener("close", () => {
    if ($("#token-dialog").returnValue !== "save") return;
    api.token = $("#token-input").value.trim();
    if (api.token) sessionStorage.setItem(TOKEN_KEY, api.token);
    else sessionStorage.removeItem(TOKEN_KEY);
    boot();
  });
}
function initTabs() {
  const tabs = [...document.querySelectorAll('[role="tab"]')];
  const select = (tab) => {
    for (const t of tabs) {
      const on = t === tab;
      t.setAttribute("aria-selected", String(on));
      t.tabIndex = on ? 0 : -1;
      $(`#${t.getAttribute("aria-controls")}`).classList.toggle("hidden", !on);
    }
    tab.focus();
  };
  for (const tab of tabs) {
    tab.addEventListener("click", () => select(tab));
    tab.addEventListener("keydown", (e) => {
      const i = tabs.indexOf(tab);
      if (e.key === "ArrowRight") select(tabs[(i + 1) % tabs.length]);
      if (e.key === "ArrowLeft") select(tabs[(i - 1 + tabs.length) % tabs.length]);
    });
  }
  return select;
}

// ── catalogues ──────────────────────────────────────────────────────
const state = { moods: [], forms: {}, chatHistory: [], busy: false, selectTab: null };
const FAMILY_LABELS = { jinti: "近体诗", gufeng: "古体诗", ci: "词牌", duilian: "对联", modern: "现代诗" };

function fillFormSelect(select, catalogue) {
  const keep = select.firstElementChild;
  clear(select).append(keep);
  for (const fam of ["jinti", "gufeng", "ci", "duilian", "modern"]) {
    const names = catalogue[fam] || [];
    if (!names.length) continue;
    const group = h("optgroup", { label: FAMILY_LABELS[fam] || fam });
    for (const n of names) group.append(h("option", { value: n, text: n }));
    select.append(group);
  }
}
function fillMoodSelect(select) {
  const keep = select.firstElementChild;
  clear(select).append(keep);
  for (const m of state.moods) select.append(h("option", { value: m.id, text: `${m.name} · ${m.en}` }));
}

async function boot() {
  const status = $("#status");
  try {
    const health = await fetch("/api/health").then((r) => r.json());
    const claude = health.backend === "claude";
    status.className = `status ${claude ? "claude" : "local"}`;
    const llm = health.llm || {};
    const roles = llm.roles && !Array.isArray(llm.roles) ? llm.roles : {};
    const model = (roles.poet || roles.agent || Object.values(roles)[0] || {}).model || llm.model || "";
    status.textContent = claude ? `Claude · ${model}` : "离线引擎（未连接模型）";
    status.title = `语料 ${health.corpus.poems} 首 · v${health.version}`;
    $("#token-button").classList.toggle("hidden", !health.auth);
    if (health.auth && !api.token) { askToken(); return; }
    const [moods, forms] = await Promise.all([api.get("/api/moods"), api.get("/api/forms")]);
    state.moods = moods.moods || [];
    state.forms = forms.catalogue || {};
    fillFormSelect($("#c-form"), state.forms);
    fillFormSelect($("#v-form"), state.forms);
    fillMoodSelect($("#c-mood"));
    fillMoodSelect($("#v-mood"));
    renderMoodGrid();
  } catch (err) {
    status.className = "status down";
    status.textContent = err.code === "401" || err.status === 401 ? "需要令牌" : "无法连接服务器";
  }
}

// ── shared renderers ────────────────────────────────────────────────
const SCORE_LABELS = { overall: "综合", structure: "结构", prosody: "格律", rhyme: "用韵",
                       originality: "原创", mood: "意境", constraints: "约束" };
const SEVERITY = { error: "错误", warning: "提醒", info: "说明" };

function scoreBars(scores) {
  const box = h("div", { class: "scores" });
  for (const key of Object.keys(SCORE_LABELS)) {
    const v = scores ? scores[key] : null;
    if (v === null || v === undefined) continue;
    const fill = h("i");
    fill.style.width = `${Math.max(2, Math.min(100, v * 100))}%`;       // CSSOM: allowed by the CSP
    box.append(h("div", { class: `score ${v >= 0.85 ? "" : v >= 0.6 ? "mid" : "low"}` },
      h("span", { text: SCORE_LABELS[key] }), h("span", { class: "bar" }, fill),
      h("span", { class: "val", text: pct(v) })));
  }
  return box;
}

function toneGrid(grid) {
  if (!Array.isArray(grid) || !grid.length) return null;
  const box = h("div", { class: "tone-grid", role: "table", "aria-label": "逐字平仄" });
  grid.forEach((row, i) => {
    const line = h("div", { class: "tone-row", role: "row" }, h("span", { class: "no", text: i + 1 }));
    for (const cell of row) {
      const cls = ["cell", cell.status || "", cell.rhyme ? "rhyme" : ""].join(" ");
      const tip = cell.required ? `应${cell.required}${cell.strict ? "（关键位）" : "（可不论）"}` : "";
      line.append(h("span", { class: cls, role: "cell", title: tip },
        h("span", { class: "ch", text: cell.char }), h("span", { class: "mk", text: cell.mark || " " })));
    }
    box.append(line);
  });
  return box;
}

function issueList(issues, max = 40) {
  if (!Array.isArray(issues) || !issues.length) return null;
  const order = { error: 0, warning: 1, info: 2 };
  const sorted = [...issues].sort((a, b) => (order[a.severity] ?? 3) - (order[b.severity] ?? 3));
  return h("ul", { class: "issues" }, sorted.slice(0, max).map((it) =>
    h("li", { class: `issue ${it.severity}`, title: it.where || it.code || "" },
      h("span", { class: "sev", text: SEVERITY[it.severity] || it.severity }),
      it.message,
      it.suggestions && it.suggestions.length
        ? h("div", { class: "sugg" }, h("span", { class: "muted", text: "可换：" }),
            it.suggestions.slice(0, 8).map((s) => h("span", { class: "chip", text: s })))
        : null)));
}

function reportCard(report, title = "校验") {
  const counts = report.counts || {};
  const passed = report.passed ?? report.ok;
  const card = h("section", { class: "card" },
    h("div", { class: "card-head" },
      h("h3", { text: title }),
      h("span", { class: `verdict ${passed ? "pass" : "fail"}`, text: passed ? "合格" : `${counts.error || 0} 处错误` })),
    h("p", { text: report.summary || "" }),
    scoreBars(report.scores),
    toneGrid(report.grid),
    report.grid ? h("div", { class: "legend" },
      h("span", { text: "○ 平　● 仄（韵书）" }), h("span", { text: "◌ 平　◍ 仄（两读，按语料用例）" }),
      h("span", { text: "◐ 两读未定　？ 无考" }),
      h("span", { text: "红框：错误　黄框：提醒　虚框：拗救　下划线：韵脚" })) : null,
    issueList(report.issues));
  if (report.known_poem) {
    card.append(h("p", { class: "muted", text: `出处：${(report.known_poem.sources || [])
      .map((s) => `${s.dynasty}·${s.author}《${s.title}》`).join("；")}——按引文处理，不计抄袭。` }));
  }
  return card;
}

function poemCard(poem, opts = {}) {
  const body = poem.body || (poem.text || "").replace(/^《[^》]*》\n/, "");
  const inner = h("div", { class: "inner" },
    poem.title ? h("div", { class: "title", text: poem.title }) : null,
    h("div", { class: "byline", text: [poem.form, poem.variant, poem.mood, poem.rhyme].filter(Boolean).join(" · ") }),
    h("div", { class: "body", text: body }));
  const view = h("div", { class: "poem" }, inner);
  const vertical = h("button", { class: "ghost", type: "button", text: "竖排" , "aria-pressed": "false" });
  vertical.addEventListener("click", () => {
    const on = view.classList.toggle("vertical");
    vertical.textContent = on ? "横排" : "竖排";
    vertical.setAttribute("aria-pressed", String(on));
  });
  const copy = h("button", { class: "ghost", type: "button", text: "复制" });
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(`${poem.text || body}\n\n${opts.declaration || ""}`.trim());
      copy.textContent = "已复制";
    } catch { copy.textContent = "无法复制"; }
    setTimeout(() => { copy.textContent = "复制"; }, 1600);
  });
  return h("section", { class: "card poem-card" },
    h("div", { class: "card-head" }, h("h3", { text: opts.heading || "定稿" }), h("div", { class: "poem-tools" }, vertical, copy)),
    view,
    poem.note ? h("p", { class: "muted", text: poem.note }) : null,
    opts.declaration ? h("div", { class: "declaration", text: opts.declaration }) : null);
}

// ── compose ─────────────────────────────────────────────────────────
const STAGES = [["brief", "解题"], ["research", "检索"], ["conceive", "立意"], ["draft", "起草·校验·修订"],
                ["critic", "评审"], ["polish", "润色"]];
const EXAMPLES = [
  "七绝，秋夜怀友，冲淡",
  "填一阕浣溪沙，写春日庭院，纤秾，要用『秋千』",
  "七律，登楼远眺，写大江落日，雄浑",
  "五绝，雪夜访友，清奇，藏头「雪夜」",
  "念奴娇，写长江，豪放",
  "写一首现代诗，城市夜晚，含蓄",
];

function composeRequest() {
  const val = (id) => $(id).value.trim();
  const list = (id) => val(id).split(/[，,、\s]+/).filter(Boolean);
  const body = {};
  if (val("#c-prompt")) body.prompt = val("#c-prompt");
  for (const [id, key] of [["#c-form", "form"], ["#c-mood", "mood"], ["#c-rhyme", "rhyme"], ["#c-qishi", "qishi"],
                           ["#c-acrostic", "acrostic"], ["#c-style", "style_of"]]) {
    if (val(id)) body[key] = val(id);
  }
  if (list("#c-include").length) body.include = list("#c-include");
  if (list("#c-avoid").length) body.avoid = list("#c-avoid");
  if (val("#c-candidates")) body.candidates = Number(val("#c-candidates"));
  if (val("#c-seed")) body.seed = Number(val("#c-seed"));
  return body;
}

class ComposeView {
  constructor(stage) {
    this.stage = stage;
    this.steps = {};
    this.concepts = {};
    this.chosen = null;
  }
  start() {
    clear(this.stage);
    const timeline = h("div", { class: "timeline" });
    STAGES.forEach(([key, label], i) => {
      if (i) timeline.append(h("span", { class: "step-sep", text: "—" }));
      this.steps[key] = h("span", { class: "step", text: label });
      timeline.append(this.steps[key]);
    });
    this.live = h("div", { class: "live" });
    this.notes = h("ul", { class: "notes" });
    this.progress = h("section", { class: "card" },
      h("div", { class: "card-head" }, h("h3", { text: "推敲过程" }), this.runId = h("span", { class: "muted" })),
      timeline, this.live, this.notes);
    this.briefBox = h("div", { class: "kv" });
    this.conceptGrid = h("div", { class: "concepts" });
    this.stage.append(this.progress);
  }
  on(type, ev) {
    switch (type) {
      case "run":
        this.runId.textContent = `run ${ev.id} · ${ev.backend === "local" ? "离线引擎" : ev.backend}`;
        if (ev.backend === "local" && this.steps.polish) {
          this.steps.polish.previousElementSibling.remove();          // its separator
          this.steps.polish.remove();
          delete this.steps.polish;
        }
        break;
      case "stage": {
        const step = this.steps[ev.stage];
        if (step) step.className = `step ${ev.status === "done" ? "done" : "active"}`;
        break;
      }
      case "brief": this.showBrief(ev.brief); break;
      case "plan": this.showPlan(ev); break;
      case "conceptions": this.showConceptions(ev.conceptions); break;
      case "version": this.showVersion(ev.candidate, ev.version); break;
      case "warning": this.notes.append(h("li", { text: ev.message })); break;
      case "critique": this.showCritique(ev.reviews || []); break;
      case "selected": this.select(ev.candidate); break;
      case "llm":
        if (ev.kind === "start") this.live.textContent = `${ev.label || ev.role}……`;
        else if (ev.kind === "text" && ev.text) {
          this.live.textContent = (this.live.textContent + ev.text).slice(-600);
        }
        break;
      default: break;
    }
  }
  showBrief(b) {
    clear(this.briefBox);
    const labels = { theme: "题", form: "体", mood: "境", rhyme: "韵", qishi: "起式", acrostic: "藏头", style_of: "仿",
                     scene: "景", occasion: "事", persona: "人" };
    for (const [k, label] of Object.entries(labels)) {
      if (b[k]) this.briefBox.append(h("span", { class: "chip" }, `${label} `, h("b", { text: b[k] })));
    }
    if ((b.include || []).length) this.briefBox.append(h("span", { class: "chip" }, "须用 ", h("b", { text: b.include.join("、") })));
    if ((b.avoid || []).length) this.briefBox.append(h("span", { class: "chip" }, "忌用 ", h("b", { text: b.avoid.join("、") })));
    this.progress.append(h("div", { class: "kv-wrap" }, this.briefBox));
  }
  showPlan(ev) {
    const plan = ev.plan || {};
    const form = plan.form ? plan.form.name || plan.form.id : "";
    const mood = plan.mood ? plan.mood.label || "" : "";
    const rhyme = typeof plan.rhyme === "string" ? plan.rhyme : "";
    const evidence = ev.evidence || [];
    const excerpt = (e) => (Array.isArray(e.excerpt) ? e.excerpt.join("，") : e.excerpt || "");
    this.stage.append(h("section", { class: "card" },
      h("div", { class: "card-head" }, h("h3", { text: "检索所得" }),
        h("span", { class: "muted", text: [form, plan.qishi, mood, rhyme && `韵：${rhyme}`].filter(Boolean).join(" · ") })),
      evidence.length
        ? h("ul", { class: "cites" }, evidence.slice(0, 6).map((e) =>
            h("li", {}, h("span", { text: e.citation || `${e.author}《${e.title}》` }), " ",
              h("span", { class: "muted", text: excerpt(e) }))))
        : h("p", { class: "muted", text: "无可用范例" }),
      (ev.palette || []).length
        ? h("div", { class: "palette" }, h("span", { class: "muted", text: "意象色板：" }),
            ev.palette.slice(0, 18).map((w) => h("span", { class: "chip", text: w })))
        : null));
  }
  showConceptions(list) {
    this.stage.append(h("section", { class: "card" },
      h("div", { class: "card-head" }, h("h3", { text: "立意与草稿" }), h("span", { class: "muted", text: `${list.length} 个候选` })),
      this.conceptGrid));
    for (const c of list) {
      const box = h("article", { class: "concept" },
        h("span", { class: "tag", text: c.id }),
        h("h4", { text: c.title || "" }),
        h("p", { class: "angle", text: c.angle || "" }),
        h("div", { class: "meta", text: [(c.images || []).slice(0, 5).join(" "), c.rhyme && `韵：${c.rhyme}`, c.qishi]
          .filter(Boolean).join(" · ") }));
      box.draft = h("div", { class: "draft" });
      box.status = h("div", { class: "meta" });
      box.append(box.draft, box.status);
      this.concepts[c.id] = box;
      this.conceptGrid.append(box);
    }
  }
  showVersion(id, v) {
    const box = this.concepts[id];
    if (!box) return;
    if (v.accepted !== false) box.draft.textContent = (v.lines || []).join("\n");
    const stageName = v.stage === "draft" ? "初稿" : v.stage === "polish" ? "润色" : v.stage.replace("revise#", "修订 ");
    box.status.textContent = `${stageName}${v.accepted === false ? "（未采纳）" : ""} · ${v.summary || ""}`;
  }
  showCritique(reviews) {
    if (!reviews.length) return;
    const rows = reviews.map((r) => h("tr", { dataset: { id: r.id } },
      h("td", { text: r.id }), h("td", { class: "num", text: (r.mean ?? 0).toFixed(1) }),
      h("td", { text: r.gejie || "" }), h("td", { text: r.best_line || "" }), h("td", { text: r.comment || "" })));
    this.reviewTable = h("table", { class: "reviews" },
      h("thead", {}, h("tr", {}, ["候选", "均分", "隔/不隔", "佳句", "评语"].map((t) => h("th", { text: t })))),
      h("tbody", {}, rows));
    this.stage.append(h("section", { class: "card" }, h("h3", { text: "评审（依《人间词话》设问）" }), this.reviewTable));
  }
  select(id) {
    this.chosen = id;
    for (const [cid, box] of Object.entries(this.concepts)) box.classList.toggle("chosen", cid === id);
    if (this.reviewTable) for (const tr of this.reviewTable.querySelectorAll("tbody tr")) tr.classList.toggle("chosen", tr.dataset.id === id);
  }
  finish(result) {
    for (const step of Object.values(this.steps)) if (step.classList.contains("active")) step.className = "step done";
    this.live.textContent = "";
    const poem = result.poem || {};
    const final = poemCard(poem, { declaration: result.declaration });
    this.stage.insertBefore(final, this.progress.nextSibling);
    this.stage.insertBefore(reportCard(result.report || {}, "逐字校验"), final.nextSibling);
    this.stage.append(provenanceCard(result.provenance || {}));
    final.scrollIntoView({ behavior: "smooth", block: "start" });
  }
}

function provenanceCard(p) {
  const usage = (p.usage && p.usage.total) || {};
  const facts = [
    ["引擎", `${p.backend || ""}${p.llm && p.llm.model ? ` · ${p.llm.model}` : ""}`],
    ["模型调用", `${usage.calls ?? 0} 次`],
    ["花费", usage.cost_usd ? `$${usage.cost_usd.toFixed(4)}` : "$0"],
    ["用时", p.wall_ms ? `${(p.wall_ms / 1000).toFixed(1)} 秒` : "—"],
    ["语料", p.corpus ? `CNPoetry-Hermes ${p.corpus.version} · ${p.corpus.poems} 首` : "—"],
    ["运行编号", p.run_id || "—"],
  ];
  if (p.budget_reached) facts.push(["预算", "已达上限，结果为当时最佳稿"]);
  return h("section", { class: "card" },
    h("h3", { text: "出处与过程" }),
    h("dl", { class: "facts" }, facts.map(([k, v]) => [h("dt", { text: k }), h("dd", { text: v })])),
    (p.evidence || []).length ? [h("p", { class: "muted", text: "检索参照：" }),
      h("ul", { class: "cites" }, p.evidence.map((e) => h("li", { text: e })))] : null,
    (p.mood_sources || []).length ? [h("p", { class: "muted", text: "意境依据：" }),
      h("ul", { class: "cites" }, p.mood_sources.map((e) => h("li", { text: e })))] : null,
    (p.principles || []).length ? h("p", { class: "muted", text: `评审所依：${p.principles.join("、")}` }) : null,
    (p.warnings || []).length ? h("ul", { class: "notes" }, p.warnings.map((w) => h("li", { text: w }))) : null);
}

function initCompose() {
  const examples = $("#examples");
  for (const ex of EXAMPLES) {
    examples.append(h("button", { class: "chip", type: "button", text: ex,
      on: { click: () => { $("#c-prompt").value = ex; $("#c-prompt").focus(); } } }));
  }
  const submit = $("#compose-submit");
  $("#compose-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = composeRequest();
    if (!body.prompt && !body.theme && !body.form && !body.mood) {
      $("#c-prompt").focus();
      return;
    }
    if (!body.prompt) body.prompt = [body.form, body.mood].filter(Boolean).join("，");
    submit.disabled = true;
    const view = new ComposeView($("#compose-stage"));
    view.start();
    try {
      const result = await api.stream("/api/compose", body, (type, ev) => view.on(type, ev));
      view.finish(result);
    } catch (err) {
      $("#compose-stage").append(errorCard(err));
    } finally {
      submit.disabled = false;
    }
  });
}

// ── chat ────────────────────────────────────────────────────────────
const CHAT_STARTERS = ["「看」字在诗中读平还是仄？", "什么是「冲淡」？举两句名句", "浣溪沙的词谱",
                       "找几首写边塞的五律", "李清照的风格有什么特点", "写一首春雨的七绝，要含蓄"];

function chatEmpty() {
  const log = clear($("#chat-log"));
  log.append(h("div", { class: "chat-empty" },
    h("p", { text: "它会按需调用十三种工具——检索名篇、查平仄韵部、解释意境、校验与创作——并标明出处。" }),
    h("div", {}, CHAT_STARTERS.map((s) => h("button", { class: "chip", type: "button", text: s,
      on: { click: () => { $("#chat-message").value = s; $("#chat-form").requestSubmit(); } } })))));
}

function initChat() {
  chatEmpty();
  $("#chat-new").addEventListener("click", () => { state.chatHistory = []; chatEmpty(); });
  $("#chat-message").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("#chat-form").requestSubmit(); }
  });
  $("#chat-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = $("#chat-message");
    const message = input.value.trim();
    if (!message || state.busy) return;
    const log = $("#chat-log");
    const empty = $(".chat-empty", log);
    if (empty) empty.remove();
    log.append(h("div", { class: "msg user", text: message }));
    input.value = "";
    const tools = h("div", { class: "tools" });
    const text = h("div", { class: "text" });
    const typing = h("div", { class: "typing", text: "思考中……" });
    const bubble = h("div", { class: "msg assistant" }, tools, text, typing);
    log.append(bubble);
    log.scrollTop = log.scrollHeight;
    const chips = {};
    state.busy = true;
    $("#chat-send").disabled = true;
    try {
      const reply = await api.stream("/api/chat", { message, history: state.chatHistory }, (type, ev) => {
        if (type === "agent_step") typing.textContent = ev.step > 1 ? `整理工具结果（第 ${ev.step} 步）……` : "思考中……";
        else if (type === "tool_call") {
          chips[ev.id] = h("div", { class: "tool-chip" }, h("span", { class: "state", text: "…" }),
            h("span", { class: "name", text: ev.name }), h("span", { class: "sum", text: "运行中" }));
          tools.append(chips[ev.id]);
        } else if (type === "tool_result") {
          const chip = chips[ev.id];
          if (chip) {
            chip.classList.add(ev.ok ? "ok" : "err");
            $(".state", chip).textContent = ev.ok ? "✓" : "✗";
            $(".sum", chip).textContent = ev.summary || "";
          }
          if (ev.data && ev.data.poem) tools.append(h("div", { class: "mini-poem", text: ev.data.poem.text }));
        } else if (type === "compose" && ev.event && ev.event.type === "stage" && ev.event.status === "start") {
          typing.textContent = `创作中：${(STAGES.find(([k]) => k === ev.event.stage) || [0, ev.event.stage])[1]}……`;
        } else if (type === "llm" && ev.kind === "text" && ev.role === "agent" && ev.text) {
          text.textContent += ev.text;
        }
        log.scrollTop = log.scrollHeight;
      });
      state.chatHistory = reply.messages || [];
      text.textContent = reply.text || "";
      typing.remove();
    } catch (err) {
      typing.remove();
      bubble.append(errorCard(err));
    } finally {
      state.busy = false;
      $("#chat-send").disabled = false;
      log.scrollTop = log.scrollHeight;
    }
  });
}

// ── verify ──────────────────────────────────────────────────────────
function initVerify() {
  $("#verify-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = $("#v-text").value.trim();
    if (!text) { $("#v-text").focus(); return; }
    const body = { text };
    if ($("#v-form").value) body.form = $("#v-form").value;
    if ($("#v-qishi").value) body.qishi = $("#v-qishi").value;
    if ($("#v-mood").value) body.mood = $("#v-mood").value;
    const stage = clear($("#verify-stage"));
    try {
      const report = await api.post("/api/verify", body);
      const form = report.form ? `${report.form.name}${report.form_guessed ? "（自动识别）" : ""}` : "";
      stage.append(reportCard(report, form ? `校验 · ${form}` : "校验"));
    } catch (err) {
      stage.append(errorCard(err));
    }
  });
}

// ── moods ───────────────────────────────────────────────────────────
function renderMoodGrid() {
  const grid = clear($("#mood-grid"));
  const q = $("#mood-filter").value.trim().toLowerCase();
  state.moods.forEach((m, i) => {
    const hay = `${m.name} ${m.en} ${m.gist} ${m.id}`.toLowerCase();
    if (q && !hay.includes(q)) return;
    grid.append(h("button", { class: "mood-card", type: "button", "aria-pressed": "false", dataset: { id: m.id },
      on: { click: (e) => showMood(m.id, e.currentTarget) } },
      h("span", { class: "o", text: i + 1 }), h("span", { class: "n", text: m.name }), h("span", { class: "e", text: m.en })));
  });
}

async function showMood(id, button) {
  for (const b of document.querySelectorAll(".mood-card")) b.setAttribute("aria-pressed", String(b === button));
  const stage = clear($("#mood-detail"));
  try {
    const d = await api.post("/api/tools/describe_mood", { mood: id });
    const comp = (d.components || [])[0] || {};
    const detail = (d.details || [])[0] || {};
    const brief = state.moods.find((m) => m.id === id) || {};
    const axes = h("div", { class: "axes" });
    for (const [name, v] of Object.entries(d.axes || {})) {
      const fill = h("span", { class: "fill" });
      const w = Math.abs(v) * 50;
      fill.style.left = v < 0 ? `${50 - w}%` : "50%";
      fill.style.width = `${w}%`;
      axes.append(h("div", { class: "axis" }, h("span", { text: name[0] }), h("span", { class: "track" }, fill),
        h("span", { text: name[1] }), h("span", { class: "v", text: (v > 0 ? "+" : "") + v.toFixed(2) })));
    }
    const start = h("button", { class: "primary", type: "button", text: "以此意境创作",
      on: { click: () => { $("#c-mood").value = id; state.selectTab($("#tab-compose")); $("#c-prompt").focus(); } } });
    stage.append(
      h("section", { class: "card mood-hero" },
        h("div", { class: "card-head" }, h("h2", { class: "name", text: comp.name || brief.name || id }),
          h("span", { class: "muted", text: `${comp.en || brief.en || ""}` })),
        h("p", { class: "gist", text: detail.gist || brief.gist || "" }),
        detail.source_text ? h("div", { class: "source-text", text: detail.source_text }) : null,
        detail.reading ? h("p", { text: detail.reading }) : null,
        h("p", { class: "muted", text: [detail.stance || d.stance, detail.beauty || d.beauty,
          (d.forms || []).length ? `宜：${d.forms.join("、")}` : ""].filter(Boolean).join(" · ") }),
        start),
      h("section", { class: "card" }, h("h3", { text: "八轴取向" }), axes,
        h("p", { class: "muted", text: (d.axis_summary || []).join("　") })),
      h("section", { class: "card" }, h("h3", { text: "意象色板与炼字" }),
        h("div", { class: "palette" }, (d.palette || []).map((w) => h("span", { class: "chip", text: w }))),
        h("p", {}), h("div", { class: "palette" }, (d.diction || []).map((w) => h("span", { class: "chip", text: w })))),
      h("section", { class: "card" }, h("h3", { text: "作法与所忌" }),
        h("ul", { class: "plain" }, (d.craft || []).map((t) => h("li", { text: t }))),
        (d.avoid || []).length ? h("p", { class: "muted", text: `忌：${d.avoid.join("、")}` }) : null),
      (d.verified_lines || []).length ? h("section", { class: "card" }, h("h3", { text: "名句（经语料核对）" }),
        h("ul", { class: "cites" }, d.verified_lines.map((e) => h("li", { text: e })))) : null);
  } catch (err) {
    stage.append(errorCard(err));
  }
}

function initMoods() {
  $("#mood-filter").addEventListener("input", renderMoodGrid);
}

// ── start ───────────────────────────────────────────────────────────
document.addEventListener("DOMContentLoaded", () => {
  initTheme();
  initToken();
  state.selectTab = initTabs();
  initCompose();
  initChat();
  initVerify();
  initMoods();
  boot();
});
