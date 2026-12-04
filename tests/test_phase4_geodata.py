"""Phase 4: reference geodata (import, priors, landmarks) and recorded model runs.

Covers: T-GEODATA-001, T-GEODATA-002, T-GEODATA-003, T-RUN-001
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

import geodata_fixtures as F
from geoworkosint.geo import GeoPoint, LocalFrame, inverse
from geoworkosint.geodata import DistancePrior, LayerError, MaskPrior, RasterPrior, import_layer, landmarks, load_layer, normalise
from geoworkosint.infer import CellSet, Constraint, UniformPrior, fuse, infer
from geoworkosint.infer.diagnostics import run_all
from geoworkosint.infer.record import RecordError, record_model_run, trace_model_run
from geoworkosint.infer.regions import map_point
from geoworkosint.modules import GeometryModule
from geoworkosint.sim import generate, save_scenario
from geoworkosint.sim.calibration import combined_constraints
from geoworkosint_verifier.verify import verify_case


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    d = tmp_path_factory.mktemp("geodata")
    (d / "shp").mkdir()
    return {"land_geojson": F.write_geojson(d / "land.geojson"), "road": F.write_geojson(d / "road.geojson", "road"),
            "landmarks": F.write_geojson(d / "landmarks.geojson", "landmarks"),
            "land_gpkg": F.write_vector(d / "land.gpkg", "GPKG"), "land_fgb": F.write_vector(d / "land.fgb", "FlatGeobuf"),
            "land_zip": F.write_zipped_shapefile(d / "shp"), "dem": F.write_geotiff(d / "dem.tif"), "dir": d}


def _norm(path, **meta):
    return normalise(Path(path).read_bytes(), Path(path).name, {**F.META, **meta})


# --------------------------------------------------------------------------- T-GEODATA-001: import
@pytest.mark.parametrize("key,epsg", [("land_geojson", 4326), ("land_gpkg", 32647), ("land_fgb", 32647), ("land_zip", 32647)])
def test_vector_formats_normalise_to_the_same_wgs84_geometry(files, key, epsg):
    """Covers: T-GEODATA-001"""
    layer = _norm(files[key])
    assert layer["kind"] == "vector" and layer["source_crs"]["epsg"] == epsg and layer["feature_count"] == 1
    assert layer["invalid_geometries"] == 0 and not layer["crs_assumed"]
    ref = _norm(files["land_geojson"])
    for k in ("west", "south", "east", "north"):
        assert abs(float(layer["bounds"][k]) - float(ref["bounds"][k])) < 1e-6
    for ring in layer["features"][0]["geometry"]["coordinates"]:
        for lon, lat in ring:
            assert isinstance(lon, str) and isinstance(lat, str) and "e" not in lon


def test_raster_is_described_and_sampled_in_wgs84(files):
    """Covers: T-GEODATA-001"""
    layer = _norm(files["dem"])
    assert layer["kind"] == "raster" and layer["source_crs"]["epsg"] == 32647 and layer["nodata"] == "-9999"
    assert (layer["width"], layer["height"]) == (60, 60) and layer["valid_pixels"] == 3600 - 25
    from geoworkosint.geodata.layers import sample_raster
    east, _ = LocalFrame(F.CENTRE).point(1000, 0).lon_deg, None
    vals = sample_raster(files["dem"].read_bytes(), "dem.tif", [(F.CENTRE.lon_deg, F.CENTRE.lat_deg), (east, F.CENTRE.lat_deg), (0.0, 0.0)])
    assert vals[0] == pytest.approx(100, abs=6) and vals[1] - vals[0] == pytest.approx(100, abs=12) and vals[2] is None


def test_required_metadata_is_enforced(files):
    """Covers: T-GEODATA-001"""
    for bad in ({"licence": ""}, {"source": None}, {"retrieved_on": "05/12/2026"}, {"retrieved_on": "2026-02-30"},
                {"retrieved_on": "2999-01-01"}, {"positional_accuracy_m": "0"}, {"positional_accuracy_m": "x"}):
        with pytest.raises(LayerError):
            _norm(files["land_geojson"], **bad)


def test_hostile_and_unsupported_files_are_refused(files):
    """Covers: T-GEODATA-001"""
    d = files["dir"]
    (d / "broken.geojson").write_text('{"type": "FeatureCollection", "features": [', encoding="utf-8")
    vrt = ('<VRTDataset rasterXSize="1" rasterYSize="1"><VRTRasterBand dataType="Byte" band="1"><SimpleSource>'
           '<SourceFilename>/etc/passwd</SourceFilename></SimpleSource></VRTRasterBand></VRTDataset>')
    (d / "sneaky.tif").write_text(vrt, encoding="utf-8")
    (d / "map.kml").write_text("<kml/>", encoding="utf-8")
    (d / "nocrs.gpkg").write_bytes(b"")
    for name, code in (("broken.geojson", "layer_unreadable"), ("sneaky.tif", "layer_unreadable"), ("map.kml", "format_unsupported"),
                       ("nocrs.gpkg", "layer_unreadable")):
        with pytest.raises(LayerError) as exc:
            _norm(d / name)
        assert exc.value.code == code, name


def test_import_records_source_and_licence_in_the_ledger(case, files):
    """Covers: T-GEODATA-001"""
    out = import_layer(case, files["land_gpkg"], F.META)
    assert out["layer"]["original_sha256"] == out["original_sha256"]
    loaded = load_layer(case, out["layer_sha256"])
    assert loaded == out["layer"]
    from geoworkosint.inventory import load_events
    ev = [e for e in load_events(case.case_dir) if any(o["role"] == "reference_layer" for o in e.get("outputs") or [])][0]
    assert ev["params"]["licence"] == "CC0-1.0" and ev["params"]["source_crs_epsg"] == 32647
    assert ev["inputs"][0]["sha256"] == out["original_sha256"] and ev["tool"]["name"].endswith("vector")
    with pytest.raises(LayerError):
        import_layer(case, files["dir"] / "broken.geojson", F.META)   # nothing enters the case
    case.close()
    assert verify_case(case.case_dir).outcome == "PASS"


# --------------------------------------------------------------------------- T-GEODATA-002: priors
def test_mask_prior_follows_the_polygon_and_its_hole(files):
    """Covers: T-GEODATA-002"""
    prior = MaskPrior(_norm(files["land_geojson"]), "a" * 64, leak="0.05")
    cells = CellSet.regular(F.CENTRE, 5000.0, 50)
    ld = prior.log_density(cells)
    e, n = cells.enu()
    land = (np.abs(e) < 2990) & (np.abs(n) < 2990) & ~((np.abs(e) < 510) & (np.abs(n) < 510))
    sea = (np.abs(e) > 3010) | (np.abs(n) > 3010) | ((np.abs(e) < 490) & (np.abs(n) < 490))
    assert np.all(ld[land] == 0) and np.allclose(ld[sea], np.log(0.05))
    assert prior.describe() == {"name": "geodata_mask", "params": {"layer_sha256": "a" * 64, "leak": "0.05", "invert": False}}
    with pytest.raises(LayerError):
        MaskPrior(_norm(files["land_geojson"]), "a" * 64, leak="0")
    with pytest.raises(LayerError):
        MaskPrior(_norm(files["road"]), "a" * 64)          # no polygons


def test_distance_prior_falls_away_from_the_road(files):
    """Covers: T-GEODATA-002"""
    prior = DistancePrior(_norm(files["road"]), "b" * 64, scale_m="200", floor="0.01")
    cells = CellSet.regular(F.CENTRE, 4000.0, 40)
    ld = prior.log_density(cells)
    e, n = cells.enu()
    near = (np.abs(n - 2000) <= 101) & (np.abs(e) < 2900)
    far = np.abs(n - 2000) > 2000
    assert near.any() and ld[near].min() > np.log(0.55) and ld[far].max() < np.log(0.02)


def test_raster_prior_rises_with_the_values(files):
    """Covers: T-GEODATA-002"""
    prior = RasterPrior(files["dem"].read_bytes(), "dem.tif", "c" * 64, power="1", floor="0.01")
    cells = CellSet.regular(F.CENTRE, 2000.0, 10)
    ld = prior.log_density(cells)
    e, _ = cells.enu()
    assert np.corrcoef(e, ld)[0, 1] > 0.9 and prior.describe()["params"]["raster_sha256"] == "c" * 64


def test_a_mask_moves_an_ambiguous_answer_onto_land(files):
    """Covers: T-GEODATA-002"""
    # Two bearings from observers either side of the lake: the region spans the lake and its shore.
    lake_edge = LocalFrame(F.CENTRE).point(450, 0)
    sc = generate("geometry", 1, {"mode": "intersection", "points": 2, "sigma_deg": "8"})
    obs = []
    for pid, (de, dn) in (("A", (-2500, 2500)), ("B", (2500, 2500))):
        p = LocalFrame(F.CENTRE).point(de, dn)
        obs.append({"kind": "position", "value": {"point_id": pid, "lat_deg": repr(p.lat_deg), "lon_deg": repr(p.lon_deg)}, "units": "metre",
                    "uncertainty": {"type": "normal", "sigma": "1"}, "reference_frame": {"angle": "not_applicable", "time": "not_applicable", "datum": "WGS84"}})
        obs.append({"kind": "bearing", "value": {"point_id": pid, "azimuth_deg": f"{inverse(p, lake_edge).azimuth1_deg:.6f}"}, "units": "degree",
                    "uncertainty": {"type": "normal", "sigma": "8"}, "reference_frame": {"angle": "true_north", "time": "not_applicable", "datum": "WGS84"}})
    con = [Constraint(GeometryModule(), obs, {"mode": "intersection", "outlier_probability": "0"})]
    plain = infer(F.CENTRE, 4000.0, con)
    masked = fuse(plain.cells, con, [UniformPrior(), MaskPrior(_norm(files["land_geojson"]), "d" * 64, leak="0.001")])
    e, n, _ = LocalFrame(F.CENTRE).to_enu(map_point(masked).lat_deg, map_point(masked).lon_deg)
    assert not (abs(float(e)) < 500 and abs(float(n)) < 500)          # not in the lake
    assert sc is not None


# --------------------------------------------------------------------------- T-GEODATA-003: landmarks
def test_point_features_become_m1_landmarks(files):
    """Covers: T-GEODATA-003"""
    layer = _norm(files["landmarks"], positional_accuracy_m="3")
    pts = landmarks(layer, "e" * 64, id_property="name")
    assert {p["value"]["point_id"] for p in pts} == set(F.LANDMARKS)
    assert all(p["uncertainty"]["sigma"] == "3" and p["value"]["layer_sha256"] == "e" * 64 for p in pts)
    observer = LocalFrame(F.CENTRE).point(0, 0)
    bearings = []
    for p in pts:
        az = inverse(observer, GeoPoint.from_record(p["value"])).azimuth1_deg
        bearings.append({"kind": "bearing", "value": {"point_id": p["value"]["point_id"], "azimuth_deg": f"{az:.6f}"}, "units": "degree",
                         "uncertainty": {"type": "normal", "sigma": "0.5"}, "reference_frame": {"angle": "true_north", "time": "not_applicable", "datum": "WGS84"}})
    post = infer(F.CENTRE, 3000.0, [Constraint(GeometryModule(), pts + bearings, {"mode": "resection"})])
    assert inverse(map_point(post), observer).distance_m < 15
    with pytest.raises(LayerError):
        landmarks(_norm(files["land_geojson"]), "e" * 64)
    with pytest.raises(LayerError):
        landmarks(layer, "e" * 64, id_property="missing_field")


# --------------------------------------------------------------------------- T-RUN-001: recorded model runs
def test_model_run_is_recorded_and_traceable_to_the_layer(case, files, tmp_path):
    """The Phase 4 exit gate: a layer used in a run traces back to its file, licence and source.

    Covers: T-RUN-001
    """
    layer = import_layer(case, files["land_geojson"], F.META)
    sc = generate("combined", 4)
    scen_sha = case.ingest(save_scenario(sc, tmp_path))["outputs"][0]["sha256"]
    from geoworkosint.sim.calibration import infer_scenario
    post = infer_scenario(sc, priors=[UniformPrior(), MaskPrior(load_layer(case, layer["layer_sha256"]), layer["layer_sha256"], leak="0.01")])
    rec = record_model_run(case, post, parents=[scen_sha], diagnostics=run_all(post))
    roles = [o["role"] for o in rec["event"]["outputs"]]
    assert roles == ["observation_set", "constraint_set", "posterior", "credible_region", "credible_region", "diagnostics", "model_run"]
    assert {i["sha256"] for i in rec["event"]["inputs"]} == {scen_sha, layer["layer_sha256"]}
    run_sha = rec["event"]["outputs"][-1]["sha256"]
    stored = json.loads(case.vault.read_verified(run_sha))
    assert stored == rec["model_run"] and stored["prior"]["name"] == "product"
    assert stored["posterior_sha256"] == rec["event"]["outputs"][2]["sha256"]
    case.close()
    trace = trace_model_run(case.case_dir, run_sha)
    lay = [i for i in trace["inputs"] if i.get("kind") == "reference_layer"][0]
    assert (lay["licence"], lay["source"], lay["original_sha256"], lay["original_name"]) == \
        ("CC0-1.0", F.META["source"], layer["original_sha256"], "land.geojson")
    assert verify_case(case.case_dir).outcome == "PASS"
    with pytest.raises(RecordError):
        trace_model_run(case.case_dir, scen_sha)


def test_recording_refuses_runs_without_sources(case):
    """Covers: T-RUN-001"""
    sc = generate("combined", 2)
    from geoworkosint.sim.calibration import infer_scenario
    with pytest.raises(RecordError):
        record_model_run(case, infer_scenario(sc), parents=[])
