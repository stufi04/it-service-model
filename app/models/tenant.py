from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

# Lowercase words separated by single hyphens, e.g. "tenant-a". Slugs appear in
# URLs and determine the schema name, so they are kept strict.
SLUG_PATTERN = r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$"
SLUG_MIN_LENGTH = 2
SLUG_MAX_LENGTH = 40


@dataclass(frozen=True)
class Tenant:
    id: int
    slug: str
    name: str
    schema_name: str
    timezone: ZoneInfo  # used to interpret the tenant's local timestamps
    created_at: datetime
    updated_at: datetime


class TenantAlreadyExistsError(Exception):
    def __init__(self, slug: str) -> None:
        super().__init__(f"Tenant '{slug}' already exists")
        self.slug = slug


def schema_name_for(slug: str) -> str:
    """Postgres schema for a tenant, e.g. "tenant-a" -> "tenant_tenant_a".

    Slugs can't contain underscores, so different slugs never map to the
    same schema name.
    """
    return "tenant_" + slug.replace("-", "_")
