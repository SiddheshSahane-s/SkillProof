"""Portable SQLAlchemy column types for PostgreSQL (pgvector/JSONB) and SQLite tests."""

from sqlalchemy import JSON
from sqlalchemy.dialects import postgresql
from sqlalchemy.types import TypeDecorator

# Uses JSONB on PostgreSQL and standard JSON on other dialects (e.g., SQLite in tests).
JSONVariant = JSON().with_variant(postgresql.JSONB(), "postgresql")


class EmbeddingVector(TypeDecorator):
    """Vector column that uses pgvector on PostgreSQL and JSON elsewhere."""

    impl = JSON
    cache_ok = True

    def __init__(self, dim: int = 384, *args, **kwargs):
        self.dim = dim
        super().__init__(*args, **kwargs)

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            from pgvector.sqlalchemy import Vector

            return dialect.type_descriptor(Vector(self.dim))
        return dialect.type_descriptor(JSON())
