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
    scenario: null, reveal: false, sim: null, calib: null, job: null, caseResult: null, casePath: "", card: null };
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
  function store(key, value) { try { localStorage.setItem("geowork." + key, value); } catch (e) { /* storage unavailable */ } }
  function recall(key) { try { return localStorage.getItem("geowork." + key); } catch (e) { return null; } }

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
    const opts = { method, headers: {} };
    if (method !== "GET") { opts.headers["Content-Type"] = "application/json"; opts.headers["X-GeoWork-Token"] = TOKEN; opts.body = JSON.stringify(body || {}); }
    const res = await fetch("api/" + path, opts);
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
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
  let toastTimer = null;
  function toast(msg) {
    const n = document.getElementById("toast"); n.textContent = msg; n.hidden = false;
    clearTimeout(toastTimer); toastTimer = setTimeout(() => { n.hidden = true; }, 6000);
  }
  function fail(e) { toast(errorText(e)); }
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
    return el("div", { class: "table-wrap" }, [el("table", {}, [el("thead", {}, [head]), el("tbody", {}, body)])]);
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
    store("locale", tag);
    applyI18n();
  }
  function applyTheme(v) {
    if (v === "light" || v === "dark") document.documentElement.dataset.theme = v; else delete document.documentElement.dataset.theme;
    store("theme", v);
  }
  function route() {
    const page = (location.hash.replace(/^#\//, "") || "overview").split("?")[0];
    S.page = ["overview", "simulator", "calibration", "geodesy", "reference", "cases", "methods"].includes(page) ? page : "overview";
    document.querySelectorAll(".sidenav a").forEach((a) => a.classList.toggle("active", a.dataset.page === S.page));
    render();
  }
  function render() {
    clearCharts();
    const main = document.getElementById("main");
    main.replaceChildren();
    ({ overview: renderOverview, simulator: renderSimulator, calibration: renderCalibration, geodesy: renderGeodesy,
      reference: renderReference, cases: renderCases, methods: renderMethods })[S.page](main);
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
          kpi(t("overview.modules"), a.modules.map((m) => m.name + " " + m.version).join(", "), "#10b981"),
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
      if (f.mode.value === "intersection") f.frame.value = "true_north"; f.frame.disabled = f.mode.value === "intersection";
      const off = f.metadata.value === "no"; [f.metadata_sigma_m, f.tamper_probability, f.force_tamper].forEach((x) => { x.disabled = off; });
    };
    f.mode.addEventListener("change", sync); f.metadata.addEventListener("change", sync); sync();
    const nodes = [el("fieldset", { class: "plain-fieldset" }, [el("legend", { i18n: "sim.bearings_group" }),
      field("sim.mode", f.mode, "sim.mode_note"), field("sim.frame", f.frame, "sim.frame_note"), field("sim.points", f.points),
      el("div", { class: "pair" }, [field("sim.min_distance", f.min_distance_m), field("sim.max_distance", f.max_distance_m)]),
      field("sim.sigma", f.sigma_deg, "sim.sigma_note"), field("sim.outliers", f.outlier_probability, "sim.outliers_note"),
      field("sim.point_sigma", f.point_sigma_m, "sim.point_sigma_note")]), metaBox];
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
    return { f, nodes, read };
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
      S.sim = Object.assign({}, params, { seed: Number(form.f.seed.value), prior: form.f.prior.value });
      go.classList.add("busy"); go.disabled = true;
      try {
        S.scenario = await api("POST", "scenarios/generate", { seed: Number(form.f.seed.value), params, prior: form.f.prior.value });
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
    const k = [kpi(t("sim.kpi_scenario"), s.scenario_id.slice(0, 12)), kpi(t("sim.kpi_bearings"), String(s.bearings.length), TOOL)];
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
      diagCard.append(el("h3", { i18n: "diag.gross" }), table([{ key: "col.point", id: "point_id" },
        { key: "col.residual", num: true, get: (r) => fmt(r.residual_deg, 2) }, { key: "col.sds", num: true, get: (r) => fmt(r.standard_deviations, 1) },
        { key: "col.flagged", get: (r) => yesNo(r.suspected_gross_error) }], d.gross_bearings));
      diagCard.append(el("h3", { i18n: "diag.sensitivity" }), table([{ key: "col.factor", num: true, get: (r) => fmt(r.uncertainty_factor, 2) },
        { key: "col.area_ratio", num: true, get: (r) => fmt(r.area95_ratio, 3) }, { key: "col.shift", num: true, get: (r) => fmt(r.map_shift_m, 1) },
        { key: "col.overlap", num: true, get: (r) => fmt(r.overlap, 4) }], d.sensitivity));
      if (d.tamper_robustness.length) diagCard.append(el("h3", { i18n: "diag.tamper" }), table([{ key: "col.assumed_tamper", num: true, get: (r) => pct(Number(r.tamper_probability)) },
        { key: "col.shift", num: true, get: (r) => fmt(r.map_shift_m, 1) }, { key: "col.overlap", num: true, get: (r) => fmt(r.overlap, 4) }], d.tamper_robustness));
    }
    const issueCard = el("div", { class: "card" }, [el("h2", { i18n: "sim.issues" }), issuesList(s.issues)]);
    const obsCard = el("div", { class: "card" }, [el("h2", { i18n: "sim.observations" }),
      table([{ key: "col.point", id: "id" }, { key: "col.azimuth", num: true, get: (b) => fmt(b.azimuth_deg, 4) },
        { key: "col.sigma_deg", num: true, get: (b) => fmt(b.sigma_deg, 3) }, { key: "col.frame", get: (b) => t("frame." + b.frame) }], s.bearings),
      el("h3", { i18n: "sim.points_title" }),
      table([{ key: "col.point", id: "id" }, { key: "col.lat", cls: "mono", id: "lat_deg" }, { key: "col.lon", cls: "mono", id: "lon_deg" },
        { key: "col.sigma_m", num: true, get: (p) => fmt(p.sigma_m, 3) }], s.points),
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
    kids.push(el("div", { class: "spacer" }), el("div", { class: "grid grid-2" }, [issueCard, obsCard]));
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
        const r = await api("POST", "calibration", { params: form.read(), runs: Number(runs.value), first_seed: Number(first.value) });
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
  async function poll(prog, go, result) {
    const id = S.job;
    while (S.job === id) {
      let j;
      try { j = await api("GET", "jobs/" + id); } catch (e) { fail(e); S.job = null; break; }
      prog.querySelector("progress").value = j.total ? j.done / j.total : 0;
      prog.querySelector("span").textContent = t("cal.progress", { done: j.done, total: j.total || "?" });
      if (j.state !== "running") {
        S.job = null; go.disabled = false; prog.hidden = true;
        if (j.state === "finished") { S.calib = j.result; if (S.page === "calibration") drawCalibration(result); }
        else if (j.state === "cancelled") toast(t("cal.cancelled"));
        else toast(t("cal.failed", { error: j.error || "" }));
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
      el("p", { class: "muted small mono break", text: t("cal.settings_used", { params: JSON.stringify(c.params), first: c.first_seed }) })]));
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

  // ------------------------------------------------------------------ cases (read-only)
  function renderCases(main) {
    main.append(...header("cases"));
    const path = el("input", { type: "text", class: "input wide", value: S.casePath, placeholder: t("cases.path_placeholder"), "aria-label": t("cases.path") });
    const out = el("div", {});
    const go = el("button", { class: "btn", type: "button", i18n: "cases.inspect" });
    const run = async () => {
      S.casePath = path.value; go.disabled = true;
      try { S.caseResult = await api("POST", "cases/inspect", { path: path.value }); drawCase(out); } catch (e) { fail(e); } finally { go.disabled = false; }
    };
    go.addEventListener("click", run);
    path.addEventListener("keydown", (e) => { if (e.key === "Enter") run(); });
    main.append(el("div", { class: "card" }, [el("div", { class: "controls" }, [field("cases.path", path), go]), el("p", { class: "muted small", i18n: "cases.readonly" })]),
      el("div", { class: "spacer" }), out);
    if (S.caseResult) drawCase(out);
  }
  function drawCase(out) {
    const r = S.caseResult, outcome = String(r.outcome).toLowerCase(), cls = { pass: "ok", warn: "warn", fail: "fail" }[outcome] || "warn";
    out.replaceChildren(
      el("div", { class: "card" }, [el("h2", {}, [t("cases.outcome") + " ", el("span", { class: "chip " + cls, text: t("outcome." + outcome) })]),
        el("p", { class: "mono small break", text: r.path }),
        r.findings.length ? el("ul", { class: "issues" }, r.findings.map((f) => el("li", {}, [el("span", { class: "lvl " + f.level.toLowerCase(), text: f.level }),
          el("span", { text: (f.seq !== null ? "#" + f.seq + "  " : "") + f.code + ": " + f.message })]))) : el("p", { class: "ok-text", i18n: "cases.no_findings" })]),
      el("div", { class: "spacer" }),
      el("div", { class: "card" }, [el("h2", { i18n: "cases.objects" }), r.inventory_error ? el("p", { class: "err-text", text: r.inventory_error }) : null,
        table([{ key: "col.sha256", cls: "mono", get: (o) => o.sha256.slice(0, 16) }, { key: "col.status", id: "status" }, { key: "col.integrity", id: "integrity" },
          { key: "col.names", id: "names" }, { key: "col.methods", id: "methods" }, { key: "col.views", num: true, id: "views" },
          { key: "col.derivations", num: true, id: "derivations" }, { key: "col.exports", num: true, id: "exports" }, { key: "col.last_use", id: "last_use_utc" }], r.objects)]));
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
        if (!tbl) { tbl = el("table"); box.appendChild(el("div", { class: "table-wrap" }, [tbl])); tbl.appendChild(el("tr", {}, cells.map((x) => el("th", {}, [inline(x)])))); }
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

  // ------------------------------------------------------------------ start
  async function start() {
    const modeSel = document.getElementById("mode-select"), themeSel = document.getElementById("theme-select"), locSel = document.getElementById("locale-select");
    S.mode = recall("mode") === "technical" ? "technical" : "plain"; modeSel.value = S.mode;
    themeSel.value = recall("theme") || "system"; applyTheme(themeSel.value);
    S.locales = await api("GET", "locales");
    locSel.replaceChildren(...S.locales.map((l) => el("option", { value: l.tag, text: l.native_name })));
    const wanted = recall("locale") || (navigator.language && navigator.language.toLowerCase().startsWith("zh") ? "zh-Hans" : "en-GB");
    await loadLocale(S.locales.some((l) => l.tag === wanted) ? wanted : "en-GB");
    locSel.value = S.locale;
    modeSel.addEventListener("change", () => { S.mode = modeSel.value; store("mode", S.mode); applyI18n(); render(); });
    themeSel.addEventListener("change", () => { applyTheme(themeSel.value); render(); });
    if (window.matchMedia) window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { if (themeSel.value === "system") render(); });
    locSel.addEventListener("change", async () => { try { await loadLocale(locSel.value); render(); } catch (e) { fail(e); } });
    document.getElementById("quit-btn").addEventListener("click", async () => {
      if (!window.confirm(t("top.quit_confirm"))) return;
      try { await api("POST", "quit"); } catch (e) { /* the server is stopping */ }
      document.getElementById("main").replaceChildren(el("div", { class: "card empty", i18n: "top.stopped" }));
    });
    window.addEventListener("hashchange", route);
    route();
  }
  start().catch((e) => { document.getElementById("main").textContent = String(e); });
})();
