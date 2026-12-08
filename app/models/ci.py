"""Configuration items and the named entities they belong to."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class NamedEntity(StrEnum):
    """Entities identified only by a unique name. The value is the table name."""

    ENVIRONMENT = "environment"
    SERVICE = "service"
    TEAM = "team"


@dataclass(frozen=True)
class Ci:
    id: int
    external_id: str  # the CMDB's ci_id, e.g. CI-0001
    name: str
    fqdn: str | None
    type: str | None
    env_id: int | None
    service_id: int | None
    team_id: int | None  # owning team
    raw_record_id: int  # the CMDB row it was last built from
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


@dataclass(frozen=True)
class CiFields:
    """The values an upload sets on a CI (new or existing)."""

    external_id: str
    name: str
    fqdn: str | None
    type: str | None
    env_id: int | None
    service_id: int | None
    team_id: int | None
    raw_record_id: int
