"""Constrained commercial launch without activating legacy financial writers.

This is independent of Demo/Recovery. Unknown mutations fail closed. Existing
RBAC/ownership/CSRF still runs in every allowed handler. No DB writes occur here.
"""
import re

from fastapi import HTTPException
from sqlalchemy.exc import DBAPIError
from starlette.responses import JSONResponse

from app.config import settings
from app import commercial_cod
from app.database import demo_read_transaction

PREFIX = '/api/v1'
MESSAGE = 'Chức năng giao dịch này chưa được mở. Yêu cầu chưa được thực hiện.'
# Deliberate method/path inventory, not a broad /seller or /admin prefix bypass.
SAFE_WRITES = (
    ('POST', r'/auth/(?:register|verify-email|resend-verification|forgot-password|reset-password|login|logout|change-password)'),
    ('PUT', r'/auth/me'),
    ('POST', r'/auth/social/google/(?:start|unlink)'),
    ('POST', r'/locations/address-(?:search|place|reverse)'),
    ('POST', r'/customer/addresses'), ('PUT|DELETE', r'/customer/addresses/[1-9][0-9]*'),
    ('POST', r'/cart/items'), ('PUT|DELETE', r'/cart/items/[1-9][0-9]*'),
    ('POST|DELETE', r'/wishlist/[1-9][0-9]*'),
    ('PUT', r'/seller/shop'), ('POST', r'/seller/shop/delivery-zones'),
    ('PUT|DELETE', r'/seller/shop/delivery-zones/[1-9][0-9]*'),
    ('PUT', r'/seller/shop/delivery-slots'),
    ('PUT', r'/seller/shops/[1-9][0-9]*/delivery-closures/[0-9]{4}-[0-9]{2}-[0-9]{2}'),
    ('POST', r'/seller/product-(?:image|video)'),
    ('POST', r'/seller/products'), ('PUT|DELETE', r'/seller/products/[1-9][0-9]*'),
    ('PUT', r'/seller/variants/[1-9][0-9]*/(?:shipping-profile|direct-stock)'),
    ('POST', r'/seller/variants/[1-9][0-9]*/batches'),
    ('POST', r'/ai/(?:chat|search|image-search)'), ('POST', r'/seller/ai/product-copy'),
    ('POST', r'/admin/ai/product-embeddings/reindex'),
    ('POST', r'/conversations'),
    ('POST', r'/conversations/[1-9][0-9]*/(?:product|quote|messages|read)'),
    ('POST', r'/vouchers/validate'),
    ('POST', r'/admin/drivers'),
    ('POST', r'/admin/onboarding/[1-9][0-9]*/decision'),
    ('PUT|DELETE', r'/admin/routing-locations/(?:shop|customer-address)/[1-9][0-9]*'),
    ('PUT', r'/customer/crm/profile'), ('POST', r'/customer/crm/(?:consents|tickets)'),
    ('POST', r'/admin/crm/tickets/[1-9][0-9]*/actions'),
    # Versioned CRM metadata only; financial loyalty approval stays fenced.
    ('POST', r'/admin/crm/policies/drafts'),
    ('POST', r'/admin/crm/policies/[1-9][0-9]*/confirm'),
    ('POST', r'/admin/catalog/categories'), ('PUT', r'/admin/catalog/categories/[1-9][0-9]*'),
    ('PUT', r'/seller/inventory-costing/[1-9][0-9]*/suppliers/[A-Za-z0-9_-]+'),
    ('POST', r'/seller/inventory-costing/[1-9][0-9]*/lots'),
    ('POST', r'/seller/inventory-costing/[1-9][0-9]*/lots/[1-9][0-9]*/adjust'),
)

COD_WRITES = (
    ('POST', r'/delivery-incidents/(?P<parcel>[1-9][0-9]*)/(?:return-inspection|cancel-unpaid)'),
    ('POST', r'/orders/(?P<order>[1-9][0-9]*)/cancel'),
    ('PATCH', r'/seller/orders/(?P<parcel>[1-9][0-9]*)/status'),
    ('POST', r'/seller/orders/(?P<parcel>[1-9][0-9]*)/(?:delivery|delivery/cancel|cod-collection/report|cod-advance-return)'),
    ('POST', r'/drivers/jobs/(?P<job>[1-9][0-9]*)/(?:accept|reject|arrived-shop|picked-up|arrived-customer|complete|failed-attempt|complete-return|photos|cod-advance|cod-collection|cod-advance-return-confirm)'),
    ('DELETE', r'/drivers/jobs/(?P<job>[1-9][0-9]*)/photos/[1-9][0-9]*'),
    ('POST', r'/admin/delivery-jobs/(?P<job>[1-9][0-9]*)/(?:assign|release-driver|status)'),
    ('POST', r'/admin/cod-collection/reports/(?P<report>[1-9][0-9]*)/review'),
    ('POST', r'/admin/finance/settlements/(?P<parcel>[1-9][0-9]*)'),
    ('PUT', r'/seller/inventory-costing/[1-9][0-9]*/dispatches/(?P<parcel>[1-9][0-9]*)'),
    ('POST', r'/seller/inventory-costing/[1-9][0-9]*/returns/(?P<item>[1-9][0-9]*)'),
    ('POST', r'/drivers/jobs/(?P<job>[1-9][0-9]*)/receipt/handoffs'),
    ('POST', r'/orders/(?P<order>[1-9][0-9]*)/receipt/handoffs/[1-9][0-9]*/confirm'),
)

PREPAID_PILOT_FULFILLMENT = (
    ('PATCH', r'/seller/orders/(?P<parcel>[1-9][0-9]*)/status'),
    ('POST', r'/admin/delivery-jobs/(?P<job>[1-9][0-9]*)/(?:assign|release-driver)'),
    ('POST', r'/drivers/jobs/(?P<job>[1-9][0-9]*)/(?:accept|reject|arrived-shop|picked-up|arrived-customer|complete|failed-attempt|complete-return|photos|review-return)'),
    ('DELETE', r'/drivers/jobs/(?P<job>[1-9][0-9]*)/photos/[1-9][0-9]*'),
    ('POST', r'/delivery-incidents/(?P<parcel>[1-9][0-9]*)/return-inspection'),
)


def operational_guard() -> bool:
    return settings.commercial_live and settings.commercial_operational_guard_enabled

def require_wallet_mutation_allowed() -> None:
    if operational_guard():
        raise HTTPException(403, 'Ví chưa được phê duyệt sử dụng cho giao dịch tiền thật.')

def capability_projection() -> dict:
    guarded = operational_guard()
    return {'operational_guard': guarded,
            'wallet_spending': not guarded,
            'cod_checkout': commercial_cod.enabled(),
            'financial_decisions': False if guarded else None,
            'automatic_dispatch': not guarded,
            **({'seller_pickup_confirmation': True} if settings.commercial_seller_pickup_confirmation_enabled else {})}

class ProductionWritePolicy:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] not in {'http', 'websocket'}:
            return await self.app(scope, receive, send)
        guarded = operational_guard()
        if scope['type'] == 'websocket':
            # The sole guarded TEST exception is the read-only delivery notification stream.
            academic_delivery_stream = (settings.self_hosted_academic_features_available
                                        and re.fullmatch(r'/api/v1/orders/[1-9][0-9]*/delivery/stream', scope['path']))
            if guarded and not academic_delivery_stream:
                return await send({'type': 'websocket.close', 'code': 1013})
            return await self.app(scope, receive, send)
        if not scope['path'].startswith(PREFIX + '/'):
            return await self.app(scope, receive, send)
        path = scope['path'].removeprefix(PREFIX).rstrip('/')
        method = scope['method']
        visual_lookup = (method == 'POST' and path == '/catalog/image-search'
                         and (settings.live_standalone_image_search_available
                              or settings.self_hosted_academic_image_search_available))
        if not guarded and not visual_lookup:
            return await self.app(scope, receive, send)
        if settings.recovery_mode:
            response = JSONResponse({'detail': 'Hệ thống đang bảo trì.'}, 503, headers={'Retry-After': '60'})
            return await response(scope, receive, send)
        read_only = visual_lookup or method in {'GET', 'HEAD'} or (method == 'POST' and path == '/admin/payments/payos/lookup')
        # OAuth callback and the existing shop-code allocator are reviewed, nonfinancial writes.
        if method == 'GET' and (path == '/auth/social/google/callback' or path == '/seller/shop'):
            read_only = False
            return await self.app(scope, receive, send)
        if read_only or method == 'OPTIONS':
            token = demo_read_transaction.set(read_only)
            try:
                return await self.app(scope, receive, send)
            except DBAPIError as error:
                if getattr(error.orig, 'sqlstate', None) != '25006':
                    raise
            finally:
                demo_read_transaction.reset(token)
        elif any(re.fullmatch(methods, method) and re.fullmatch(pattern, path) for methods, pattern in SAFE_WRITES):
            return await self.app(scope, receive, send)
        elif settings.academic_seller_voucher_writes_available and (
            (method == 'POST' and path == '/vouchers')
            or (method == 'PATCH' and re.fullmatch(r'/seller/vouchers/[1-9][0-9]*/activation', path))
        ):
            # The routes enforce Seller, shop ownership and Academic DB provenance.
            return await self.app(scope, receive, send)
        elif method == 'POST':
            from app.services import limited_payos, payos_orders
            if limited_payos.configured() and path == '/payments/payos/webhook':
                if settings.payos_limited_live_webhook_enabled:
                    return await self.app(scope, receive, send)
            elif limited_payos.configured() or payos_orders.isolated_pilot_enabled():
                if payos_orders.isolated_pilot_enabled() and path in {
                    '/orders/checkout', '/delivery-estimate', '/delivery-quote', '/orders/external/quote', '/payments/payos/webhook',
                }:
                    # The route still checks customer, method, PostgreSQL provenance and cart.
                    return await self.app(scope, receive, send)
                match = re.fullmatch(
                    r'/orders/([1-9][0-9]*)/(?:payments/payos|cancel)'
                    r'|/admin/orders/([1-9][0-9]*)/payments/payos/reconcile', path,
                )
                if match and (not limited_payos.configured() or not match.group(2)
                              or settings.payos_limited_live_reconcile_enabled):
                    order_id = int(match.group(1) or match.group(2))
                    from starlette.concurrency import run_in_threadpool
                    def pilot_eligible():
                        from app.database import SessionLocal
                        with SessionLocal() as db:
                            return payos_orders.guarded_pilot_order_id_allowed(db, order_id)
                    if await run_in_threadpool(pilot_eligible):
                        return await self.app(scope, receive, send)
        if settings.payos_limited_live_fulfillment_enabled:
            from app.services import limited_payos
            for required_method, pattern in PREPAID_PILOT_FULFILLMENT:
                match = re.fullmatch(pattern, path)
                if method == required_method and match:
                    kind, value = next(iter(match.groupdict().items()))
                    from starlette.concurrency import run_in_threadpool

                    action = path.rsplit('/', 1)[-1]
                    review_only_route = action in {'review-return', 'return-inspection'}
                    review_allowed = method == 'POST' and action in {
                        'review-return', 'photos', 'complete-return', 'return-inspection',
                    }

                    def paid_order_scope():
                        from app.database import SessionLocal
                        with SessionLocal() as db:
                            order_id = commercial_cod.resource_order(db, kind, int(value))
                            if not review_only_route and limited_payos.paid_fulfillment_allowed(db, order_id):
                                return order_id, False
                            if review_allowed and limited_payos.paid_fulfillment_allowed(db, order_id, review_return=True):
                                return order_id, True
                            return None

                    if (order_scope := await run_in_threadpool(paid_order_scope)) is not None:
                        allowed_order, review_return = order_scope
                        token = limited_payos.fulfillment_order.set(allowed_order)
                        review_token = limited_payos.review_return_only.set(review_return)
                        try:
                            return await self.app(scope, receive, send)
                        finally:
                            limited_payos.review_return_only.reset(review_token)
                            limited_payos.fulfillment_order.reset(token)
                    break
        if commercial_cod.enabled():
            if method == 'POST' and path in {'/orders/checkout', '/delivery-estimate', '/delivery-quote', '/orders/external/quote', '/drivers/status', '/drivers/location', '/admin/finance/confirmation'}:
                return await self.app(scope, receive, send)
            for methods, pattern in COD_WRITES:
                match = re.fullmatch(pattern, path)
                if re.fullmatch(methods, method) and match:
                    kind, value = next(iter(match.groupdict().items()))
                    from starlette.concurrency import run_in_threadpool
                    def eligible():
                        from app.database import SessionLocal
                        with SessionLocal() as db:
                            return commercial_cod.order_allowed(db, commercial_cod.resource_order(db, kind, int(value)))
                    allowed = await run_in_threadpool(eligible)
                    if allowed:
                        return await self.app(scope, receive, send)
                    break
        webhook = path.startswith('/payments/') and path.endswith('/webhook') or path.startswith('/webhooks/')
        response = JSONResponse({'detail': MESSAGE}, 503 if webhook else 403,
                                headers={'Retry-After': '60', 'Cache-Control': 'no-store'} if webhook else {'Cache-Control': 'no-store'})
        return await response(scope, receive, send)
