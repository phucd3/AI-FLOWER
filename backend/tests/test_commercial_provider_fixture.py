from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import runpy
import time
from uuid import uuid4

import pytest

from app.services.payos import PayOSCheckout
from app.services.payment_providers import PaymentIntent, PaymentProtocolError, PaymentStatus

FixturePayOSProvider = runpy.run_path(str(Path(__file__).with_name('integration') / 'mock_payos_fixture.py'))['FixturePayOSProvider']


def pair(kind='AFD', offset=1):
    provider=FixturePayOSProvider('fixture-provider-checksum')
    path={'AFD':'/orders/1/payment','AFV':'/wallet?funding='+uuid4().hex,'AFS':'/seller?funding='+uuid4().hex}[kind]
    gateway=PayOSCheckout('fixture-only','fixture-only','fixture-provider-checksum',
                         'https://pilot.flower.test'+path,transport=provider.transport,description_prefix=kind)
    intent=PaymentIntent(str(1_000_000_000_000+offset),str(uuid4()),180000,expires_at=int(time.time()+600))
    return provider,gateway,intent


@pytest.mark.parametrize('kind',['AFD','AFV','AFS'])
def test_mock_supports_order_customer_and_seller_links_without_network(kind):
    provider,gateway,intent=pair(kind)
    link=gateway.create(intent)
    assert provider.snapshot()[0]['description'].startswith(kind)
    assert len(provider.snapshot()[0]['description'])==9
    bound=PaymentIntent(intent.reference,intent.request_id,intent.amount_vnd,link.provider_link_id,intent.expires_at)
    assert gateway.query(bound).status==PaymentStatus.PENDING
    first=provider.notification(int(intent.reference))
    assert gateway.verify_notification(bound,first).status==PaymentStatus.PAID
    assert gateway.query(bound).transaction_id==first['data']['reference']


def test_mock_replay_and_concurrent_notifications_keep_one_bank_reference():
    provider,gateway,intent=pair();gateway.create(intent)
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies=list(pool.map(lambda _:provider.notification(int(intent.reference)),range(2)))
    assert replies[0]==replies[1]
    assert provider.snapshot()[0]['transfers']==1


def test_mock_second_actual_transfer_requires_reconciliation_not_silent_success():
    provider,gateway,intent=pair();gateway.create(intent)
    provider.notification(int(intent.reference));provider.notification(int(intent.reference),new_transfer=True)
    with pytest.raises(PaymentProtocolError,match='multiple transfers'):
        gateway.query(intent)


def test_mock_rejects_reference_reuse_bad_credentials_and_bad_signature():
    provider,gateway,intent=pair();gateway.create(intent)
    with pytest.raises(PaymentProtocolError,match='Conflicting'):
        gateway.create(PaymentIntent(intent.reference,str(uuid4()),200000,expires_at=int(time.time()+600)))
    for client,key,checksum in [('wrong','fixture-only','fixture-provider-checksum'),
                                ('fixture-only','wrong','fixture-provider-checksum'),
                                ('fixture-only','fixture-only','wrong')]:
        bad=PayOSCheckout(client,key,checksum,gateway.return_url,transport=provider.transport)
        with pytest.raises(PaymentProtocolError):
            bad.create(intent)


def test_mock_controls_are_absent_from_the_application_router():
    from app.main import api_app
    assert not any(getattr(route,'path','').startswith('/api/v1/_test/') for route in api_app.routes)
