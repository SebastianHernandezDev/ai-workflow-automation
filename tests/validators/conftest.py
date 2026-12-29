"""Hypothesis profiles: fixed seed and a few hundred examples in CI, a long run locally.

Select with ``HYPOTHESIS_PROFILE=long`` (tens of thousands of examples).
"""

import os

from hypothesis import HealthCheck, settings

settings.register_profile(
    "ci",
    derandomize=True,  # fixed seed: a failure is reproducible
    max_examples=300,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.register_profile(
    "long", max_examples=20_000, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))
