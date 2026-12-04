"""Fusion: posterior = prior x product of module likelihoods, in log space (INFER-02).

Every prior is an object with a name and parameters (decimal strings) that go into the model-run record;
there is no implicit prior. The uniform prior over the region is ``UniformPrior``; priors from reference
layers are in ``geodata.priors``. Densities are per square metre, so cells of different sizes combine
correctly: a cell's probability is its density times its area.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Protocol

import numpy as np

from geoworkosint_verifier.canonical import canonicalize

from ..geo import GeoPoint
from .grid import CellSet, refine

ENGINE_VERSION = "1.0.0"


class Prior(Protocol):
    name: str

    def describe(self) -> dict: ...

    def log_density(self, cells: CellSet) -> np.ndarray: ...


class UniformPrior:
    """Every location in the analysis region equally likely before the evidence."""

    name = "uniform_region"

    def describe(self) -> dict:
        return {"name": self.name, "params": {}}

    def log_density(self, cells: CellSet) -> np.ndarray:
        return np.zeros(cells.shape)


@dataclass
class Constraint:
    """One module applied to a set of observations."""

    module: Any
    observations: list[dict]
    params: dict
    label: str = ""

    def describe(self) -> dict:
        return {"module": self.module.name, "module_version": self.module.version, "params": self.params,
                "label": self.label or self.module.name, "observations": len(self.observations)}


@dataclass
class Posterior:
    cells: CellSet
    log_prior: np.ndarray
    log_likelihoods: list[np.ndarray]
    constraints: list[Constraint]
    priors: list[Any]
    meta: dict = field(default_factory=dict)

    @property
    def log_density(self) -> np.ndarray:
        return self.log_prior + sum(self.log_likelihoods)

    @property
    def probabilities(self) -> np.ndarray:
        lp = self.log_density + np.log(self.cells.area_m2)
        top = np.max(lp)
        if not np.isfinite(top):
            raise ValueError("the posterior is zero everywhere in the region")
        p = np.exp(lp - top)
        return p / p.sum()

    def prior_record(self) -> dict:
        parts = [p.describe() for p in self.priors]
        return parts[0] if len(parts) == 1 else {"name": "product", "params": {"components": parts}}

    def describe(self) -> dict:
        return {"engine_version": ENGINE_VERSION, "grid": self.cells.describe(), "prior": self.prior_record(),
                "constraints": [c.describe() for c in self.constraints], **self.meta}

    def digest(self) -> str:
        """SHA-256 over the run description, the cell layout and the probabilities as little-endian doubles."""
        h = hashlib.sha256()
        h.update(canonicalize(self.describe()))
        h.update(b"\x00")
        h.update(np.ascontiguousarray(self.probabilities, dtype="<f8").tobytes())
        return h.hexdigest()

    def without(self, k: int) -> "Posterior":
        """The same cells with constraint ``k`` left out (for diagnostics)."""
        return Posterior(self.cells, self.log_prior, [l for i, l in enumerate(self.log_likelihoods) if i != k],
                         [c for i, c in enumerate(self.constraints) if i != k], self.priors, dict(self.meta))

    def only(self, k: int) -> "Posterior":
        return Posterior(self.cells, self.log_prior, [self.log_likelihoods[k]], [self.constraints[k]], self.priors, dict(self.meta))


def _log_prior(cells: CellSet, priors: list) -> np.ndarray:
    total = np.zeros(cells.shape)
    for p in priors:
        total = total + p.log_density(cells)
    return total


def fuse(cells: CellSet, constraints: list[Constraint], priors: list | None = None) -> Posterior:
    priors = list(priors) if priors else [UniformPrior()]
    lls = [c.module.likelihood(cells, c.observations, c.params).values for c in constraints]
    return Posterior(cells, _log_prior(cells, priors), lls, list(constraints), priors)


def infer(centre: GeoPoint, half_width_m: float, constraints: list[Constraint], priors: list | None = None, *,
          base_cells: int = 64, levels: int = 8, target_m: float | None = None, mass: float = 0.999,
          min_cells: int = 400) -> Posterior:
    """Adaptive evaluation over a square region, then the posterior on the final cells."""
    if not constraints:
        raise ValueError("at least one constraint is needed")
    priors = list(priors) if priors else [UniformPrior()]

    def logd(cells: CellSet) -> np.ndarray:
        return _log_prior(cells, priors) + sum(c.module.likelihood(cells, c.observations, c.params).values for c in constraints)

    cells, _ = refine(CellSet.regular(centre, half_width_m, base_cells), logd, levels=levels, mass=mass, target_m=target_m,
                      min_cells=min_cells)
    post = fuse(cells, constraints, priors)
    post.meta = {"refinement": {"base_cells": base_cells, "levels": levels, "mass": f"{mass:g}", "min_cells": min_cells,
                                "target_m": None if target_m is None else f"{target_m:g}"}}
    return post
