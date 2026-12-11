/* GeoWork OSINT: offline interface.
 * Plain JavaScript, no build step, in the form of the other research-suite tools. All visible text goes
 * through t() so that languages can be added by dropping a locale file into web/locales (see ui/i18n.py).
 * Every chart is made by plot.js, so every chart zooms, pans, resets, takes typed ranges and exports alike.
 */
(function () {
  "use strict";

  const TOKEN = document.querySelector('meta[name="geowork-token"]').content;
  const TOOL = "#0ea5e9", TRUTH = "#10b981", MAPC = "#ef4444";
  const S = { mode: "plain", strings: {}, locale: "en-GB", meta: {}, locales: [], page: "overview", about: null,
    scenario: null, reveal: false, sim: null, calib: null, job: null, caseResult: null, casePath: "", card: null, work: null, caseTab: "summary", onDrop: null };
  const charts = [], maps = [];

  // ------------------------------------------------------------------ i18n
  function has(key) { return Object.prototype.hasOwnProperty.call(S.strings, key); }
  function t(key, params) {
    const variant = key + (S.mode === "technical" ? ".tech" : ".plain");
    let s = has(variant) ? S.strings[variant] : has(key) ? S.strings[key] : key;
    if (params) s = s.replace(/\{(\w+)\}/g, (m, k) => (params[k] === undefined || params[k] === null ? m : String(params[k])));
    return s;
  }
  function applyI18n(root) {
    (root || document).querySelectorAll("[data-i18n]").forEach((n) => { n.textContent = t(n.dataset.i18n); });
    (root || document).querySelectorAll("[data-i18n-title]").forEach((n) => { n.title = t(n.dataset.i18nTitle); });
    (root || document).querySelectorAll("[data-i18n-aria]").forEach((n) => { n.setAttribute("aria-label", t(n.dataset.i18nAria)); });
  }
  function fmt(n, digits) {
    if (n === null || n === undefined || n === "") return "";
    const x = Number(n);
    if (!Number.isFinite(x)) return String(n);
    return new Intl.NumberFormat(S.locale, { maximumFractionDigits: digits === undefined ? 2 : digits }).format(x);
  }
  function pct(x) { return x === null || x === undefined ? "" : new Intl.NumberFormat(S.locale, { style: "percent", maximumFractionDigits: 1 }).format(x); }
  // Settings live in the program's settings folder (0.14, UI-17); browser storage is read only once, to move
  // what an earlier version kept there across.
  function oldStored(key) { try { return localStorage.getItem("geowork." + key); } catch (e) { return null; } }
  async function saveSettings(changes) {
    Object.assign(S.settings, changes);                         // the page goes on at once; the file follows
    try { const r = await api("POST", "settings", changes); S.settings = r; return r; } catch (e) { fail(e); return null; }
  }

  // ------------------------------------------------------------------ helpers
  function el(tag, attrs, kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "text") n.textContent = v;
      else if (k === "i18n") { n.dataset.i18n = v; n.textContent = t(v); }
      else if (k === "class") n.className = v;
      else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
      else n.setAttribute(k, v === true ? "" : v);
    }
    for (const c of kids || []) if (c !== null && c !== undefined) n.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
    return n;
  }
  async function api(method, path, body) {
    const opts = { method, headers: { "X-GeoWork-Token": TOKEN } };
    if (method !== "GET") { opts.headers["Content-Type"] = "application/json"; opts.headers["X-GeoWork-Token"] = TOKEN; opts.body = JSON.stringify(body || {}); }
    const res = await fetch("api/" + path, opts);
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (res.ok && S.work && path.startsWith("session/") && body && body.session === S.work.session) { S.work.touched = Date.now(); S.work.warned = false; }
    if (!res.ok) {
      const err = new Error((data && data.message) || res.statusText);
      err.code = data && data.error; err.params = (data && data.params) || {};
      throw err;
    }
    return data;
  }
  function errorText(e) {
    const key = "error." + (e.code || "internal");
    return has(key) ? t(key, e.params) : (e.message || String(e));
  }
  // ------------------------------------------------------------------ notices and status bar (0.13)
  // A notice shows the latest message; errors and warnings stay until dismissed, others go after six seconds.
  // Every notice of this session (the last 30) can be read again from the status bar.
  const NOTICES = [];
  let toastTimer = null;
  function toast(msg, kind, action) {
    kind = kind || "info";
    NOTICES.unshift({ msg, kind, at: new Date() }); NOTICES.length = Math.min(NOTICES.length, 30);
    const n = document.getElementById("toast");
    n.className = "toast toast-" + kind;
    n.setAttribute("aria-live", kind === "error" ? "assertive" : "polite");
    n.replaceChildren(el("span", { class: "toast-text", text: msg }));
    if (action) n.append(el("button", { class: "btn btn-small toast-action", type: "button", text: action.label, onclick: () => { n.hidden = true; action.run(); } }));
    const sticky = kind === "error" || kind === "warn";
    if (sticky) n.append(el("button", { class: "icon-btn toast-close", type: "button", "aria-label": t("notice.dismiss"), text: "\u00d7", onclick: () => { n.hidden = true; } }));
    n.hidden = false;
    clearTimeout(toastTimer);
    if (!sticky) toastTimer = setTimeout(() => { n.hidden = true; }, 6000);
    drawStatus();
  }
  function fail(e) { toast(errorText(e), "error"); }
  // Long operations show in the status bar while they run and leave a notice when they end.
  const BUSY = new Map();
  let busySeq = 0;
  function busy(label) {
    const id = ++busySeq;
    BUSY.set(id, label); drawStatus();
    return {
      update(text) { BUSY.set(id, text); drawStatus(); },
      end(msg, kind) { BUSY.delete(id); drawStatus(); if (msg) toast(msg, kind || "ok"); },
    };
  }
  function idleLeft() { const W = S.work; return W && W.idle_limit_s ? W.idle_limit_s - (Date.now() - W.touched) / 1000 : Infinity; }
  function warnAt() { return Math.min(300, (S.work && S.work.idle_limit_s ? S.work.idle_limit_s : 3600) / 5); }
  async function keepOpen() {
    if (!S.work) return;
    try { await api("POST", "session/state", { session: S.work.session }); toast(t("status.kept_open"), "ok"); } catch (e) { idleClosed(e); }
  }
  function idleClosed(e) {
    if (e && e.code && e.code !== "session_unknown") { fail(e); return; }
    if (S.work) api("POST", "session/close", { session: S.work.session }).catch(() => null);   // the server agrees, or already has
    S.work = null;
    toast(t("status.closed_idle"), "warn");
    if (S.page === "cases") render(); else drawStatus();
  }
  let SB = null;
  function drawStatus() {
    const bar = document.getElementById("statusbar");
    if (!bar) return;
    if (!SB) {                     // built once; later only texts change, so focus on its buttons is kept
      SB = { who: el("span", { class: "sb-who" }), work: el("span", { class: "sb-work" }), clock: el("span", { class: "sb-clock" }),
        keep: el("button", { class: "btn btn-ghost btn-small", type: "button", i18n: "status.keep_open", hidden: true, onclick: keepOpen }),
        log: el("button", { class: "btn btn-ghost btn-small", type: "button", onclick: showNotices }) };
      bar.replaceChildren(el("div", { class: "sb-left" }, [SB.who]), el("div", { class: "sb-mid", role: "status", "aria-live": "polite" }, [SB.work]),
        el("div", { class: "sb-right" }, [SB.clock, SB.keep, SB.log]));
    }
    const W = S.work;
    SB.who.replaceChildren(...(W ? [el("span", { class: "sb-case", text: W.title || W.path }), el("span", { class: "muted", text: " \u00b7 " + W.user + " \u00b7 " }),
      el("span", { class: "muted", text: W.roles.map((x) => t("role." + x)).join(", ") })] : [el("span", { class: "muted", text: t("status.no_case") })]));
    const jobs = Array.from(BUSY.values());
    SB.work.replaceChildren(...(jobs.length ? [el("span", { class: "spinner", "aria-hidden": "true" }),
      el("span", { text: jobs[jobs.length - 1] + (jobs.length > 1 ? " " + t("status.more", { n: jobs.length - 1 }) : "") })] : []));
    const left = idleLeft();
    SB.clock.hidden = !W; SB.keep.hidden = !W || left > warnAt();
    if (W) {
      SB.clock.className = "sb-clock " + (left <= warnAt() ? "sb-warn" : "muted");
      SB.clock.textContent = left < 60 ? t("status.closes_soon") : t("status.closes_in", { min: Math.ceil(left / 60) });
    }
    SB.log.textContent = t("status.notices", { n: NOTICES.length });
  }
  function showNotices() {
    const fmt = (d) => d.toLocaleTimeString(S.locale, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    const list = NOTICES.length ? el("ul", { class: "notice-list" }, NOTICES.map((x) => el("li", { class: "notice-" + x.kind }, [
      el("span", { class: "muted small mono", text: fmt(x.at) + "  " }), el("span", { class: "chip " + ({ error: "fail", warn: "warn", ok: "ok" }[x.kind] || "neutral"), text: t("notice." + x.kind) }),
      el("span", { text: " " + x.msg })]))) : el("p", { class: "muted", i18n: "status.no_notices" });
    const d = el("dialog", { class: "modal", "aria-labelledby": "notices-title" }, [el("h2", { id: "notices-title", i18n: "status.notices_title" }), list,
      el("div", { class: "btn-row" }, [el("button", { class: "btn", type: "button", i18n: "dlg.close", onclick: () => { d.close(); d.remove(); } })])]);
    d.addEventListener("cancel", () => d.remove());
    document.body.append(d); d.showModal();
  }
  setInterval(() => {               // the idle clock: warn once before the case closes, and say when it has
    const W = S.work;
    if (W && W.idle_limit_s) {
      const left = idleLeft();
      if (left <= 0) idleClosed();
      else if (left <= warnAt() && !W.warned) { W.warned = true; toast(t("status.closing_warning", { min: Math.max(1, Math.ceil(left / 60)) }), "warn", { label: t("status.keep_open"), run: keepOpen }); }
    }
    drawStatus();
  }, 1000);
  function guide(id) {
    const plain = S.mode !== "technical";
    return el("details", { class: "guide" + (plain ? " plain" : ""), open: plain ? true : null }, [
      el("summary", { i18n: plain ? "guide.summary.plain" : "guide.summary.tech" }), el("p", { text: t("guide." + id) })]);
  }
  function header(page) {
    return [el("h1", { text: t("title." + page) }), el("p", { class: "lede", text: t("intro." + page) })];
  }
  function kpi(label, value, colour) {
    const c = el("div", { class: "card kpi" }, [el("div", { class: "value", text: value }), el("div", { class: "label", text: label })]);
    if (colour) c.style.setProperty("--c", colour);
    return c;
  }
  function field(labelKey, input, noteKey) {
    return el("label", { class: "field" }, [el("span", { text: t(labelKey) }), input, noteKey ? el("span", { class: "note", text: t(noteKey) }) : null]);
  }
  function select(options, value) {
    const s = el("select", { class: "select" });
    options.forEach(([v, key]) => s.appendChild(el("option", { value: v, text: t(key) })));
    s.value = value;
    return s;
  }
  function num(value, attrs) { return el("input", Object.assign({ type: "number", class: "input", value: String(value) }, attrs || {})); }
  function table(columns, rows) {
    const head = el("tr", {}, columns.map((c) => el("th", { text: t(c.key) })));
    const body = rows.map((r) => el("tr", {}, columns.map((c) => el("td", { class: c.num ? "num" : (c.cls || null), text: c.get ? c.get(r) : r[c.id] }))));
    return el("div", { class: "table-wrap", tabindex: "0" }, [el("table", {}, [el("thead", {}, [head]), el("tbody", {}, body)])]);   // scrollable by keyboard
  }
  function issuesList(issues) {
    if (!issues || !issues.length) return el("p", { class: "ok-text", i18n: "issues.none" });
    return el("ul", { class: "issues" }, issues.map((i) => el("li", {}, [el("span", { class: "lvl " + i.level, text: t("level." + i.level) }),
      el("span", { text: has("issue." + i.code) ? t("issue." + i.code) : i.message })])));
  }
  function download(name, text, type) {
    const a = el("a", { href: URL.createObjectURL(new Blob([text], { type: type || "application/json" })), download: name });
    document.body.appendChild(a); a.click(); a.remove();
  }
  function chart(node, spec) {
    const c = GWPlot.create(node, Object.assign({ t, locale: S.locale }, spec));
    charts.push(c);
    return c;
  }
  function clearCharts() { while (charts.length) charts.pop().destroy(); while (maps.length) maps.pop().destroy(); }
  // A map over the offline basemap opened on the reference page, if any (GEODATA-05).
  function basemapCard(titleKey, overlay) {
    const node = el("div", {}), b = S.basemap;
    const card = el("div", { class: "card" }, [el("h2", { i18n: titleKey }),
      el("p", { class: "small muted break", text: t("bm.caption", { file: b.file, sha: b.sha256.slice(0, 16), kind: b.kind.toUpperCase() }) }), node]);
    window.GeoMap.create(node, { styleUrl: "api/basemaps/" + encodeURIComponent(b.id) + "/style.json", overlay, height: 480 })
      .then((m) => maps.push(m)).catch((e) => node.replaceChildren(el("p", { class: "err-text", text: t("bm.failed") + " " + String(e && e.message || e) })));
    return card;
  }

  // ------------------------------------------------------------------ shell
  async function loadLocale(tag) {
    const data = await api("GET", "locales/" + encodeURIComponent(tag));
    S.strings = data.strings; S.locale = tag; S.meta = data.meta || {};
    document.documentElement.lang = tag;
    document.documentElement.dir = S.meta.dir || "ltr";
    document.title = t("app.title");
    if (S.settings && S.settings.locale !== tag) saveSettings({ locale: tag });
    applyI18n();
  }
  function applyTheme(v) {
    if (v === "light" || v === "dark") document.documentElement.dataset.theme = v; else delete document.documentElement.dataset.theme;
    if (S.settings && S.settings.theme !== v) saveSettings({ theme: v });
  }
  function route() {
    const page = (location.hash.replace(/^#\//, "") || "overview").split("?")[0];
    S.page = ["overview", "simulator", "calibration", "geodesy", "reference", "media", "sound", "cases", "methods", "settings"].includes(page) ? page : "overview";
    document.querySelectorAll(".sidenav a").forEach((a) => a.classList.toggle("active", a.dataset.page === S.page));
    render();
  }
  function render() {
    clearCharts();
    S.onDrop = null;                                 // each page sets its own handler for dropped files
    const main = document.getElementById("main");
    main.replaceChildren();
    ({ overview: renderOverview, simulator: renderSimulator, calibration: renderCalibration, geodesy: renderGeodesy,
      reference: renderReference, media: renderMedia, sound: renderSound, cases: renderCases, methods: renderMethods, settings: renderSettings })[S.page](main);
  }

  // ------------------------------------------------------------------ overview
  function renderOverview(main) {
    main.append(...header("overview"));
    const box = el("div", {}, [el("p", { class: "muted", i18n: "common.loading" })]);
    main.append(box);
    const draw = (a) => {
      const found = a.tools.filter((x) => x.found).length;
      box.replaceChildren(
        el("div", { class: "kpis" }, [kpi(t("overview.version"), a.version), kpi(t("overview.phase"), String(a.phase), TOOL),
          (() => {        // a count as the figure, the modules themselves as a compact list under it
            const c = kpi(t("overview.modules"), String(a.modules.length), "#10b981");
            c.append(el("div", { class: "kpi-list" }, a.modules.map((m) => el("span", { class: "chip neutral", title: m.name + " " + m.version, text: m.name.split("_")[0] }))));
            return c;
          })(),
          kpi(t("overview.tools"), t("overview.tools_found", { n: found, total: a.tools.length }), "#f59e0b")]),
        el("div", { class: "grid grid-2" }, [
          el("div", { class: "card" }, [el("h2", { i18n: "overview.start" }), el("ol", { class: "steps" }, [
            el("li", {}, [el("div", {}, [el("strong", { i18n: "overview.step1" }), el("div", { class: "muted small", i18n: "overview.step1_note" })])]),
            el("li", {}, [el("div", {}, [el("strong", { i18n: "overview.step2" }), el("div", { class: "muted small", i18n: "overview.step2_note" })])]),
            el("li", {}, [el("div", {}, [el("strong", { i18n: "overview.step3" }), el("div", { class: "muted small", i18n: "overview.step3_note" })])]),
            el("li", {}, [el("div", {}, [el("strong", { i18n: "overview.step4" }), el("div", { class: "muted small", i18n: "overview.step4_note" })])])]),
            el("div", { class: "btn-row" }, [el("a", { class: "btn", href: "#/simulator", i18n: "overview.go_simulator" }),
              el("a", { class: "btn btn-ghost", href: "#/calibration", i18n: "overview.go_calibration" })])]),
          el("div", { class: "card" }, [el("h2", { i18n: "overview.libraries" }),
            table([{ key: "col.library", id: "name" }, { key: "col.version", id: "version" }],
              Object.entries(a.libraries).map(([name, version]) => ({ name, version: version || t("common.missing") }))),
            el("p", { class: "muted small", i18n: "overview.libraries_note" })])]),
        el("div", { class: "spacer" }),
        el("div", { class: "card" }, [el("h2", { i18n: "overview.extractors" }), el("p", { class: "muted small", i18n: "overview.extractors_note" }),
          table([{ key: "col.tool", id: "name" }, { key: "col.version", get: (r) => r.version || t("common.not_found") },
            { key: "col.program", cls: "mono break", get: (r) => r.path || "" },
            { key: "col.launcher", get: (r) => !r.launcher ? t("launcher.none") : r.launcher.resolved ? t("launcher.resolved", { kind: t("launcher." + r.launcher.kind) }) : t("launcher.unresolved", { kind: t("launcher." + r.launcher.kind) }) },
            { key: "col.sha256", cls: "mono", get: (r) => (r.sha256 || "").slice(0, 16) }], a.tools)]));
    };
    if (S.about) draw(S.about); else api("GET", "about").then((a) => { S.about = a; if (S.page === "overview") draw(a); }).catch(fail);
  }

  // ------------------------------------------------------------------ scenario workbench
  const SIM_DEFAULTS = { mode: "resection", frame: "true_north", points: 5, min_distance_m: 500, max_distance_m: 5000,
    sigma_deg: 1, outlier_probability: 0, point_sigma_m: 0, metadata: "yes", metadata_sigma_m: 30, tamper_probability: 0.2,
    force_tamper: "none", prior: "uniform", seed: 1 };
  function simForm(values, opts) {
    const f = {};
    f.generator = select([["combined", "sim.gen_combined"], ["solar", "sim.gen_solar"], ["terrain", "sim.gen_terrain"], ["acoustic", "sim.gen_acoustic"], ["doppler", "sim.gen_doppler"], ["tracks", "sim.gen_tracks"]],
      values.generator || "combined");
    f.mode = select([["resection", "sim.mode_resection"], ["intersection", "sim.mode_intersection"]], values.mode);
    f.frame = select([["true_north", "sim.frame_true"], ["image_axes", "sim.frame_image"]], values.frame);
    f.points = num(values.points, { min: 2, max: 30, step: 1 });
    f.min_distance_m = num(values.min_distance_m, { min: 10, step: 10 });
    f.max_distance_m = num(values.max_distance_m, { min: 10, step: 10 });
    f.sigma_deg = num(values.sigma_deg, { min: 0.01, max: 30, step: 0.1 });
    f.outlier_probability = num(values.outlier_probability, { min: 0, max: 0.5, step: 0.01 });
    f.point_sigma_m = num(values.point_sigma_m, { min: 0, max: 1000, step: 1 });
    f.metadata = select([["yes", "sim.metadata_yes"], ["no", "sim.metadata_no"]], values.metadata);
    f.metadata_sigma_m = num(values.metadata_sigma_m, { min: 1, max: 10000, step: 1 });
    f.tamper_probability = num(values.tamper_probability, { min: 0.001, max: 0.999, step: 0.01 });
    f.force_tamper = select([["none", "sim.force_none"], ["genuine", "sim.force_genuine"], ["tampered", "sim.force_tampered"]], values.force_tamper);
    const metaBox = el("fieldset", { class: "plain-fieldset" }, [el("legend", { i18n: "sim.metadata_group" }),
      field("sim.metadata", f.metadata, "sim.metadata_note"), field("sim.metadata_sigma", f.metadata_sigma_m),
      field("sim.tamper", f.tamper_probability, "sim.tamper_note"), field("sim.force", f.force_tamper, "sim.force_note")]);
    const sync = () => {
      const other = f.generator.value !== "combined";
      nodes.slice(1, 3).forEach((n) => { n.disabled = other; n.hidden = other; });
      genNote.textContent = t("sim.gen_note_" + f.generator.value);
      if (f.mode.value === "intersection") f.frame.value = "true_north"; f.frame.disabled = f.mode.value === "intersection";
      const off = f.metadata.value === "no"; [f.metadata_sigma_m, f.tamper_probability, f.force_tamper].forEach((x) => { x.disabled = off; });
    };
    const genNote = el("p", { class: "small muted" });
    f.mode.addEventListener("change", sync); f.metadata.addEventListener("change", sync); f.generator.addEventListener("change", sync);
    const nodes = [el("div", {}, [field("sim.generator", f.generator), genNote]), el("fieldset", { class: "plain-fieldset" }, [el("legend", { i18n: "sim.bearings_group" }),
      field("sim.mode", f.mode, "sim.mode_note"), field("sim.frame", f.frame, "sim.frame_note"), field("sim.points", f.points),
      el("div", { class: "pair" }, [field("sim.min_distance", f.min_distance_m), field("sim.max_distance", f.max_distance_m)]),
      field("sim.sigma", f.sigma_deg, "sim.sigma_note"), field("sim.outliers", f.outlier_probability, "sim.outliers_note"),
      field("sim.point_sigma", f.point_sigma_m, "sim.point_sigma_note")]), metaBox];
    sync();
    if (opts && opts.prior) {
      f.prior = select([["uniform", "sim.prior_uniform"], ["demo_land", "sim.prior_land"]], values.prior);
      nodes.push(field("sim.prior", f.prior, "sim.prior_note"));
    }
    if (opts && opts.seed) { f.seed = num(values.seed, { min: 0, step: 1 }); nodes.push(field("sim.seed", f.seed, "sim.seed_note")); }
    const read = () => {
      const p = {};
      for (const k of ["mode", "frame", "metadata", "force_tamper"]) p[k] = f[k].value;
      for (const k of ["points", "min_distance_m", "max_distance_m", "sigma_deg", "outlier_probability", "point_sigma_m", "metadata_sigma_m", "tamper_probability"]) p[k] = f[k].value;
      return p;
    };
    return { f, nodes, read, generator: () => f.generator.value };
  }
  function renderSimulator(main) {
    main.append(...header("simulator"));
    const values = Object.assign({}, SIM_DEFAULTS, S.sim || {});
    const form = simForm(values, { seed: true, prior: true });
    const result = el("div", {}, [el("div", { class: "card empty", i18n: "sim.empty" })]);
    const go = el("button", { class: "btn", type: "button", i18n: "sim.generate" });
    const fileInput = el("input", { type: "file", accept: ".json,application/json", class: "sr-only", id: "scenario-file" });
    const generate = async (seed) => {
      if (seed !== undefined) form.f.seed.value = String(seed);
      const params = form.read();
      S.sim = Object.assign({}, params, { seed: Number(form.f.seed.value), prior: form.f.prior.value, generator: form.generator() });
      go.classList.add("busy"); go.disabled = true;
      try {
        S.scenario = await api("POST", "scenarios/generate", { seed: Number(form.f.seed.value), params, prior: form.f.prior.value, generator: form.generator() });
        S.reveal = false; drawScenario(result);
      } catch (e) { fail(e); } finally { go.classList.remove("busy"); go.disabled = false; }
    };
    go.addEventListener("click", () => generate());
    fileInput.addEventListener("change", async () => {
      const file = fileInput.files[0]; if (!file) return;
      try { S.scenario = await api("POST", "scenarios/open", { file: await file.text(), prior: form.f.prior.value }); S.reveal = false; drawScenario(result); toast(t("sim.opened")); }
      catch (e) { fail(e); } finally { fileInput.value = ""; }
    });
    const panel = el("div", { class: "card live-panel" }, [el("h2", { i18n: "sim.settings" }),
      el("div", { class: "btn-row panel-actions" }, [go, el("button", { class: "btn btn-ghost", type: "button", i18n: "sim.new_seed",
        onclick: () => generate(Math.floor(Math.random() * 1e9)) })]),
      ...form.nodes,
      el("label", { class: "btn btn-ghost btn-small", for: "scenario-file", i18n: "sim.open_file" }), fileInput]);
    main.append(el("div", { class: "live-grid" }, [panel, result]));
    if (S.scenario) drawScenario(result);
  }

  function flagChips(flags) {
    if (!flags.length) return el("div", { class: "flag-row" }, [el("span", { class: "chip ok", i18n: "diag.no_flags" })]);
    return el("div", { class: "flag-row" }, flags.map((f) => el("span", { class: "chip fail", text: t("flag." + f) })));
  }
  function yesNo(b) { return t(b ? "common.yes" : "common.no"); }

  function drawScenario(box) {
    clearCharts();
    const s = S.scenario, f = s.fit, rel = s.bearings.length && s.bearings[0].frame === "image_axes";
    const truthKnown = S.reveal;
    const kids = [];
    // count what this kind of scenario actually holds: bearings, or tracks and sightings (M6), or neither
    const k = [kpi(t("sim.kpi_scenario"), s.scenario_id.slice(0, 12))];
    if (s.bearings.length) k.push(kpi(t("sim.kpi_bearings"), String(s.bearings.length), TOOL));
    if ((s.tracks || []).length) k.push(kpi(t("sim.kpi_tracks"), String(s.tracks.length), TOOL));
    if ((s.sightings || []).length) k.push(kpi(t("sim.kpi_sightings"), String(s.sightings.length), TOOL));
    if (f) {
      k.push(kpi(t("sim.kpi_area95"), t("unit.km2", { v: fmt(Number(f.area_m2["0.95"]) / 1e6, 4) }), "#10b981"));
      k.push(kpi(t("sim.kpi_area50"), t("unit.km2", { v: fmt(Number(f.area_m2["0.5"]) / 1e6, 4) }), "#10b981"));
      k.push(kpi(t("sim.kpi_cells"), t("sim.cells_value", { n: fmt(f.grid.cells, 0), m: fmt(f.grid.finest_m, 1) }), "#f59e0b"));
      if (truthKnown) {
        k.push(kpi(t("sim.kpi_error"), t("unit.m", { v: fmt(f.map.error_m, 1) }), MAPC));
        k.push(kpi(t("sim.kpi_truth_level"), f.truth_level === null ? t("sim.outside") : pct(Number(f.truth_level)), TRUTH));
      }
    }
    kids.push(el("div", { class: "kpis" }, k));
    if (f) kids.push(flagChips(f.diagnostics.flags));
    const reveal = el("button", { class: "btn btn-ghost", type: "button", i18n: truthKnown ? "sim.hide_truth" : "sim.reveal_truth",
      onclick: () => { S.reveal = !S.reveal; drawScenario(box); } });
    kids.push(el("div", { class: "btn-row" }, [reveal,
      el("button", { class: "btn btn-ghost", type: "button", i18n: "sim.download", onclick: () => download("scenario_" + s.scenario_id.slice(0, 12) + ".json", s.file) })]));
    if (truthKnown && s.metadata.length) kids.push(el("p", { class: "small muted", text: t(s.truth.forged ? "sim.truth_forged" : "sim.truth_genuine") }));
    kids.push(el("div", { class: "spacer" }));
    const mapCard = el("div", { class: "card" }, [el("h2", { i18n: "sim.map" }), guide(rel ? "map_relative" : "map")]);
    const plotNode = el("div", {});
    mapCard.append(plotNode);
    kids.push(mapCard);
    if (f && S.basemap) {
      const roles = { point: { _colour: TOOL, _radius: 6 }, map: { _colour: MAPC, _radius: 6 }, truth: { _colour: TRUTH, _radius: 7 } };
      const feats = f.geojson.features.filter((x) => x.properties.role !== "truth" || truthKnown).map((x) => {
        const r = x.properties.role, extra = r === "region" ? { _colour: "#10b981", _width: x.properties.level === "0.5" ? 2.4 : 1.2 } : roles[r];
        const tip = r === "region" ? "" : (r === "point" ? x.properties.label : t(r === "map" ? "map.most_likely" : "map.truth")) + "\n" + x.geometry.coordinates[1] + ", " + x.geometry.coordinates[0];
        return Object.assign({}, x, { properties: Object.assign({ _tip: tip }, x.properties, extra) });
      });
      kids.push(el("div", { class: "spacer" }), basemapCard("bm.scenario_map", { type: "FeatureCollection", features: feats }));
    }
    const diagCard = f ? el("div", { class: "card" }, [el("h2", { i18n: "diag.title" }), guide("diagnostics")]) : null;
    const diagNode = el("div", {});
    if (diagCard) {
      const d = f.diagnostics;
      diagCard.append(diagNode);
      if (d.forgery.length) diagCard.append(el("h3", { i18n: "diag.forgery" }), table([{ key: "col.constraint", id: "constraint" },
        { key: "col.stated_tamper", num: true, get: (r) => pct(Number(r.stated_tamper_probability)) },
        { key: "col.posterior_tamper", num: true, get: (r) => pct(Number(r.posterior_tamper_probability)) },
        { key: "col.flagged", get: (r) => yesNo(r.suspected_forgery) }], d.forgery));
      if (d.conflicts.length) diagCard.append(el("h3", { i18n: "diag.conflicts" }), table([{ key: "col.constraint", id: "constraint" },
        { key: "col.overlap", num: true, get: (r) => fmt(r.overlap_with_rest, 4) }, { key: "col.flagged", get: (r) => yesNo(r.conflict) }], d.conflicts));
      if (d.gross_bearings.length) diagCard.append(el("h3", { i18n: "diag.gross" }), table([{ key: "col.point", id: "point_id" },
        { key: "col.residual", num: true, get: (r) => fmt(r.residual_deg, 2) }, { key: "col.sds", num: true, get: (r) => fmt(r.standard_deviations, 1) },
        { key: "col.flagged", get: (r) => yesNo(r.suspected_gross_error) }], d.gross_bearings));
      diagCard.append(el("h3", { i18n: "diag.sensitivity" }), table([{ key: "col.factor", num: true, get: (r) => fmt(r.uncertainty_factor, 2) },
        { key: "col.area_ratio", num: true, get: (r) => fmt(r.area95_ratio, 3) }, { key: "col.shift", num: true, get: (r) => fmt(r.map_shift_m, 1) },
        { key: "col.overlap", num: true, get: (r) => fmt(r.overlap, 4) }], d.sensitivity));
      if (d.tamper_robustness.length) diagCard.append(el("h3", { i18n: "diag.tamper" }), table([{ key: "col.assumed_tamper", num: true, get: (r) => pct(Number(r.tamper_probability)) },
        { key: "col.shift", num: true, get: (r) => fmt(r.map_shift_m, 1) }, { key: "col.overlap", num: true, get: (r) => fmt(r.overlap, 4) }], d.tamper_robustness));
    }
    const issueCard = el("div", { class: "card" }, [el("h2", { i18n: "sim.issues" }), issuesList(s.issues)]);
    // only the tables this kind of scenario has rows for (an M6 scenario has no bearings or known points)
    const hasObs = s.bearings.length || s.points.length || s.metadata.length;
    const obsCard = !hasObs ? null : el("div", { class: "card" }, [el("h2", { i18n: "sim.observations" }),
      s.bearings.length ? table([{ key: "col.point", id: "id" }, { key: "col.azimuth", num: true, get: (b) => fmt(b.azimuth_deg, 4) },
        { key: "col.sigma_deg", num: true, get: (b) => fmt(b.sigma_deg, 3) }, { key: "col.frame", get: (b) => t("frame." + b.frame) }], s.bearings) : null,
      s.points.length ? el("h3", { i18n: "sim.points_title" }) : null,
      s.points.length ? table([{ key: "col.point", id: "id" }, { key: "col.lat", cls: "mono", id: "lat_deg" }, { key: "col.lon", cls: "mono", id: "lon_deg" },
        { key: "col.sigma_m", num: true, get: (p) => fmt(p.sigma_m, 3) }], s.points) : null,
      s.metadata.length ? el("h3", { i18n: "sim.metadata_title" }) : null,
      s.metadata.length ? table([{ key: "col.lat", cls: "mono", id: "lat_deg" }, { key: "col.lon", cls: "mono", id: "lon_deg" },
        { key: "col.sigma_m", num: true, get: (p) => fmt(p.sigma_m, 1) }, { key: "col.stated_tamper", num: true, get: (p) => pct(Number(p.tamper_probability)) }], s.metadata) : null]);
    const fitCard = f ? el("div", { class: "card" }, [el("h2", { i18n: "sim.record" }), el("dl", { class: "small" }, [
      el("dt", { i18n: "sim.constraints" }), el("dd", { class: "mono break", text: f.constraints.map((c) => c.module + " " + c.module_version + " " + JSON.stringify(c.params)).join("; ") }),
      el("dt", { i18n: "sim.prior_used" }), el("dd", { class: "mono break", text: JSON.stringify(f.prior) }),
      f.layer ? el("dt", { i18n: "sim.layer" }) : null, f.layer ? el("dd", { class: "break", text: f.layer.title + " (" + f.layer.licence + ")" }) : null,
      el("dt", { i18n: "sim.grid" }), el("dd", { class: "mono break", text: JSON.stringify(f.grid) }),
      el("dt", { i18n: "sim.digest" }), el("dd", { class: "mono break", text: f.digest })])]) : null;
    if (diagCard) kids.push(el("div", { class: "spacer" }), diagCard);
    kids.push(el("div", { class: "spacer" }), obsCard ? el("div", { class: "grid grid-2" }, [issueCard, obsCard]) : issueCard);
    if (fitCard) kids.push(el("div", { class: "spacer" }), fitCard);
    box.replaceChildren(...kids);

    // layers, in metres east and north of the centre of the analysis region
    const layers = [];
    if (f) {
      if (f.layer) layers.push({ type: "lines", label: t("map.layer"), segments: f.layer.segments, color: "#78716c", width: 1.5, bounds: false });
      layers.push({ type: "cells", label: t("map.posterior"), valueLabel: t("map.density"), x: f.cells.x, y: f.cells.y, size: f.cells.size, value: f.cells.value });
      layers.push({ type: "lines", label: t("map.region95"), segments: f.outline95, color: "#4338ca", width: 1.6, dash: [5, 3] });
      layers.push({ type: "lines", label: t("map.region50"), segments: f.outline50, color: "#4338ca", width: 2.2 });
    }
    const reach = 1.6 * Math.max(...s.points.map((p) => Math.hypot(p.x, p.y)), 100);
    if (!rel) {
      const segs = s.bearings.map((b) => {
        const p = s.points.find((q) => q.id === b.id), az = Number(b.azimuth_deg) * Math.PI / 180;
        const dir = s.params.mode === "intersection" ? 1 : -1;  // resection: the observer lies behind the point
        return [p.x, p.y, p.x + dir * reach * Math.sin(az), p.y + dir * reach * Math.cos(az)];
      });
      layers.push({ type: "lines", label: t("map.bearings"), segments: segs, color: TOOL, width: 1.4, dash: [6, 4], bounds: false });
    }
    layers.push({ type: "points", label: t(s.params.mode === "intersection" ? "map.observers" : "map.landmarks"), shape: "diamond", size: 7, color: TOOL, labels: true,
      data: s.points.map((p) => ({ x: p.x, y: p.y, label: p.id, tip: p.id + "\n" + p.lat_deg + ", " + p.lon_deg })) });
    (s.tracks || []).forEach((tr, k) => layers.push({ type: "lines", label: t("map.track") + " " + tr.id, segments: tr.segments,
      color: ["#0e7490", "#7c3aed", "#b45309", "#be123c", "#15803d"][k % 5], width: 1.6 }));
    if ((s.sightings || []).length) layers.push({ type: "points", label: t("map.sightings"), shape: "square", size: 6, color: "#0f172a", labels: true,
      data: s.sightings.map((g) => ({ x: g.x, y: g.y, label: g.id, tip: t("map.sightings") + " " + g.id + "\n" + g.time_s + " s" +
        (g.bearing_deg ? "\n" + g.bearing_deg + "\u00b0" : "") })) });
    if (s.metadata.length) layers.push({ type: "points", label: t("map.metadata"), shape: "square", size: 6, color: "#f59e0b",
      data: s.metadata.map((m) => ({ x: m.x, y: m.y, label: "GPS", tip: t("map.metadata") + "\n" + m.lat_deg + ", " + m.lon_deg })) , labels: true });
    if (f) layers.push({ type: "points", label: t("map.most_likely"), shape: "cross", size: 7, color: MAPC,
      data: [{ x: f.map.x, y: f.map.y, label: "", tip: t("map.most_likely") + "\n" + f.map.lat_deg + ", " + f.map.lon_deg }] });
    if (truthKnown) layers.push({ type: "points", label: t("map.truth"), shape: "ring", size: 9, color: TRUTH,
      data: [{ x: s.truth.x, y: s.truth.y, label: "", tip: t("map.truth") + "\n" + s.truth.lat_deg + ", " + s.truth.lon_deg }] });
    const rows = s.points.map((p) => ({ kind: "known_point", id: p.id, east_m: p.x.toFixed(2), north_m: p.y.toFixed(2), lat_deg: p.lat_deg, lon_deg: p.lon_deg }));
    s.metadata.forEach((m) => rows.push({ kind: "metadata_position", id: "", east_m: m.x.toFixed(2), north_m: m.y.toFixed(2), lat_deg: m.lat_deg, lon_deg: m.lon_deg }));
    if (f) rows.push({ kind: "most_likely_cell", id: "", east_m: f.map.x.toFixed(2), north_m: f.map.y.toFixed(2), lat_deg: f.map.lat_deg, lon_deg: f.map.lon_deg });
    if (truthKnown) rows.push({ kind: "truth", id: "", east_m: s.truth.x.toFixed(2), north_m: s.truth.y.toFixed(2), lat_deg: s.truth.lat_deg, lon_deg: s.truth.lon_deg });
    chart(plotNode, { name: "scenario_" + s.scenario_id.slice(0, 12) + "_map", title: t("sim.map"), equal: true, height: 560,
      xLabel: t("axis.east"), yLabel: t("axis.north"), xShort: t("axis.east_short"), yShort: t("axis.north_short"), layers,
      watermark: t("chart.synthetic"), csv: { columns: ["kind", "id", "east_m", "north_m", "lat_deg", "lon_deg"], rows } });
    if (f && f.diagnostics.leave_one_out.length) {
      const loo = f.diagnostics.leave_one_out;
      chart(diagNode, { name: "scenario_" + s.scenario_id.slice(0, 12) + "_influence", title: t("diag.influence"), height: 260,
        xLabel: t("axis.constraint"), yLabel: t("axis.overlap"), xShort: t("axis.constraint_short"), yShort: t("axis.overlap_short"),
        yRange: [0, 1], xRange: [0.4, loo.length + 0.6], allowLog: false, xTicks: loo.map((r, i) => ({ x: i + 1, label: r.constraint })),
        layers: [{ type: "bars", label: t("diag.influence_bars"), color: "#10b981", data: loo.map((r, i) => ({ x: i + 1, y: Number(r.overlap), w: 0.6 })) }],
        csv: { columns: ["constraint", "overlap", "map_shift_m"], rows: loo } });
    }
  }

  // ------------------------------------------------------------------ calibration
  function renderCalibration(main) {
    main.append(...header("calibration"));
    const values = Object.assign({}, SIM_DEFAULTS, S.sim || {});
    const form = simForm(values, { seed: false });
    const runs = num(S.calibRuns || 100, { min: 10, max: 2000, step: 10, id: "cal-runs" });
    const first = num(S.calibFirst || 0, { min: 0, step: 1 });
    const result = el("div", {}, [el("div", { class: "card empty", i18n: "cal.empty" })]);
    const go = el("button", { class: "btn", type: "button", i18n: "cal.run" });
    const prog = el("div", { class: "btn-row", hidden: true }, [el("progress", { class: "progress", max: "1", value: "0" }), el("span", { class: "small muted" }),
      el("button", { class: "btn btn-ghost btn-small", type: "button", i18n: "cal.cancel", onclick: () => S.job && api("POST", "jobs/" + S.job + "/cancel").catch(fail) })]);
    go.addEventListener("click", async () => {
      S.calibRuns = Number(runs.value); S.calibFirst = Number(first.value);
      try {
        const r = await api("POST", "calibration", { params: form.read(), runs: Number(runs.value), first_seed: Number(first.value), generator: form.generator() });
        S.job = r.job_id; go.disabled = true; prog.hidden = false; poll(prog, go, result);
      } catch (e) { fail(e); }
    });
    const panel = el("div", { class: "card live-panel" }, [el("h2", { i18n: "sim.settings" }),
      el("div", { class: "btn-row panel-actions" }, [go]), prog,
      el("div", { class: "pair" }, [field("cal.runs", runs), field("cal.first_seed", first)]), ...form.nodes]);
    main.append(el("div", { class: "live-grid" }, [panel, result]));
    if (S.calib) drawCalibration(result);
    if (S.job) { go.disabled = true; prog.hidden = false; poll(prog, go, result); }
  }
  let calibJob = null;
  async function poll(prog, go, result) {
    const id = S.job;
    if (!calibJob) calibJob = busy(t("busy.calibration"));
    while (S.job === id) {
      let j;
      try { j = await api("GET", "jobs/" + id); } catch (e) { fail(e); S.job = null; if (calibJob) { calibJob.end(); calibJob = null; } break; }
      prog.querySelector("progress").value = j.total ? j.done / j.total : 0;
      prog.querySelector("span").textContent = t("cal.progress", { done: j.done, total: j.total || "?" });
      if (calibJob) calibJob.update(t("busy.calibration") + " " + t("cal.progress", { done: j.done, total: j.total || "?" }));
      if (j.state !== "running") {
        S.job = null; go.disabled = false; prog.hidden = true;
        const ended = calibJob; calibJob = null;
        if (j.state === "finished") {
          S.calib = j.result; if (S.page === "calibration") drawCalibration(result);
          ended.end(S.page === "calibration" ? t("cal.finished", { runs: j.done }) : null);
          if (S.page !== "calibration") toast(t("cal.finished", { runs: j.done }), "ok", { label: t("cal.show"), run: () => { location.hash = "#/calibration"; } });
        }
        else if (j.state === "cancelled") ended.end(t("cal.cancelled"), "info");
        else ended.end(t("cal.failed", { error: j.error || "" }), "error");
        break;
      }
      await new Promise((r) => setTimeout(r, 400));
    }
  }
  function drawCalibration(box) {
    clearCharts();
    const c = S.calib, lv = c.levels, n = c.runs;
    const verdict = c.calibrated ? el("span", { class: "chip ok", i18n: "cal.calibrated" }) : el("span", { class: "chip fail", i18n: "cal.not_calibrated" });
    const kids = [el("div", { class: "kpis" }, [kpi(t("cal.kpi_runs"), String(n)),
      kpi(t("cal.kpi_share", { level: pct(0.5) }), pct(lv["0.5"].share), "#10b981"), kpi(t("cal.kpi_share", { level: pct(0.95) }), pct(lv["0.95"].share), "#10b981"),
      kpi(t("cal.kpi_outside"), String(c.outside_grid), MAPC)]), el("p", {}, [verdict, " ", el("span", { class: "muted small", text: t("cal.band_note") })])];
    const covCard = el("div", { class: "card" }, [el("h2", { i18n: "cal.coverage" }), guide("coverage")]);
    const covNode = el("div", {}); covCard.append(covNode);
    const errCard = el("div", { class: "card" }, [el("h2", { i18n: "cal.errors" }), guide("errors")]);
    const errNode = el("div", {}); errCard.append(errNode);
    kids.push(covCard, el("div", { class: "spacer" }), errCard, el("div", { class: "spacer" }),
      el("div", { class: "card" }, [el("h2", { i18n: "cal.table" }), table([{ key: "col.level", get: (r) => pct(Number(r.level)) },
        { key: "col.contained", num: true, id: "contained" }, { key: "col.share", num: true, get: (r) => pct(r.share) },
        { key: "col.band", get: (r) => pct(r.band[0]) + " " + t("chart.to") + " " + pct(r.band[1]) }],
      Object.entries(lv).map(([level, v]) => Object.assign({ level }, v))),
      el("p", { class: "muted small mono break", text: t("cal.settings_used", { params: (c.generator ? c.generator + " " : "") + JSON.stringify(c.params), first: c.first_seed }) })]));
    box.replaceChildren(...kids);

    // coverage curve: share of runs whose truth lies inside the region at each nominal level
    const sorted = c.truth_levels.slice().sort((a, b) => a - b), xs = [], ys = [], lo = [], hi = [];
    for (let i = 0; i <= 100; i++) {
      const a = i / 100; xs.push(a);
      let k = 0; while (k < sorted.length && sorted[k] <= a + 1e-12) k++;
      ys.push(k / n);
      const se = Math.sqrt(a * (1 - a) / n); lo.push(Math.max(0, a - 3 * se)); hi.push(Math.min(1, a + 3 * se));
    }
    chart(covNode, { name: "calibration_coverage", title: t("cal.coverage"), height: 420, xLabel: t("axis.nominal"), yLabel: t("axis.observed"),
      xShort: t("axis.nominal_short"), yShort: t("axis.observed_short"), xRange: [0, 1], yRange: [0, 1], allowLog: false,
      layers: [{ type: "series", label: t("cal.band"), group: "band", xs, ys: lo, color: "#9ca3af", width: 1, dash: [4, 4] },
        { type: "series", label: t("cal.band"), group: "band", legend: false, xs, ys: hi, color: "#9ca3af", width: 1, dash: [4, 4] },
        { type: "series", label: t("cal.ideal"), xs: [0, 1], ys: [0, 1], color: "#6b7280", width: 1 },
        { type: "series", label: t("cal.observed"), xs, ys, color: "#10b981", width: 2.5 },
        { type: "points", label: t("cal.checked_levels"), shape: "circle", size: 5, color: MAPC,
          data: Object.entries(lv).map(([level, v]) => ({ x: Number(level), y: v.share, label: pct(v.share), tip: t("cal.point_tip", { level: pct(Number(level)), share: pct(v.share) }) })) }],
      csv: { columns: ["nominal_level", "observed_share", "band_low", "band_high"], rows: xs.map((x, i) => ({ nominal_level: x, observed_share: ys[i], band_low: lo[i].toFixed(4), band_high: hi[i].toFixed(4) })) } });

    // distribution of distances from the most likely cell to the truth
    const e = c.errors_m.slice().sort((a, b) => a - b), top = e[e.length - 1] || 1, step = GWPlot.niceStep(top, 24), bins = [];
    for (let x = 0; x <= top + step; x += step) bins.push({ x: x + step / 2, y: 0, w: step });
    e.forEach((v) => { const i = Math.min(bins.length - 1, Math.floor(v / step)); bins[i].y++; });
    chart(errNode, { name: "calibration_errors", title: t("cal.errors"), height: 340, xLabel: t("axis.error_m"), yLabel: t("axis.runs"),
      xShort: t("axis.error_short"), yShort: t("axis.runs_short"), layers: [{ type: "bars", label: t("cal.runs_label"), data: bins.filter((b) => b.y > 0), color: TOOL }],
      csv: { columns: ["seed", "error_m", "truth_level"], rows: c.errors_m.map((v, i) => ({ seed: c.first_seed + i, error_m: v, truth_level: c.truth_levels[i] })) } });
  }

  // ------------------------------------------------------------------ geodesy
  function renderGeodesy(main) {
    main.append(...header("geodesy"));
    const inv = { lat1: num(51.5074, { step: "any" }), lon1: num(-0.1278, { step: "any" }), lat2: num(3.139, { step: "any" }), lon2: num(101.6869, { step: "any" }) };
    const invOut = el("div", { class: "small" });
    const dir = { lat: num(3.139, { step: "any" }), lon: num(101.6869, { step: "any" }), azimuth: num(45, { step: "any" }), distance: num(1000, { step: "any" }) };
    const dirOut = el("div", { class: "small" });
    const val = (o) => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, v.value]));
    const runInv = async () => { try { const r = await api("POST", "geodesic/inverse", val(inv)); invOut.replaceChildren(el("dl", {}, [
      el("dt", { i18n: "geo.distance" }), el("dd", { class: "mono", text: t("unit.m", { v: fmt(r.distance_m, 3) }) }),
      el("dt", { i18n: "geo.azimuth1" }), el("dd", { class: "mono", text: fmt(r.azimuth1_deg, 6) + "°" }),
      el("dt", { i18n: "geo.azimuth2" }), el("dd", { class: "mono", text: fmt(r.azimuth2_deg, 6) + "°" })])); } catch (e) { fail(e); } };
    const runDir = async () => { try { const r = await api("POST", "geodesic/direct", val(dir)); dirOut.replaceChildren(el("dl", {}, [
      el("dt", { i18n: "geo.end" }), el("dd", { class: "mono", text: r.lat_deg + ", " + r.lon_deg }),
      el("dt", { i18n: "geo.azimuth2" }), el("dd", { class: "mono", text: fmt(r.azimuth2_deg, 6) + "°" })])); } catch (e) { fail(e); } };
    main.append(el("div", { class: "banner", i18n: "geo.frames" }), el("div", { class: "grid grid-2" }, [
      el("div", { class: "card" }, [el("h2", { i18n: "geo.inverse" }), el("p", { class: "muted small", i18n: "geo.inverse_note" }),
        el("div", { class: "pair" }, [field("geo.lat1", inv.lat1), field("geo.lon1", inv.lon1), field("geo.lat2", inv.lat2), field("geo.lon2", inv.lon2)]),
        el("button", { class: "btn", type: "button", i18n: "geo.compute", onclick: runInv }), el("div", { class: "spacer" }), invOut]),
      el("div", { class: "card" }, [el("h2", { i18n: "geo.direct" }), el("p", { class: "muted small", i18n: "geo.direct_note" }),
        el("div", { class: "pair" }, [field("geo.lat", dir.lat), field("geo.lon", dir.lon), field("geo.azimuth", dir.azimuth), field("geo.distance_in", dir.distance)]),
        el("button", { class: "btn", type: "button", i18n: "geo.compute", onclick: runDir }), el("div", { class: "spacer" }), dirOut])]));
    runInv(); runDir();
  }

  // ------------------------------------------------------------------ reference data (preview)
  function renderReference(main) {
    main.append(...header("reference"));
    const v = S.ref || {};
    const inp = (key, value, attrs) => el("input", Object.assign({ type: "text", class: "input", value: value || "", "aria-label": t(key) }, attrs || {}));
    const fields = { path: inp("ref.path", v.path, { placeholder: t("ref.path_placeholder"), class: "input wide" }),
      title: inp("ref.title", v.title), source: inp("ref.source", v.source), licence: inp("ref.licence", v.licence, { placeholder: "ODbL-1.0, CC-BY-4.0" }),
      retrieved_on: inp("ref.retrieved_on", v.retrieved_on, { placeholder: "2026-12-01" }), positional_accuracy_m: inp("ref.accuracy", v.positional_accuracy_m, { placeholder: "5" }) };
    const out = el("div", {});
    const go = el("button", { class: "btn", type: "button", i18n: "ref.preview" });
    go.addEventListener("click", async () => {
      S.ref = Object.fromEntries(Object.entries(fields).map(([k, x]) => [k, x.value]));
      const meta = Object.assign({}, S.ref); delete meta.path;
      go.disabled = true;
      try { S.refResult = await api("POST", "geodata/preview", { path: S.ref.path, meta }); drawReference(out); } catch (e) { fail(e); } finally { go.disabled = false; }
    });
    main.append(el("div", { class: "card" }, [field("ref.path", fields.path, "ref.formats"),
      el("div", { class: "pair" }, [field("ref.title", fields.title), field("ref.source", fields.source), field("ref.licence", fields.licence, "ref.licence_note"),
        field("ref.retrieved_on", fields.retrieved_on), field("ref.accuracy", fields.positional_accuracy_m, "ref.accuracy_note")]),
      el("div", { class: "btn-row" }, [go]), el("p", { class: "muted small", i18n: "ref.readonly" })]), el("div", { class: "spacer" }), out);
    const bmPath = el("input", { type: "text", class: "input wide", value: S.basemapPath || "", placeholder: t("bm.path_placeholder"), "aria-label": t("bm.path") });
    const bmGo = el("button", { class: "btn", type: "button", i18n: "bm.open" });
    const bmInfo = el("div", {});
    const showInfo = () => {
      const b = S.basemap;
      if (!b) return bmInfo.replaceChildren(el("p", { class: "small muted", i18n: "bm.none" }));
      const rows = [["bm.file", b.file], ["bm.kind", b.kind.toUpperCase() + " / " + b.format], ["bm.zooms", b.minzoom + " to " + b.maxzoom],
        ["ref.bounds", b.bounds.map((v) => v.toFixed(5)).join(", ")], ["bm.attribution", b.attribution || "-"], ["col.sha256", b.sha256]];
      bmInfo.replaceChildren(el("dl", { class: "small" }, rows.flatMap(([k, v]) => [el("dt", { text: t(k) }), el("dd", { class: "break", text: v })])));
    };
    bmGo.addEventListener("click", async () => {
      S.basemapPath = bmPath.value; bmGo.disabled = true;
      try { S.basemap = await api("POST", "basemaps/open", { path: bmPath.value }); showInfo(); if (S.refResult) drawReference(out); else drawBasemapOnly(out); }
      catch (e) { fail(e); } finally { bmGo.disabled = false; }
    });
    main.insertBefore(el("div", { class: "card" }, [el("h2", { i18n: "bm.title" }), guide("basemap"),
      el("div", { class: "controls" }, [field("bm.path", bmPath, "bm.formats"), bmGo]), bmInfo, el("p", { class: "muted small", i18n: "bm.offline" })]), main.children[main.children.length - 3]);
    main.insertBefore(el("div", { class: "spacer" }), main.children[main.children.length - 3]);
    showInfo();
    if (S.refResult) drawReference(out); else if (S.basemap) drawBasemapOnly(out);
  }
  function drawBasemapOnly(out) {
    clearCharts();
    out.replaceChildren(basemapCard("bm.map", { type: "FeatureCollection", features: [] }));
  }
  function drawReference(out) {
    clearCharts();
    const r = S.refResult, L = r.layer;
    const rows = [["ref.kind", t("ref.kind_" + L.kind)], ["ref.title", L.title], ["ref.source", L.source], ["ref.licence", L.licence],
      ["ref.retrieved_on", L.retrieved_on], ["ref.accuracy", L.positional_accuracy_m + " m"], ["ref.format", L.driver],
      ["ref.crs", L.source_crs.name + (L.source_crs.epsg ? " (EPSG:" + L.source_crs.epsg + ")" : "") + (L.crs_assumed ? "  " + t("ref.crs_assumed") : "")],
      ["ref.bounds", [L.bounds.south, L.bounds.west, L.bounds.north, L.bounds.east].join(", ")], ["col.sha256", L.original_sha256]];
    if (L.kind === "vector") rows.push(["ref.features", String(L.feature_count)], ["ref.invalid", String(L.invalid_geometries)]);
    else rows.push(["ref.size", L.width + " x " + L.height], ["ref.values", [L.band1.min, L.band1.mean, L.band1.max].join(" / ")], ["ref.nodata", String(L.nodata)]);
    const mapNode = el("div", {});
    out.replaceChildren(el("div", { class: "grid grid-2" }, [
      el("div", { class: "card" }, [el("h2", { i18n: "ref.record" }), el("dl", { class: "small" }, rows.flatMap(([k, val]) => [el("dt", { text: t(k) }), el("dd", { class: "break", text: val })]))]),
      el("div", { class: "card" }, [el("h2", { i18n: "ref.map" }), mapNode])]));
    const layers = [];
    if (r.segments.length) layers.push({ type: "lines", label: t(L.kind === "raster" ? "ref.extent" : "ref.lines"), segments: r.segments, color: "#78716c", width: 1.5 });
    if (r.points.length) layers.push({ type: "points", label: t("ref.points"), shape: "diamond", size: 6, color: TOOL, labels: r.points.length <= 50, data: r.points.map((p) => ({ x: p.x, y: p.y, label: p.label, tip: p.label })) });
    chart(mapNode, { name: "reference_layer_preview", title: t("ref.map"), equal: true, height: 420, xLabel: t("axis.east"), yLabel: t("axis.north"),
      xShort: t("axis.east_short"), yShort: t("axis.north_short"), layers, csv: { columns: ["x", "y", "label"], rows: r.points } });
    if (S.basemap && r.geojson) out.append(el("div", { class: "spacer" }), basemapCard("bm.map", r.geojson));
  }

  // ------------------------------------------------------------------ media: measuring on a frame (read-only)
  // Picks become observations on the server (media.measure.run_item), so the page and the Python interface
  // cannot disagree. Pictures are blurred until revealed (SAFE-01); nothing here is written to a case.
  const MEDIA_TOOLS = { column_bearing: 1, skyline_point: 1, segment_azimuth: 2, length_ratio: 4 };
  function renderMedia(main) {
    main.append(...header("media"));
    const M = S.media || (S.media = { lens: { fov_deg: "70", fov_sigma_deg: "0", focal_px: "" }, pitch_deg: "0", pitch_sigma_deg: "0.1",
      up_deg: "0", up_sigma_deg: "0.5", sigma_px: "1.5", tool: "column_bearing", label: "P1", items: [], obs: [], pending: [], frame: 0, reveal: false });
    const path = el("input", { type: "text", class: "input wide", value: M.path || "", placeholder: t("media.path_placeholder"), "aria-label": t("media.path") });
    const open = el("button", { class: "btn", type: "button", i18n: "media.open" });
    const out = el("div", {});
    open.addEventListener("click", async () => {
      M.path = path.value; open.disabled = true;
      try { M.info = await api("POST", "media/open", { path: path.value }); M.frame = 0; M.items = []; M.obs = []; M.pending = []; M.reveal = false; drawMedia(out); }
      catch (e) { fail(e); } finally { open.disabled = false; }
    });
    if (NATIVE) S.onDrop = (paths) => { path.value = paths[0]; open.click(); };     // a picture dropped on the window
    main.append(el("div", { class: "card" }, [guide("media"), el("div", { class: "controls" }, [field("media.path", path, "media.formats"),
      NATIVE ? browseButton(path, "open") : null, open]),
      el("p", { class: "muted small", i18n: "media.readonly" })]), el("div", { class: "spacer" }), out);
    if (M.info) drawMedia(out);
  }
  function drawMedia(out) {
    clearCharts();
    const M = S.media, info = M.info;
    const inp = (key, value, set, attrs) => { const x = el("input", Object.assign({ type: "text", class: "input", value, "aria-label": t(key) }, attrs || {}));
      x.addEventListener("change", () => set(x.value)); return field(key, x); };
    const frameNo = el("input", { type: "number", class: "input", min: "0", max: String(info.frames - 1), value: String(M.frame), "aria-label": t("media.frame") });
    const goFrame = (n) => { M.frame = Math.max(0, Math.min(info.frames - 1, n)); M.pending = []; drawMedia(out); };
    frameNo.addEventListener("change", () => goFrame(Number(frameNo.value) || 0));
    const nextKey = (dir) => { const ks = info.keys || []; const k = dir > 0 ? ks.find((i) => i > M.frame) : [...ks].reverse().find((i) => i < M.frame); if (k !== undefined) goFrame(k); };
    const frameRow = info.frames > 1 ? el("div", { class: "btn-row" }, [field("media.frame", frameNo),
      el("button", { class: "btn btn-ghost", type: "button", i18n: "media.prev", onclick: () => goFrame(M.frame - 1) }),
      el("button", { class: "btn btn-ghost", type: "button", i18n: "media.next", onclick: () => goFrame(M.frame + 1) }),
      el("button", { class: "btn btn-ghost", type: "button", i18n: "media.next_key", onclick: () => nextKey(1) }),
      el("span", { class: "small muted", text: t("media.time", { t: info.times[M.frame] === undefined ? "?" : info.times[M.frame] }) })]) : null;
    const toolSel = select(Object.keys(MEDIA_TOOLS).concat(["stated_time"]).map((k) => [k, "media.tool_" + k]), M.tool);
    toolSel.addEventListener("change", () => { M.tool = toolSel.value; M.pending = []; drawMedia(out); });
    const settings = el("div", { class: "pair" }, [field("media.tool", toolSel, "media.tool_note_" + M.tool),
      inp("media.label", M.label, (v) => { M.label = v; }), inp("media.sigma_px", M.sigma_px, (v) => { M.sigma_px = v; })]);
    const lensRow = el("div", { class: "pair" }, [inp("media.fov", M.lens.fov_deg, (v) => { M.lens.fov_deg = v; }), inp("media.fov_sigma", M.lens.fov_sigma_deg, (v) => { M.lens.fov_sigma_deg = v; }),
      inp("media.focal_px", M.lens.focal_px, (v) => { M.lens.focal_px = v; }, { placeholder: t("media.focal_px_note") }),
      inp("media.pitch", M.pitch_deg, (v) => { M.pitch_deg = v; }), inp("media.pitch_sigma", M.pitch_sigma_deg, (v) => { M.pitch_sigma_deg = v; }),
      inp("media.up", M.up_deg, (v) => { M.up_deg = v; }), inp("media.up_sigma", M.up_sigma_deg, (v) => { M.up_sigma_deg = v; })]);
    const timeRow = M.tool === "stated_time" ? (() => {
      const when = el("input", { type: "text", class: "input", placeholder: "2026-06-01T09:30:00Z", "aria-label": t("media.when") });
      const sd = el("input", { type: "text", class: "input", value: "60", "aria-label": t("media.when_sigma") });
      const add = el("button", { class: "btn", type: "button", i18n: "media.add_time" });
      add.addEventListener("click", () => {
        const ms = Date.parse(when.value);
        if (!Number.isFinite(ms) || !/(Z|[+-]\d\d:?\d\d)$/.test(when.value.trim())) { toast(t("media.when_invalid")); return; }
        measureItem({ tool: "stated_time", unix_s: String(ms / 1000), sigma_s: sd.value, source: "stated" });
      });
      return el("div", { class: "pair" }, [field("media.when", when, "media.when_note"), field("media.when_sigma", sd), add]);
    })() : null;
    const lensBody = () => ({ width: info.width, height: info.height, fov_deg: M.lens.fov_deg, fov_sigma_deg: M.lens.fov_sigma_deg, focal_px: M.lens.focal_px });
    async function measureItem(item) {
      try {
        const needsLens = item.tool === "column_bearing" || item.tool === "skyline_point";
        const r = await api("POST", "media/measure", { lens: needsLens ? lensBody() : null, item });
        M.items.push(item); M.obs.push(r.observation); M.pending = [];
        const m = /^(.*?)(\d+)$/.exec(M.label || ""); if (m && item.tool === "column_bearing") M.label = m[1] + (Number(m[2]) + 1);
        drawMedia(out);
      } catch (e) { M.pending = []; fail(e); drawMedia(out); }
    }
    const r2 = (v) => String(Math.round(v * 100) / 100);
    function onPick(x, y) {
      const X = x, Y = -y;                                     // picture rows grow downwards
      if (X < 0 || X > info.width || Y < 0 || Y > info.height || M.tool === "stated_time") return;
      M.pending.push([r2(X), r2(Y)]);
      if (M.pending.length < MEDIA_TOOLS[M.tool]) { drawMedia(out); return; }
      const P = M.pending, base = { tool: M.tool, sigma_px: M.sigma_px };
      const item = M.tool === "column_bearing" ? Object.assign(base, { x: P[0][0], y: P[0][1], point_id: M.label })
        : M.tool === "skyline_point" ? Object.assign(base, { x: P[0][0], y: P[0][1], pitch_deg: M.pitch_deg, pitch_sigma_deg: M.pitch_sigma_deg, profile_id: M.label || "skyline" })
        : M.tool === "segment_azimuth" ? Object.assign(base, { p0: P[0], p1: P[1], image_up_azimuth_deg: M.up_deg, image_up_sigma_deg: M.up_sigma_deg, object_id: M.label })
        : Object.assign(base, { numerator: P[0].concat(P[1]), denominator: P[2].concat(P[3]), object_id: M.label });
      measureItem(item);
    }
    const reveal = el("button", { class: "btn btn-ghost", type: "button", i18n: M.reveal ? "media.hide" : "media.reveal",
      onclick: async () => {
        if (!M.reveal && !(await dialog({ title: t("media.reveal"), note: t("media.reveal_confirm"), confirm: "media.reveal", fields: [] }))) return;
        M.reveal = !M.reveal; drawMedia(out); } });
    const pic = el("div", {});
    const status = el("p", { class: "small muted", text: M.tool === "stated_time" ? "" : t("media.picks", { n: M.pending.length, of: MEDIA_TOOLS[M.tool] }) });
    const rows = M.items.map((it, i) => ({ i, tool: t("media.tool_" + it.tool), label: it.point_id || it.object_id || it.profile_id || "",
      kind: M.obs[i].kind, value: Object.entries(M.obs[i].value).filter(([k]) => !/_id$/.test(k)).map(([k, v]) => k + " " + v).join(", "),
      sigma: (M.obs[i].uncertainty || {}).sigma || "" }));
    const dl = el("button", { class: "btn", type: "button", i18n: "media.download", disabled: M.items.length ? null : "" });
    dl.addEventListener("click", async () => {
      try {
        const lens = M.items.some((it) => it.tool === "column_bearing" || it.tool === "skyline_point") ? lensBody() : null;
        const doc = await api("POST", "media/file", { id: info.id, frame: M.frame, lens, items: M.items });
        download("measurements_" + info.sha256.slice(0, 12) + "_f" + M.frame + ".json", JSON.stringify(doc, null, 1), "application/json");
      } catch (e) { fail(e); }
    });
    const rec = S.work && S.work.allowed.includes("measure") ? el("button", { class: "btn", type: "button", i18n: info.frames > 1 ? "media.record_frame" : "media.record_open", disabled: M.items.length ? null : "" }) : null;
    if (rec) rec.addEventListener("click", async () => {
      const why = await reason("media.record_open"); if (why === null) return;
      try {
        const lens = M.items.some((it) => it.tool === "column_bearing" || it.tool === "skyline_point") ? lensBody() : null;
        const r = await api("POST", "session/measurements", { session: S.work.session, id: info.id, frame: M.frame, lens, items: M.items, justification: why });
        toast(info.frames > 1 ? t(r.frame_recorded ? "media.recorded_frame_new" : "media.recorded_frame", { n: r.count, seq: r.seq, frame: r.frame }) : t("media.recorded", { n: r.count, seq: r.seq }));
      } catch (e) { fail(e); }
    });
    const clear = el("button", { class: "btn btn-ghost", type: "button", i18n: "media.clear", onclick: () => { M.items = []; M.obs = []; M.pending = []; drawMedia(out); } });
    out.replaceChildren(
      el("div", { class: "card" }, [el("h2", { text: info.name }),
        el("p", { class: "small muted break", text: t("media.info", { w: info.width, h: info.height, n: info.frames, sha: info.sha256.slice(0, 16) }) }),
        frameRow, settings, lensRow, timeRow]),
      el("div", { class: "spacer" }),
      el("div", { class: "card" }, [el("div", { class: "btn-row" }, [reveal, el("span", { class: "small muted", i18n: M.reveal ? "media.revealed_note" : "media.blurred_note" })]), status, pic]),
      el("div", { class: "spacer" }),
      el("div", { class: "card" }, [el("h2", { i18n: "media.measurements" }),
        rows.length ? table([{ key: "media.tool", id: "tool" }, { key: "media.label", id: "label" }, { key: "media.kind", id: "kind" },
          { key: "media.value", id: "value" }, { key: "media.sigma", id: "sigma", num: true }], rows) : el("p", { class: "small muted", i18n: "media.none" }),
        el("div", { class: "btn-row" }, [dl, rec, clear]), el("p", { class: "small muted", i18n: S.work ? "media.record_open_note" : "media.record_note" })]));
    const img = new Image();
    img.onload = () => {
      const picks = [];
      M.items.forEach((it, i) => {
        const pts = it.x !== undefined ? [[it.x, it.y]] : it.p0 ? [it.p0, it.p1] : it.numerator ? [it.numerator.slice(0, 2), it.numerator.slice(2), it.denominator.slice(0, 2), it.denominator.slice(2)] : [];
        pts.forEach((q) => picks.push({ x: Number(q[0]), y: -Number(q[1]), label: rows[i].label, tip: rows[i].tool + "\n" + rows[i].value }));
      });
      const layers = [{ type: "picture", label: t("media.picture"), src: img, x0: 0, x1: info.width, y0: -info.height, y1: 0, blur: !M.reveal },
        { type: "points", label: t("media.picked"), shape: "cross", size: 8, color: MAPC, labels: true, data: picks }];
      if (M.pending.length) layers.push({ type: "points", label: t("media.pending"), shape: "ring", size: 8, color: TOOL, data: M.pending.map((q) => ({ x: Number(q[0]), y: -Number(q[1]), label: "" })) });
      chart(pic, { name: "frame_" + info.sha256.slice(0, 12) + "_" + M.frame, title: info.name, equal: true, height: 560, yNegate: true,
        xLabel: t("media.axis_x"), yLabel: t("media.axis_y"), xShort: "x", yShort: "y", layers, onPick, allowLog: false,
        csv: { columns: ["x", "y", "label"], rows: picks.map((q) => ({ x: q.x, y: -q.y, label: q.label })) } });
    };
    img.onerror = () => pic.replaceChildren(el("p", { class: "err-text", i18n: "media.frame_failed" }));
    img.src = "api/media/" + encodeURIComponent(info.id) + "/frames/" + M.frame;
  }

  // ------------------------------------------------------------------ sound: view, mark events, synchronise (read-only)
  // Marked events become observations on the server (media.audio.run_event); offsets come from
  // media.sync.cross_correlate. The downloaded files are recorded from Python, which checks them again.
  function renderSound(main) {
    main.append(...header("sound"));
    const A = S.sound || (S.sound = { recs: [], sel: null, sigma: "0.002", event: "E1", items: {}, view: null, sync: {} });
    const path = el("input", { type: "text", class: "input wide", placeholder: t("sound.path_placeholder"), "aria-label": t("sound.path") });
    const open = el("button", { class: "btn", type: "button", i18n: "sound.open" });
    const out = el("div", {});
    open.addEventListener("click", async () => {
      open.disabled = true;
      try {
        const r = await api("POST", "media/open", { path: path.value });
        if (!r.audio || !r.audio.length) throw Object.assign(new Error("no audio"), { code: "no_audio" });
        if (!A.recs.find((x) => x.id === r.id)) A.recs.push({ id: r.id, name: r.name, sha256: r.sha256, sensor: r.name.replace(/\.[^.]*$/, "") });
        A.sel = r.id; A.view = null; path.value = ""; drawSound(out);
      } catch (e) { fail(e); } finally { open.disabled = false; }
    });
    if (NATIVE) S.onDrop = (paths) => { path.value = paths[0]; open.click(); };     // a recording dropped on the window
    main.append(el("div", { class: "card" }, [guide("sound"), el("div", { class: "controls" }, [field("sound.path", path, "sound.formats"),
      NATIVE ? browseButton(path, "open") : null, open]),
      el("p", { class: "muted small", i18n: "sound.readonly" })]), el("div", { class: "spacer" }), out);
    drawSound(out);
  }
  function drawSound(out) {
    clearCharts();
    const A = S.sound;
    if (!A.recs.length) { out.replaceChildren(); return; }
    const rec = A.recs.find((x) => x.id === A.sel) || A.recs[0];
    A.sel = rec.id;
    const items = A.items[rec.id] || (A.items[rec.id] = []);
    const chips = el("div", { class: "btn-row" }, A.recs.map((x) => el("button", { class: "btn " + (x.id === rec.id ? "" : "btn-ghost"), type: "button", text: x.name,
      onclick: () => { A.sel = x.id; A.view = null; drawSound(out); } })));
    const inp = (key, value, set) => { const x = el("input", { type: "text", class: "input", value, "aria-label": t(key) });
      x.addEventListener("change", () => set(x.value)); return field(key, x); };
    const startI = el("input", { type: "text", class: "input", value: A.view ? String(A.view.start_s) : "", "aria-label": t("sound.from") });
    const endI = el("input", { type: "text", class: "input", value: A.view ? String(A.view.end_s) : "", "aria-label": t("sound.to") });
    const show = el("button", { class: "btn", type: "button", i18n: "sound.show" });
    const wave = el("div", {}), spec = el("div", {}), props = el("div", {});
    async function load() {
      try { A.view = await api("POST", "audio/view", { id: rec.id, start_s: startI.value || null, end_s: endI.value || null }); drawSound(out); }
      catch (e) { fail(e); }
    }
    show.addEventListener("click", load);
    async function mark(item) {
      try { const r = await api("POST", "audio/event", { item }); items.push({ item, obs: r.observation }); drawSound(out); } catch (e) { fail(e); }
    }
    const onset = (time) => mark({ tool: "onset", event_id: A.event, sensor_id: rec.sensor, clock_id: rec.sensor, time_s: String(Math.round(time * 1e6) / 1e6), sigma_s: A.sigma });
    const settings = el("div", { class: "pair" }, [inp("sound.sensor", rec.sensor, (v) => { rec.sensor = v; }), inp("sound.event", A.event, (v) => { A.event = v; }),
      inp("sound.sigma", A.sigma, (v) => { A.sigma = v; }), field("sound.from", startI), field("sound.to", endI)]);
    const kids = [el("div", { class: "card" }, [chips, el("p", { class: "small muted break", text: t("sound.info", { sha: rec.sha256.slice(0, 16) }) }), settings,
      el("div", { class: "btn-row" }, [show])])];
    const V = A.view;
    if (V) {
      const xs = [], ys = [];
      V.envelope.time_s.forEach((tt, i) => { xs.push(tt, tt); ys.push(V.envelope.min[i], V.envelope.max[i]); });
      const marked = items.filter((x) => x.item.tool === "onset").map((x) => ({ x: Number(x.item.time_s), y: 0, label: x.item.event_id, tip: x.item.event_id + "\n" + x.item.time_s + " s" }));
      chart(wave, { name: "waveform_" + rec.sha256.slice(0, 12), title: t("sound.waveform"), height: 260, xLabel: t("sound.axis_time"), yLabel: t("sound.axis_amp"),
        xShort: "t", yShort: "a", allowLog: false, onPick: (x) => onset(x),
        layers: [{ type: "series", label: t("sound.waveform"), xs, ys, color: "#64748b", width: 1 },
          { type: "points", label: t("sound.proposed"), shape: "ring", size: 7, color: TOOL, data: V.onsets.map((o) => ({ x: o.time_s, y: 0, label: "", tip: o.time_s + " s" })) },
          { type: "points", label: t("sound.marked"), shape: "cross", size: 9, color: MAPC, labels: true, data: marked }],
        csv: { columns: ["time_s", "min", "max"], rows: V.envelope.time_s.map((tt, i) => ({ time_s: tt, min: V.envelope.min[i], max: V.envelope.max[i] })) } });
      const sp = V.spectrogram;
      chart(spec, { name: "spectrogram_" + rec.sha256.slice(0, 12), title: t("sound.spectrogram"), height: 240, xLabel: t("sound.axis_time"), yLabel: t("sound.axis_freq"),
        xShort: "t", yShort: "f", allowLog: false, onPick: (x) => onset(x),
        layers: [{ type: "image", label: t("sound.power"), x0: V.start_s, x1: V.end_s, y0: 0, y1: sp.freq_hz[sp.freq_hz.length - 1], cols: sp.cols, rows: sp.rows, values: sp.values, floor: 0.02, alpha: 1 }] });
      props.replaceChildren(V.onsets.length ? table([{ key: "sound.time", id: "t", num: true }, { key: "sound.strength", id: "s", num: true }, { key: "sound.accept", id: "a" }],
        V.onsets.slice(0, 50).map((o) => ({ t: o.time_s, s: o.strength, a: "" }))) : el("p", { class: "small muted", i18n: "sound.no_proposals" }));
      props.querySelectorAll("tbody tr").forEach((tr, i) => {
        const o = V.onsets[i];
        tr.lastChild.replaceChildren(el("button", { class: "btn btn-ghost", type: "button", i18n: "sound.accept_one",
          onclick: () => mark({ tool: "onset", event_id: A.event, sensor_id: rec.sensor, clock_id: rec.sensor, time_s: String(o.time_s), sigma_s: String(Math.max(o.sigma_s, Number(A.sigma) || 0)) }) }));
      });
      kids.push(el("div", { class: "spacer" }), el("div", { class: "card" }, [el("p", { class: "small muted", i18n: "sound.click_note" }), wave, spec]),
        el("div", { class: "spacer" }), el("div", { class: "card" }, [el("h2", { i18n: "sound.proposals" }), el("p", { class: "small muted", i18n: "sound.proposals_note" }), props]));
    }
    // flash-to-bang: a flash time from the Measuring page and a marked onset
    const flashT = el("input", { type: "text", class: "input", placeholder: "12.360", "aria-label": t("sound.flash_time") });
    const flashS = el("input", { type: "text", class: "input", value: "0.02", "aria-label": t("sound.flash_sigma") });
    const fbBtn = el("button", { class: "btn btn-ghost", type: "button", i18n: "sound.add_flash" });
    fbBtn.addEventListener("click", () => {
      const bang = items.filter((x) => x.item.tool === "onset" && x.item.event_id === A.event)[0];
      if (!bang) { toast(t("sound.need_bang")); return; }
      mark({ tool: "flash_to_bang", event_id: A.event, sensor_id: rec.sensor, flash_time_s: flashT.value, flash_sigma_s: flashS.value, bang_time_s: bang.item.time_s, bang_sigma_s: bang.item.sigma_s });
    });
    const rows = items.map((x) => ({ tool: t("sound.tool_" + x.item.tool), event: x.item.event_id, sensor: x.item.sensor_id,
      value: x.obs.kind === "flash_to_bang" ? x.obs.value.delay_s + " s" : x.obs.value.time_s + " s", sigma: x.obs.uncertainty.sigma }));
    const dl = el("button", { class: "btn", type: "button", i18n: "sound.download", disabled: items.length ? null : "" });
    dl.addEventListener("click", async () => {
      try { const doc = await api("POST", "audio/file", { id: rec.id, items: items.map((x) => x.item) });
        download("events_" + rec.sha256.slice(0, 12) + ".json", JSON.stringify(doc, null, 1)); } catch (e) { fail(e); }
    });
    kids.push(el("div", { class: "spacer" }), el("div", { class: "card" }, [el("h2", { i18n: "sound.events" }),
      rows.length ? table([{ key: "sound.tool", id: "tool" }, { key: "sound.event", id: "event" }, { key: "sound.sensor", id: "sensor" },
        { key: "sound.value", id: "value", num: true }, { key: "sound.sigma_col", id: "sigma", num: true }], rows) : el("p", { class: "small muted", i18n: "sound.none" }),
      el("div", { class: "pair" }, [field("sound.flash_time", flashT, "sound.flash_note"), field("sound.flash_sigma", flashS)]),
      el("div", { class: "btn-row" }, [fbBtn, dl, el("button", { class: "btn btn-ghost", type: "button", i18n: "sound.clear", onclick: () => { A.items[rec.id] = []; drawSound(out); } })]),
      el("p", { class: "small muted", i18n: "sound.record_note" })]));
    // synchronisation
    if (A.recs.length > 1) {
      const opts = A.recs.map((x) => [x.id, x.name]);
      const selA = el("select", { class: "input", "aria-label": t("sound.sync_a") }, opts.map(([v, n]) => el("option", { value: v, text: n })));
      const selB = el("select", { class: "input", "aria-label": t("sound.sync_b") }, opts.map(([v, n]) => el("option", { value: v, text: n })));
      selA.value = A.sync.a || A.recs[0].id; selB.value = A.sync.b || A.recs[1].id;
      const lag = el("input", { type: "text", class: "input", value: A.sync.lag || "10", "aria-label": t("sound.max_lag") });
      const ws = el("input", { type: "text", class: "input", value: A.sync.ws || "", "aria-label": t("sound.sync_from") });
      const we = el("input", { type: "text", class: "input", value: A.sync.we || "", "aria-label": t("sound.sync_to") });
      const go = el("button", { class: "btn", type: "button", i18n: "sound.find_offset" });
      const res = el("div", {});
      const showRes = () => {
        const r = A.sync.result;
        if (!r) return;
        res.replaceChildren(el("dl", { class: "small" }, [el("dt", { i18n: "sound.offset" }), el("dd", { text: r.offset_s + " s" }),
          el("dt", { i18n: "sound.sigma_col" }), el("dd", { text: r.sigma_s + " s" }),
          el("dt", { i18n: "sound.parts" }), el("dd", { class: "break", text: r.part_offsets_s.join(", ") })]),
          r.ambiguous ? el("p", { class: "err-text", i18n: "sound.ambiguous" }) : el("p", { class: "small muted", i18n: "sound.offset_note" }),
          el("div", { class: "btn-row" }, [el("button", { class: "btn", type: "button", i18n: "sound.download_sync",
            onclick: () => download("sync_" + r.media_a.slice(0, 8) + "_" + r.media_b.slice(0, 8) + ".json", JSON.stringify(r.file, null, 1)) })]));
      };
      go.addEventListener("click", async () => {
        A.sync = { a: selA.value, b: selB.value, lag: lag.value, ws: ws.value, we: we.value };
        if (selA.value === selB.value) { toast(t("sound.same")); return; }
        go.disabled = true;
        const ra = A.recs.find((x) => x.id === selA.value), rb = A.recs.find((x) => x.id === selB.value);
        try { A.sync.result = await api("POST", "audio/sync", { id_a: selA.value, id_b: selB.value, max_lag_s: lag.value, start_s: ws.value || null, end_s: we.value || null,
          clock_a: ra.sensor, clock_b: rb.sensor }); showRes(); }
        catch (e) { fail(e); } finally { go.disabled = false; }
      });
      kids.push(el("div", { class: "spacer" }), el("div", { class: "card" }, [el("h2", { i18n: "sound.sync" }), el("p", { class: "small muted", i18n: "sound.sync_note" }),
        el("div", { class: "pair" }, [field("sound.sync_a", selA), field("sound.sync_b", selB), field("sound.max_lag", lag), field("sound.sync_from", ws, "sound.sync_window"), field("sound.sync_to", we)]),
        el("div", { class: "btn-row" }, [go]), res]));
      showRes();
    }
    out.replaceChildren(...kids);
  }

  // ------------------------------------------------------------------ dialogs, data tables, files (0.12)
  // Dialogs are part of the page (a <dialog> element), never the browser's prompt boxes: they can say what a
  // field is for, require it, and work alike in a browser and in the program's own window.
  const NATIVE = (document.querySelector('meta[name="geowork-native"]') || {}).content === "1";
  function dialog(opts) {
    return new Promise((resolve) => {
      const d = el("dialog", { class: "modal", "aria-labelledby": "dlg-title" });
      const inputs = {};
      const rows = (opts.fields || []).map((f) => {
        let input;
        if (f.type === "textarea") input = el("textarea", { class: "input wide", rows: String(f.rows || 3) });
        else if (f.type === "select") input = select(f.options, f.value);
        else if (f.type === "checks") {
          input = el("div", { class: "checks", role: "group", "aria-label": t(f.label) }, f.options.map(([v, k]) => el("label", { class: "field inline" }, [
            el("input", { type: "checkbox", value: v, checked: (f.value || []).includes(v) ? "" : null }), el("span", { text: t(k) })])));
        } else input = el("input", { type: f.type || "text", class: "input wide", autocomplete: f.type === "password" ? "new-password" : "off" });
        if (f.type !== "checks" && f.type !== "select" && f.value !== undefined && f.value !== null) input.value = f.value;
        if (f.type !== "checks") input.setAttribute("aria-label", t(f.label));
        if (f.placeholder) input.placeholder = t(f.placeholder);
        inputs[f.name] = input;
        const fld = field(f.label, input, f.note);
        if (f.browse && NATIVE) fld.appendChild(browseButton(input, f.browse));
        return fld;
      });
      const err = el("p", { class: "err-text small", role: "alert", hidden: true });
      const ok = el("button", { class: "btn" + (opts.danger ? " btn-danger" : ""), type: "submit", text: t(opts.confirm || "dlg.ok") });
      const cancel = el("button", { class: "btn btn-ghost", type: "button", text: t("dlg.cancel") });
      const form = el("form", { method: "dialog", novalidate: "" }, [el("h2", { id: "dlg-title", text: opts.title }),
        opts.note ? el("p", { class: "muted small", text: opts.note }) : null, ...rows, err, el("div", { class: "btn-row modal-actions" }, [cancel, ok])]);
      d.append(form); document.body.append(d);
      const finish = (v) => { d.close(); d.remove(); resolve(v); };
      cancel.addEventListener("click", () => finish(null));
      d.addEventListener("cancel", (e) => { e.preventDefault(); finish(null); });
      form.addEventListener("submit", (e) => {
        e.preventDefault();
        const vals = {};
        for (const f of opts.fields || []) {
          const i = inputs[f.name];
          vals[f.name] = f.type === "checks" ? Array.from(i.querySelectorAll("input:checked")).map((x) => x.value) : i.value;
          const empty = f.type === "checks" ? !vals[f.name].length : !String(vals[f.name]).trim();
          if (f.required && empty) { err.textContent = t("dlg.required", { field: t(f.label) }); err.hidden = false; (f.type === "checks" ? i.querySelector("input") : i).focus(); return; }
        }
        const problem = opts.check ? opts.check(vals) : null;
        if (problem) { err.textContent = problem; err.hidden = false; return; }
        finish(vals);
      });
      d.showModal();
      const first = form.querySelector("input, textarea, select");
      if (first) first.focus();
    });
  }
  // The reason recorded with an action: "" when left empty, null when the person cancels.
  async function reason(titleKey, required) {
    const v = await dialog({ title: t(titleKey), fields: [{ name: "why", label: "work.justification", type: "textarea", required: !!required, note: required ? null : "work.justification_note" }],
      confirm: "dlg.record" });
    return v === null ? null : v.why.trim();
  }
  // A table that sorts by any column and filters as you type (and, with opts.select, lets rows be chosen).
  function dataTable(columns, rows, opts) {
    opts = opts || {};
    let key = opts.sort === undefined ? null : opts.sort, dir = opts.dir || 1, needle = "";
    const chosen = new Set();
    const value = (c, r) => (c.sortValue ? c.sortValue(r) : c.get ? c.get(r) : r[c.id]);
    const text = (c, r) => { const v = c.get ? c.get(r) : r[c.id]; return v === null || v === undefined ? "" : String(v); };
    const body = el("tbody");
    const count = el("span", { class: "muted small" });
    const heads = columns.map((c, i) => {
      const th = el("th", { scope: "col" }, [el("button", { class: "th-sort", type: "button", text: t(c.key) })]);
      th.firstChild.addEventListener("click", () => { dir = key === i ? -dir : 1; key = i; draw(); });
      return th;
    });
    function draw() {
      let shown = rows.filter((r) => !needle || columns.some((c) => text(c, r).toLowerCase().includes(needle)));
      if (key !== null) {
        const c = columns[key];
        shown = shown.slice().sort((a, b) => { const x = value(c, a), y = value(c, b);
          return (typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y), S.locale, { numeric: true })) * dir; });
      }
      heads.forEach((h, i) => h.setAttribute("aria-sort", key === i ? (dir > 0 ? "ascending" : "descending") : "none"));
      body.replaceChildren(...shown.map((r) => {
        const cells = columns.map((c) => { const v = c.render ? c.render(r) : null;
          return el("td", { class: c.num ? "num" : (c.cls || null) }, v ? [v] : [text(c, r)]); });
        if (opts.select) {
          const id = opts.select(r), box = el("input", { type: "checkbox", "aria-label": t("table.choose"), checked: chosen.has(id) ? "" : null, disabled: id === null ? "" : null });
          box.addEventListener("change", () => { if (box.checked) chosen.add(id); else chosen.delete(id); });
          cells.unshift(el("td", {}, [box]));
        }
        return el("tr", {}, cells);
      }));
      count.textContent = t("table.count", { n: shown.length, total: rows.length });
    }
    const head = el("tr", {}, (opts.select ? [el("th", { scope: "col", text: "" })] : []).concat(heads));
    const kids = [];
    if (opts.filter !== false) {
      const f = el("input", { type: "search", class: "input table-filter", placeholder: t("table.filter"), "aria-label": t("table.filter"), "aria-keyshortcuts": "/" });
      f.addEventListener("input", () => { needle = f.value.trim().toLowerCase(); draw(); });
      kids.push(el("div", { class: "table-tools" }, [f, count, ...(opts.tools || [])]));
    }
    kids.push(el("div", { class: "table-wrap", tabindex: "0" }, [el("table", {}, [el("thead", {}, [head]), body])]));
    draw();
    const node = el("div", { class: "data-table" }, kids);
    node.chosen = () => Array.from(chosen);
    return node;
  }
  // "Browse..." beside a path field, in the program's own window only: the operating system's dialog.
  function browseButton(input, kind) {
    const b = el("button", { class: "btn btn-ghost btn-small", type: "button", i18n: "files.browse" });
    b.addEventListener("click", async () => {
      try { const r = await api("POST", "native/pick", { kind }); if (r.paths.length) { input.value = r.paths.join("\n"); input.dispatchEvent(new Event("change")); } }
      catch (e) { fail(e); }
    });
    return b;
  }
  async function pickPaths(kind) {
    try { return (await api("POST", "native/pick", { kind })).paths; } catch (e) { fail(e); return []; }
  }
  // Files dropped on the program's window arrive with their full paths (ui.window); each page decides what to do.
  window.addEventListener("geowork-drop", (e) => { if (S.onDrop && Array.isArray(e.detail) && e.detail.length) S.onDrop(e.detail); });
  // Commands from the program's menus (ui.window).
  window.GeoWork = { command(name) {
    if (["overview", "simulator", "calibration", "geodesy", "reference", "media", "sound", "cases", "methods"].includes(name)) { location.hash = "#/" + name; return; }
    if (name === "open_case") { location.hash = "#/cases"; setTimeout(() => { const b = document.querySelector('[data-action="browse-case"]') || document.querySelector('input[aria-label="' + t("cases.path") + '"]'); if (b) (b.click ? b.click() : b.focus()); }, 50); return; }
    if (name === "theme") { const s = document.getElementById("theme-select"); s.value = s.value === "dark" ? "light" : "dark"; s.dispatchEvent(new Event("change")); return; }
    if (name === "technical") { const s = document.getElementById("mode-select"); s.value = s.value === "technical" ? "plain" : "technical"; s.dispatchEvent(new Event("change")); return; }
    if (name === "palette") openPalette();
    if (name === "shortcuts") openShortcuts();
    if (name === "pending") checkPending();
  } };

  // A path given when the program started, or by launching it again: a file association, the folder menu or
  // --open (0.14, UI-19). The server holds it until the page takes it, once.
  async function checkPending() {
    let r;
    try { r = await api("GET", "pending"); } catch (e) { return; }
    const o = r && r.open;
    if (!o) return;
    if (o.kind === "backup") { S.pendingRestore = o.path; if (S.page === "cases") render(); else location.hash = "#/cases"; return; }
    if (o.kind === "case" || o.kind === "folder") { openRecent(o.path); return; }
    toast(t(o.kind === "missing" ? "open.missing" : "open.unknown", { path: o.path }), "error");
  }
  window.addEventListener("focus", () => checkPending());

  // ------------------------------------------------------------------ keyboard shortcuts (0.14)
  // One table drives both the keys and the help overlay. Single keys act only when no text field has the
  // focus and no dialog is open, so typing is never taken over; Ctrl/Cmd+K works everywhere.
  const PAGE_KEYS = { o: "overview", w: "simulator", l: "calibration", g: "geodesy", r: "reference", m: "media", s: "sound", c: "cases", h: "methods", p: "settings" };
  const caseOpen = () => S.page === "cases" && S.work && S.caseResult && S.caseResult.path === S.work.path;
  const caseTabs = () => CASE_TABS.filter((x) => x !== "dp" || (S.work && S.work.allowed.includes("data_protection")));
  const caseAction = (a) => CASE_ACTIONS.find((x) => x[0] === a);
  const SHORTCUTS = [
    { group: "keys.general", keys: ["Ctrl", "K"], mac: ["\u2318", "K"], label: "keys.palette" },
    { group: "keys.general", keys: ["?"], label: "keys.help", key: "?", run: () => openShortcuts() },
    { group: "keys.general", keys: ["t"], label: "palette.theme", key: "t", run: () => window.GeoWork.command("theme") },
    { group: "keys.general", keys: ["/"], label: "keys.filter", key: "/", run: () => { const f = document.querySelector("#main .table-filter"); if (f) { f.focus(); f.select(); return true; } return false; } },
    { group: "keys.general", keys: ["Esc"], label: "keys.escape" },
    ...Object.entries(PAGE_KEYS).map(([k, page]) => ({ group: "keys.pages", keys: ["g", k], label: "nav." + page, seq: k, run: () => { location.hash = "#/" + page; } })),
    { group: "keys.case", keys: ["1", "\u2013", "8"], label: "keys.sections", when: caseOpen },
    { group: "keys.case", keys: ["n"], label: "palette.note", key: "n", when: () => caseOpen() && S.work.allowed.includes("note"), run: () => caseSection("summary", caseAction("note")[3]) },
    { group: "keys.case", keys: ["a"], label: "palette.add_evidence", key: "a", when: () => caseOpen() && S.work.allowed.includes("ingest"), run: () => caseSection("evidence", caseAction("ingest")[3]) },
  ];
  const typing = (n) => n && (n.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(n.tagName));
  let gPending = 0;
  document.addEventListener("keydown", (e) => {
    if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
    if (typing(e.target) || document.querySelector("dialog[open]")) { gPending = 0; return; }
    const k = e.key;
    if (gPending && Date.now() - gPending < 1500) {
      gPending = 0;
      const hit = SHORTCUTS.find((x) => x.seq === k.toLowerCase());
      if (hit) { e.preventDefault(); hit.run(); }
      return;
    }
    gPending = 0;
    if (k === "g") { gPending = Date.now(); e.preventDefault(); return; }
    if (/^[1-9]$/.test(k) && caseOpen()) {
      const tb = caseTabs()[Number(k) - 1];
      if (tb) { e.preventDefault(); caseSection(tb); const b = document.querySelector('#main [role="tab"][data-tab="' + tb + '"]'); if (b) setTimeout(() => { const x = document.querySelector('#main [role="tab"][data-tab="' + tb + '"]'); if (x) x.focus(); }, 0); }
      return;
    }
    const hit = SHORTCUTS.find((x) => x.key === k && (!x.when || x.when()));
    if (hit && hit.run() !== false) e.preventDefault();
  });
  function openShortcuts() {
    if (document.querySelector("dialog.shortcuts")) return;
    const mac = /Mac|iPhone|iPad/.test(navigator.platform || "");
    const groups = [];
    for (const x of SHORTCUTS) { let g = groups.find((y) => y.key === x.group); if (!g) groups.push(g = { key: x.group, rows: [] }); g.rows.push(x); }
    const keycaps = (ks) => el("span", { class: "keys" }, ks.map((k) => (k === "\u2013" ? el("span", { class: "muted", text: " \u2013 " }) : el("kbd", { text: k }))));
    const body = groups.map((g) => el("section", { class: "keys-group" }, [el("h3", { i18n: g.key }),
      el("table", { class: "keys-table" }, [el("tbody", {}, g.rows.map((x) => el("tr", {}, [el("th", { scope: "row" }, [keycaps(mac && x.mac ? x.mac : x.keys)]), el("td", { text: t(x.label) })])))])]));
    const d = el("dialog", { class: "modal shortcuts", "aria-labelledby": "keys-title" }, [el("h2", { id: "keys-title", i18n: "keys.title" }),
      el("p", { class: "muted small", i18n: "keys.note" }), el("div", { class: "keys-grid" }, body),
      el("div", { class: "btn-row" }, [el("button", { class: "btn", type: "button", i18n: "dlg.close", onclick: () => { d.close(); d.remove(); } })])]);
    d.addEventListener("cancel", () => d.remove());
    document.body.append(d); d.showModal();
    d.querySelector("button").focus();
  }

  // ------------------------------------------------------------------ command palette (Ctrl+K)
  // One box over pages, recent cases, display switches and the open case's sections and actions. Case actions
  // are offered only where the signed-in person's roles allow them, and run by pressing the same button on
  // the page that a mouse user would press, so there is one code path and the server checks roles as always.
  const PAGE_NAMES = ["overview", "simulator", "calibration", "geodesy", "reference", "media", "sound", "cases", "methods", "settings"];
  const CASE_ACTIONS = [            // [allowed action, section, label, what to press or focus on the page]
    ["note", "summary", "palette.note", { focus: () => 'textarea[aria-label="' + t("work.note_text") + '"]' }],
    ["checkpoint", "summary", "work.checkpoint", { press: "work.checkpoint" }],
    ["ingest", "evidence", "palette.add_evidence", { press: () => (NATIVE ? "evidence.add_files" : null), focus: () => 'textarea[aria-label="' + t("evidence.path") + '"]' }],
    ["analyse", "analyses", "analyses.run", { focus: () => 'select[aria-label="' + t("analyses.scenario") + '"]' }],
    ["claim", "claims", "work.claim_add", { focus: () => 'textarea[aria-label="' + t("work.statement") + '"]' }],
    ["manage_people", "people", "people.add", { press: "people.add" }],
    ["export", "export", "work.export_title", { focus: () => 'input[aria-label="' + t("work.export_folder") + '"]' }],
    ["backup", "export", "backup.make", { press: "backup.make" }],
    ["report", "export", "report.record", { press: "report.record" }],
    ["transfer", "export", "transfer.case_title", { press: "transfer.case_go" }],
  ];
  function paletteItems() {
    const items = PAGE_NAMES.map((p) => ({ group: t("palette.go"), label: t("nav." + p), run: () => { location.hash = "#/" + p; } }));
    for (const c of recentCases()) items.push({ group: t("palette.recent"), label: c.title || c.path, hint: c.path, run: () => openRecent(c.path) });
    const W = S.work;
    if (W && S.caseResult && S.caseResult.path === W.path) {
      const where = W.title || W.path;
      for (const tb of CASE_TABS.filter((x) => x !== "dp" || W.allowed.includes("data_protection")))
        items.push({ group: where, label: t("palette.section", { section: t("tab." + tb) }), run: () => caseSection(tb) });
      for (const [a, tb, key, how] of CASE_ACTIONS)
        if (W.allowed.includes(a)) items.push({ group: where, label: t(key), run: () => caseSection(tb, how) });
      items.push({ group: where, label: t("palette.close_case"), run: () => caseSection(S.caseTab, { press: "work.close" }) });
    }
    items.push({ group: t("palette.display"), label: t("palette.theme"), run: () => window.GeoWork.command("theme") },
      { group: t("palette.display"), label: t("palette.wording"), run: () => window.GeoWork.command("technical") });
    for (const l of S.locales || []) if (l.tag !== S.locale)
      items.push({ group: t("palette.display"), label: t("palette.language", { name: l.native_name || l.name || l.tag }), run: () => { const s = document.getElementById("locale-select"); s.value = l.tag; s.dispatchEvent(new Event("change")); } });
    items.push({ group: t("palette.program"), label: t("keys.title"), run: () => openShortcuts() },
      { group: t("palette.program"), label: t("top.quit"), run: () => document.getElementById("quit-btn").click() });
    return items;
  }
  function openRecent(path) {
    S.casePath = path; S.autoInspect = true;
    if (S.page === "cases") render(); else location.hash = "#/cases";
  }
  // Show a section of the open case, then press a button or focus a field in it.
  function caseSection(tab, how) {
    S.caseTab = tab;
    if (S.page === "cases") render(); else location.hash = "#/cases";
    if (!how) return;
    let tries = 0;
    const step = () => {                                   // the section draws asynchronously after a route change
      const main = document.getElementById("main");
      const press = typeof how.press === "function" ? how.press() : how.press;
      const btn = press ? main.querySelector('[data-i18n="' + press + '"]') : null;
      const fld = !btn && how.focus ? main.querySelector(how.focus()) : null;
      if (btn) { btn.click(); return; }
      if (fld) { fld.focus(); return; }
      if (++tries < 20) setTimeout(step, 50);
    };
    setTimeout(step, 0);
  }
  function paletteMatch(items, query) {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    return items.filter((x) => { const hay = (x.label + " " + x.group + " " + (x.hint || "")).toLowerCase(); return words.every((w) => hay.includes(w)); });
  }
  function openPalette() {
    if (document.querySelector("dialog.palette")) return;
    const back = document.activeElement;
    const all = paletteItems();
    const input = el("input", { type: "text", class: "input wide", role: "combobox", "aria-expanded": "true", "aria-controls": "palette-list",
      "aria-autocomplete": "list", "aria-label": t("palette.label"), placeholder: t("palette.placeholder"), autocomplete: "off", spellcheck: "false" });
    const list = el("ul", { id: "palette-list", role: "listbox", class: "palette-list", "aria-label": t("palette.label") });
    const count = el("p", { class: "sr-only", "aria-live": "polite" });
    const d = el("dialog", { class: "modal palette", "aria-label": t("palette.label") }, [input, list, count,
      el("p", { class: "muted small palette-keys", text: t("palette.keys") })]);
    let shown = [], at = 0;
    const done = (item) => { d.close(); d.remove(); if (item) item.run(); else if (back && back.focus) back.focus(); };
    const mark = () => {
      Array.from(list.children).forEach((li, i) => li.setAttribute("aria-selected", i === at ? "true" : "false"));
      const cur = list.children[at];
      if (cur) { input.setAttribute("aria-activedescendant", cur.id); cur.scrollIntoView({ block: "nearest" }); } else input.removeAttribute("aria-activedescendant");
    };
    const draw = () => {
      shown = paletteMatch(all, input.value).slice(0, 60); at = 0;
      let last = null;
      list.replaceChildren(...shown.map((x, i) => {
        const li = el("li", { id: "palette-" + i, role: "option", class: "palette-item" }, [
          x.group !== last ? el("span", { class: "palette-group", text: x.group }) : null,
          el("span", { class: "palette-label", text: x.label }), x.hint ? el("span", { class: "palette-hint mono", text: x.hint }) : null]);
        last = x.group;
        li.addEventListener("mousedown", (e) => e.preventDefault());
        li.addEventListener("click", () => done(x));
        li.addEventListener("mousemove", () => { if (at !== i) { at = i; mark(); } });
        return li;
      }));
      if (!shown.length) list.append(el("li", { class: "palette-empty muted", role: "presentation", text: t("palette.none") }));
      count.textContent = t("palette.count", { n: shown.length });
      mark();
    };
    input.addEventListener("input", draw);
    input.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown") { e.preventDefault(); if (shown.length) { at = (at + 1) % shown.length; mark(); } }
      else if (e.key === "ArrowUp") { e.preventDefault(); if (shown.length) { at = (at - 1 + shown.length) % shown.length; mark(); } }
      else if (e.key === "Home" && e.ctrlKey) { e.preventDefault(); at = 0; mark(); }
      else if (e.key === "End" && e.ctrlKey) { e.preventDefault(); at = Math.max(0, shown.length - 1); mark(); }
      else if (e.key === "Enter") { e.preventDefault(); if (shown[at]) done(shown[at]); }
    });
    d.addEventListener("cancel", (e) => { e.preventDefault(); done(null); });           // Escape
    d.addEventListener("click", (e) => { if (e.target === d) done(null); });             // a click outside the box
    document.body.append(d);
    d.showModal();
    draw();
    input.focus();
  }
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "k") { e.preventDefault(); openPalette(); }
  });

  // ------------------------------------------------------------------ recent cases
  const RECENT_FIELDS = ["path", "title", "user", "key_file", "keyring_id"];       // never a passphrase
  function recentCases() { return (S.settings && S.settings.recent) || []; }
  function remember(path, extra) {
    const list = recentCases(), old = Object.assign({ path }, list.find((x) => x.path === path) || {}, extra || {});
    const item = {};
    for (const k of RECENT_FIELDS) if (old[k]) item[k] = String(old[k]);
    saveSettings({ recent: [item].concat(list.filter((x) => x.path !== path)).slice(0, 8) });
  }
  function forget(path) { saveSettings({ recent: recentCases().filter((x) => x.path !== path) }); }

  // ------------------------------------------------------------------ cases: the case workspace (0.12)
  // Checking a case reads it without changing anything; opening it for work with the person's own key lets
  // them record in it, each action signed with that key and checked against their roles (UI-08, UI-10).
  const CASE_TABS = ["summary", "evidence", "analyses", "claims", "people", "history", "export", "dp"];
  function renderCases(main) {
    main.append(...header("cases"));
    const path = el("input", { type: "text", class: "input wide", value: S.casePath, placeholder: t("cases.path_placeholder"), "aria-label": t("cases.path") });
    const ws = el("div", {});
    const go = el("button", { class: "btn", type: "button", i18n: "cases.inspect" });
    const check = async (p) => {
      if (p !== undefined) path.value = p;
      S.casePath = path.value.trim(); go.disabled = true;
      try {
        S.caseResult = await api("POST", "cases/inspect", { path: S.casePath });
        if (S.work && S.work.path !== S.caseResult.path) await closeWork();
        remember(S.caseResult.path, { title: S.caseResult.title });
        drawWorkspace(ws, recentBox);
      } catch (e) { fail(e); } finally { go.disabled = false; }
    };
    go.addEventListener("click", () => check());
    path.addEventListener("keydown", (e) => { if (e.key === "Enter") check(); });
    const controls = [field("cases.path", path), go];
    if (NATIVE) {
      const b = el("button", { class: "btn btn-ghost", type: "button", i18n: "files.browse", "data-action": "browse-case" });
      b.addEventListener("click", async () => { const p = await pickPaths("folder"); if (p.length) check(p[0]); });
      controls.splice(1, 0, b);
    }
    const restore = el("button", { class: "btn btn-ghost btn-small", type: "button", i18n: "restore.open" });
    restore.addEventListener("click", () => restoreDialog(check));
    const recentBox = el("div", { class: "recent" });
    const drawRecent = () => {
      const list = recentCases();
      recentBox.replaceChildren(...(list.length ? [el("span", { class: "muted small", i18n: "cases.recent" })].concat(list.map((x) =>
        el("span", { class: "recent-item" }, [el("button", { class: "linkish", type: "button", title: x.path, text: x.title || x.path, onclick: () => check(x.path) }),
          el("button", { class: "icon-btn", type: "button", "aria-label": t("cases.forget"), title: t("cases.forget"), text: "×", onclick: () => { forget(x.path); drawRecent(); } })]))) : []));
    };
    recentBox.redraw = drawRecent; drawRecent();
    main.append(el("div", { class: "card" }, [el("div", { class: "controls" }, controls), recentBox,
      el("div", { class: "btn-row" }, [el("p", { class: "muted small grow", i18n: "cases.readonly" }), restore])]), el("div", { class: "spacer" }), ws);
    S.onDrop = async (paths) => {
      if (S.work && S.caseResult && S.work.allowed.includes("ingest")) { S.caseTab = "evidence"; drawWorkspace(ws, recentBox); await ingestPaths(paths, ws, recentBox); }
      else if (paths.length === 1) check(paths[0]);
    };
    if (S.pendingRestore) { const b = S.pendingRestore; S.pendingRestore = null; restoreDialog(check, b); }
    if (S.autoInspect) { S.autoInspect = false; check(S.casePath); }
    else if (S.caseResult) drawWorkspace(ws, recentBox);
  }
  async function closeWork() {
    if (!S.work) return;
    try { await api("POST", "session/close", { session: S.work.session }); } catch (e) { /* already closed */ }
    S.work = null; drawStatus();
  }
  async function signIn(ws, recentBox) {
    const r = S.caseResult, prev = recentCases().find((x) => x.path === r.path) || {};
    const v = await dialog({ title: t("work.open_title", { title: r.title || r.path }), note: t("work.note"), confirm: "work.open", fields: [
      { name: "file", label: "work.key_file", value: prev.key_file || "", placeholder: "work.key_file_placeholder", browse: "open", note: "work.key_or_store" },
      { name: "user", label: "work.user_id", value: prev.user || "", placeholder: "work.user_placeholder" },
      { name: "kid", label: "work.keyring_id", value: prev.keyring_id || "" },
      { name: "pass", label: "work.passphrase", type: "password" },
      { name: "vpass", label: "work.vault_passphrase", type: "password", note: "work.vault_note" }],
      check: (x) => (!x.kid.trim() && !(x.file.trim() && x.user.trim()) ? t("work.key_needed") : null) });
    if (!v) return;
    const key = v.kid.trim() ? { keyring_id: v.kid.trim(), passphrase: v.pass } : { file: v.file.trim(), user_id: v.user.trim(), passphrase: v.pass };
    try {
      const o = await api("POST", "session/open", { path: r.path, key, vault_passphrase: v.vpass });
      S.work = { session: o.session, user: o.user_id, roles: o.roles, allowed: o.allowed, path: o.path, title: o.title, idle_limit_s: o.idle_limit_s, touched: Date.now() };
      remember(o.path, { title: o.title, user: o.user_id, key_file: v.kid.trim() ? "" : v.file.trim(), keyring_id: v.kid.trim() });
      const st = await api("POST", "session/state", { session: o.session });
      S.caseResult = st.state; drawWorkspace(ws, recentBox); drawStatus();
    } catch (e) { fail(e); }
  }
  // Record an action in the open case; the server checks the person's roles and returns the case's new state.
  const LONG_ACTIONS = ["export", "backup", "report", "analyse", "transfer.objects", "dp.apply_retention"];
  async function act(action, body, ws, recentBox, quiet) {
    const job = LONG_ACTIONS.includes(action) ? busy(t("busy." + action)) : null;
    try {
      const r = await api("POST", "session/" + action, Object.assign({ session: S.work.session }, body));
      Object.assign(S.work, { roles: r.roles, allowed: r.allowed });
      S.caseResult = r.state; drawWorkspace(ws, recentBox);
      if (job) job.end(quiet ? null : t("work.done"));
      else if (!quiet) toast(t("work.done"), "ok");
      return r.result;
    } catch (e) {
      if (job) job.end();
      if (e.code === "session_unknown") { S.work = null; drawWorkspace(ws, recentBox); drawStatus(); }
      fail(e); return null;
    }
  }
  // Hand the whole case over (it then lives in the new folder and closes here) or copy it.
  async function handOver(v, W, doAct) {
    const job = busy(t("busy.transfer.case"));
    try {
      const r = await api("POST", "session/transfer.case", { session: W.session, dest: v.dest.trim(), mode: v.mode, justification: v.why });
      job.end();
      if (r.closed) {
        const old = recentCases().find((x) => x.path === W.path) || {};
        forget(W.path);
        remember(r.result.dest, { title: old.title || W.title, user: old.user, key_file: old.key_file, keyring_id: old.keyring_id });
        S.work = null; S.caseResult = null; S.casePath = r.result.dest;
        toast(t("transfer.handed", { path: r.result.dest }), "ok");
        render();
      } else {
        Object.assign(S.work, { roles: r.roles, allowed: r.allowed }); S.caseResult = r.state;
        toast(t("transfer.copied", { path: r.result.dest }), "ok");
        render();
      }
    } catch (e) { job.end(); fail(e); }
  }
  async function ingestPaths(paths, ws, recentBox) {
    const bar = document.querySelector(".ingest-progress");
    let done = 0, added = 0;
    const job = busy(t("evidence.adding", { n: 1, total: paths.length }));
    for (const p of paths) {
      job.update(t("evidence.adding", { n: done + 1, total: paths.length }));
      if (bar) { bar.hidden = false; bar.querySelector("progress").value = done / paths.length; bar.querySelector("span").textContent = t("evidence.adding", { n: done + 1, total: paths.length }); }
      try {
        const r = await api("POST", "session/ingest", { session: S.work.session, paths: [p] });
        added += r.result.added.length; S.caseResult = r.state;
      } catch (e) { fail(e); }
      done += 1;
    }
    S.caseTab = "evidence"; drawWorkspace(ws, recentBox);
    job.end(t("evidence.added", { n: added }));
  }
  function restoreDialog(check, backup) {
    dialog({ title: t("restore.title"), note: t("restore.note"), confirm: "restore.go", fields: [
      { name: "backup", label: "restore.backup", required: true, browse: "open", value: backup || "" },
      { name: "dest", label: "restore.dest", required: true, browse: "folder", note: "restore.dest_note" },
      { name: "pass", label: "restore.passphrase", type: "password", required: true },
      { name: "vpass", label: "work.vault_passphrase", type: "password", note: "work.vault_note" }] }).then(async (v) => {
      if (!v) return;
      const job = busy(t("busy.restore"));
      try {
        const r = await api("POST", "cases/restore", { backup: v.backup, dest: v.dest, passphrase: v.pass, vault_passphrase: v.vpass });
        job.end(t("restore.done", { outcome: t("outcome." + String(r.outcome).toLowerCase()) }));
        check(r.path);
      } catch (e) { job.end(); fail(e); }
    });
  }
  function roleChips(roles) { return el("span", { class: "chips" }, roles.map((x) => el("span", { class: "chip neutral", text: t("role." + x) }))); }
  function drawWorkspace(ws, recentBox) {
    if (recentBox && recentBox.redraw) recentBox.redraw();
    const r = S.caseResult, W = S.work && S.work.path === r.path ? S.work : null;
    const can = (a) => !!W && W.allowed.includes(a);
    const redraw = () => drawWorkspace(ws, recentBox);
    const doAct = (a, b, quiet) => act(a, b, ws, recentBox, quiet);
    const outcome = String(r.outcome).toLowerCase(), cls = { pass: "ok", warn: "warn", fail: "fail" }[outcome] || "warn";
    // the case header: what case, is it intact, who is working on it
    const who = W ? el("div", { class: "case-who" }, [el("span", { class: "muted small", text: t("work.as_short") }), el("strong", { text: W.user }), roleChips(W.roles),
      el("button", { class: "btn btn-ghost btn-small", type: "button", i18n: "work.close", onclick: async () => { await closeWork(); redraw(); } })])
      : el("div", { class: "case-who" }, [el("button", { class: "btn", type: "button", i18n: "work.open", onclick: () => signIn(ws, recentBox) })]);
    const head = el("div", { class: "card case-head" }, [el("div", { class: "case-id" }, [
      el("h2", { class: "case-title", text: r.title || t("cases.untitled") }),
      el("div", { class: "btn-row" }, [el("span", { class: "chip " + cls, text: t("outcome." + outcome) }), r.vault_locked ? el("span", { class: "chip warn", i18n: "cases.locked" }) : null,
        el("span", { class: "muted small mono break", text: r.path })])]), who]);
    // tabs
    const tabs = CASE_TABS.filter((x) => x !== "dp" || can("data_protection"));
    if (!tabs.includes(S.caseTab)) S.caseTab = "summary";
    const counts = { evidence: r.objects.length, claims: (r.claims || []).length, people: (r.members || []).length, history: (r.history || []).length,
      analyses: r.objects.filter((o) => String(o.roles).includes("model_run")).length };
    const bar = el("div", { class: "tabs", role: "tablist", "aria-label": t("cases.sections") }, tabs.map((x) => {
      const b = el("button", { class: "tab" + (x === S.caseTab ? " active" : ""), type: "button", role: "tab", "aria-selected": x === S.caseTab ? "true" : "false", "data-tab": x,
        "aria-keyshortcuts": W && tabs.indexOf(x) < 9 ? String(tabs.indexOf(x) + 1) : null },
        [el("span", { text: t("tab." + x) }), counts[x] !== undefined ? el("span", { class: "tab-count", text: String(counts[x]) }) : null]);
      b.addEventListener("click", () => { S.caseTab = x; redraw(); });
      return b;
    }));
    bar.addEventListener("keydown", (e) => {        // arrow keys move between tabs, as in a native tab control
      if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
      const i = tabs.indexOf(S.caseTab) + (e.key === "ArrowRight" ? 1 : -1);
      S.caseTab = tabs[(i + tabs.length) % tabs.length]; redraw();
      const n = ws.querySelector('.tab[data-tab="' + S.caseTab + '"]'); if (n) n.focus();
    });
    const panel = el("div", { class: "tab-panel", role: "tabpanel" });
    ({ summary: panelSummary, evidence: panelEvidence, analyses: panelAnalyses, claims: panelClaims, people: panelPeople, history: panelHistory,
      export: panelExport, dp: panelDP })[S.caseTab](panel, r, W, can, doAct, redraw, ws, recentBox);
    ws.replaceChildren(head, bar, panel);
  }
  function panelSummary(panel, r, W, can, doAct) {
    if (can("note") || can("checkpoint")) {     // notes and checkpoints, as before 0.12
      const txt = el("textarea", { class: "input wide", rows: "2", "aria-label": t("work.note_text") });
      const row = [];
      if (can("note")) row.push(el("button", { class: "btn", type: "button", i18n: "work.note_add", onclick: async () => {
        if (!txt.value.trim()) { txt.focus(); toast(t("dlg.required", { field: t("work.note_text") })); return; }
        const res = await doAct("note", { text: txt.value }, true);
        if (res) toast(t("work.note_added", { seq: res.seq }));
      } }));
      if (can("checkpoint")) row.push(el("button", { class: "btn btn-ghost", type: "button", i18n: "work.checkpoint", onclick: async () => {
        const res = await doAct("checkpoint", {}, true);
        if (res) toast(t("work.checkpoint_made", { seq: res.seq }));
      } }));
      panel.append(el("div", { class: "card" }, [el("h2", { i18n: "work.note_title" }), can("note") ? field("work.note_text", txt) : null,
        el("div", { class: "btn-row" }, row)]), el("div", { class: "spacer" }));
    }
    panel.append(el("div", { class: "card" }, [el("h2", { i18n: "cases.verification" }),
      r.findings.length ? el("ul", { class: "issues" }, r.findings.map((f) => el("li", {}, [el("span", { class: "lvl " + f.level.toLowerCase(), text: f.level }),
        el("span", { text: (f.seq !== null ? "#" + f.seq + "  " : "") + f.code + ": " + f.message })]))) : el("p", { class: "ok-text", i18n: "cases.no_findings" })]),
      el("div", { class: "spacer" }), claimsMapCard(r.claims_map || { nodes: [], edges: [] }));
  }
  function panelEvidence(panel, r, W, can, doAct, redraw, ws, recentBox) {
    const tools = [];
    if (can("ingest")) {
      if (NATIVE) {
        tools.push(el("button", { class: "btn", type: "button", i18n: "evidence.add_files", onclick: async () => { const p = await pickPaths("open_many"); if (p.length) ingestPaths(p, ws, recentBox); } }),
          el("button", { class: "btn btn-ghost", type: "button", i18n: "evidence.add_folder", onclick: async () => { const p = await pickPaths("folder"); if (p.length) ingestPaths(p, ws, recentBox); } }));
      } else {
        const p = el("textarea", { class: "input wide", rows: "2", placeholder: t("evidence.path_placeholder"), "aria-label": t("evidence.path") });
        tools.push(field("evidence.path", p), el("button", { class: "btn", type: "button", i18n: "evidence.add", onclick: () => { const v = p.value.split("\n").map((x) => x.trim()).filter(Boolean); if (v.length) ingestPaths(v, ws, recentBox); } }));
      }
    }
    const prog = el("div", { class: "ingest-progress", hidden: true }, [el("progress", { max: "1", value: "0" }), el("span", { class: "small muted" })]);
    const canSend = can("transfer");
    const evidenceTable = dataTable([{ key: "col.names", get: (o) => o.names || "", cls: "break" }, { key: "col.sha256", cls: "mono", get: (o) => o.sha256.slice(0, 16), sortValue: (o) => o.sha256 },
      { key: "col.roles", id: "roles" }, { key: "col.methods", id: "methods" }, { key: "col.status", id: "status" }, { key: "col.integrity", id: "integrity" },
      { key: "col.derivations", num: true, id: "derivations", sortValue: (o) => Number(o.derivations) }, { key: "col.last_use", id: "last_use_utc" }], r.objects,
      canSend ? { select: (o) => (o.status === "live" ? o.sha256 : null) } : {});
    const sendBtn = canSend ? el("button", { class: "btn btn-ghost", type: "button", i18n: "transfer.send_chosen" }) : null;
    if (sendBtn) tools.push(sendBtn);
    panel.append(el("div", { class: "card" }, [el("h2", { i18n: "tab.evidence" }),
      can("ingest") ? el("p", { class: "muted small", i18n: NATIVE ? "evidence.note_native" : "evidence.note_browser" }) : el("p", { class: "muted small", i18n: W ? "evidence.no_role" : "evidence.open_to_add" }),
      tools.length ? el("div", { class: "controls" }, tools) : null, prog,
      r.inventory_error ? el("p", { class: "err-text", text: r.inventory_error }) : null,
      evidenceTable]));
    if (sendBtn) sendBtn.addEventListener("click", () => sendObjects(evidenceTable.chosen(), W, can, doAct));
  }
  // Send chosen objects to another case. The other case is opened with the person's key for this transfer only.
  async function sendObjects(shas, W, can, doAct) {
    if (!shas.length) { toast(t("transfer.choose_first")); return; }
    const prev = recentCases().find((x) => x.path === W.path) || {};
    const fields = [
      { name: "dest", label: "transfer.dest_case", required: true, browse: "folder", note: "transfer.dest_case_note" },
      { name: "file", label: "work.key_file", value: prev.key_file || "", browse: "open", note: "work.key_or_store" },
      { name: "user", label: "work.user_id", value: W.user },
      { name: "kid", label: "work.keyring_id", value: prev.keyring_id || "" },
      { name: "pass", label: "work.passphrase", type: "password" },
      { name: "vpass", label: "work.vault_passphrase", type: "password", note: "work.vault_note" }];
    if (W.roles.includes("case_lead")) fields.push({ name: "move", label: "transfer.how", type: "checks", options: [["move", "transfer.move"]], note: "transfer.move_note" });
    fields.push({ name: "why", label: "work.justification", type: "textarea", required: true });
    const v = await dialog({ title: t("transfer.send_title", { n: shas.length }), note: t("transfer.send_note"), confirm: "transfer.send", fields,
      check: (x) => (!x.kid.trim() && !(x.file.trim() && x.user.trim()) ? t("work.key_needed") : null) });
    if (!v) return;
    const key = v.kid.trim() ? { keyring_id: v.kid.trim(), passphrase: v.pass } : { file: v.file.trim(), user_id: v.user.trim(), passphrase: v.pass };
    const res = await doAct("transfer.objects", { objects: shas, destination: { path: v.dest.trim(), key, vault_passphrase: v.vpass },
      move: (v.move || []).includes("move"), justification: v.why }, true);
    if (res) toast(t(res.moved ? "transfer.moved" : "transfer.sent", { n: res.count, path: res.to_path }));
  }
  function panelAnalyses(panel, r, W, can, doAct) {
    const runs = r.objects.filter((o) => String(o.roles).includes("model_run"));
    const kids = [el("h2", { i18n: "tab.analyses" }), el("p", { class: "muted small", i18n: "analyses.note" })];
    if (can("analyse")) {
      const cands = r.objects.filter((o) => o.status === "live" && /\.json$/i.test(o.names || "") && String(o.roles).includes("original"));
      if (cands.length) {
        const pick = el("select", { class: "select", "aria-label": t("analyses.scenario") }, cands.map((o) => el("option", { value: o.sha256, text: (o.names || "") + " · " + o.sha256.slice(0, 12) })));
        const go = el("button", { class: "btn", type: "button", i18n: "analyses.run" });
        go.addEventListener("click", async () => {
          const why = await reason("analyses.run"); if (why === null) return;
          go.disabled = true; go.classList.add("busy");
          const res = await doAct("analyse", { sha256: pick.value, justification: why }, true);
          if (res) toast(t("analyses.done", { run: res.model_run }));
        });
        kids.push(el("div", { class: "controls" }, [field("analyses.scenario", pick), go]));
      } else kids.push(el("p", { class: "muted", i18n: "analyses.none_to_run" }));
    }
    kids.push(runs.length ? dataTable([{ key: "col.sha256", cls: "mono", get: (o) => o.sha256.slice(0, 16) }, { key: "col.derivations", num: true, id: "derivations" },
      { key: "col.last_use", id: "last_use_utc" }], runs, { filter: false }) : el("p", { class: "muted", i18n: "analyses.none" }));
    panel.append(el("div", { class: "card" }, kids));
  }
  function panelClaims(panel, r, W, can, doAct) {
    if (can("claim")) {
      const stmt = el("textarea", { class: "input wide", rows: "2", "aria-label": t("work.statement") });
      const band = select(["remote", "unlikely", "realistic_possibility", "likely", "highly_likely", "almost_certain"].map((b) => [b, "band." + b]), "likely");
      const runs = el("select", { class: "select", multiple: true, size: "3", "aria-label": t("work.runs") });
      api("POST", "session/runs", { session: W.session }).then((x) => x.result.runs.forEach((id) => runs.appendChild(el("option", { value: id, text: id })))).catch(fail);
      const add = el("button", { class: "btn", type: "button", i18n: "work.claim_add" });
      add.addEventListener("click", async () => {
        const why = await reason("work.claim_add"); if (why === null) return;
        doAct("claim.create", { statement: stmt.value, band: band.value, runs: Array.from(runs.selectedOptions).map((o) => o.value), justification: why });
      });
      panel.append(el("div", { class: "card" }, [el("h2", { i18n: "work.claim_title" }), field("work.statement", stmt),
        el("div", { class: "pair" }, [field("work.band", band), field("work.runs", runs, "work.runs_note")]), add]), el("div", { class: "spacer" }));
    }
    const actions = (c) => {
      if (!W) return [];
      const btns = [];
      const btn = (key, fn) => el("button", { class: "btn btn-ghost btn-small", type: "button", i18n: key, onclick: fn });
      if (c.status === "draft" && can("claim")) {
        btns.push(btn("work.submit", async () => { const why = await reason("work.submit"); if (why !== null) doAct("claim.submit", { claim: c.lineage, justification: why }); }));
        btns.push(btn("work.withdraw", async () => { const why = await reason("work.withdraw_prompt", true); if (why) doAct("claim.withdraw", { claim: c.lineage, reason: why }); }));
      }
      if (c.status === "under_review" && can("review") && c.author !== W.user) {
        btns.push(btn("work.review", async () => {
          const v = await dialog({ title: t("work.review"), note: c.statement, confirm: "dlg.record", fields: [
            { name: "outcome", label: "col.outcome", type: "select", value: "approved", options: [["approved", "review.approved"], ["changes_requested", "review.changes_requested"], ["rejected", "review.rejected"]] },
            { name: "challenge", label: "work.challenge", type: "textarea", note: "work.challenge_note" },
            { name: "why", label: "work.justification", type: "textarea" }],
            check: (x) => (x.outcome !== "approved" && !x.challenge.trim() ? t("error.challenge_missing") : null) });
          if (v) doAct("review", { claim: c.lineage, outcome: v.outcome, challenge: v.challenge, justification: v.why });
        }));
      }
      // the ledger's rule (reason.review.finalise): an approval of the current version by someone other than
      // the author, no rejection, and the person finalising is the author or a case lead but not the approver
      const cur = c.reviews.filter((v) => v.current);
      const approvers = cur.filter((v) => v.outcome === "approved" && v.reviewer !== c.author).map((v) => v.reviewer);
      const finalisable = approvers.length && !cur.some((v) => v.outcome === "rejected") && approvers[approvers.length - 1] !== W.user
        && (c.author === W.user || W.roles.includes("case_lead"));
      if (c.status === "under_review" && can("finalise") && finalisable) {
        btns.push(btn("work.finalise", async () => { const why = await reason("work.finalise"); if (why !== null) doAct("finalise", { claim: c.lineage, justification: why }); }));
      }
      if (can("respond") && c.author === W.user) {
        c.reviews.filter((v) => v.outcome !== "approved" && !v.response).forEach((v) => btns.push(el("button", { class: "btn btn-ghost btn-small", type: "button", text: t("work.respond", { who: v.reviewer }),
          onclick: async () => { const a = await dialog({ title: t("work.respond", { who: v.reviewer }), note: v.challenge, confirm: "dlg.record",
            fields: [{ name: "response", label: "work.response", type: "textarea", required: true }] }); if (a) doAct("review.respond", { review: v.id, response: a.response }); } })));
      }
      return btns;
    };
    panel.append(claimsCard(r, actions));
  }
  function panelPeople(panel, r, W, can, doAct) {
    const roleOpts = ["case_lead", "investigator", "reviewer", "auditor", "read_only"].map((x) => [x, "role." + x]);
    const tools = [];
    if (can("manage_people")) {
      tools.push(el("button", { class: "btn btn-small", type: "button", i18n: "people.add", onclick: async () => {
        const v = await dialog({ title: t("people.add"), note: t("people.add_note"), confirm: "people.add", fields: [
          { name: "user_id", label: "people.user_id", required: true, placeholder: "work.user_placeholder" },
          { name: "display_name", label: "people.name", required: true },
          { name: "public_key", label: "people.public_key", required: true, note: "people.public_key_note" },
          { name: "roles", label: "people.roles", type: "checks", options: roleOpts, value: ["investigator", "reviewer"], required: true },
          { name: "why", label: "work.justification", type: "textarea", required: true }] });
        if (v) doAct("member.add", { user_id: v.user_id.trim(), display_name: v.display_name.trim(), public_key: v.public_key.trim(), roles: v.roles, justification: v.why });
      } }));
    }
    const cols = [{ key: "people.user_id", id: "user_id", cls: "mono" }, { key: "people.name", id: "display_name" },
      { key: "people.roles", get: (m) => m.roles.map((x) => t("role." + x)).join(", "), render: (m) => roleChips(m.roles) },
      { key: "people.keys", get: (m) => (m.live ? t("people.live") : t("people.revoked")), render: (m) => el("span", { class: "chip " + (m.live ? "ok" : "fail"), text: m.live ? t("people.live") : t("people.revoked") }) }];
    if (can("manage_people")) cols.push({ key: "people.manage", get: () => "", render: (m) => el("span", { class: "btn-row" }, [
      el("button", { class: "btn btn-ghost btn-small", type: "button", i18n: "people.change_roles", onclick: async () => {
        const v = await dialog({ title: t("people.change_roles") + ": " + m.user_id, confirm: "dlg.record", fields: [
          { name: "roles", label: "people.roles", type: "checks", options: roleOpts, value: m.roles, required: true },
          { name: "why", label: "work.justification", type: "textarea", required: true }] });
        if (v) doAct("member.roles", { user_id: m.user_id, roles: v.roles, justification: v.why });
      } }),
      m.keys.some((k) => k.live) && m.user_id !== W.user ? el("button", { class: "btn btn-ghost btn-small", type: "button", i18n: "people.revoke", onclick: async () => {
        const live = m.keys.filter((k) => k.live);
        const v = await dialog({ title: t("people.revoke") + ": " + m.user_id, note: t("people.revoke_note"), confirm: "people.revoke", danger: true, fields: [
          { name: "key_id", label: "people.key", type: "select", options: live.map((k) => [k.key_id, k.key_id]), value: live[0].key_id },
          { name: "reason", label: "people.revoke_reason", type: "select", value: "user_left", options: [["user_left", "people.reason_user_left"], ["compromised", "people.reason_compromised"], ["superseded", "people.reason_superseded"], ["other", "people.reason_other"]] },
          { name: "why", label: "work.justification", type: "textarea", required: true }] });
        if (v) doAct("member.revoke", { key_id: v.key_id, reason: v.reason, justification: v.why });
      } }) : null]) });
    panel.append(el("div", { class: "card" }, [el("h2", { i18n: "tab.people" }), el("p", { class: "muted small", i18n: "people.note" }),
      dataTable(cols, r.members || [], { tools })]));
  }
  function panelHistory(panel, r) {
    const types = Array.from(new Set((r.history || []).map((h) => h.type))).sort();
    const pick = el("select", { class: "select select-small", "aria-label": t("history.type") }, [el("option", { value: "", text: t("history.all_types") })].concat(types.map((x) => el("option", { value: x, text: x }))));
    const box = el("div", {});
    const draw = () => box.replaceChildren(dataTable([{ key: "history.seq", num: true, id: "seq", sortValue: (h) => h.seq }, { key: "history.time", id: "time", cls: "mono" },
      { key: "history.type", id: "type" }, { key: "history.user", id: "user", cls: "mono" }, { key: "history.detail", id: "detail", cls: "break" },
      { key: "history.why", id: "justification", cls: "break" }], (r.history || []).filter((h) => !pick.value || h.type === pick.value), { sort: 0, dir: -1, tools: [pick] }));
    pick.addEventListener("change", draw); draw();
    panel.append(el("div", { class: "card" }, [el("h2", { i18n: "tab.history" }), el("p", { class: "muted small", i18n: "history.note" }), box]));
  }
  function panelExport(panel, r, W, can, doAct) {
    if (can("export")) {
      const dest = el("input", { type: "text", class: "input wide", placeholder: t("work.export_placeholder"), "aria-label": t("work.export_folder") });
      const prof = select([["standard", "work.profile_standard"], ["disclosure", "work.profile_disclosure"], ["my_s90a", "work.profile_my_s90a"], ["tribunal", "work.profile_tribunal"]], "standard");
      const fld = field("work.export_folder", dest, "work.export_note");
      if (NATIVE) fld.appendChild(browseButton(dest, "folder"));
      panel.append(el("div", { class: "card" }, [el("h2", { i18n: "work.export_title" }), el("div", { class: "pair" }, [fld, field("work.profile", prof)]),
        el("button", { class: "btn", type: "button", i18n: "work.export", onclick: async () => { const why = await reason("work.export"); if (why !== null) doAct("export", { out: dest.value, profile: prof.value, justification: why }); } })]),
        el("div", { class: "spacer" }));
    }
    if (can("backup")) {
      panel.append(el("div", { class: "card" }, [el("h2", { i18n: "backup.title" }), el("p", { class: "muted small", i18n: "backup.note" }),
        el("button", { class: "btn btn-ghost", type: "button", i18n: "backup.make", onclick: async () => {
          const v = await dialog({ title: t("backup.title"), note: t("backup.note"), confirm: "backup.make", fields: [
            { name: "out", label: "backup.file", required: true, browse: "save", placeholder: "backup.file_placeholder" },
            { name: "pass", label: "backup.passphrase", type: "password", required: true, note: "backup.passphrase_note" },
            { name: "pass2", label: "backup.passphrase_again", type: "password", required: true }],
            check: (x) => (x.pass !== x.pass2 ? t("backup.mismatch") : x.pass.length < 12 ? t("error.passphrase_short") : null) });
          if (!v) return;
          const res = await doAct("backup", { out: v.out, passphrase: v.pass }, true);
          if (res) toast(t("backup.done", { path: res.path }));
        } })]), el("div", { class: "spacer" }));
    }
    if (can("transfer")) {
      panel.append(el("div", { class: "card" }, [el("h2", { i18n: "transfer.case_title" }), el("p", { class: "muted small", i18n: "transfer.case_note" }),
        el("button", { class: "btn btn-ghost", type: "button", i18n: "transfer.case_go", onclick: async () => {
          const v = await dialog({ title: t("transfer.case_title"), note: t("transfer.case_note"), confirm: "transfer.case_go", fields: [
            { name: "dest", label: "transfer.case_dest", required: true, browse: "folder", note: "transfer.case_dest_note" },
            { name: "mode", label: "transfer.mode", type: "select", options: [["handoff", "transfer.mode_handoff"], ["copy", "transfer.mode_copy"]], value: "handoff" },
            { name: "why", label: "work.justification", type: "textarea", required: true }] });
          if (!v) return;
          handOver(v, W, doAct);
        } })]), el("div", { class: "spacer" }));
    }
    if (can("report")) {
      panel.append(el("div", { class: "card" }, [el("h2", { i18n: "report.record_title" }), el("p", { class: "muted small", i18n: "report.record_note" }),
        el("button", { class: "btn btn-ghost", type: "button", i18n: "report.record", onclick: async () => {
          const why = await reason("report.record"); if (why === null) return;
          const res = await doAct("report", { justification: why }, true);
          if (res) {
            download("case_report_" + res.seq + ".html", res.html, "text/html");
            toast(t("report.recorded", { seq: res.seq }), "ok", res.print_url ? { label: t("report.print"), run: () => printReport(res.print_url) } : null);
          }
        } })]), el("div", { class: "spacer" }));
    }
    panel.append(reportCard(r.path));
  }
  function panelDP(panel, r, W, can, doAct) {
    const box = el("div", {}, [el("p", { class: "muted", i18n: "common.loading" })]);
    panel.append(box);
    api("POST", "session/dp.state", { session: W.session }).then((x) => {
      const st = x.result, lb = st.lawful_basis || {};
      const restricted = new Set(st.restricted);
      const cards = [];
      cards.push(el("div", { class: "card" }, [el("h2", { i18n: "dp.basis_title" }),
        st.lawful_basis ? el("dl", { class: "small" }, ["controller", "regime", "basis", "purpose", "special_categories"].flatMap((k) => [el("dt", { i18n: "dp." + k }), el("dd", { text: lb[k] || "-" })]))
          : el("p", { class: "muted", i18n: "dp.basis_none" }),
        el("button", { class: "btn btn-ghost btn-small", type: "button", i18n: st.lawful_basis ? "dp.basis_change" : "dp.basis_record", onclick: async () => {
          const v = await dialog({ title: t("dp.basis_title"), confirm: "dlg.record", fields: ["controller", "regime", "basis", "purpose"].map((k) => ({ name: k, label: "dp." + k, required: true, value: lb[k] || "" }))
            .concat([{ name: "special_categories", label: "dp.special_categories", value: lb.special_categories || "" }, { name: "why", label: "work.justification", type: "textarea" }]) });
          if (v) doAct("dp.lawful_basis", Object.assign({}, v, { justification: v.why }));
        } })]));
      const live = r.objects.filter((o) => o.status === "live");
      const restrictTable = dataTable([{ key: "col.names", get: (o) => o.names || "" }, { key: "col.sha256", cls: "mono", get: (o) => o.sha256.slice(0, 16) },
        { key: "col.roles", id: "roles" }, { key: "dp.restricted", get: (o) => (restricted.has(o.sha256) ? t("common.yes") : t("common.no")) }], live, { select: (o) => o.sha256 });
      cards.push(el("div", { class: "spacer" }), el("div", { class: "card" }, [el("h2", { i18n: "dp.restrict_title" }), el("p", { class: "muted small", i18n: "dp.restrict_note" }), restrictTable,
        el("button", { class: "btn btn-ghost", type: "button", i18n: "dp.restrict", onclick: async () => {
          const chosen = restrictTable.chosen().filter((s) => !restricted.has(s));
          if (!chosen.length) { toast(t("dp.choose_first")); return; }
          const why = await reason("dp.restrict", true); if (why) doAct("dp.restrict", { objects: chosen, justification: why });
        } })]));
      cards.push(el("div", { class: "spacer" }), el("div", { class: "card" }, [el("h2", { i18n: "dp.retention_title" }), el("p", { class: "muted small", i18n: "dp.retention_note" }),
        el("button", { class: "btn btn-ghost btn-small", type: "button", i18n: "dp.retention_set", onclick: async () => {
          const v = await dialog({ title: t("dp.retention_title"), confirm: "dlg.record", fields: [
            { name: "role", label: "col.roles", value: "original", required: true, note: "dp.retention_role_note" },
            { name: "days", label: "dp.keep_days", type: "number", value: "365", required: true },
            { name: "basis", label: "dp.retention_basis", required: true },
            { name: "why", label: "work.justification", type: "textarea", required: true }],
            check: (x) => (!(Number(x.days) >= 1) ? t("dp.days_invalid") : null) });
          if (v) doAct("dp.retention", { rules: [{ role: v.role.trim(), keep_days: Math.floor(Number(v.days)), basis: v.basis.trim() }], justification: v.why });
        } }),
        st.due.length ? el("div", {}, [el("p", { class: "warn-text", text: t("dp.due", { n: st.due.length }) }),
          el("button", { class: "btn btn-danger", type: "button", i18n: "dp.apply", onclick: async () => {
            const v = await dialog({ title: t("dp.apply"), note: t("dp.apply_note", { n: st.due.length }), confirm: "dp.apply", danger: true, fields: [] });
            if (v) doAct("dp.apply_retention", {});
          } })]) : el("p", { class: "ok-text small", i18n: "dp.none_due" })]));
      box.replaceChildren(...cards);
    }).catch(fail);
  }
  // Claims and their review history (REASON-01, REVIEW-01), read-only.
  function claimsCard(r, actions) {
    const claims = r.claims || [];
    const kids = [el("h2", { i18n: "cases.claims" }), el("p", { class: "muted small", i18n: "cases.claims_note" })];
    if (r.vault_locked) kids.push(el("p", { class: "muted", i18n: "error.vault_locked" }));
    if (r.reason_error) kids.push(el("p", { class: "err-text", text: r.reason_error }));
    if (!claims.length) kids.push(el("p", { class: "muted", i18n: "cases.no_claims" }));
    claims.forEach((c) => {
      const cls = { final: "ok", withdrawn: "fail", under_review: "warn", draft: "warn" }[c.status] || "warn";
      kids.push(el("div", { class: "claim" }, [
        el("p", {}, [el("span", { class: "chip " + cls, text: t("claim.status." + c.status) }), " ", el("strong", { text: t("band." + c.band) }),
          c.probability ? el("span", { class: "muted small", text: "  (" + t("cases.basis_" + c.basis) + ": " + c.probability + ")" }) : el("span", { class: "muted small", text: "  (" + t("cases.basis_none") + ")" })]),
        el("p", { text: c.statement }),
        el("p", { class: "muted small mono", text: c.lineage.slice(0, 16) + " · " + t("cases.versions", { n: c.versions }) + " · " + c.author + " · #" + c.seq }),
        c.reviews.length ? table([{ key: "col.reviewer", id: "reviewer" }, { key: "col.outcome", get: (v) => t("review." + v.outcome) },
          { key: "col.challenge", id: "challenge" }, { key: "col.response", get: (v) => v.response || "" }], c.reviews) : null,
        (() => { const b = actions ? actions(c) : []; return b.length ? el("div", { class: "btn-row claim-actions" }, b) : null; })()]));
    });
    return el("div", { class: "card" }, kids);
  }
  // The claims map drawn from nodes and edges (no markup from the server is inserted).
  function claimsMapCard(m) {
    const card = el("div", { class: "card" }, [el("h2", { i18n: "cases.map" }), el("p", { class: "muted small", i18n: "cases.map_note" })]);
    if (!m.nodes.length) { card.appendChild(el("p", { class: "muted", i18n: "cases.no_claims" })); return card; }
    const NS = "http://www.w3.org/2000/svg", W = 170, H = 44, GX = 50, GY = 12, pos = {}, cols = {};
    const svg = (tag, a) => { const n = document.createElementNS(NS, tag); Object.entries(a || {}).forEach(([k, v]) => n.setAttribute(k, v)); return n; };
    m.nodes.forEach((n) => { (cols[n.column] = cols[n.column] || []).push(n); });
    Object.entries(cols).forEach(([c, items]) => items.forEach((n, i) => { pos[n.id] = [8 + Number(c) * (W + GX), 8 + i * (H + GY)]; }));
    const width = 16 + (Math.max(...Object.keys(cols).map(Number)) + 1) * (W + GX) - GX;
    const height = 16 + Math.max(...Object.values(cols).map((v) => v.length)) * (H + GY) - GY;
    const root = svg("svg", { viewBox: "0 0 " + width + " " + height, width, height, role: "img", "aria-label": t("cases.map"), class: "claims-map" });
    m.edges.forEach((e) => { const [x1, y1] = pos[e.from], [x2, y2] = pos[e.to];
      root.appendChild(svg("line", { x1: x1 + W, y1: y1 + H / 2, x2, y2: y2 + H / 2, class: "edge" + (e.kind === "supersedes" ? " dashed" : "") })); });
    m.nodes.forEach((n) => {
      const [x, y] = pos[n.id], g = svg("g", { class: "node k-" + n.kind + (n.tombstoned || n.status === "withdrawn" ? " gone" : "") });
      const title = svg("title"); title.textContent = n.id + " · #" + n.seq; g.appendChild(title);
      g.appendChild(svg("rect", { x, y, width: W, height: H, rx: 4 }));
      const a = svg("text", { x: x + 6, y: y + 16 }); a.textContent = t("kind." + n.kind) + (n.status ? ": " + t("claim.status." + n.status) : n.outcome ? ": " + t("review." + n.outcome) : "");
      const b = svg("text", { x: x + 6, y: y + 32, class: "mono" }); b.textContent = (["claim", "review", "model_run"].includes(n.kind) ? "" : String(n.label).slice(0, 16) + " · ") + n.id.slice(0, 8);
      g.append(a, b); root.appendChild(g);
    });
    card.appendChild(el("div", { class: "table-wrap", tabindex: "0" }, [root]));
    return card;
  }
  // The case report (REPORT-01): preview in the page, download as Markdown or HTML.
  function reportCard(path) {
    const out = el("div", {}), go = el("button", { class: "btn", type: "button", i18n: "cases.report_write" });
    go.addEventListener("click", async () => {
      go.disabled = true;
      try {
        const r = await api("POST", "cases/report", { path });
        const stem = "case_report_" + r.ledger_head_seq;
        out.replaceChildren(el("div", { class: "controls" }, [
          el("button", { class: "btn btn-ghost", type: "button", i18n: "cases.report_md", onclick: () => download(stem + ".md", r.markdown, "text/markdown") }),
          el("button", { class: "btn btn-ghost", type: "button", i18n: "cases.report_html", onclick: () => download(stem + ".html", r.html, "text/html") }),
          r.print_url ? el("button", { class: "btn", type: "button", i18n: "report.print", onclick: () => printReport(r.print_url) }) : null]),
          markdown(r.markdown));
      } catch (e) { fail(e); } finally { go.disabled = false; }
    });
    return el("div", { class: "card" }, [el("h2", { i18n: "cases.report" }), el("p", { class: "muted small", i18n: "cases.report_note" }), go, out]);
  }

  // Print a report through a hidden frame holding the server's printable copy (its own styles, no script):
  // the browser's or the window's print dialog, which also offers saving as PDF (0.14, UI-18).
  function printReport(url) {
    let f = document.getElementById("print-frame");
    if (f) f.remove();
    f = el("iframe", { id: "print-frame", class: "print-frame", title: t("report.print"), src: url, tabindex: "-1", "aria-hidden": "true" });
    f.addEventListener("load", () => {
      try {
        if (!f.contentDocument || !f.contentDocument.title) { toast(t("report.print_expired"), "warn"); return; }
        f.contentWindow.focus(); f.contentWindow.print();
      } catch (e) { toast(t("report.print_failed"), "error"); }
    });
    document.body.append(f);
  }

  // ------------------------------------------------------------------ methods
  function markdown(md) {
    const box = el("div", { class: "prose" });
    const lines = md.replace(/\r/g, "").split("\n");
    let list = null, tbl = null, code = null;
    const inline = (s) => { const n = el("span"); s.split(/(`[^`]+`|\*\*[^*]+\*\*)/).forEach((p) => {
      if (p.startsWith("`") && p.endsWith("`")) n.appendChild(el("code", { text: p.slice(1, -1) }));
      else if (p.startsWith("**") && p.endsWith("**")) n.appendChild(el("strong", { text: p.slice(2, -2) }));
      else n.appendChild(document.createTextNode(p)); }); return n; };
    for (const line of lines) {
      if (code) { if (line.startsWith("```")) { box.appendChild(el("pre", {}, [el("code", { text: code.join("\n") })])); code = null; } else code.push(line); continue; }
      if (line.startsWith("```")) { code = []; list = null; tbl = null; continue; }
      const h = line.match(/^(#{1,4})\s+(.*)$/);
      if (h) { box.appendChild(el("h" + Math.min(4, h[1].length), {}, [inline(h[2])])); list = null; tbl = null; continue; }
      if (/^\s*([-*]|\d+\.)\s+/.test(line)) { if (!list) { list = el(/^\s*\d+\./.test(line) ? "ol" : "ul"); box.appendChild(list); } list.appendChild(el("li", {}, [inline(line.replace(/^\s*([-*]|\d+\.)\s+/, ""))])); continue; }
      if (line.startsWith("|")) {
        const cells = line.split("|").slice(1, -1).map((x) => x.trim());
        if (cells.every((x) => /^:?-+:?$/.test(x))) continue;
        if (!tbl) { tbl = el("table"); box.appendChild(el("div", { class: "table-wrap", tabindex: "0" }, [tbl])); tbl.appendChild(el("tr", {}, cells.map((x) => el("th", {}, [inline(x)])))); }
        else tbl.appendChild(el("tr", {}, cells.map((x) => el("td", {}, [inline(x)]))));
        continue;
      }
      list = null; tbl = null;
      if (line.trim()) box.appendChild(el("p", {}, [inline(line)]));
    }
    return box;
  }
  function renderMethods(main) {
    main.append(...header("methods"));
    const list = el("div", { class: "btn-row" }), body = el("div", { class: "card" }, [el("p", { class: "muted", i18n: "methods.pick" })]);
    main.append(el("div", { class: "card" }, [el("h2", { i18n: "methods.cards" }), list]), el("div", { class: "spacer" }), body);
    const open = async (name) => { try { const c = await api("GET", "method_cards/" + encodeURIComponent(name)); S.card = name; body.replaceChildren(markdown(c.markdown)); } catch (e) { fail(e); } };
    api("GET", "method_cards").then((cards) => {
      if (!cards.length) { list.replaceChildren(el("p", { class: "muted", i18n: "methods.none" })); return; }
      list.replaceChildren(...cards.map((c) => el("button", { class: "btn btn-ghost btn-small", type: "button", text: c.title.replace(/^Method card:\s*/, ""), onclick: () => open(c.name) })));
      open(S.card || (cards.find((c) => c.name === "m1-geometry") || cards[0]).name);
    }).catch(fail);
  }

  // ------------------------------------------------------------------ settings (0.14, UI-17)
  function renderSettings(main) {
    main.append(...header("settings"));
    const st = S.settings;
    const saved = () => toast(t("settings.saved"), "ok");
    const sync = (id, v) => { const sel = document.getElementById(id); if (sel.value !== v) { sel.value = v; sel.dispatchEvent(new Event("change")); } };
    const select = (labelKey, value, options, onchange) => {
      const s = el("select", { class: "input", "aria-label": t(labelKey) }, options.map(([v, k]) => el("option", { value: v, text: k.startsWith("=") ? k.slice(1) : t(k), selected: v === value ? "" : null })));
      s.addEventListener("change", () => onchange(s.value));
      return field(labelKey, s);
    };
    main.append(el("div", { class: "card" }, [el("h2", { i18n: "settings.appearance" }), el("div", { class: "grid grid-3" }, [
      select("settings.theme", st.theme, [["system", "theme.system"], ["light", "theme.light"], ["dark", "theme.dark"]], (v) => { sync("theme-select", v); saved(); }),
      select("settings.language", S.locale, (S.locales || []).map((l) => [l.tag, "=" + l.native_name]), (v) => { sync("locale-select", v); saved(); }),
      select("settings.wording", S.mode, [["plain", "mode.option_plain"], ["technical", "mode.option_technical"]], (v) => { sync("mode-select", v); saved(); })])]), el("div", { class: "spacer" }));

    const folder = el("input", { type: "text", class: "input wide", value: st.start_folder || "", "aria-label": t("settings.start_folder") });
    folder.addEventListener("change", async () => { if (await saveSettings({ start_folder: folder.value.trim() })) saved(); });
    main.append(el("div", { class: "card" }, [el("h2", { i18n: "settings.folders" }), el("p", { class: "muted small", i18n: "settings.start_folder_note" }),
      field("settings.start_folder", el("div", { class: "row" }, [folder, NATIVE ? browseButton(folder, "folder") : null]))]), el("div", { class: "spacer" }));

    const idle = select("settings.idle", String(st.idle_minutes), [["15", "settings.idle_15"], ["30", "settings.idle_30"], ["60", "settings.idle_60"], ["120", "settings.idle_120"]], async (v) => {
      const r = await saveSettings({ idle_minutes: Number(v) });
      if (!r) return;
      if (S.work) S.work.idle_limit_s = r.idle_minutes * 60;
      drawStatus(); saved();
    });
    const rec = recentCases();
    const table = rec.length ? el("div", { class: "table-wrap", tabindex: "0" }, [el("table", { class: "data-table" }, [
      el("thead", {}, [el("tr", {}, ["settings.col_title", "settings.col_path", "work.user_id", ""].map((k) => el("th", { scope: "col", text: k ? t(k) : "" })))]),
      el("tbody", {}, rec.map((x) => el("tr", {}, [el("td", { text: x.title || t("cases.untitled") }), el("td", { class: "mono break", text: x.path }), el("td", { text: x.user || "" }),
        el("td", {}, [el("button", { class: "btn btn-ghost btn-small", type: "button", text: t("cases.forget"), "aria-label": t("settings.forget_one", { path: x.path }),
          onclick: async () => { forget(x.path); saved(); render(); } })])])))])]) : el("p", { class: "muted", i18n: "settings.no_recent" });
    main.append(el("div", { class: "card" }, [el("h2", { i18n: "settings.cases" }), el("div", { class: "grid grid-3" }, [idle]),
      el("p", { class: "muted small", i18n: "settings.idle_note" }), el("h3", { i18n: "cases.recent" }), table,
      rec.length ? el("div", { class: "btn-row" }, [el("button", { class: "btn btn-ghost", type: "button", i18n: "settings.forget_all", onclick: async () => {
        if (!(await dialog({ title: t("settings.forget_all"), note: t("settings.forget_all_note"), confirm: "settings.forget_all", danger: true, fields: [] }))) return;
        await saveSettings({ recent: [] }); saved(); render();
      } })]) : null]), el("div", { class: "spacer" }));

    const auto = el("input", { type: "checkbox", checked: st.update_check ? "" : null });
    auto.addEventListener("change", async () => { if (await saveSettings({ update_check: auto.checked })) saved(); });
    const result = el("p", { class: "small", role: "status", "aria-live": "polite" });
    if (S.update) result.replaceChildren(...updateLine(S.update));
    const now = el("button", { class: "btn btn-ghost", type: "button", i18n: "updates.check_now", onclick: async () => {
      now.disabled = true; result.textContent = t("updates.checking");
      const r = await checkUpdates(true);
      now.disabled = false;
      result.replaceChildren(...(r ? updateLine(r) : []));
    } });
    main.append(el("div", { class: "card" }, [el("h2", { i18n: "updates.title" }), el("p", { class: "muted small", i18n: "updates.note" }),
      el("label", { class: "check-row" }, [auto, el("span", { i18n: "updates.auto" })]), el("div", { class: "btn-row" }, [now]), result]), el("div", { class: "spacer" }));

    main.append(el("div", { class: "card" }, [el("h2", { i18n: "settings.stored" }), el("p", { class: "muted small", i18n: "settings.stored_note" }),
      el("p", { class: "mono small break", text: st.file || "" })]));
  }

  // ------------------------------------------------------------------ update check (0.14, UI-20; opt-in)
  function updateLine(r) {
    if (r.state === "newer") return [el("span", { text: t("updates.newer", { latest: r.latest, current: r.current }) + " " }),
      r.url ? el("button", { class: "btn btn-small", type: "button", i18n: "updates.show", onclick: () => openRelease(r.url) }) : null];
    return [el("span", { class: r.state === "failed" ? "warn-text" : "muted", text: t("updates." + r.state, { current: r.current, reason: r.reason || "" }) })];
  }
  function openRelease(url) { api("POST", "open_link", { url }).catch(fail); }
  async function checkUpdates(asked) {
    try {
      const r = await api("POST", "updates/check", {});
      S.update = r;
      if (r.state === "newer") toast(t("updates.newer", { latest: r.latest, current: r.current }), "info", r.url ? { label: t("updates.show"), run: () => openRelease(r.url) } : null);
      else if (asked) toast(t("updates." + r.state, { current: r.current, reason: r.reason || "" }), r.state === "failed" ? "warn" : "info");
      return r;
    } catch (e) { if (asked) fail(e); return null; }
  }

  // ------------------------------------------------------------------ start
  async function start() {
    const modeSel = document.getElementById("mode-select"), themeSel = document.getElementById("theme-select"), locSel = document.getElementById("locale-select");
    S.settings = await api("GET", "settings");
    if (!S.settings.migrated) {                     // once: what earlier versions kept in this browser
      const moved = { migrated: true };
      const th = oldStored("theme"), mo = oldStored("mode"), lo = oldStored("locale");
      if (["system", "light", "dark"].includes(th)) moved.theme = th;
      if (["plain", "technical"].includes(mo)) moved.mode = mo;
      if (lo && lo.length <= 20) moved.locale = lo;
      try {
        const rec = JSON.parse(oldStored("recent") || "[]");
        if (Array.isArray(rec) && rec.length) moved.recent = rec.filter((x) => x && x.path).slice(0, 8).map((x) => { const o = {}; for (const k of RECENT_FIELDS) if (x[k]) o[k] = String(x[k]); return o; });
      } catch (e) { /* nothing usable */ }
      await saveSettings(moved);
    }
    S.mode = S.settings.mode === "technical" ? "technical" : "plain"; modeSel.value = S.mode;
    themeSel.value = S.settings.theme || "system"; applyTheme(themeSel.value);
    S.locales = await api("GET", "locales");
    locSel.replaceChildren(...S.locales.map((l) => el("option", { value: l.tag, text: l.native_name })));
    const wanted = S.settings.locale || (navigator.language && navigator.language.toLowerCase().startsWith("zh") ? "zh-Hans" : "en-GB");
    await loadLocale(S.locales.some((l) => l.tag === wanted) ? wanted : "en-GB");
    locSel.value = S.locale;
    modeSel.addEventListener("change", () => { S.mode = modeSel.value; saveSettings({ mode: S.mode }); applyI18n(); render(); });
    themeSel.addEventListener("change", () => { applyTheme(themeSel.value); render(); });
    if (window.matchMedia) window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { if (themeSel.value === "system") render(); });
    locSel.addEventListener("change", async () => { try { await loadLocale(locSel.value); render(); } catch (e) { fail(e); } });
    const pal = document.getElementById("palette-btn");
    const mac = /Mac|iPhone|iPad/.test(navigator.platform || "");
    pal.title = t(mac ? "top.palette_title_mac" : "top.palette_title");
    if (mac) pal.querySelector("kbd").textContent = "\u2318 K";
    pal.addEventListener("click", openPalette);
    document.getElementById("quit-btn").addEventListener("click", async () => {
      if (!(await dialog({ title: t("top.quit"), note: t("top.quit_confirm"), confirm: "top.quit", fields: [] }))) return;
      try { await api("POST", "quit"); } catch (e) { /* the server is stopping */ }
      document.getElementById("main").replaceChildren(el("div", { class: "card empty", i18n: "top.stopped" }));
    });
    window.addEventListener("hashchange", route);
    route();
    drawStatus();
    checkPending();
    if (S.settings.update_check) checkUpdates(false);       // only when switched on in Settings
  }
  start().catch((e) => { document.getElementById("main").textContent = String(e); });
})();
