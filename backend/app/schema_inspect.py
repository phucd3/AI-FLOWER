"""Read-only PostgreSQL schema contract inspection.

This module never executes DDL or DML.  The runtime adapter only reads
SQLAlchemy's catalog inspector and the PostgreSQL extension catalog.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import re
from typing import Any, Protocol

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Engine

from app.database import Base, engine as default_engine
from app import models as _models  # noqa: F401 - register every ORM table


class DriftStatus(str, Enum):
    MATCH = "MATCH"
    MISSING = "MISSING"
    MISMATCH = "MISMATCH"
    UNEXPECTED = "UNEXPECTED"
    UNVERIFIED = "UNVERIFIED"


class ContractStatus(str, Enum):
    APPROVED = "CONTRACT_APPROVED"
    NOT_APPROVED = "CONTRACT_NOT_APPROVED"


@dataclass(frozen=True)
class ContractApproval:
    """Explicit approval evidence; absence is always not approved."""

    approved: bool = False
    evidence: str | None = None
    unresolved_decisions: tuple[str, ...] = (
        "SC-01",
        "SC-04",
        "SC-07",
        "SC-17",
        "MIG-01",
        "availability_calendar_uniqueness",
    )


@dataclass(frozen=True)
class DriftFinding:
    object_type: str
    object_name: str
    status: DriftStatus
    detail: str


@dataclass
class InspectionResult:
    findings: list[DriftFinding] = field(default_factory=list)
    contract_status: ContractStatus = ContractStatus.NOT_APPROVED
    contract_evidence: str | None = None

    @property
    def orm_match(self) -> bool:
        return bool(self.findings) and all(
            finding.status is DriftStatus.MATCH for finding in self.findings
        )

    @property
    def contract_approved(self) -> bool:
        return self.contract_status is ContractStatus.APPROVED

    @property
    def database_ready(self) -> bool:
        return self.orm_match and self.contract_approved

    @property
    def ready(self) -> bool:
        """Compatibility alias for database readiness, never ORM-only match."""
        return self.database_ready

    def by_status(self, status: DriftStatus) -> list[DriftFinding]:
        return [finding for finding in self.findings if finding.status is status]


class CatalogReader(Protocol):
    def table_names(self) -> list[str]: ...

    def columns(self, table_name: str) -> list[dict[str, Any]]: ...

    def primary_key(self, table_name: str) -> dict[str, Any]: ...

    def foreign_keys(self, table_name: str) -> list[dict[str, Any]]: ...

    def indexes(self, table_name: str) -> list[dict[str, Any]]: ...

    def unique_constraints(self, table_name: str) -> list[dict[str, Any]]: ...

    def check_constraints(self, table_name: str) -> list[dict[str, Any]]: ...

    def extensions(self) -> set[str]: ...


class PostgresCatalogReader:
    """Read PostgreSQL catalog metadata through SQLAlchemy only."""

    def __init__(self, connection: Connection):
        self._connection = connection
        self._inspector = inspect(connection)

    def table_names(self) -> list[str]:
        return self._inspector.get_table_names()

    def columns(self, table_name: str) -> list[dict[str, Any]]:
        return self._inspector.get_columns(table_name)

    def primary_key(self, table_name: str) -> dict[str, Any]:
        return self._inspector.get_pk_constraint(table_name)

    def foreign_keys(self, table_name: str) -> list[dict[str, Any]]:
        return self._inspector.get_foreign_keys(table_name)

    def indexes(self, table_name: str) -> list[dict[str, Any]]:
        return self._inspector.get_indexes(table_name)

    def unique_constraints(self, table_name: str) -> list[dict[str, Any]]:
        return self._inspector.get_unique_constraints(table_name)

    def check_constraints(self, table_name: str) -> list[dict[str, Any]]:
        return self._inspector.get_check_constraints(table_name)

    def extensions(self) -> set[str]:
        rows = self._connection.execute(
            text("SELECT extname FROM pg_extension")
        ).scalars()
        return set(rows)


def inspect_database(
    target_engine: Engine = default_engine,
    contract_approval: ContractApproval | None = None,
) -> InspectionResult:
    """Inspect a database without opening a write transaction or changing it."""
    with target_engine.connect() as connection:
        return inspect_catalog(PostgresCatalogReader(connection), contract_approval)


def inspect_catalog(
    catalog: CatalogReader,
    contract_approval: ContractApproval | None = None,
) -> InspectionResult:
    """Compare a catalog reader with the ORM plus SQL-only schema contract."""
    approval = contract_approval or ContractApproval()
    result = InspectionResult(
        contract_status=(
            ContractStatus.APPROVED
            if approval.approved and approval.evidence and not approval.unresolved_decisions
            else ContractStatus.NOT_APPROVED
        ),
        contract_evidence=approval.evidence,
    )
    try:
        actual_tables = set(catalog.table_names())
        expected_tables = set(Base.metadata.tables) | {"product_embeddings"}
        _compare_tables(result, actual_tables, expected_tables)
        for table_name in sorted(expected_tables & actual_tables):
            _compare_table(result, catalog, table_name)
        for table_name in sorted(actual_tables - expected_tables):
            result.findings.append(
                DriftFinding("table", table_name, DriftStatus.UNEXPECTED,
                             "catalog table is outside the schema contract")
            )
        _compare_extension(result, catalog)
    except Exception as exc:
        result.findings.append(
            DriftFinding("catalog", "postgresql_catalog", DriftStatus.UNVERIFIED,
                         f"catalog query failed: {type(exc).__name__}: {exc}")
        )
    return result


def _compare_tables(result: InspectionResult, actual: set[str], expected: set[str]) -> None:
    for name in sorted(expected):
        status = DriftStatus.MATCH if name in actual else DriftStatus.MISSING
        detail = "table exists" if status is DriftStatus.MATCH else "required table is absent"
        result.findings.append(DriftFinding("table", name, status, detail))


def _compare_table(result: InspectionResult, catalog: CatalogReader, table_name: str) -> None:
    expected = Base.metadata.tables.get(table_name)
    if expected is None:
        expected_columns = _vector_columns()
        expected_fks = _vector_fks()
        expected_indexes = _vector_indexes()
        expected_uniques: list[dict[str, Any]] = []
        expected_checks: list[dict[str, Any]] = []
    else:
        expected_columns = {
            column.name: {
                "type": _type_name(column.type),
                "nullable": column.nullable,
                "default": _default_name(column.server_default),
            }
            for column in expected.columns
        }
        expected_fks = _orm_fks(expected)
        expected_indexes = _orm_indexes(expected)
        expected_uniques = _orm_uniques(expected)
        expected_checks = _orm_checks(expected)

    try:
        actual_columns = {item["name"]: item for item in catalog.columns(table_name)}
        _compare_named_objects(result, "column", table_name, set(actual_columns), set(expected_columns))
        for name in sorted(set(actual_columns) & set(expected_columns)):
            actual = actual_columns[name]
            expected_column = expected_columns[name]
            differences = []
            if _type_name(actual.get("type")) != expected_column["type"]:
                differences.append(f"type {actual.get('type')!s} != {expected_column['type']}")
            if bool(actual.get("nullable", True)) != bool(expected_column["nullable"]):
                differences.append(f"nullable {actual.get('nullable')} != {expected_column['nullable']}")
            if _default_name(actual.get("default")) != expected_column["default"]:
                differences.append("server default differs")
            result.findings.append(DriftFinding(
                "column", f"{table_name}.{name}",
                DriftStatus.MATCH if not differences else DriftStatus.MISMATCH,
                "column matches" if not differences else "; ".join(differences),
            ))
        _compare_pk(result, catalog, table_name, expected, table_name == "product_embeddings")
        _compare_foreign_keys(result, catalog.foreign_keys(table_name), expected_fks, table_name)
        _compare_collection(result, catalog.indexes(table_name), expected_indexes,
                            "index", table_name, _index_signature)
        _compare_collection(result, catalog.unique_constraints(table_name), expected_uniques,
                            "unique_constraint", table_name, _unique_signature)
        _compare_collection(result, catalog.check_constraints(table_name), expected_checks,
                            "check_constraint", table_name, _check_signature)
    except Exception as exc:
        result.findings.append(
            DriftFinding("table", table_name, DriftStatus.UNVERIFIED,
                         f"catalog query failed: {type(exc).__name__}: {exc}")
        )


def _compare_named_objects(result: InspectionResult, kind: str, table: str,
                           actual: set[str], expected: set[str]) -> None:
    for name in sorted(expected - actual):
        result.findings.append(DriftFinding(kind, f"{table}.{name}", DriftStatus.MISSING,
                                             "required object is absent"))
    for name in sorted(actual - expected):
        result.findings.append(DriftFinding(kind, f"{table}.{name}", DriftStatus.UNEXPECTED,
                                             "catalog object is outside the contract"))


def _compare_pk(result: InspectionResult, catalog: CatalogReader, table_name: str,
                expected, sql_only: bool = False) -> None:
    expected_columns = (
        ["product_id", "embedding_model", "embedding_version"] if sql_only
        else ([] if expected is None else [column.name for column in expected.primary_key.columns])
    )
    actual_columns = catalog.primary_key(table_name).get("constrained_columns") or []
    status = DriftStatus.MATCH if actual_columns == expected_columns else DriftStatus.MISMATCH
    result.findings.append(DriftFinding("primary_key", table_name, status,
                                         f"actual={actual_columns}, expected={expected_columns}"))


def _compare_collection(result: InspectionResult, actual: list[dict[str, Any]],
                        expected: list[dict[str, Any]], kind: str, table: str, signature) -> None:
    actual_map = {signature(item): item for item in actual}
    expected_map = {signature(item): item for item in expected}
    for key in sorted(expected_map.keys() - actual_map.keys(), key=str):
        result.findings.append(DriftFinding(kind, f"{table}.{key}", DriftStatus.MISSING,
                                             "required object is absent"))
    for key in sorted(actual_map.keys() - expected_map.keys(), key=str):
        result.findings.append(DriftFinding(kind, f"{table}.{key}", DriftStatus.UNEXPECTED,
                                             "catalog object is outside the contract"))
    for key in sorted(actual_map.keys() & expected_map.keys(), key=str):
        result.findings.append(DriftFinding(kind, f"{table}.{key}", DriftStatus.MATCH,
                                             "object matches"))


def _compare_foreign_keys(result: InspectionResult, actual: list[dict[str, Any]],
                          expected: list[dict[str, Any]], table: str) -> None:
    def logical(item: dict[str, Any]) -> tuple:
        return (
            tuple(item.get("constrained_columns") or []),
            item.get("referred_table"),
            tuple(item.get("referred_columns") or []),
        )

    actual_map = {logical(item): item for item in actual}
    expected_map = {logical(item): item for item in expected}
    for key in sorted(expected_map.keys() - actual_map.keys(), key=str):
        result.findings.append(DriftFinding("foreign_key", f"{table}.{key}",
                                             DriftStatus.MISSING, "required object is absent"))
    for key in sorted(actual_map.keys() - expected_map.keys(), key=str):
        result.findings.append(DriftFinding("foreign_key", f"{table}.{key}",
                                             DriftStatus.UNEXPECTED,
                                             "catalog object is outside the contract"))
    for key in sorted(actual_map.keys() & expected_map.keys(), key=str):
        actual_action = ((actual_map[key].get("options") or {}).get("ondelete") or "").upper()
        expected_action = ((expected_map[key].get("options") or {}).get("ondelete") or "").upper()
        status = DriftStatus.MATCH if actual_action == expected_action else DriftStatus.MISMATCH
        result.findings.append(DriftFinding(
            "foreign_key", f"{table}.{key}", status,
            "delete action matches" if status is DriftStatus.MATCH
            else f"ondelete {actual_action or 'NO ACTION'} != {expected_action or 'NO ACTION'}",
        ))


def _compare_extension(result: InspectionResult, catalog: CatalogReader) -> None:
    extensions = catalog.extensions()
    status = DriftStatus.MATCH if "vector" in extensions else DriftStatus.MISSING
    result.findings.append(DriftFinding("extension", "vector", status,
                                         "extension is installed" if status is DriftStatus.MATCH
                                         else "required extension is absent"))


def _type_name(value: Any) -> str:
    if value is None:
        return "unknown"
    value = str(value).lower().replace(" ", "")
    if value.startswith("vector("):
        return value
    return re.sub(r"\(\d+(,\d+)?\)", "", value)


def _default_name(value: Any) -> str | None:
    if value is None:
        return None
    text_value = getattr(value, "arg", value)
    return str(text_value).lower().replace(" ", "")


def _orm_fks(table) -> list[dict[str, Any]]:
    return [{"constrained_columns": [fk.parent.name], "referred_table": fk.column.table.name,
             "referred_columns": [fk.column.name], "options": {"ondelete": fk.ondelete}}
            for column in table.columns for fk in column.foreign_keys]


def _orm_indexes(table) -> list[dict[str, Any]]:
    return [{"name": index.name, "column_names": [column.name for column in index.columns],
             "unique": bool(index.unique)} for index in table.indexes]


def _orm_uniques(table) -> list[dict[str, Any]]:
    return [{"name": constraint.name, "column_names": [column.name for column in constraint.columns]}
            for constraint in table.constraints if constraint.__class__.__name__ == "UniqueConstraint"]


def _orm_checks(table) -> list[dict[str, Any]]:
    return [{"name": constraint.name, "sqltext": str(constraint.sqltext)}
            for constraint in table.constraints if constraint.__class__.__name__ == "CheckConstraint"]


def _vector_columns() -> dict[str, dict[str, Any]]:
    return {
        "product_id": {"type": "integer", "nullable": False, "default": None},
        "embedding_model": {"type": "varchar", "nullable": False, "default": None},
        "embedding_version": {"type": "varchar", "nullable": False, "default": None},
        "embedding": {"type": "vector(1536)", "nullable": False, "default": None},
        "document_hash": {"type": "varchar", "nullable": False, "default": None},
        "embedded_at": {"type": "timestamp", "nullable": False, "default": "current_timestamp"},
    }


def _vector_fks() -> list[dict[str, Any]]:
    return [{"constrained_columns": ["product_id"], "referred_table": "products",
             "referred_columns": ["id"], "options": {"ondelete": "CASCADE"}}]


def _vector_indexes() -> list[dict[str, Any]]:
    return [
        {"name": "ix_product_embeddings_cosine", "column_names": ["embedding"], "unique": False},
        {"name": "ix_product_embeddings_model_version",
         "column_names": ["embedding_model", "embedding_version"], "unique": False},
    ]


def _fk_signature(item: dict[str, Any]) -> tuple:
    options = item.get("options") or {}
    return (tuple(item.get("constrained_columns") or []), item.get("referred_table"),
            tuple(item.get("referred_columns") or []), (options.get("ondelete") or "").upper())


def _index_signature(item: dict[str, Any]) -> tuple:
    return (tuple(item.get("column_names") or []), bool(item.get("unique")))


def _unique_signature(item: dict[str, Any]) -> tuple:
    return tuple(item.get("column_names") or [])


def _check_signature(item: dict[str, Any]) -> str:
    return re.sub(r"\s+", "", str(item.get("sqltext", ""))).lower()
