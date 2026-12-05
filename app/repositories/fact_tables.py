"""The tables of the fact store (migrations 0004 and 0006)."""

from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Integer, MetaData, Table, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()

source_files = Table(
    "source_files",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("repository_id", Text, nullable=False),
    Column("path", Text, nullable=False),
    Column("commit", Text, nullable=False),
    Column("content_hash", Text, nullable=False),
    Column("parser", Text, nullable=False),
    Column("indexed_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    UniqueConstraint("repository_id", "path", name="source_files_repository_path_key"),
)

facts = Table(
    "facts",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("identity", Text, nullable=False),
    Column("subject", Text, nullable=False),
    Column("predicate", Text, nullable=False),
    Column("value", JSONB, nullable=False),
    Column("kind", Text, nullable=False),
    Column("source_file_id", BigInteger, ForeignKey("source_files.id", ondelete="CASCADE"), nullable=False),
    Column("line_start", Integer, nullable=False),
    Column("line_end", Integer, nullable=False),
)

conventions = Table(
    "conventions",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("repository_id", Text, nullable=False),
    Column("role", Text, nullable=False),
    Column("expected", JSONB, nullable=False),
    Column("support", Integer, nullable=False),
    Column("total", Integer, nullable=False),
    Column("exceptions", JSONB, nullable=False),
    Column("evidence", JSONB, nullable=False),
    Column("indexed_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

builds = Table(
    "builds",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("repository_id", Text, nullable=False),
    Column("kind", Text, nullable=False),
    Column("from_commit", Text, nullable=True),
    Column("to_commit", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("started_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("finished_at", DateTime(timezone=True), nullable=True),
    Column("error", Text, nullable=True),
)

build_diagnostics = Table(
    "build_diagnostics",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("build_id", BigInteger, ForeignKey("builds.id", ondelete="CASCADE"), nullable=False),
    Column("path", Text, nullable=False),
    Column("line", Integer, nullable=True),
    Column("message", Text, nullable=False),
)
