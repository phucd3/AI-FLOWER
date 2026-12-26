"""Operational launch must not open the historical financial write surface."""
import os,secrets,unittest,sys,asyncio
from pathlib import Path
from decimal import Decimal
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock,patch

os.environ.setdefault('APP_ENV','test')
os.environ.setdefault('DATABASE_URL','sqlite:///:memory:')
os.environ.setdefault('JWT_SECRET',secrets.token_hex(32))
os.environ.setdefault('DELIVERY_OTP_SECRET',secrets.token_hex(32))
os.environ.setdefault('DELIVERY_OTP_LEGACY_SECRET',secrets.token_hex(32))
from fastapi import HTTPException
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
sys.path.insert(0,str(Path(__file__).resolve().parent/'integration'))
from wallet_policy_w02_rehearsal import LocalASGIClient
from app.config import settings
from app.database import demo_read_transaction
from app import production_policy as policy

class PolicyClient(LocalASGIClient):
    """Reuse the existing in-process ASGI harness, including raw response headers."""
    def __init__(self,app):
        async def wrapper(scope,receive,send):
            async def capture(event):
                if event['type']=='http.response.start':self.headers=dict((k.decode(),v.decode()) for k,v in event.get('headers',[]))
                await send(event)
            await app(scope,receive,capture)
        super().__init__(wrapper)
    async def request(self,*args,**kwargs):
        response=await super().request(*args,**kwargs);response.headers=self.headers;return response
    def put(self,path,*,json=None):return asyncio.run(self.request(path,{},json,method='PUT'))
    def close(self):pass

class OperationalPolicy(unittest.TestCase):
    def setUp(self):
        self.scope=patch.multiple(settings,app_env='commercial_live',commercial_operational_guard_enabled=True,
                                  recovery_mode=False,commercial_demo_read_only=False)
        self.scope.start();self.addCleanup(self.scope.stop)
        async def handler(request):return JSONResponse({'reached':True,'read_only':demo_read_transaction.get()})
        app=Starlette(routes=[Route('/{path:path}',handler,methods=['GET','POST','PUT','PATCH','DELETE','OPTIONS'])])
        self.client=PolicyClient(policy.ProductionWritePolicy(app));self.addCleanup(self.client.close)

    def test_financial_and_unknown_mutations_closed_before_handler(self):
        for path in ('/orders/1/pay','/vouchers','/wallet/topup','/wallet/fundings','/admin/finance/settlements/4',
                     '/drivers/wallet/withdrawals','/admin/cod-collection/reports/1/review',
                     '/orders/checkout','/orders/4/cancel','/seller/batches/1/waste','/new-unreviewed-writer'):
            with self.subTest(path=path):
                r=self.client.post('/api/v1'+path,json={})
                self.assertEqual(r.status_code,403);self.assertNotIn('reached',r.json())

    def test_academic_voucher_writer_allows_only_two_routes_after_opt_in(self):
        scope = dict(commercial_runtime_platform='SELF_HOSTED_ACADEMIC',
                     self_hosted_academic_host='test.aiflower.id.vn',
                     cors_frontend_origins='https://test.aiflower.id.vn', commercial_data_mode='TEST')
        with patch.multiple(settings, **scope):
            self.assertEqual(self.client.post('/api/v1/vouchers', json={}).status_code, 403)
            with patch.object(settings, 'self_hosted_academic_seller_vouchers_enabled', True):
                self.assertEqual(self.client.post('/api/v1/vouchers', json={}).status_code, 200)
                self.assertEqual(asyncio.run(self.client.request(
                    '/api/v1/seller/vouchers/2/activation', {}, {}, method='PATCH')).status_code, 200)
                for path in ('/api/v1/admin/vouchers/2/funding-drafts', '/api/v1/orders/checkout', '/api/v1/wallet/topup'):
                    self.assertEqual(self.client.post(path, json={}).status_code, 403)
                with patch.object(settings, 'commercial_data_mode', 'LIVE'):
                    self.assertEqual(self.client.post('/api/v1/vouchers', json={}).status_code, 403)

    def test_safe_mutations_and_read_projections(self):
        for method,path in [('post','/auth/register'),('put','/auth/me'),('post','/cart/items'),
                            ('post','/seller/products'),('put','/seller/shop'),('post','/customer/crm/tickets'),
                            ('post','/locations/address-search'),('post','/locations/address-place'),
                            ('post','/locations/address-reverse'),
                            ('put','/admin/routing-locations/customer-address/1'),
                            ('post','/seller/inventory-costing/1/lots'),
                            ('post','/seller/inventory-costing/1/lots/1/adjust'),
                            ('put','/seller/inventory-costing/1/suppliers/VALID'),
                            ('post','/admin/crm/tickets/1/actions')]:
            with self.subTest(path=path):self.assertEqual(getattr(self.client,method)('/api/v1'+path,json={}).status_code,200)
        for method,path in [('get','/wallet/me'),('post','/admin/payments/payos/lookup')]:
            with self.subTest(path=path):self.assertTrue(getattr(self.client,method)('/api/v1'+path).json()['read_only'])
        self.assertFalse(demo_read_transaction.get())

    def test_callback_retry_and_recovery_health(self):
        r=self.client.post('/api/v1/payments/payos/webhook',json={})
        self.assertEqual(r.status_code,503);self.assertEqual(r.headers['retry-after'],'60')
        with patch.object(settings,'recovery_mode',True):
            self.assertEqual(self.client.post('/api/v1/auth/login').status_code,503)
            self.assertEqual(self.client.get('/health').status_code,200)

    def test_fulfilment_and_cash_writes_stay_closed_until_separate_cod_qualification(self):
        # This release does not claim COD qualification. Its unaccepted draft is
        # retained in the operational evidence, not activated in this allowlist.
        for path in ('/drivers/jobs/6/accept','/drivers/status','/drivers/location',
                     '/drivers/jobs/7/cod-advance','/drivers/jobs/7/cod-collection',
                     '/admin/delivery-jobs/6/assign','/seller/orders/6/delivery',
                     '/orders/7/schedule-proposal/1/confirm'):
            with self.subTest(path=path):self.assertEqual(self.client.post('/api/v1'+path).status_code,403)

    def test_wallet_service_and_checkout_cannot_bypass_policy(self):
        from app.services import wallet_service as wallet
        db=Mock()
        with self.assertRaises(HTTPException) as e:wallet.pay_with_wallet(db,1,Decimal(100),1)
        self.assertEqual(e.exception.status_code,403);self.assertEqual(db.mock_calls,[])
        with self.assertRaises(HTTPException):wallet.refund_to_wallet(db,1,Decimal(100),1)
        with self.assertRaises(HTTPException):wallet.record_payos_funding_credit(db,1,Decimal(100),'fixture')
        with self.assertRaises(HTTPException):wallet.topup_wallet(db,1,Decimal(100))
        self.assertEqual(db.mock_calls,[])
        from app.api import routes
        for method in ('WALLET','COD','PAYOS'):
            with patch.object(routes,'_checkout_replay') as replay:
                with self.assertRaises(HTTPException):routes.checkout(SimpleNamespace(payment_method=method),Mock(),SimpleNamespace(role='CUSTOMER'),db)
                replay.assert_not_called();self.assertEqual(db.mock_calls,[])

    def test_worker_and_retention_cannot_write(self):
        from app import main
        with patch.object(main,'SessionLocal',side_effect=AssertionError('Worker opened DB')):
            main._expire_driver_offers();main._cleanup_location_history()

    def test_configuration_refuses_accidental_financial_activation(self):
        for key in ('commercial_checkout_enabled','commercial_public_checkout_enabled','payos_enabled',
                    'payos_reconciliation_enabled','payos_payout_enabled','commercial_public_payos_enabled',
                    'commercial_payos_wallet_funding_enabled','commercial_payos_seller_funding_enabled'):
            with self.subTest(key=key),patch.object(settings,key,True),self.assertRaisesRegex(ValueError,'Nonfinancial operational launch'):
                settings.validate_commercial_settings()

    def test_legacy_mode_is_unchanged(self):
        with patch.object(settings,'commercial_operational_guard_enabled',False):
            self.assertEqual(self.client.post('/api/v1/admin/finance/settlements/4').status_code,200)

    def test_read_funding_does_not_require_enabling_provider_decisions(self):
        from app.api import payos_routes
        from starlette.responses import Response
        db=Mock()
        db.execute.return_value.mappings.return_value.all.return_value=[]
        with patch.object(settings,'financial_admin_user_ids',{4}), \
             patch.object(payos_routes.funding,'schema_exists',return_value=True), \
             patch.object(payos_routes,'_require_funding_reconciliation') as provider:
            self.assertEqual(payos_routes.admin_wallet_fundings(Response(),SimpleNamespace(role='ADMIN',id=4),db),[])
            provider.assert_not_called()
            db.reset_mock()
            with self.assertRaises(HTTPException) as rejected:
                payos_routes.admin_wallet_fundings(Response(),SimpleNamespace(role='CUSTOMER',id=4),db)
            self.assertEqual(rejected.exception.status_code,403)
            self.assertEqual(db.mock_calls,[])

    def test_existing_pending_funding_link_hidden_without_changing_receipt_or_status(self):
        from app.services import wallet_funding
        now=datetime.now(timezone.utc)
        row=dict(id='f'*32,customer_id=1,provider='PAYOS',reference=1_000_000_000_001,
                 amount_vnd=42000,status='PENDING',provider_link_id='e'*32,
                 qr_payload='SYNTHETIC-TEST-QR',created_at=now,expires_at=now+timedelta(minutes=10))
        db=Mock();db.scalar.return_value=False
        original=dict(row)
        with patch.object(wallet_funding.ledger_control,'active',return_value=False):
            value=wallet_funding.view(db,row,role='CUSTOMER')
        self.assertIsNone(value['checkout_url'])
        self.assertIsNone(value['qr_payload'])
        self.assertEqual(value['status'],'PENDING')
        self.assertEqual(value['amount_vnd'],42000)
        self.assertEqual(row,original)
        db.commit.assert_not_called();db.add.assert_not_called()

    def test_readonly_ledger_query_and_snapshot_keep_legacy_lock_contract(self):
        from app.database import set_read_only
        from app.services import financial_reconciliation as recon, seller_finance_service as finance, payment_policy
        connection=Mock();set_read_only(None,None,connection)
        connection.exec_driver_sql.assert_called_once_with('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        with patch.object(settings,'commercial_operational_guard_enabled',False):
            connection.reset_mock();set_read_only(None,None,connection)
            connection.exec_driver_sql.assert_called_once_with('SET TRANSACTION READ ONLY')
        seller=SimpleNamespace(id=1,user_id=2)
        for read_only in (True,False):
            db=Mock();db.scalar.return_value=None;db.scalars.return_value=[]
            with patch.object(payment_policy,'test_database',return_value=False), \
                 patch.object(finance,'seller_summary',return_value={'reconciliation_difference':'0'}):
                result=recon.audit_seller_ledger(db,seller,read_only=read_only)
            self.assertTrue(result['verified'])
            query=db.scalar.call_args_list[0].args[0]
            self.assertEqual(query._for_update_arg is None,read_only)
            db.commit.assert_not_called();db.flush.assert_not_called()

if __name__=='__main__':unittest.main()
