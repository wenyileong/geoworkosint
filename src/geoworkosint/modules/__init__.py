"""Analysis modules (M0 to M6). Each implements ``base.ConstraintModule``, including ``simulate``."""

from .base import ConstraintModule, InputError, Issue, LogLikelihoodField
from .m0_metadata import MetadataModule
from .m1_geometry import GeometryModule
from .m2_solar import SolarModule
from .m3_terrain import TerrainModule
from .m4_acoustic import AcousticModule
from .m5_doppler import DopplerModule

MODULES = {GeometryModule.name: GeometryModule, MetadataModule.name: MetadataModule, SolarModule.name: SolarModule,
           TerrainModule.name: TerrainModule, AcousticModule.name: AcousticModule, DopplerModule.name: DopplerModule}

__all__ = ["ConstraintModule", "InputError", "Issue", "LogLikelihoodField", "GeometryModule", "MetadataModule", "SolarModule", "TerrainModule", "AcousticModule", "DopplerModule", "MODULES"]
