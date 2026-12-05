/* GeoWork OSINT: map view over an offline basemap (GEODATA-05).
 * MapLibre and PMTiles are vendored in web/vendor (see MANIFEST.json) and loaded only when a map is shown.
 * Styles come from the local server and point only at this computer; the page's Content Security Policy
 * would refuse anything else. Overlays are GeoJSON in WGS84 drawn above the basemap.
 */
(function () {
  "use strict";
  let loading = null;

  function addScript(src) {
    return new Promise((resolve, reject) => {
      const s = document.createElement("script");
      s.src = src; s.onload = resolve; s.onerror = () => reject(new Error("could not load " + src));
      document.head.appendChild(s);
    });
  }
  function load() {
    if (loading) return loading;
    loading = (async () => {
      const css = document.createElement("link");
      css.rel = "stylesheet"; css.href = "vendor/maplibre-gl.css";
      document.head.appendChild(css);
      await addScript("vendor/pmtiles.js");
      await addScript("vendor/maplibre-gl-csp.js");
      window.maplibregl.setWorkerUrl("vendor/maplibre-gl-csp-worker.js");
      const protocol = new window.pmtiles.Protocol();
      window.maplibregl.addProtocol("pmtiles", protocol.tile);
    })();
    return loading;
  }

  const OVERLAY_LAYERS = [
    { id: "ov-fill", type: "fill", filter: ["==", ["geometry-type"], "Polygon"], paint: { "fill-color": ["coalesce", ["get", "_colour"], "#64748b"], "fill-opacity": 0.18 } },
    { id: "ov-line", type: "line", filter: ["!=", ["geometry-type"], "Point"],
      paint: { "line-color": ["coalesce", ["get", "_colour"], "#475569"], "line-width": ["coalesce", ["get", "_width"], 1.5],
        "line-opacity": 0.95 } },
    { id: "ov-point", type: "circle", filter: ["==", ["geometry-type"], "Point"],
      paint: { "circle-color": ["coalesce", ["get", "_colour"], "#0ea5e9"], "circle-radius": ["coalesce", ["get", "_radius"], 5],
        "circle-stroke-color": "#ffffff", "circle-stroke-width": 1.5 } },
  ];

  function bboxOf(gj) {
    let w = 180, s = 90, e = -180, n = -90, any = false;
    const walk = (c) => {
      if (typeof c[0] === "number") { any = true; w = Math.min(w, c[0]); e = Math.max(e, c[0]); s = Math.min(s, c[1]); n = Math.max(n, c[1]); }
      else c.forEach(walk);
    };
    (gj.features || []).forEach((f) => f.geometry && walk(f.geometry.coordinates));
    return any ? [[w, s], [e, n]] : null;
  }

  /** Draw ``opts.styleUrl`` in ``node`` with ``opts.overlay`` (GeoJSON) on top. Returns {destroy, setOverlay}. */
  async function create(node, opts) {
    await load();
    const box = document.createElement("div");
    box.className = "geomap";
    box.style.height = (opts.height || 480) + "px";
    node.replaceChildren(box);
    const map = new window.maplibregl.Map({ container: box, style: opts.styleUrl, attributionControl: { compact: true },
      maxPitch: 0, dragRotate: false, pitchWithRotate: false, cooperativeGestures: false });
    map.touchZoomRotate.disableRotation();
    map.addControl(new window.maplibregl.NavigationControl({ showCompass: false }), "top-right");
    map.addControl(new window.maplibregl.ScaleControl({ unit: "metric" }), "bottom-left");
    let overlay = opts.overlay || { type: "FeatureCollection", features: [] };
    const ready = new Promise((resolve) => map.on("load", resolve));
    ready.then(() => {
      map.addSource("overlay", { type: "geojson", data: overlay });
      OVERLAY_LAYERS.forEach((l) => map.addLayer(Object.assign({ source: "overlay" }, l)));
      const b = bboxOf(overlay);
      if (b && opts.fit !== false) map.fitBounds(b, { padding: 40, maxZoom: 16, duration: 0 });
      if (opts.onReady) opts.onReady(map);
    });
    map.on("click", "ov-point", (e) => {
      const f = e.features && e.features[0];
      if (!f || !f.properties._tip) return;
      new window.maplibregl.Popup({ closeButton: true }).setLngLat(e.lngLat).setText(f.properties._tip).addTo(map);
    });
    return {
      map, ready,
      setOverlay(gj) { overlay = gj; ready.then(() => map.getSource("overlay").setData(gj)); },
      destroy() { try { map.remove(); } catch (e) { /* already gone */ } },
    };
  }

  window.GeoMap = { load, create, bboxOf };
})();
