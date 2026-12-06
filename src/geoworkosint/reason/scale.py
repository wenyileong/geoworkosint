"""The verbal confidence scale (REASON-02).

Each word stands for a band of probability, fixed for an installation and stated in every report. The
bands are modelled on the probability yardstick used in UK intelligence assessment, with its deliberate
gaps (a probability in a gap is not given a word, so that neighbouring words are not confused). This
installation merges "highly unlikely" into "unlikely" because the claim record has six words.

The scale is recorded in each case's ledger (a ``config.change`` event, key ``confidence_scale``) when the
first claim is made, so a report can show the scale in force when each claim was written; changing it
later is a further, visible configuration change.
"""

from __future__ import annotations

from decimal import Decimal

SCALE_ID = "geoworkosint/confidence-scale/v1"
#: (word, lower bound, upper bound), both inclusive, as decimal strings.
BANDS = (
    ("remote", "0", "0.05"),
    ("unlikely", "0.10", "0.35"),
    ("realistic_possibility", "0.40", "0.50"),
    ("likely", "0.55", "0.75"),
    ("highly_likely", "0.80", "0.90"),
    ("almost_certain", "0.95", "1"),
)
WORDS = {"remote": "remote chance", "unlikely": "unlikely", "realistic_possibility": "realistic possibility",
         "likely": "likely", "highly_likely": "highly likely", "almost_certain": "almost certain"}


def scale_record() -> dict:
    return {"scale": SCALE_ID, "bands": [{"band": b, "words": WORDS[b], "from": lo, "to": hi} for b, lo, hi in BANDS]}


def band_for(probability) -> str | None:
    """The word for a probability, or None when it falls in a gap between bands."""
    p = Decimal(str(probability))
    for band, lo, hi in BANDS:
        if Decimal(lo) <= p <= Decimal(hi):
            return band
    return None


def bounds(band: str) -> tuple[Decimal, Decimal]:
    for b, lo, hi in BANDS:
        if b == band:
            return Decimal(lo), Decimal(hi)
    raise KeyError(band)


def ensure_recorded(case) -> dict:
    """Record the scale in the case's ledger unless the current recorded scale is this one."""
    from ..inventory import load_events
    current = None
    for ev in load_events(case.case_dir):
        if ev.get("type") == "config.change" and (ev.get("params") or {}).get("key") == "confidence_scale":
            current = ev["params"].get("new_value")
    if current == scale_record():
        return current
    case.change_config("confidence_scale", current, scale_record(),
                       justification="the verbal confidence scale used for claims in this case")
    return scale_record()
