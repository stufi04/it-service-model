"""CMDB export (cmdb_assets.csv): the inventory of CIs, their environment,
service, owning team and the CIs they depend on.

Rules (agreed per data decision, see the README's data problems):
- The file is rejected if it isn't UTF-8 or a required column is missing.
  Extra columns are ignored and column order doesn't matter.
- Values are trimmed and stored as written; every lookup ignores case.
- A CI is identified by its name. A known name updates that CI (uploads only
  add or update; CIs missing from a later file are left untouched).
- Rejected rows: wrong number of values, missing ci_id or name, the same name
  twice in one file, or a ci_id / fqdn that belongs to another CI.
- Flagged rows (stored, worth a look): missing optional fields, an fqdn whose
  host isn't the name, a changed ci_id, a self-dependency or repeated target,
  and a dependency on a CI that isn't in the CMDB (kept with no target CI and
  linked automatically once that CI is uploaded).
"""

import csv
import io
from typing import Any

from app.ingestion.base import FileFormatError, IngestionContext, Mapper, RowOutcome
from app.models.ci import CiFields, NamedEntity
from app.models.upload import RecordType, SourceSystem
from app.repositories import (
    ci_dependencies_repository,
    cis_repository,
    named_entities_repository,
    raw_records_repository,
)

COLUMNS = ("ci_id", "name", "fqdn", "type", "environment", "service", "owner_team", "depends_on")
DEPENDENCY_SEPARATOR = ";"

# csv.DictReader puts values beyond the header under this key.
_EXTRA_VALUES = "_extra_values"

_NAMED_ENTITY_COLUMNS = {
    "environment": NamedEntity.ENVIRONMENT,
    "service": NamedEntity.SERVICE,
    "owner_team": NamedEntity.TEAM,
}


class CmdbMapper(Mapper):
    source_system = SourceSystem.CMDB
    record_type = RecordType.CI

    def read_rows(self, content: bytes) -> list[dict[str, Any]]:
        try:
            text = content.decode("utf-8-sig")  # tolerates a byte order mark
        except UnicodeDecodeError as error:
            raise FileFormatError(f"File is not valid UTF-8: {error}") from None

        reader = csv.DictReader(io.StringIO(text, newline=""), restkey=_EXTRA_VALUES)
        missing = [column for column in COLUMNS if column not in (reader.fieldnames or [])]
        if missing:
            raise FileFormatError(f"Missing column(s): {', '.join(missing)}")
        try:
            return list(reader)
        except csv.Error as error:
            raise FileFormatError(f"Invalid CSV: {error}") from None

    def process_row(
        self, context: IngestionContext, raw_record_id: int, row: dict[str, Any]
    ) -> RowOutcome:
        connection = context.connection

        if width_problem := _width_problem(row):
            return RowOutcome.rejected(width_problem)

        values = {column: (row.get(column) or "").strip() for column in COLUMNS}
        ci_id, name, fqdn = values["ci_id"], values["name"], values["fqdn"]

        missing_required = [column for column in ("ci_id", "name") if not values[column]]
        if missing_required:
            return RowOutcome.rejected(f"missing {', '.join(missing_required)}")

        existing = cis_repository.find_by_name(connection, name)
        if existing is not None:
            upload_id, row_number = raw_records_repository.get_position(
                connection, existing.raw_record_id
            )
            if upload_id == context.upload_id:
                return RowOutcome.rejected(f"duplicate of row {row_number} (name '{name}')")

        owner = cis_repository.find_by_external_id(connection, ci_id)
        if owner is not None and (existing is None or owner.id != existing.id):
            return RowOutcome.rejected(f"ci_id {ci_id} already belongs to {owner.name}")

        if fqdn:
            owner = cis_repository.find_by_fqdn(connection, fqdn)
            if owner is not None and (existing is None or owner.id != existing.id):
                return RowOutcome.rejected(f"fqdn {fqdn} already belongs to {owner.name}")

        flags: list[str] = []

        missing_optional = [
            column
            for column in ("fqdn", "type", "environment", "service", "owner_team")
            if not values[column]
        ]
        if missing_optional:
            flags.append(f"missing {', '.join(missing_optional)}")

        if fqdn and fqdn.split(".")[0].lower() != name.lower():
            flags.append(f"fqdn {fqdn} doesn't start with the name {name}")

        if existing is not None and existing.external_id != ci_id:
            flags.append(f"ci_id changed from {existing.external_id} to {ci_id}")

        entity_ids = {
            column: named_entities_repository.get_or_create_id(connection, entity, values[column])
            if values[column]
            else None
            for column, entity in _NAMED_ENTITY_COLUMNS.items()
        }
        fields = CiFields(
            external_id=ci_id,
            name=name,
            fqdn=fqdn or None,
            type=values["type"] or None,
            env_id=entity_ids["environment"],
            service_id=entity_ids["service"],
            team_id=entity_ids["owner_team"],
            raw_record_id=raw_record_id,
        )
        if existing is None:
            ci_db_id = cis_repository.insert_ci(connection, fields)
        else:
            ci_db_id = existing.id
            cis_repository.update_ci(connection, existing.id, fields)

        targets, dependency_flags = _parse_dependencies(values["depends_on"], name)
        flags.extend(dependency_flags)
        ci_dependencies_repository.replace_for_ci(connection, ci_db_id, targets)

        return RowOutcome.flagged(*flags) if flags else RowOutcome.ok()

    def finalize(self, context: IngestionContext) -> None:
        # Targets defined later in the file (or in an earlier upload) exist by now.
        connection = context.connection
        ci_dependencies_repository.resolve_unknown_targets(connection)
        unresolved = ci_dependencies_repository.list_unresolved_for_upload(
            connection, context.upload_id
        )
        for raw_record_id, target in unresolved:
            raw_records_repository.add_flag(
                connection, raw_record_id, f"depends on {target}, which is not in the CMDB"
            )


def _width_problem(row: dict[str, Any]) -> str | None:
    """A row with more or fewer values than the header has columns."""
    extra = row.get(_EXTRA_VALUES) or []
    columns = len(row) - (1 if _EXTRA_VALUES in row else 0)
    missing = sum(1 for key, value in row.items() if key != _EXTRA_VALUES and value is None)
    if extra or missing:
        return f"row has {columns - missing + len(extra)} values, expected {columns}"
    return None


def _parse_dependencies(depends_on: str, name: str) -> tuple[list[str], list[str]]:
    """The dependency targets to store, plus flags for entries that were skipped."""
    targets: list[str] = []
    seen: set[str] = set()
    flags: list[str] = []
    for part in depends_on.split(DEPENDENCY_SEPARATOR):
        target = part.strip()
        if not target:
            continue
        key = target.lower()
        if key == name.lower():
            flags.append("depends on itself (skipped)")
        elif key in seen:
            flags.append(f"depends on {target} more than once (stored once)")
        else:
            seen.add(key)
            targets.append(target)
    return targets, flags
