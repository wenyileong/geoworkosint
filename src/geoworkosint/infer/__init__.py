"""The inference engine (Phase 4): adaptive grid, fusion with named priors, credible regions, diagnostics."""

from .grid import CellSet, refine
from .fusion import Constraint, Posterior, UniformPrior, fuse, infer
from .regions import credible_region, summarise

__all__ = ["CellSet", "refine", "Constraint", "Posterior", "UniformPrior", "fuse", "infer", "credible_region", "summarise"]
