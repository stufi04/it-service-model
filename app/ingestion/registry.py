"""Which mapper handles which source system.

The client states the source with the upload (the source_system form field),
so choosing the mapper is a lookup, not a guess based on the file name or
contents. Each mapper then checks that the file really has that source's
format. Format variants of the same source (e.g. different column names per
export) are handled inside that source's mapper.
"""

from app.ingestion.alpha_mapper import AlphaMapper
from app.ingestion.base import Mapper
from app.ingestion.beta_mapper import BetaMapper
from app.ingestion.cmdb_mapper import CmdbMapper
from app.ingestion.legacy_mapper import LegacyMapper
from app.models.upload import SourceSystem

# One mapper instance per source. Mappers keep no state between calls.
MAPPERS: dict[SourceSystem, Mapper] = {
    SourceSystem.CMDB: CmdbMapper(),
    SourceSystem.ALPHA: AlphaMapper(),
    SourceSystem.BETA: BetaMapper(),
    SourceSystem.LEGACY: LegacyMapper(),
}


def get_mapper(source_system: SourceSystem) -> Mapper | None:
    return MAPPERS.get(source_system)
