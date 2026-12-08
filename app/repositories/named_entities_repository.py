"""Environments, services and teams: entities identified by a unique name.
The connection must be tenant-scoped (tenant_transaction)."""

from sqlalchemy import Connection, text

from app.models.ci import NamedEntity


def get_or_create_id(connection: Connection, entity: NamedEntity, name: str) -> int:
    """The id of the entity with this name (ignoring case), created if needed."""
    # The table name comes from the NamedEntity enum, never from input.
    table = NamedEntity(entity).value
    created = connection.execute(
        text(
            f"INSERT INTO {table} (name) VALUES (:name) "
            "ON CONFLICT (lower(name)) DO NOTHING RETURNING id"
        ),
        {"name": name},
    ).scalar_one_or_none()
    if created is not None:
        return created
    return connection.execute(
        text(f"SELECT id FROM {table} WHERE lower(name) = lower(:name)"), {"name": name}
    ).scalar_one()
