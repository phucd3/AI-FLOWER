"""Profile boundaries must not turn an optional Commercial schema into Academic DDL."""

from sqlalchemy import Column, Integer, Table
import pytest

# Reproduce the model inventory registered when main imports all API modules.
from app import crm_models
from app import schema_upgrade as schema
from app.database import Base

CRM = frozenset(model.__table__.name for model in (
    crm_models.CRMCustomerProfile, crm_models.CRMMarketingConsentEvent,
    crm_models.CRMPolicyVersion, crm_models.CRMLoyaltyLedger,
    crm_models.CRMSupportTicket, crm_models.CRMSupportTicketEvent, crm_models.CRMCampaign,
))


class ReadOnlyEngine:
    def __init__(self):
        self.statements = []

    def connect(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, query):
        sql = str(query).strip()
        if not sql.upper().startswith('SELECT '):
            raise AssertionError('Readiness attempted a write')
        self.statements.append(sql)
        return self

    def one(self):
        return True, 'vector(1536)', True


class LegacyAcademicCatalog:
    def __init__(self, missing=()):
        self.missing = CRM | frozenset(missing)

    def get_table_names(self):
        return [name for name in Base.metadata.tables if name not in self.missing]

    def get_columns(self, name):
        columns = [{'name': c.name, 'nullable': c.nullable, 'default': None}
                   for c in Base.metadata.tables[name].columns]
        if name == 'products':
            for column in columns:
                if column['name'] == 'review_count':
                    column.update(nullable=False, default='0')
        return columns


def catalog(monkeypatch, profile, missing=()):
    monkeypatch.setattr(schema.settings, 'app_env', profile)
    monkeypatch.setattr(schema, 'inspect', lambda engine: LegacyAcademicCatalog(missing))
    return ReadOnlyEngine()


def test_academic_legacy_schema_is_ready_without_commercial_only_crm(monkeypatch):
    engine = catalog(monkeypatch, 'academic_demo')
    schema.verify_schema_ready(target_engine=engine)
    assert len(engine.statements) == 1


def test_commercial_missing_crm_still_fails_closed(monkeypatch):
    engine = catalog(monkeypatch, 'commercial_live')
    with pytest.raises(RuntimeError, match='table crm_'):
        schema.verify_schema_ready(target_engine=engine)


def test_academic_missing_core_table_still_fails_closed(monkeypatch):
    engine = catalog(monkeypatch, 'academic_demo', missing=('users',))
    with pytest.raises(RuntimeError, match='table users'):
        schema.verify_schema_ready(target_engine=engine)


def test_academic_does_not_skip_arbitrary_crm_prefix(monkeypatch):
    table = Table('crm_future_required_fixture', Base.metadata, Column('id', Integer, primary_key=True))
    try:
        engine = catalog(monkeypatch, 'academic_demo', missing=(table.name,))
        with pytest.raises(RuntimeError, match='table crm_future_required_fixture'):
            schema.verify_schema_ready(target_engine=engine)
    finally:
        Base.metadata.remove(table)


def test_explicit_profile_inventory_matches_registered_crm_models():
    assert schema.ACADEMIC_UNUSED_COMMERCIAL_CRM_TABLES == CRM
