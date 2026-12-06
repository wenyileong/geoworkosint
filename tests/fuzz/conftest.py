"""Hypothesis profiles for the fuzz targets (GOV-08).

The ordinary test run uses ``ci`` (a quick pass on every push); the nightly workflow sets
``HYPOTHESIS_PROFILE=nightly`` for a long run, and keeps Hypothesis's example database between runs so that a
failure found one night is retried first the next.
"""

import os

from hypothesis import HealthCheck, settings

settings.register_profile("ci", max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
settings.register_profile("nightly", max_examples=4000, deadline=None,
                          suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))
