"""The contract every analysis module implements (build plan, section 5.5).

A module turns observations into a log-likelihood over candidate locations, and can generate synthetic
observations from a known truth (``simulate``). No module is accepted without ``simulate``: it is how the
module's own validation evidence is produced.

Observations reach a module as record values (the ``kind``, ``value``, ``units``, ``uncertainty`` and
``reference_frame`` of an observation record); numbers in them are decimal strings. Modules compute in
floating point and return a ``LogLikelihoodField``; nothing a module returns goes into a hashed record
without passing through ``geo.decimal_str`` or the field's own digest.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

import numpy as np

from ..geo import LocalGrid

#: The parts of an observation record a module reads.
OBSERVATION_PARTS = ("kind", "value", "units", "uncertainty", "reference_frame", "tamper_probability")


@dataclass(frozen=True)
class Issue:
    """A problem with a module's inputs. ``error`` issues stop the module; ``warning`` issues do not."""

    level: str      # "error" or "warning"
    code: str       # stable identifier, translated in the interface (``issue.<code>``)
    message: str    # English text for logs and the command line
    index: int | None = None  # the observation concerned, if one

    def as_dict(self) -> dict:
        return {"level": self.level, "code": self.code, "message": self.message, "index": self.index}


class InputError(ValueError):
    def __init__(self, issues: list[Issue]):
        self.issues = issues
        super().__init__("; ".join(i.message for i in issues if i.level == "error"))


@dataclass
class LogLikelihoodField:
    """Natural-log likelihood (up to an additive constant) at every cell of a grid."""

    grid: Any  # a LocalGrid or an infer.CellSet: anything with latlon(), shape and describe()
    values: np.ndarray
    module: str
    module_version: str
    params: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.values.shape != self.grid.shape:
            raise ValueError("field shape does not match the grid")
        if np.isnan(self.values).any() or np.isposinf(self.values).any():
            raise ValueError("a log-likelihood may be -inf but never NaN or +inf")

    def digest(self) -> str:
        """SHA-256 over the grid description and the values as little-endian IEEE 754 doubles.

        Doubles are written exactly, so the same inputs, versions and platform give the same digest;
        a different numerical library may change the last bits, which is why library versions are pinned
        and recorded with every model run (INFER-06).
        """
        from geoworkosint_verifier.canonical import canonicalize
        h = hashlib.sha256()
        h.update(canonicalize({"grid": self.grid.describe(), "module": self.module, "module_version": self.module_version,
                               "params": self.params, "dtype": "<f8", "shape": list(self.values.shape)}))
        h.update(b"\x00")
        h.update(np.ascontiguousarray(self.values, dtype="<f8").tobytes())
        return h.hexdigest()

    def posterior(self) -> np.ndarray:
        """Cell probabilities under a uniform prior over the grid's cells (equal-area cells)."""
        top = float(np.max(self.values))
        if not np.isfinite(top):
            raise ValueError("the likelihood is zero everywhere on the grid")
        p = np.exp(self.values - top)
        total = p.sum()
        if not np.isfinite(total) or total <= 0:
            raise ValueError("the likelihood is zero everywhere on the grid")
        return p / total


@runtime_checkable
class ConstraintModule(Protocol):
    name: str
    version: str
    method_card: str

    def validate_inputs(self, observations: list[dict], params: dict) -> list[Issue]: ...

    def likelihood(self, grid: LocalGrid, observations: list[dict], params: dict) -> LogLikelihoodField: ...

    def simulate(self, truth: dict, noise: dict, rng: np.random.Generator) -> list[dict]: ...


def observation_parts(record: dict) -> dict:
    """The parts of an observation record that a module reads (a full record or a draft)."""
    return {k: record[k] for k in OBSERVATION_PARTS if k in record}
