"""Analysis modules (M0 to M6). Each implements ``base.ConstraintModule``, including ``simulate``."""

from .base import ConstraintModule, InputError, Issue, LogLikelihoodField
from .m0_metadata import MetadataModule
from .m1_geometry import GeometryModule
from .m2_solar import SolarModule

MODULES = {GeometryModule.name: GeometryModule, MetadataModule.name: MetadataModule, SolarModule.name: SolarModule}

__all__ = ["ConstraintModule", "InputError", "Issue", "LogLikelihoodField", "GeometryModule", "MetadataModule", "SolarModule", "MODULES"]
