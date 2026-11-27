from copy import deepcopy

from app.schema_inspect import (
    ContractApproval,
    ContractStatus,
    DriftStatus,
    inspect_catalog,
)
from app.database import Base


def _catalog():
    tables = {}
    for name, table in Base.metadata.tables.items():
        tables[name] = {
            "columns": [
                {"name": column.name, "type": column.type, "nullable": column.nullable,
                 "default": column.server_default}
                for column in table.columns
            ],
            "pk": {"constrained_columns": [column.name for column in table.primary_key.columns]},
            "fks": [
                {"constrained_columns": [fk.parent.name], "referred_table": fk.column.table.name,
                 "referred_columns": [fk.column.name], "options": {"ondelete": fk.ondelete}}
                for column in table.columns for fk in column.foreign_keys
            ],
            "indexes": [
                {"name": index.name, "column_names": [column.name for column in index.columns],
                 "unique": bool(index.unique)}
                for index in table.indexes
            ],
            "uniques": [
                {"name": constraint.name, "column_names": [column.name for column in constraint.columns]}
                for constraint in table.constraints if constraint.__class__.__name__ == "UniqueConstraint"
            ],
            "checks": [
                {"name": constraint.name, "sqltext": str(constraint.sqltext)}
                for constraint in table.constraints if constraint.__class__.__name__ == "CheckConstraint"
            ],
        }
    tables["product_embeddings"] = {
        "columns": [
            {"name": "product_id", "type": "INTEGER", "nullable": False, "default": None},
            {"name": "embedding_model", "type": "VARCHAR(120)", "nullable": False, "default": None},
            {"name": "embedding_version", "type": "VARCHAR(80)", "nullable": False, "default": None},
            {"name": "embedding", "type": "vector(1536)", "nullable": False, "default": None},
            {"name": "document_hash", "type": "VARCHAR(64)", "nullable": False, "default": None},
            {"name": "embedded_at", "type": "TIMESTAMP", "nullable": False, "default": "CURRENT_TIMESTAMP"},
        ],
        "pk": {"constrained_columns": ["product_id", "embedding_model", "embedding_version"]},
        "fks": [{"constrained_columns": ["product_id"], "referred_table": "products",
                 "referred_columns": ["id"], "options": {"ondelete": "CASCADE"}}],
        "indexes": [
            {"name": "ix_product_embeddings_cosine", "column_names": ["embedding"], "unique": False},
            {"name": "ix_product_embeddings_model_version",
             "column_names": ["embedding_model", "embedding_version"], "unique": False},
        ],
        "uniques": [], "checks": [],
    }
    return tables


class FixtureCatalog:
    def __init__(self, tables=None, extensions=None, fail=False):
        self.tables = tables if tables is not None else _catalog()
        self._extensions = {"vector"} if extensions is None else set(extensions)
        self.fail = fail

    def _table(self, name):
        if self.fail:
            raise RuntimeError("fixture catalog failure")
        return self.tables[name]

    def table_names(self): return list(self.tables)
    def columns(self, name): return self._table(name)["columns"]
    def primary_key(self, name): return self._table(name)["pk"]
    def foreign_keys(self, name): return self._table(name)["fks"]
    def indexes(self, name): return self._table(name)["indexes"]
    def unique_constraints(self, name): return self._table(name)["uniques"]
    def check_constraints(self, name): return self._table(name)["checks"]
    def extensions(self): return self._extensions


def test_matching_schema_is_orm_match_but_not_database_ready_without_approval():
    result = inspect_catalog(FixtureCatalog())
    assert result.orm_match
    assert result.contract_status is ContractStatus.NOT_APPROVED
    assert not result.database_ready
    assert not result.ready
    assert not result.by_status(DriftStatus.MISSING)


def test_pending_sc01_blocks_database_readiness():
    result = inspect_catalog(FixtureCatalog())
    assert result.orm_match
    assert "SC-01" in ContractApproval().unresolved_decisions
    assert not result.database_ready


def test_pending_sc04_blocks_database_readiness():
    result = inspect_catalog(FixtureCatalog())
    assert result.orm_match
    assert "SC-04" in ContractApproval().unresolved_decisions
    assert not result.database_ready


def test_unapproved_contract_is_explicit_even_when_catalog_matches():
    result = inspect_catalog(FixtureCatalog(), ContractApproval(approved=True))
    assert result.orm_match
    assert result.contract_status is ContractStatus.NOT_APPROVED
    assert not result.database_ready


def test_approved_contract_and_matching_catalog_can_be_ready_in_fixture():
    result = inspect_catalog(
        FixtureCatalog(),
        ContractApproval(
            approved=True,
            evidence="offline fixture approval evidence",
            unresolved_decisions=(),
        ),
    )
    assert result.orm_match
    assert result.contract_approved
    assert result.database_ready
    assert result.ready


def test_missing_table_and_column_are_not_ready():
    tables = _catalog()
    del tables["products"]
    tables["users"]["columns"].pop()
    result = inspect_catalog(FixtureCatalog(tables))
    assert not result.orm_match
    assert not result.database_ready
    assert result.by_status(DriftStatus.MISSING)


def test_type_nullability_fk_index_unique_and_check_drift():
    tables = _catalog()
    tables["users"]["columns"][0]["type"] = "TEXT"
    tables["users"]["columns"][0]["nullable"] = True
    tables["messages"]["fks"][0]["options"]["ondelete"] = "CASCADE"
    tables["users"]["indexes"].pop()
    tables["shops"]["checks"][0]["sqltext"] = "FALSE"
    tables["sellers"]["uniques"].clear()
    result = inspect_catalog(FixtureCatalog(tables))
    statuses = {finding.status for finding in result.findings}
    assert DriftStatus.MISMATCH in statuses
    assert DriftStatus.MISSING in statuses
    assert not result.orm_match
    assert not result.database_ready


def test_vector_extension_and_product_table_are_required():
    tables = _catalog()
    del tables["product_embeddings"]
    result = inspect_catalog(FixtureCatalog(tables, extensions=set()))
    assert not result.orm_match
    assert not result.database_ready
    assert any(f.status is DriftStatus.MISSING and f.object_type == "extension"
               for f in result.findings)
    assert any(f.status is DriftStatus.MISSING and f.object_name == "product_embeddings"
               for f in result.findings)


def test_vector_dimension_drift_is_mismatch():
    tables = _catalog()
    embedding = next(column for column in tables["product_embeddings"]["columns"]
                     if column["name"] == "embedding")
    embedding["type"] = "vector(1024)"
    result = inspect_catalog(FixtureCatalog(tables))
    assert any(f.status is DriftStatus.MISMATCH
               and f.object_name == "product_embeddings.embedding"
               for f in result.findings)
    assert not result.orm_match
    assert not result.database_ready


def test_unexpected_object_is_reported():
    tables = _catalog()
    tables["unexpected_table"] = {"columns": [], "pk": {}, "fks": [], "indexes": [],
                                  "uniques": [], "checks": []}
    result = inspect_catalog(FixtureCatalog(tables))
    assert any(f.status is DriftStatus.UNEXPECTED for f in result.findings)
    assert not result.ready


def test_catalog_failure_is_unverified_and_not_ready():
    result = inspect_catalog(FixtureCatalog(fail=True))
    assert not result.ready
    assert result.by_status(DriftStatus.UNVERIFIED)
