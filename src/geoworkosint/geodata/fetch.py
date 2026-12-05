"""Online acquisition of reference geodata (GEODATA-04).

Off by default: nothing is fetched unless the caller passes a ``FetchPolicy`` naming the hosts allowed.
Every request goes through the acquisition layer (``acquire.capture_web``), so the full HTTP exchange is
kept as WARC and ledgered with its URL; the response body is then imported as a reference layer whose
ledger record names the request. OpenStreetMap Overpass responses (``out geom`` JSON) are first converted
to GeoJSON, and the conversion is a recorded derivative too.

Only plain HTTPS is allowed, except to the loopback address (for tests and local mirrors). Services whose
terms forbid caching or extraction must not be added to a policy; the policy records why each host is
allowed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit

from geoworkosint_verifier.canonical import canonicalize

from .. import __version__
from .layers import LayerError, normalise, worker_tool

LOOPBACK = ("127.0.0.1", "localhost", "::1")


@dataclass(frozen=True)
class FetchPolicy:
    """Hosts that may be contacted, each with the reason it is allowed (for example its licence)."""

    allowed_hosts: dict[str, str] = field(default_factory=dict)

    def check(self, url: str) -> str:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if parts.scheme not in ("https", "http") or (parts.scheme == "http" and host not in LOOPBACK):
            raise LayerError("fetch_scheme", "only https is allowed (http only to this computer)")
        if host not in self.allowed_hosts:
            raise LayerError("fetch_host", f"{host or '(none)'} is not in the list of allowed hosts")
        if parts.username or parts.password:
            raise LayerError("fetch_scheme", "credentials in URLs are not allowed")
        return host


def overpass_url(endpoint: str, query: str) -> str:
    """The GET URL of an Overpass query (the query is part of the URL, so it is in the ledger)."""
    if "out geom" not in query.replace("  ", " "):
        raise LayerError("overpass_query", "the query must end with 'out geom;' so that ways carry their geometry")
    return endpoint + ("&" if "?" in endpoint else "?") + urlencode({"data": query})


AREA_KEYS = ("building", "landuse", "natural", "water", "leisure", "amenity", "area", "place")


def overpass_to_geojson(doc: dict) -> tuple[dict, dict]:
    """Nodes become Points and ways LineStrings, or Polygons when closed and tagged as areas.
    Relations are not converted and are counted in the report."""
    if not isinstance(doc, dict) or not isinstance(doc.get("elements"), list):
        raise LayerError("overpass_format", "not an Overpass JSON response")
    feats, skipped = [], {"relations": 0, "ways_without_geometry": 0, "nodes_without_position": 0}
    for el in doc["elements"]:
        t, tags = el.get("type"), el.get("tags") or {}
        props = {"osm_type": t, "osm_id": el.get("id"), **{str(k): str(v) for k, v in tags.items()}}
        if t == "node":
            if "lat" not in el or "lon" not in el:
                skipped["nodes_without_position"] += 1
                continue
            geom = {"type": "Point", "coordinates": [el["lon"], el["lat"]]}
        elif t == "way":
            pts = [[p["lon"], p["lat"]] for p in el.get("geometry") or [] if isinstance(p, dict) and "lat" in p]
            if len(pts) < 2:
                skipped["ways_without_geometry"] += 1
                continue
            closed = len(pts) >= 4 and pts[0] == pts[-1]
            if closed and (tags.get("area") != "no") and any(k in tags for k in AREA_KEYS):
                geom = {"type": "Polygon", "coordinates": [pts]}
            else:
                geom = {"type": "LineString", "coordinates": pts}
        else:
            skipped["relations"] += 1
            continue
        feats.append({"type": "Feature", "properties": props, "geometry": geom})
    if not feats:
        raise LayerError("layer_empty", "the response contained no usable features")
    return {"type": "FeatureCollection", "features": feats}, skipped


def fetch_layer(case, url: str, meta: dict, *, policy: FetchPolicy, kind: str = "geojson", justification: str = "") -> dict:
    """Fetch ``url`` (allowed by ``policy``), capture it, and import the body as a reference layer.

    ``kind`` is ``geojson`` (the body is a GeoJSON file) or ``overpass`` (Overpass ``out geom`` JSON).
    ``meta`` needs ``title``, ``licence`` and ``positional_accuracy_m``; ``source`` defaults to the URL and
    ``retrieved_on`` is today's UTC date.
    """
    from ..acquire import capture_web
    host = policy.check(url)
    if kind not in ("geojson", "overpass"):
        raise LayerError("fetch_kind", "kind must be geojson or overpass")
    meta = {"source": url[:500], **meta, "retrieved_on": datetime.now(timezone.utc).date().isoformat()}
    cap = capture_web(case, url, justification=justification or f"reference geodata from {host} ({policy.allowed_hosts[host][:200]})")
    if cap.status != 200 or cap.body_sha256 is None:
        raise LayerError("fetch_failed", f"the server answered {cap.status}; the capture is kept as evidence")
    body = case.read_for_analysis(cap.body_sha256, "reference geodata import")
    source_sha, name = cap.body_sha256, "fetched.geojson"
    report = None
    if kind == "overpass":
        try:
            doc = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise LayerError("overpass_format", "the response is not JSON") from None
        gj, report = overpass_to_geojson(doc)
        body = json.dumps(gj, ensure_ascii=True).encode("ascii")
        ev = case.derive_many([cap.body_sha256], [(body, "converted_layer")],
                              {"name": "geoworkosint.geodata.fetch.overpass_to_geojson", "version": __version__,
                               "binary_sha256": None, "args": []},
                              params={"skipped": report, "features": len(gj["features"])},
                              justification="Overpass response converted to GeoJSON")
        source_sha = ev["outputs"][0]["sha256"]
    layer = normalise(body, name, meta)
    layer["original_sha256"] = source_sha
    params = {k: layer[k] for k in ("title", "source", "licence", "retrieved_on", "positional_accuracy_m")}
    params.update({"kind": layer["kind"], "source_crs_epsg": layer["source_crs"]["epsg"], "request_url": url[:2000],
                   "warc_sha256": cap.warc_sha256, "fetched_from": host})
    ev = case.derive_many([source_sha], [(canonicalize(layer), "reference_layer")], worker_tool("vector"), params=params,
                          justification=justification or "normalised reference layer (fetched)")
    return {"layer": layer, "layer_sha256": ev["outputs"][0]["sha256"], "warc_sha256": cap.warc_sha256,
            "body_sha256": cap.body_sha256, "conversion": report}
