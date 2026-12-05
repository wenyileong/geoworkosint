/* GeoWork OSINT: interactive chart runtime (first-party, no dependencies).
 *
 * Every chart in the interface is made here, so every chart behaves the same way, as the charts of the
 * other tools in the research suite do:
 *   wheel or pinch to zoom (both axes, or one axis only); drag to pan; shift-drag to zoom to a box;
 *   double-click, the Reset button or the 0 key to reset; + and - keys zoom and arrow keys pan;
 *   typed axis ranges; a logarithmic y axis where every value is positive; click a legend entry to hide
 *   or show a layer; drag the lower edge to make the chart taller, or show it full screen;
 *   download as PNG, as SVG (vector, with any images embedded) or the data as CSV.
 * Maps use equal scales on both axes, so distances look the same in every direction; one-axis zoom is
 * not offered there.
 *
 * Layers: image (a grid of values drawn as cells), points, lines (segments), series (a polyline) and bars.
 * All text comes from the t() function passed in, so charts follow the interface language.
 */
(function () {
  "use strict";

  const RAMP = ["#0d0887", "#4c02a1", "#7e03a8", "#a92395", "#cc4778", "#e66c5c", "#f89540", "#f9b625"];
  const MARGIN = { l: 64, r: 16, t: 14, b: 46 };

  function cssVar(name, fallback) {
    const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return v || fallback;
  }
  function hexToRgb(h) { const n = parseInt(h.slice(1), 16); return [(n >> 16) & 255, (n >> 8) & 255, n & 255]; }
  function rampColour(v) {
    const x = Math.max(0, Math.min(1, v)) * (RAMP.length - 1), i = Math.floor(x), f = x - i;
    const a = hexToRgb(RAMP[i]), b = hexToRgb(RAMP[Math.min(i + 1, RAMP.length - 1)]);
    return [0, 1, 2].map((k) => Math.round(a[k] + (b[k] - a[k]) * f));
  }
  function el(tag, attrs, kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k === "text") n.textContent = v; else if (k === "class") n.className = v;
      else if (k.startsWith("on")) n.addEventListener(k.slice(2), v); else if (v !== null && v !== undefined && v !== false) n.setAttribute(k, v === true ? "" : v);
    }
    for (const c of kids || []) if (c) n.appendChild(c);
    return n;
  }
  function niceStep(span, target) {
    const raw = span / Math.max(1, target), mag = Math.pow(10, Math.floor(Math.log10(raw))), r = raw / mag;
    return (r < 1.5 ? 1 : r < 3 ? 2 : r < 7 ? 5 : 10) * mag;
  }
  function ticks(lo, hi, target, log) {
    if (log) {
      const out = [];
      for (let e = Math.floor(lo); e <= Math.ceil(hi); e++) if (e >= lo - 1e-9 && e <= hi + 1e-9) out.push(e);
      return out.length >= 2 ? out : ticks(lo, hi, target, false);
    }
    const step = niceStep(hi - lo, target), out = [];
    for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step) out.push(Math.abs(v) < step * 1e-9 ? 0 : v);
    return out;
  }
  function fmtTick(v, span, locale, log) {
    if (log) return new Intl.NumberFormat(locale, { maximumSignificantDigits: 3 }).format(Math.pow(10, v));
    const digits = Math.max(0, Math.min(6, -Math.floor(Math.log10(Math.max(span, 1e-12) / 5))));
    return new Intl.NumberFormat(locale, { maximumFractionDigits: digits }).format(v);
  }
  function download(name, blob) {
    const a = el("a", { href: URL.createObjectURL(blob), download: name });
    document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 4000);
  }
  function csvText(columns, rows) {
    const q = (v) => { const s = v === null || v === undefined ? "" : String(v); return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s; };
    return [columns.join(","), ...rows.map((r) => columns.map((c) => q(r[c])).join(","))].join("\n") + "\n";
  }
  function xmlEsc(s) { return String(s).replace(/[<>&"]/g, (c) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;", '"': "&quot;" }[c])); }

  // ------------------------------------------------------------------ the chart
  function create(container, spec) {
    const t = spec.t || ((k) => k);
    const state = { spec, view: null, home: null, mode: "xy", logY: false, hidden: new Set(), images: new Map(), drag: null, pointers: new Map() };
    const canvas = el("canvas", { class: "gw-canvas", tabindex: "0", role: "img" });
    const tip = el("div", { class: "gw-tip", hidden: true });
    const sel = el("div", { class: "gw-box", hidden: true });
    const frame = el("div", { class: "gw-frame" }, [canvas, sel, tip]);
    const legend = el("div", { class: "gw-legend" });
    const bar = el("div", { class: "gw-bar" });
    const hint = el("div", { class: "gw-hint" });
    const root = el("div", { class: "gw-chart" }, [bar, frame, legend, hint]);
    container.replaceChildren(root);
    frame.style.height = (spec.height || 460) + "px";

    // ---------------------------------------------------------------- geometry
    function plotRect() {
      const w = frame.clientWidth, h = frame.clientHeight;
      return { l: MARGIN.l, t: MARGIN.t, w: Math.max(10, w - MARGIN.l - MARGIN.r), h: Math.max(10, h - MARGIN.t - MARGIN.b), W: w, H: h };
    }
    const ty = (y) => (state.logY ? Math.log10(y) : y);
    function px(x, r) { const v = state.view; return r.l + (x - v.x0) / (v.x1 - v.x0) * r.w; }
    function py(y, r) { const v = state.view; return r.t + r.h - (ty(y) - v.y0) / (v.y1 - v.y0) * r.h; }
    function unx(X, r) { const v = state.view; return v.x0 + (X - r.l) / r.w * (v.x1 - v.x0); }
    function uny(Y, r) { const v = state.view; return v.y0 + (r.t + r.h - Y) / r.h * (v.y1 - v.y0); }

    function dataBounds() {
      let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
      const add = (x, y) => { if (!Number.isFinite(x) || !Number.isFinite(y)) return; x0 = Math.min(x0, x); x1 = Math.max(x1, x); const yy = ty(y); if (!Number.isFinite(yy)) return; y0 = Math.min(y0, yy); y1 = Math.max(y1, yy); };
      for (const L of spec.layers) {
        if (L.bounds === false) continue;
        if (L.type === "image" || L.type === "picture") { add(L.x0, L.y0); add(L.x1, L.y1); }
        else if (L.type === "cells") L.x.forEach((x, i) => { const h = L.size[i] / 2; add(x - h, L.y[i] - h); add(x + h, L.y[i] + h); });
        else if (L.type === "points") L.data.forEach((p) => add(p.x, p.y));
        else if (L.type === "lines") L.segments.forEach((s) => { add(s[0], s[1]); add(s[2], s[3]); });
        else if (L.type === "series") L.xs.forEach((x, i) => add(x, L.ys[i]));
        else if (L.type === "bars") L.data.forEach((b) => { add(b.x - (b.w || 0) / 2, b.y); add(b.x + (b.w || 0) / 2, state.logY ? b.y : 0); });
      }
      if (spec.xRange) { x0 = spec.xRange[0]; x1 = spec.xRange[1]; }
      if (spec.yRange && !state.logY) { y0 = spec.yRange[0]; y1 = spec.yRange[1]; }
      if (!Number.isFinite(x0)) { x0 = 0; x1 = 1; y0 = 0; y1 = 1; }
      if (x1 - x0 < 1e-9) { x0 -= 1; x1 += 1; }
      if (y1 - y0 < 1e-9) { y0 -= 1; y1 += 1; }
      const px_ = spec.xRange ? 0 : 0.04 * (x1 - x0), py_ = spec.yRange && !state.logY ? 0 : 0.06 * (y1 - y0);
      return fitAspect({ x0: x0 - px_, x1: x1 + px_, y0: y0 - py_, y1: y1 + py_ });
    }
    function fitAspect(v) {
      if (!spec.equal) return v;
      const r = plotRect(), ux = (v.x1 - v.x0) / r.w, uy = (v.y1 - v.y0) / r.h, u = Math.max(ux, uy);
      const cx = (v.x0 + v.x1) / 2, cy = (v.y0 + v.y1) / 2;
      return { x0: cx - u * r.w / 2, x1: cx + u * r.w / 2, y0: cy - u * r.h / 2, y1: cy + u * r.h / 2 };
    }

    // ---------------------------------------------------------------- images
    function imageCanvas(L) {
      const key = L;
      if (state.images.has(key)) return state.images.get(key);
      const c = document.createElement("canvas"); c.width = L.cols; c.height = L.rows;
      const g = c.getContext("2d"), img = g.createImageData(L.cols, L.rows);
      const accent = hexToRgb(cssVar("--accent", "#4f46e5").length === 7 ? cssVar("--accent", "#4f46e5") : "#4f46e5");
      for (let r = 0; r < L.rows; r++) {
        for (let k = 0; k < L.cols; k++) {
          const v = L.values[r * L.cols + k], o = ((L.rows - 1 - r) * L.cols + k) * 4;  // row 0 is the bottom
          let rgb = [0, 0, 0], a = 0;
          if (L.palette === "regions") { if (v >= 2) { rgb = accent; a = 150; } else if (v >= 1) { rgb = accent; a = 70; } }
          else if (v >= (L.floor === undefined ? 0.002 : L.floor)) { rgb = rampColour(Math.pow(v, 0.5)); a = Math.round(255 * Math.min(1, 0.1 + 0.9 * Math.pow(v, 0.45)) * (L.alpha === undefined ? 0.85 : L.alpha)); }
          img.data[o] = rgb[0]; img.data[o + 1] = rgb[1]; img.data[o + 2] = rgb[2]; img.data[o + 3] = a;
        }
      }
      g.putImageData(img, 0, 0);
      state.images.set(key, c);
      return c;
    }

    // ---------------------------------------------------------------- drawing
    function shape(g, kind, X, Y, s) {
      g.beginPath();
      if (kind === "diamond") { g.moveTo(X, Y - s); g.lineTo(X + s, Y); g.lineTo(X, Y + s); g.lineTo(X - s, Y); g.closePath(); }
      else if (kind === "square") g.rect(X - s * 0.85, Y - s * 0.85, s * 1.7, s * 1.7);
      else if (kind === "cross") { g.moveTo(X - s, Y - s); g.lineTo(X + s, Y + s); g.moveTo(X + s, Y - s); g.lineTo(X - s, Y + s); }
      else g.arc(X, Y, s, 0, Math.PI * 2);
    }
    function draw(target, scale) {
      const r = plotRect(), dpr = scale || window.devicePixelRatio || 1;
      const c = target || canvas;
      c.width = Math.round(r.W * dpr); c.height = Math.round(r.H * dpr);
      if (!target) { c.style.width = r.W + "px"; c.style.height = r.H + "px"; }
      const g = c.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0);
      const ink = cssVar("--text", "#1c1f2a"), muted = cssVar("--muted", "#6b7280"), line = cssVar("--line", "#e7e8ec"), surface = cssVar("--surface", "#fff");
      g.fillStyle = surface; g.fillRect(0, 0, r.W, r.H);
      const v = state.view, locale = spec.locale || "en-GB";
      const xt = spec.xTicks ? spec.xTicks.map((k) => k.x).filter((x) => x >= v.x0 && x <= v.x1) : ticks(v.x0, v.x1, Math.max(3, r.w / 90), false), yt = ticks(v.y0, v.y1, Math.max(3, r.h / 60), state.logY);
      g.strokeStyle = line; g.lineWidth = 1; g.font = "12px " + cssVar("--font", "sans-serif"); g.fillStyle = muted;
      g.textAlign = "center"; g.textBaseline = "top";
      const xlab = (x) => { const c = spec.xTicks && spec.xTicks.find((k) => k.x === x); return c ? c.label : fmtTick(x, v.x1 - v.x0, locale, false); };
      xt.forEach((x) => { const X = Math.round(px(x, r)) + 0.5; g.beginPath(); g.moveTo(X, r.t); g.lineTo(X, r.t + r.h); g.stroke(); g.fillText(xlab(x), X, r.t + r.h + 6); });
      g.textAlign = "right"; g.textBaseline = "middle";
      yt.forEach((y) => { const Y = Math.round(r.t + r.h - (y - v.y0) / (v.y1 - v.y0) * r.h) + 0.5; g.beginPath(); g.moveTo(r.l, Y); g.lineTo(r.l + r.w, Y); g.stroke(); g.fillText(fmtTick(spec.yNegate ? (0 - y || 0) : y, v.y1 - v.y0, locale, state.logY), r.l - 8, Y); });
      g.textAlign = "center"; g.textBaseline = "bottom"; g.fillStyle = ink;
      if (spec.xLabel) g.fillText(spec.xLabel, r.l + r.w / 2, r.H - 4);
      if (spec.yLabel) { g.save(); g.translate(14, r.t + r.h / 2); g.rotate(-Math.PI / 2); g.textBaseline = "middle"; g.fillText(spec.yLabel, 0, 0); g.restore(); }
      g.save(); g.beginPath(); g.rect(r.l, r.t, r.w, r.h); g.clip();
      for (const L of spec.layers) {
        if (state.hidden.has(L.group || L.label)) continue;
        if (L.type === "image") {
          g.imageSmoothingEnabled = false;
          const X0 = px(L.x0, r), X1 = px(L.x1, r), Y1 = py(L.y1, r), Y0 = py(L.y0, r);
          g.drawImage(imageCanvas(L), X0, Y1, X1 - X0, Y0 - Y1);
        } else if (L.type === "picture") {           // a photograph or frame; blurred unless revealed (SAFE-01)
          const X0 = px(L.x0, r), X1 = px(L.x1, r), Y1 = py(L.y1, r), Y0 = py(L.y0, r);
          g.save(); g.imageSmoothingEnabled = (X1 - X0) < L.src.width * 2;
          if (L.blur) g.filter = "blur(" + Math.max(8, Math.round((X1 - X0) / 60)) + "px)";
          g.drawImage(L.src, X0, Y1, X1 - X0, Y0 - Y1); g.restore();
        } else if (L.type === "cells") {
          const a = L.alpha === undefined ? 0.85 : L.alpha;
          for (let k = 0; k < L.x.length; k++) {
            const v = L.value[k]; if (v < (L.floor === undefined ? 0.002 : L.floor)) continue;
            const h = L.size[k] / 2, X0 = px(L.x[k] - h, r), X1 = px(L.x[k] + h, r), Y0 = py(L.y[k] - h, r), Y1 = py(L.y[k] + h, r);
            if (X1 < r.l || X0 > r.l + r.w || Y0 < r.t || Y1 > r.t + r.h) continue;
            const c = rampColour(Math.pow(v, 0.5));
            g.fillStyle = "rgba(" + c[0] + "," + c[1] + "," + c[2] + "," + (Math.min(1, 0.1 + 0.9 * Math.pow(v, 0.45)) * a).toFixed(3) + ")";
            g.fillRect(X0, Y1, Math.max(1, X1 - X0 + 0.5), Math.max(1, Y0 - Y1 + 0.5));
          }
        } else if (L.type === "lines") {
          g.strokeStyle = L.color || ink; g.lineWidth = L.width || 1.5; g.setLineDash(L.dash || []);
          g.beginPath(); L.segments.forEach((s) => { g.moveTo(px(s[0], r), py(s[1], r)); g.lineTo(px(s[2], r), py(s[3], r)); }); g.stroke(); g.setLineDash([]);
        } else if (L.type === "series") {
          g.strokeStyle = L.color || ink; g.lineWidth = L.width || 2; g.setLineDash(L.dash || []);
          g.beginPath(); let started = false;
          L.xs.forEach((x, i) => { const y = L.ys[i]; if (!Number.isFinite(ty(y))) { started = false; return; } const X = px(x, r), Y = py(y, r); if (started) g.lineTo(X, Y); else { g.moveTo(X, Y); started = true; } });
          g.stroke(); g.setLineDash([]);
        } else if (L.type === "bars") {
          g.fillStyle = L.color || cssVar("--accent", "#4f46e5");
          L.data.forEach((b) => { const w = b.w || 1, X0 = px(b.x - w / 2, r), X1 = px(b.x + w / 2, r), Y = py(b.y, r), Yb = state.logY ? r.t + r.h : py(0, r); g.fillRect(X0 + 1, Math.min(Y, Yb), Math.max(1, X1 - X0 - 2), Math.abs(Yb - Y)); });
        } else if (L.type === "points") {
          const s = L.size || 5;
          L.data.forEach((p) => {
            const X = px(p.x, r), Y = py(p.y, r);
            shape(g, L.shape, X, Y, s);
            if (L.shape === "cross" || L.shape === "ring") { g.strokeStyle = L.color || ink; g.lineWidth = L.shape === "ring" ? 2.5 : 3; g.stroke(); }
            else { g.fillStyle = L.color || ink; g.fill(); g.strokeStyle = surface; g.lineWidth = 1.5; g.stroke(); }
            if (L.labels && p.label) { g.fillStyle = ink; g.textAlign = "left"; g.textBaseline = "bottom"; g.fillText(p.label, X + s + 3, Y - 2); }
          });
        }
      }
      g.restore();
      g.strokeStyle = muted; g.lineWidth = 1; g.strokeRect(r.l + 0.5, r.t + 0.5, r.w - 1, r.h - 1);
      if (spec.watermark) { g.fillStyle = muted; g.textAlign = "right"; g.textBaseline = "top"; g.font = "11px " + cssVar("--font", "sans-serif"); g.fillText(spec.watermark, r.l + r.w - 6, r.t + 6); }
    }

    // ---------------------------------------------------------------- view changes
    function setView(v, keepAspect) {
      if (!(v.x1 > v.x0) || !(v.y1 > v.y0)) return;
      state.view = keepAspect === false ? v : fitAspect(v);
      syncInputs(); draw();
    }
    function zoomAt(X, Y, factor, mode) {
      const r = plotRect(), v = state.view, cx = unx(X, r), cy = uny(Y, r);
      const m = spec.equal ? "xy" : mode || state.mode;
      const fx = m === "y" ? 1 : factor, fy = m === "x" ? 1 : factor;
      setView({ x0: cx - (cx - v.x0) * fx, x1: cx + (v.x1 - cx) * fx, y0: cy - (cy - v.y0) * fy, y1: cy + (v.y1 - cy) * fy }, false);
    }
    function pan(dX, dY) {
      const r = plotRect(), v = state.view, sx = (v.x1 - v.x0) / r.w, sy = (v.y1 - v.y0) / r.h;
      const m = spec.equal ? "xy" : state.mode;
      const ddx = m === "y" ? 0 : -dX * sx, ddy = m === "x" ? 0 : dY * sy;
      setView({ x0: v.x0 + ddx, x1: v.x1 + ddx, y0: v.y0 + ddy, y1: v.y1 + ddy }, false);
    }
    function reset() { state.home = dataBounds(); setView(state.home, false); }

    // ---------------------------------------------------------------- pointer and keyboard
    canvas.addEventListener("wheel", (e) => { e.preventDefault(); const b = canvas.getBoundingClientRect(); zoomAt(e.clientX - b.left, e.clientY - b.top, Math.exp(e.deltaY * 0.0015)); }, { passive: false });
    canvas.addEventListener("pointerdown", (e) => {
      canvas.setPointerCapture(e.pointerId); canvas.focus({ preventScroll: true });
      const b = canvas.getBoundingClientRect();
      state.pointers.set(e.pointerId, { x: e.clientX - b.left, y: e.clientY - b.top });
      if (state.pointers.size === 2) { const [a, c] = [...state.pointers.values()]; state.drag = { pinch: Math.hypot(a.x - c.x, a.y - c.y) }; return; }
      state.drag = { x: e.clientX - b.left, y: e.clientY - b.top, box: e.shiftKey };
    });
    canvas.addEventListener("pointermove", (e) => {
      const b = canvas.getBoundingClientRect(), X = e.clientX - b.left, Y = e.clientY - b.top;
      if (state.pointers.has(e.pointerId)) state.pointers.set(e.pointerId, { x: X, y: Y });
      const d = state.drag;
      if (d && d.pinch && state.pointers.size === 2) {
        const [a, c] = [...state.pointers.values()], dist = Math.hypot(a.x - c.x, a.y - c.y);
        if (dist > 0) { zoomAt((a.x + c.x) / 2, (a.y + c.y) / 2, d.pinch / dist); d.pinch = dist; }
        return;
      }
      if (d && d.box) {
        sel.hidden = false;
        Object.assign(sel.style, { left: Math.min(d.x, X) + "px", top: Math.min(d.y, Y) + "px", width: Math.abs(X - d.x) + "px", height: Math.abs(Y - d.y) + "px" });
        return;
      }
      if (d) { pan(X - d.x, Y - d.y); d.x = X; d.y = Y; d.moved = true; tip.hidden = true; return; }
      hover(X, Y);
    });
    function endDrag(e) {
      const d = state.drag; state.pointers.delete(e.pointerId);
      if (d && !d.box && !d.moved && !d.pinch && spec.onPick && e.type === "pointerup") {
        const b = canvas.getBoundingClientRect(), r = plotRect(), X = e.clientX - b.left, Y = e.clientY - b.top;
        if (X >= r.l && X <= r.l + r.w && Y >= r.t && Y <= r.t + r.h) spec.onPick(unx(X, r), uny(Y, r));
      }
      if (d && d.box) {
        sel.hidden = true;
        const b = canvas.getBoundingClientRect(), X = e.clientX - b.left, Y = e.clientY - b.top, r = plotRect();
        if (Math.abs(X - d.x) > 6 && Math.abs(Y - d.y) > 6) {
          const xa = unx(Math.min(d.x, X), r), xb = unx(Math.max(d.x, X), r), ya = uny(Math.max(d.y, Y), r), yb = uny(Math.min(d.y, Y), r);
          const v = state.view, m = spec.equal ? "xy" : state.mode;
          setView({ x0: m === "y" ? v.x0 : xa, x1: m === "y" ? v.x1 : xb, y0: m === "x" ? v.y0 : ya, y1: m === "x" ? v.y1 : yb });
        }
      }
      if (state.pointers.size === 0) state.drag = null;
    }
    canvas.addEventListener("pointerup", endDrag);
    canvas.addEventListener("pointercancel", endDrag);
    canvas.addEventListener("pointerleave", () => { tip.hidden = true; });
    canvas.addEventListener("dblclick", reset);
    canvas.addEventListener("keydown", (e) => {
      const r = plotRect(), cx = r.l + r.w / 2, cy = r.t + r.h / 2;
      const acts = { "+": () => zoomAt(cx, cy, 0.8), "=": () => zoomAt(cx, cy, 0.8), "-": () => zoomAt(cx, cy, 1.25), "0": reset,
        ArrowLeft: () => pan(40, 0), ArrowRight: () => pan(-40, 0), ArrowUp: () => pan(0, 40), ArrowDown: () => pan(0, -40) };
      if (acts[e.key]) { e.preventDefault(); acts[e.key](); }
    });

    function hover(X, Y) {
      const r = plotRect();
      if (X < r.l || X > r.l + r.w || Y < r.t || Y > r.t + r.h) { tip.hidden = true; return; }
      let best = null, bestD = 12;
      for (const L of spec.layers) {
        if (L.type !== "points" || state.hidden.has(L.group || L.label)) continue;
        for (const p of L.data) { const d = Math.hypot(px(p.x, r) - X, py(p.y, r) - Y); if (d < bestD) { bestD = d; best = { L, p }; } }
      }
      const locale = spec.locale || "en-GB", nf = (n) => new Intl.NumberFormat(locale, { maximumFractionDigits: 2 }).format(n);
      let text;
      if (best) text = (best.p.tip || ((best.L.label ? best.L.label + ": " : "") + (best.p.label || ""))) + "\n" + nf(best.p.x) + ", " + nf(spec.yNegate ? (0 - best.p.y || 0) : best.p.y);
      else {
        const x = unx(X, r), yv = uny(Y, r), y = state.logY ? Math.pow(10, yv) : yv;
        text = (spec.xShort || "x") + " " + nf(x) + "  ·  " + (spec.yShort || "y") + " " + nf(spec.yNegate ? (0 - y || 0) : y);
        for (const L of spec.layers) {
          if (L.type === "cells" && !state.hidden.has(L.group || L.label) && L.valueLabel) {
            for (let k = 0; k < L.x.length; k++) {
              const h = L.size[k] / 2;
              if (Math.abs(x - L.x[k]) <= h && Math.abs(y - L.y[k]) <= h) { text += "\n" + L.valueLabel + " " + new Intl.NumberFormat(locale, { maximumSignificantDigits: 3 }).format(L.value[k]) + "  ·  " + nf(L.size[k]) + " m"; break; }
            }
            continue;
          }
          if (L.type !== "image" || state.hidden.has(L.group || L.label) || !L.valueLabel) continue;
          const k = Math.floor((x - L.x0) / (L.x1 - L.x0) * L.cols), rr = Math.floor((y - L.y0) / (L.y1 - L.y0) * L.rows);
          if (k >= 0 && k < L.cols && rr >= 0 && rr < L.rows) text += "\n" + L.valueLabel + " " + new Intl.NumberFormat(locale, { maximumSignificantDigits: 3 }).format(L.values[rr * L.cols + k]);
        }
      }
      tip.textContent = text; tip.hidden = false;
      tip.style.left = Math.min(X + 14, r.W - 220) + "px"; tip.style.top = Math.max(0, Y - 10) + "px";
    }

    // ---------------------------------------------------------------- toolbar
    const inputs = {};
    function syncInputs() {
      const v = state.view, f = (n) => String(Number(n.toPrecision(6)));
      if (!inputs.x0) return;
      inputs.x0.value = f(v.x0); inputs.x1.value = f(v.x1);
      inputs.y0.value = f(state.logY ? Math.pow(10, v.y0) : v.y0); inputs.y1.value = f(state.logY ? Math.pow(10, v.y1) : v.y1);
    }
    function buildBar() {
      const btn = (key, on, title) => el("button", { type: "button", class: "btn btn-ghost btn-small", text: t(key), title: title ? t(title) : null, onclick: on });
      const kids = [btn("chart.reset", reset, "chart.reset_title")];
      if (!spec.equal) {
        const mode = el("select", { class: "select select-small", "aria-label": t("chart.zoom_mode"), title: t("chart.zoom_mode") });
        [["xy", "chart.zoom_xy"], ["x", "chart.zoom_x"], ["y", "chart.zoom_y"]].forEach(([v, k]) => mode.appendChild(el("option", { value: v, text: t(k) })));
        mode.value = state.mode; mode.addEventListener("change", () => { state.mode = mode.value; });
        kids.push(mode);
      }
      const positive = !spec.equal && spec.allowLog !== false && spec.layers.every((L) => L.type === "image" || L.type === "cells" ||
        (L.type === "series" ? L.ys.every((y) => y > 0) : L.type === "bars" ? L.data.every((b) => b.y > 0) : L.type === "points" ? L.data.every((p) => p.y > 0) : L.segments.every((s) => s[1] > 0 && s[3] > 0)));
      if (positive) {
        const cb = el("input", { type: "checkbox" });
        cb.addEventListener("change", () => { state.logY = cb.checked; reset(); });
        kids.push(el("label", { class: "gw-check" }, [cb, document.createTextNode(" " + t("chart.log_y"))]));
      }
      ["x0", "x1", "y0", "y1"].forEach((k) => { inputs[k] = el("input", { type: "text", inputmode: "decimal", class: "input input-small", "aria-label": t("chart.range_" + k) }); });
      const apply = () => {
        const n = (k) => Number(inputs[k].value.replace(",", "."));
        let y0 = n("y0"), y1 = n("y1");
        if (state.logY) { if (!(y0 > 0 && y1 > 0)) return; y0 = Math.log10(y0); y1 = Math.log10(y1); }
        setView({ x0: n("x0"), x1: n("x1"), y0, y1 });
      };
      Object.values(inputs).forEach((i) => i.addEventListener("keydown", (e) => { if (e.key === "Enter") apply(); }));
      const ranges = el("details", { class: "gw-ranges" }, [el("summary", { text: t("chart.ranges") }),
        el("div", { class: "gw-range-row" }, [el("span", { text: spec.xShort || "x" }), inputs.x0, el("span", { text: t("chart.to") }), inputs.x1]),
        el("div", { class: "gw-range-row" }, [el("span", { text: spec.yShort || "y" }), inputs.y0, el("span", { text: t("chart.to") }), inputs.y1]),
        btn("chart.apply", apply)]);
      kids.push(ranges);
      kids.push(el("span", { class: "gw-spacer" }));
      kids.push(btn("chart.png", () => exportPng(), "chart.png_title"), btn("chart.svg", () => exportSvg(), "chart.svg_title"));
      if (spec.csv) kids.push(btn("chart.csv", () => download((spec.name || "chart") + ".csv", new Blob([csvText(spec.csv.columns, spec.csv.rows)], { type: "text/csv" })), "chart.csv_title"));
      kids.push(btn("chart.fullscreen", () => { if (document.fullscreenElement) document.exitFullscreen(); else root.requestFullscreen && root.requestFullscreen(); }, "chart.fullscreen_title"));
      bar.replaceChildren(...kids);
      hint.textContent = t(spec.equal ? "chart.hint_map" : "chart.hint");
      canvas.setAttribute("aria-label", t("chart.aria", { name: spec.title || spec.name || "" }));
    }
    function buildLegend() {
      const items = (spec.layers || []).filter((L) => L.label && L.legend !== false);
      legend.replaceChildren(...items.map((L) => {
        const sw = el("span", { class: "gw-swatch gw-" + (L.type === "points" ? (L.shape || "circle") : L.palette === "regions" ? "regions" : L.type === "cells" ? "image" : L.dash ? "dashed" : L.type) });
        sw.style.setProperty("--c", L.color || (L.type === "image" ? (L.palette === "regions" ? cssVar("--accent", "#4f46e5") : RAMP[5]) : cssVar("--text", "#111")));
        const key = L.group || L.label;
        const b = el("button", { type: "button", class: "gw-legend-item" + (state.hidden.has(key) ? " off" : ""), "aria-pressed": String(!state.hidden.has(key)), title: t("chart.legend_toggle") }, [sw, document.createTextNode(L.label)]);
        b.addEventListener("click", () => { if (state.hidden.has(key)) state.hidden.delete(key); else state.hidden.add(key); buildLegend(); draw(); });
        return b;
      }));
    }

    // ---------------------------------------------------------------- export
    function exportPng() {
      const c = document.createElement("canvas"); draw(c, 2);
      c.toBlob((b) => download((spec.name || "chart") + ".png", b), "image/png");
    }
    function exportSvg() {
      const r = plotRect(), v = state.view, locale = spec.locale || "en-GB";
      const ink = cssVar("--text", "#1c1f2a"), muted = cssVar("--muted", "#6b7280"), line = cssVar("--line", "#e7e8ec"), surface = cssVar("--surface", "#fff");
      const out = [`<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="${r.W}" height="${r.H}" viewBox="0 0 ${r.W} ${r.H}" font-family="Segoe UI, Noto Sans, sans-serif" font-size="12">`,
        `<rect width="${r.W}" height="${r.H}" fill="${surface}"/>`, `<defs><clipPath id="plot"><rect x="${r.l}" y="${r.t}" width="${r.w}" height="${r.h}"/></clipPath></defs>`];
      (spec.xTicks ? spec.xTicks.map((k) => k.x).filter((x) => x >= v.x0 && x <= v.x1) : ticks(v.x0, v.x1, Math.max(3, r.w / 90), false)).forEach((x) => { const X = px(x, r).toFixed(1), c = spec.xTicks && spec.xTicks.find((k) => k.x === x); out.push(`<line x1="${X}" y1="${r.t}" x2="${X}" y2="${r.t + r.h}" stroke="${line}"/><text x="${X}" y="${r.t + r.h + 18}" text-anchor="middle" fill="${muted}">${xmlEsc(c ? c.label : fmtTick(x, v.x1 - v.x0, locale, false))}</text>`); });
      ticks(v.y0, v.y1, Math.max(3, r.h / 60), state.logY).forEach((y) => { const Y = (r.t + r.h - (y - v.y0) / (v.y1 - v.y0) * r.h).toFixed(1); out.push(`<line x1="${r.l}" y1="${Y}" x2="${r.l + r.w}" y2="${Y}" stroke="${line}"/><text x="${r.l - 8}" y="${Y}" text-anchor="end" dominant-baseline="middle" fill="${muted}">${xmlEsc(fmtTick(spec.yNegate ? (0 - y || 0) : y, v.y1 - v.y0, locale, state.logY))}</text>`); });
      out.push('<g clip-path="url(#plot)">');
      for (const L of spec.layers) {
        if (state.hidden.has(L.group || L.label)) continue;
        if (L.type === "picture") {
          if (L.blur) continue;                       // a hidden picture is never written into an export
          const X0 = px(L.x0, r), X1 = px(L.x1, r), Y1 = py(L.y1, r), Y0 = py(L.y0, r);
          const c = document.createElement("canvas"); c.width = L.src.width; c.height = L.src.height; c.getContext("2d").drawImage(L.src, 0, 0);
          out.push(`<image x="${X0.toFixed(1)}" y="${Y1.toFixed(1)}" width="${(X1 - X0).toFixed(1)}" height="${(Y0 - Y1).toFixed(1)}" preserveAspectRatio="none" href="${c.toDataURL("image/png")}"/>`);
        } else if (L.type === "image") {
          const X0 = px(L.x0, r), X1 = px(L.x1, r), Y1 = py(L.y1, r), Y0 = py(L.y0, r);
          out.push(`<image x="${X0.toFixed(1)}" y="${Y1.toFixed(1)}" width="${(X1 - X0).toFixed(1)}" height="${(Y0 - Y1).toFixed(1)}" preserveAspectRatio="none" style="image-rendering:pixelated" href="${imageCanvas(L).toDataURL("image/png")}"/>`);
        } else if (L.type === "cells") {
          const a = L.alpha === undefined ? 0.85 : L.alpha;
          for (let k = 0; k < L.x.length; k++) {
            const v = L.value[k]; if (v < (L.floor === undefined ? 0.002 : L.floor)) continue;
            const h = L.size[k] / 2, X0 = px(L.x[k] - h, r), X1 = px(L.x[k] + h, r), Y0 = py(L.y[k] - h, r), Y1 = py(L.y[k] + h, r);
            const c = rampColour(Math.pow(v, 0.5));
            out.push(`<rect x="${X0.toFixed(1)}" y="${Y1.toFixed(1)}" width="${Math.max(0.5, X1 - X0).toFixed(1)}" height="${Math.max(0.5, Y0 - Y1).toFixed(1)}" fill="rgb(${c.join(",")})" fill-opacity="${(Math.min(1, 0.1 + 0.9 * Math.pow(v, 0.45)) * a).toFixed(3)}"/>`);
          }
        } else if (L.type === "lines") {
          const d = L.segments.map((s) => `M${px(s[0], r).toFixed(1)} ${py(s[1], r).toFixed(1)}L${px(s[2], r).toFixed(1)} ${py(s[3], r).toFixed(1)}`).join("");
          out.push(`<path d="${d}" stroke="${L.color || ink}" stroke-width="${L.width || 1.5}" fill="none"${L.dash ? ` stroke-dasharray="${L.dash.join(" ")}"` : ""}/>`);
        } else if (L.type === "series") {
          const pts = L.xs.map((x, i) => [x, L.ys[i]]).filter((p) => Number.isFinite(ty(p[1])));
          out.push(`<polyline points="${pts.map((p) => px(p[0], r).toFixed(1) + "," + py(p[1], r).toFixed(1)).join(" ")}" stroke="${L.color || ink}" stroke-width="${L.width || 2}" fill="none"${L.dash ? ` stroke-dasharray="${L.dash.join(" ")}"` : ""}/>`);
        } else if (L.type === "bars") {
          L.data.forEach((b) => { const w = b.w || 1, X0 = px(b.x - w / 2, r), X1 = px(b.x + w / 2, r), Y = py(b.y, r), Yb = state.logY ? r.t + r.h : py(0, r); out.push(`<rect x="${(X0 + 1).toFixed(1)}" y="${Math.min(Y, Yb).toFixed(1)}" width="${Math.max(1, X1 - X0 - 2).toFixed(1)}" height="${Math.abs(Yb - Y).toFixed(1)}" fill="${L.color || cssVar("--accent", "#4f46e5")}"/>`); });
        } else if (L.type === "points") {
          const s = L.size || 5, col = L.color || ink;
          L.data.forEach((p) => {
            const X = px(p.x, r).toFixed(1), Y = py(p.y, r).toFixed(1);
            if (L.shape === "cross") out.push(`<path d="M${X - s} ${Y - s}L${+X + s} ${+Y + s}M${+X + s} ${Y - s}L${X - s} ${+Y + s}" stroke="${col}" stroke-width="3"/>`);
            else if (L.shape === "ring") out.push(`<circle cx="${X}" cy="${Y}" r="${s}" fill="none" stroke="${col}" stroke-width="2.5"/>`);
            else if (L.shape === "diamond") out.push(`<path d="M${X} ${Y - s}L${+X + s} ${Y}L${X} ${+Y + s}L${X - s} ${Y}Z" fill="${col}" stroke="${surface}"/>`);
            else out.push(`<circle cx="${X}" cy="${Y}" r="${s}" fill="${col}" stroke="${surface}" stroke-width="1.5"/>`);
            if (L.labels && p.label) out.push(`<text x="${+X + s + 3}" y="${Y - 2}" fill="${ink}">${xmlEsc(p.label)}</text>`);
          });
        }
      }
      out.push("</g>", `<rect x="${r.l + 0.5}" y="${r.t + 0.5}" width="${r.w - 1}" height="${r.h - 1}" fill="none" stroke="${muted}"/>`);
      if (spec.xLabel) out.push(`<text x="${r.l + r.w / 2}" y="${r.H - 6}" text-anchor="middle" fill="${ink}">${xmlEsc(spec.xLabel)}</text>`);
      if (spec.yLabel) out.push(`<text transform="translate(14 ${r.t + r.h / 2}) rotate(-90)" text-anchor="middle" dominant-baseline="middle" fill="${ink}">${xmlEsc(spec.yLabel)}</text>`);
      if (spec.watermark) out.push(`<text x="${r.l + r.w - 6}" y="${r.t + 16}" text-anchor="end" font-size="11" fill="${muted}">${xmlEsc(spec.watermark)}</text>`);
      out.push("</svg>");
      download((spec.name || "chart") + ".svg", new Blob([out.join("\n")], { type: "image/svg+xml" }));
    }

    // ---------------------------------------------------------------- lifecycle
    const ro = new ResizeObserver(() => { if (state.view) { state.view = fitAspect(state.view); syncInputs(); draw(); } });
    ro.observe(frame);
    function update(next) {
      Object.assign(spec, next || {}); state.images.clear();
      buildBar(); buildLegend(); reset();
    }
    update();
    return { update, reset, redraw: () => { state.images.clear(); buildBar(); buildLegend(); draw(); }, destroy: () => ro.disconnect(), view: () => Object.assign({}, state.view), root, canvas,
      zoomAt, pan, setView };
  }

  window.GWPlot = { create, ticks, niceStep, RAMP };
})();
