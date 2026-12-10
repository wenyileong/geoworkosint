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
    scenario: null, reveal: false, sim: null, calib: null, job: null, caseResult: null, casePath: "", card: null, work: null };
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
    S.page = ["overview", "simulator", "calibration", "geodesy", "reference", "media", "sound", "cases", "methods"].includes(page) ? page : "overview";
    document.querySelectorAll(".sidenav a").forEach((a) => a.classList.toggle("active", a.dataset.page === S.page));
    render();
  }
  function render() {
    clearCharts();
    const main = document.getElementById("main");
    main.replaceChildren();
    ({ overview: renderOverview, simulator: renderSimulator, calibration: renderCalibration, geodesy: renderGeodesy,
      reference: renderReference, media: renderMedia, sound: renderSound, cases: renderCases, methods: renderMethods })[S.page](main);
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
    main.append(el("div", { class: "card" }, [guide("media"), el("div", { class: "controls" }, [field("media.path", path, "media.formats"), open]),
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
      onclick: () => { if (!M.reveal && !window.confirm(t("media.reveal_confirm"))) return; M.reveal = !M.reveal; drawMedia(out); } });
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
    const rec = S.work && info.frames === 1 && S.work.allowed.includes("measure") ? el("button", { class: "btn", type: "button", i18n: "media.record_open", disabled: M.items.length ? null : "" }) : null;
    if (rec) rec.addEventListener("click", async () => {
      const why = window.prompt(t("work.justification_prompt")) || "";
      try {
        const lens = M.items.some((it) => it.tool === "column_bearing" || it.tool === "skyline_point") ? lensBody() : null;
        const r = await api("POST", "session/measurements", { session: S.work.session, id: info.id, lens, items: M.items, justification: why });
        toast(t("media.recorded", { n: r.count, seq: r.seq }));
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
    main.append(el("div", { class: "card" }, [guide("sound"), el("div", { class: "controls" }, [field("sound.path", path, "sound.formats"), open]),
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
    const work = el("div", {});
    main.append(el("div", { class: "card" }, [el("div", { class: "controls" }, [field("cases.path", path), go]), el("p", { class: "muted small", i18n: "cases.readonly" })]),
      el("div", { class: "spacer" }), work, el("div", { class: "spacer" }), out);
    drawWork(work, out, () => path.value);
    if (S.caseResult) drawCase(out);
  }

  // ------------------------------------------------------------------ working on a case (UI-08)
  // The case is opened with the person's own key; the server records each action under their name and the
  // ledger checks it against their roles. Passphrases are sent once, to open the case, and cleared here.
  async function workAct(action, body, work, out, getPath) {
    try {
      const r = await api("POST", "session/" + action, Object.assign({ session: S.work.session }, body));
      Object.assign(S.work, { roles: r.roles, allowed: r.allowed });
      S.caseResult = r.state; drawCase(out); drawWork(work, out, getPath);
      toast(t("work.done"));
      return r.result;
    } catch (e) {
      if (e.code === "session_unknown") { S.work = null; drawWork(work, out, getPath); }
      fail(e); return null;
    }
  }
  function drawWork(work, out, getPath) {
    const W = S.work;
    if (!W) {
      const src = select([["file", "work.key_file"], ["keyring", "work.key_keyring"]], "file");
      const file = el("input", { type: "text", class: "input wide", placeholder: t("work.key_file_placeholder"), "aria-label": t("work.key_file") });
      const user = el("input", { type: "text", class: "input", placeholder: "u_…", "aria-label": t("work.user_id") });
      const kid = el("input", { type: "text", class: "input", "aria-label": t("work.keyring_id") });
      const pass = el("input", { type: "password", class: "input", autocomplete: "off", "aria-label": t("work.passphrase") });
      const vpass = el("input", { type: "password", class: "input", autocomplete: "off", "aria-label": t("work.vault_passphrase") });
      const fileRow = el("div", { class: "pair" }, [field("work.key_file", file), field("work.user_id", user)]);
      const ringRow = el("div", { class: "pair", hidden: true }, [field("work.keyring_id", kid)]);
      src.addEventListener("change", () => { fileRow.hidden = src.value !== "file"; ringRow.hidden = src.value !== "keyring"; });
      const go = el("button", { class: "btn", type: "button", i18n: "work.open" });
      go.addEventListener("click", async () => {
        go.disabled = true;
        const key = src.value === "file" ? { file: file.value, user_id: user.value, passphrase: pass.value } : { keyring_id: kid.value, passphrase: pass.value };
        try {
          const r = await api("POST", "session/open", { path: getPath(), key, vault_passphrase: vpass.value });
          S.work = { session: r.session, user: r.user_id, roles: r.roles, allowed: r.allowed, path: r.path };
          const st = await api("POST", "session/state", { session: r.session });
          S.caseResult = st.state; drawCase(out); drawWork(work, out, getPath);
        } catch (e) { fail(e); } finally { pass.value = ""; vpass.value = ""; go.disabled = false; }
      });
      work.replaceChildren(el("div", { class: "card" }, [el("h2", { i18n: "work.title" }), el("p", { class: "muted small", i18n: "work.note" }),
        el("div", { class: "pair" }, [field("work.key_source", src), field("work.passphrase", pass), field("work.vault_passphrase", vpass, "work.vault_note")]),
        fileRow, ringRow, go]));
      return;
    }
    const can = (a) => W.allowed.includes(a);
    const act = (action, body) => workAct(action, body, work, out, getPath);
    const close = el("button", { class: "btn btn-ghost", type: "button", i18n: "work.close", onclick: async () => {
      try { await api("POST", "session/close", { session: W.session }); } catch (e) { /* already closed */ }
      S.work = null; drawWork(work, out, getPath); } });
    const kids = [el("h2", { i18n: "work.title" }),
      el("p", {}, [t("work.as", { user: W.user, roles: W.roles.map((r) => t("role." + r)).join(", ") }), " ", close]),
      el("p", { class: "muted small mono break", text: W.path })];
    const just = () => window.prompt(t("work.justification_prompt")) || "";
    if (can("note")) {
      const txt = el("textarea", { class: "input wide", rows: "2", "aria-label": t("work.note_text") });
      kids.push(el("h3", { i18n: "work.note_title" }), txt, el("div", { class: "btn-row" }, [
        el("button", { class: "btn", type: "button", i18n: "work.note_add", onclick: () => act("note", { text: txt.value }) }),
        el("button", { class: "btn btn-ghost", type: "button", i18n: "work.checkpoint", onclick: () => act("checkpoint", {}) })]));
    }
    if (can("claim")) {
      const stmt = el("textarea", { class: "input wide", rows: "2", "aria-label": t("work.statement") });
      const band = select(["remote", "unlikely", "realistic_possibility", "likely", "highly_likely", "almost_certain"].map((b) => [b, "band." + b]), "likely");
      const runs = el("select", { class: "select", multiple: true, size: "3", "aria-label": t("work.runs") });
      api("POST", "session/runs", { session: W.session }).then((r) => r.result.runs.forEach((id) => runs.appendChild(el("option", { value: id, text: id })))).catch(fail);
      kids.push(el("h3", { i18n: "work.claim_title" }), field("work.statement", stmt), el("div", { class: "pair" }, [field("work.band", band), field("work.runs", runs, "work.runs_note")]),
        el("button", { class: "btn", type: "button", i18n: "work.claim_add", onclick: () => act("claim.create",
          { statement: stmt.value, band: band.value, runs: Array.from(runs.selectedOptions).map((o) => o.value), justification: just() }) }));
    }
    const claims = (S.caseResult && S.caseResult.claims) || [];
    const rows = [];
    claims.forEach((c) => {
      const btns = [];
      if (c.status === "draft" && can("claim")) {
        btns.push(el("button", { class: "btn btn-ghost", type: "button", i18n: "work.submit", onclick: () => act("claim.submit", { claim: c.lineage, justification: just() }) }));
        btns.push(el("button", { class: "btn btn-ghost", type: "button", i18n: "work.withdraw", onclick: () => { const why = window.prompt(t("work.withdraw_prompt")); if (why) act("claim.withdraw", { claim: c.lineage, reason: why }); } }));
      }
      if (c.status === "under_review" && can("review") && c.author !== W.user) {
        const outcome = select([["approved", "review.approved"], ["changes_requested", "review.changes_requested"], ["rejected", "review.rejected"]], "approved");
        const ch = el("input", { type: "text", class: "input", placeholder: t("work.challenge"), "aria-label": t("work.challenge") });
        btns.push(outcome, ch, el("button", { class: "btn btn-ghost", type: "button", i18n: "work.review", onclick: () => act("review", { claim: c.lineage, outcome: outcome.value, challenge: ch.value, justification: just() }) }));
      }
      // the ledger's rule (reason.review.finalise): an approval of the current version by someone other than
      // the author, no rejection, and the person finalising is the author or a case lead but not the approver
      const cur = c.reviews.filter((v) => v.current);
      const approvers = cur.filter((v) => v.outcome === "approved" && v.reviewer !== c.author).map((v) => v.reviewer);
      const finalisable = approvers.length && !cur.some((v) => v.outcome === "rejected") && approvers[approvers.length - 1] !== W.user
        && (c.author === W.user || W.roles.includes("case_lead"));
      if (c.status === "under_review" && can("finalise") && finalisable) {
        btns.push(el("button", { class: "btn btn-ghost", type: "button", i18n: "work.finalise", onclick: () => act("finalise", { claim: c.lineage, justification: just() }) }));
      }
      if (can("respond") && c.author === W.user) {
        c.reviews.filter((v) => v.outcome !== "approved" && !v.response).forEach((v) => btns.push(el("button", { class: "btn btn-ghost", type: "button", text: t("work.respond", { who: v.reviewer }),
          onclick: () => { const ans = window.prompt(t("work.respond_prompt") + "\n\n" + v.challenge); if (ans) act("review.respond", { review: v.id, response: ans }); } })));
      }
      if (btns.length) rows.push(el("div", { class: "claim" }, [el("p", { class: "small", text: c.statement }), el("div", { class: "btn-row" }, btns)]));
    });
    if (rows.length) kids.push(el("h3", { i18n: "work.claims_title" }), ...rows);
    if (can("export")) {
      const dest = el("input", { type: "text", class: "input wide", placeholder: t("work.export_placeholder"), "aria-label": t("work.export_folder") });
      const prof = select([["standard", "work.profile_standard"], ["disclosure", "work.profile_disclosure"], ["my_s90a", "work.profile_my_s90a"], ["tribunal", "work.profile_tribunal"]], "standard");
      kids.push(el("h3", { i18n: "work.export_title" }), el("div", { class: "pair" }, [field("work.export_folder", dest, "work.export_note"), field("work.profile", prof)]),
        el("button", { class: "btn", type: "button", i18n: "work.export", onclick: () => act("export", { out: dest.value, profile: prof.value, justification: just() }) }));
    }
    work.replaceChildren(el("div", { class: "card" }, kids));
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
          { key: "col.names", id: "names" }, { key: "col.methods", id: "methods" }, { key: "col.roles", id: "roles" }, { key: "col.views", num: true, id: "views" },
          { key: "col.derivations", num: true, id: "derivations" }, { key: "col.exports", num: true, id: "exports" }, { key: "col.last_use", id: "last_use_utc" }], r.objects)]),
      el("div", { class: "spacer" }), claimsCard(r), el("div", { class: "spacer" }), claimsMapCard(r.claims_map || { nodes: [], edges: [] }),
      el("div", { class: "spacer" }), reportCard(r.path));
  }
  // Claims and their review history (REASON-01, REVIEW-01), read-only.
  function claimsCard(r) {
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
          { key: "col.challenge", id: "challenge" }, { key: "col.response", get: (v) => v.response || "" }], c.reviews) : null]));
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
    card.appendChild(el("div", { class: "table-wrap" }, [root]));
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
          el("button", { class: "btn btn-ghost", type: "button", i18n: "cases.report_html", onclick: () => download(stem + ".html", r.html, "text/html") })]),
          markdown(r.markdown));
      } catch (e) { fail(e); } finally { go.disabled = false; }
    });
    return el("div", { class: "card" }, [el("h2", { i18n: "cases.report" }), el("p", { class: "muted small", i18n: "cases.report_note" }), go, out]);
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
