"""File ingestion: one mapper per source system.

- base.py      the Mapper interface every source implements
- registry.py  which mapper handles which source_system

The shared steps (duplicate detection, raw records, row outcomes, the report)
are in app/services/ingestion_service.py.
"""
