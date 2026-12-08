"""Which mapper handles which source system.

The client states the source with the upload (the source_system form field),
so choosing the mapper is a lookup, not a guess based on the file name or
contents. Each mapper then checks that the file really has that source's
format. Format variants of the same source (e.g. different column names per
export) are handled inside that source's mapper.
"""

from app.ingestion.base import Mapper
from app.models.upload import SourceSystem

# Register a mapper instance per source here, e.g. SourceSystem.CMDB: CmdbMapper().
MAPPERS: dict[SourceSystem, Mapper] = {}


def get_mapper(source_system: SourceSystem) -> Mapper | None:
    return MAPPERS.get(source_system)
