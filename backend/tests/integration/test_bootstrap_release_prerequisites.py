"""Real release prerequisite bootstrap, target rejection and idempotence."""
import pytest
from sqlalchemy import text
from app.database import engine
from safety import prepare_schema, UnsafeIntegrationTarget


def _contract():
    with engine.connect() as db:
        return db.execute(text("""SELECT
          (SELECT count(*) FROM information_schema.columns WHERE table_schema='public' AND table_name='operation_notifications'
             AND column_name IN ('audit_id','external_event_id','external_claim_event_id')),
          (SELECT count(*) FROM pg_constraint WHERE conrelid='operation_notifications'::regclass
             AND conname IN ('fk_operation_external_event','fk_operation_claim_event','ck_operation_one_source')),
          (SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal AND tgenabled='O' AND
             (tgrelid='admin_operation_audits'::regclass AND tgname='protect_admin_operation_audit'
               OR tgrelid='operation_notifications'::regclass AND tgname='protect_operation_notification')),
          (SELECT rolcanlogin FROM pg_roles WHERE rolname='flower_commercial_api'),
          (SELECT count(*) FROM orders),(SELECT count(*) FROM wallet_transactions)
        """)).one()


def test_real_bootstrap_prerequisites_and_repeated_preparation_are_consistent():
    before=_contract()
    assert tuple(before)==(3,3,2,False,0,0)
    prepare_schema()
    assert _contract()==before
    with engine.connect() as db:
        # The actual release migration retains recipient scoped read permission,
        # with no runtime ability to rewrite or delete protected audit history.
        # Compare every effective table privilege from PostgreSQL's own
        # vocabulary. Protected history permits exactly read and append; this
        # is read-only catalog introspection, never a cleanup statement.
        granted=set(db.execute(text("""SELECT DISTINCT p.privilege_type
            FROM aclexplode(acldefault('r',0::oid)) p
            WHERE has_table_privilege('flower_commercial_api','admin_operation_audits',p.privilege_type)
        """)).scalars())
        assert granted=={'SELECT','INSERT'}
        assert db.scalar(text("SELECT has_column_privilege('flower_commercial_api','operation_notifications','read_at','UPDATE')"))


def test_bootstrap_rejects_wrong_environment_before_schema_or_business_writes(monkeypatch):
    before=_contract()
    with monkeypatch.context() as isolated:
        isolated.setenv('APP_ENV','commercial_live')
        with pytest.raises(UnsafeIntegrationTarget,match='APP_ENV must be integration-test'):
            prepare_schema()
    assert _contract()==before
