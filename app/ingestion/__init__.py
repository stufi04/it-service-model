"""File ingestion: one mapper per source system.

- base.py      the Mapper interface every source implements
- registry.py  which mapper handles which source_system
- <source>_mapper.py  one per source, e.g. cmdb_mapper.py

The shared steps (duplicate detection, raw records, row outcomes, the report)
are in app/services/ingestion_service.py.
"""
