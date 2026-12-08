"""Repositories: the only code that queries tables.

Each module covers one table (or a few closely related ones). Functions take
the caller's Connection, so the service layer decides what runs in one
transaction, and they return models (app/models), never database rows.
"""
