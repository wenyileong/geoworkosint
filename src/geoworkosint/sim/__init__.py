"""Synthetic scenarios with a hidden ground truth, for validating analysis modules.

No real data is in scope (build plan, section 8). A scenario records everything needed to regenerate it
(generator name and version, seed, parameters), the hidden truth, and the observations a module sees.
The same seed and generator version always give the same scenario, byte for byte.
"""

from .scenario import GENERATORS, Scenario, generate, load_scenario, save_scenario
from .calibration import CalibrationResult, credible_mask, fit_scenario, run_calibration

__all__ = ["GENERATORS", "Scenario", "generate", "load_scenario", "save_scenario",
           "CalibrationResult", "credible_mask", "fit_scenario", "run_calibration"]
