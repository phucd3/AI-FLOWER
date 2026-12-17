"""TEST-only follow/publication/save contract layered on existing vouchers."""
from datetime import datetime, timezone
from fastapi import HTTPException
from sqlalchemy import select, text, func
from sqlalchemy.dialects.postgresql import insert
from app.config import settings
from app.models import User, Shop, Seller, Voucher, VoucherRedemption
from app.marketplace_community_models import ShopFollow, VoucherPublication, CustomerVoucher
from app.services import commercial_vouchers


def require_test(db):
    if (not getattr(settings,'marketplace_community_enabled',False) or not settings.commercial_live or settings.commercial_data_mode != 'TEST'
            or settings.commercial_operational_guard_enabled or settings.recovery_mode
            or db.get_bind().dialect.name != 'postgresql'):
        raise HTTPException(503, 'Chức năng cộng đồng chỉ được nghiệm thu trên TEST.')
    require_schema(db)


def require_schema(db):
    from sqlalchemy.exc import SQLAlchemyError
    try:
        ready=db.scalar(text("""WITH pk(tab,cols) AS (VALUES
          ('marketplace_shop_follows',ARRAY['customer_id','shop_id']),
          ('marketplace_voucher_publications',ARRAY['voucher_id']),
          ('marketplace_customer_vouchers',ARRAY['customer_id','voucher_id'])),
        fk(tab,col,target,targetcol) AS (VALUES
          ('marketplace_shop_follows','customer_id','users','id'),('marketplace_shop_follows','shop_id','shops','id'),
          ('marketplace_voucher_publications','voucher_id','vouchers','id'),('marketplace_voucher_publications','published_by','users','id'),
          ('marketplace_customer_vouchers','customer_id','users','id'),('marketplace_customer_vouchers','voucher_id','marketplace_voucher_publications','voucher_id')),
        acl(tab,perm,allowed) AS (SELECT tab,perm,perm IN ('SELECT','INSERT') OR (tab='marketplace_shop_follows' AND perm='DELETE')
          FROM pk CROSS JOIN unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE']) perm)
        SELECT NOT EXISTS(SELECT FROM pk WHERE to_regclass('public.'||tab) IS NULL OR NOT EXISTS(
          SELECT FROM pg_constraint c WHERE c.conrelid=to_regclass('public.'||tab) AND c.contype='p' AND NOT c.condeferrable
          AND ARRAY(SELECT a.attname::text FROM unnest(c.conkey) WITH ORDINALITY k(n,o)
            JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=k.n ORDER BY k.o)=cols))
        AND NOT EXISTS(SELECT FROM fk WHERE NOT EXISTS(SELECT FROM pg_constraint c
          JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attname=fk.col
          JOIN pg_attribute b ON b.attrelid=c.confrelid AND b.attname=fk.targetcol
          WHERE c.contype='f' AND c.convalidated AND NOT c.condeferrable
          AND c.conrelid=to_regclass('public.'||fk.tab) AND c.confrelid=to_regclass('public.'||fk.target)
          AND c.conkey=ARRAY[a.attnum] AND c.confkey=ARRAY[b.attnum] AND c.confdeltype='r'))
        AND NOT EXISTS(SELECT FROM acl WHERE coalesce(has_table_privilege('flower_commercial_api','public.'||tab,perm),false) IS DISTINCT FROM allowed)
        AND NOT EXISTS(SELECT FROM pk JOIN pg_class c ON c.oid=to_regclass('public.'||pk.tab),LATERAL aclexplode(c.relacl) x WHERE x.grantee=0)
        AND NOT EXISTS(SELECT FROM pk JOIN pg_attribute a ON a.attrelid=to_regclass('public.'||pk.tab)
          WHERE a.attnum>0 AND NOT a.attisdropped AND coalesce(cardinality(a.attacl),0)>0)
        AND EXISTS(SELECT FROM pg_proc p WHERE p.oid=to_regprocedure('public.protect_marketplace_publication()')
          AND NOT p.prosecdef AND p.proconfig=ARRAY['search_path=pg_catalog, public']
          AND encode(sha256(convert_to(p.prosrc,'UTF8')),'hex')=:body)
        AND (SELECT count(*)=2 FROM pg_trigger t WHERE t.tgrelid=to_regclass('public.marketplace_voucher_publications')
          AND ((t.tgname='marketplace_publication_guard' AND t.tgtype=31)
            OR (t.tgname='marketplace_publication_truncate_guard' AND t.tgtype=34))
          AND t.tgfoid=to_regprocedure('public.protect_marketplace_publication()') AND t.tgenabled IN ('O','A')
          AND t.tgqual IS NULL AND t.tgnargs=0 AND NOT t.tgdeferrable)
        """),{'body':'232b7bd666773eb5e89b5960d2c0544d6cfebdb705ff31f74cd0211e63ef59a4'})
    except SQLAlchemyError:
        raise HTTPException(503,'Chưa đủ dữ liệu để sử dụng chức năng cộng đồng.') from None
    if not ready:raise HTTPException(503, 'Chưa đủ dữ liệu để sử dụng chức năng cộng đồng.')



def customer(db, user):
    require_test(db)
    if user.role!='CUSTOMER' or user.status!='ACTIVE':
        raise HTTPException(403, 'Chỉ Khách hàng đang hoạt động được sử dụng chức năng này.')


def active_shop(db, shop_id):
    shop=db.get(Shop,shop_id)
    if not shop or shop.status!='ACTIVE':raise HTTPException(404, 'Không tìm thấy cửa hàng đang hoạt động.')
    return shop


def following(db, customer_id, shop_id):
    return db.get(ShopFollow,(customer_id,shop_id)) is not None


def set_follow(db,user,shop_id,value):
    customer(db,user)
    if value:active_shop(db,shop_id)
    # Serialize opposing follow/unfollow requests for this account, without
    # sharing or merging any Shop/Product/SKU identity.
    db.execute(select(User.id).where(User.id==user.id).with_for_update())
    if value:
        db.execute(insert(ShopFollow).values(customer_id=user.id,shop_id=shop_id).on_conflict_do_nothing())
    else:
        row=db.get(ShopFollow,(user.id,shop_id))
        if row:db.delete(row)
    db.commit()
    return {'shop_id':shop_id,'following':value}


def publish(db,user,voucher_id,followers_only):
    require_test(db)
    if user.status!='ACTIVE' or user.role not in {'ADMIN','SELLER'}:raise HTTPException(403,'Không có quyền phát hành voucher.')
    voucher=db.scalar(select(Voucher).where(Voucher.id==voucher_id).with_for_update())
    if not voucher:raise HTTPException(404,'Không tìm thấy voucher.')
    shop=db.get(Shop,voucher.shop_id) if voucher.scope=='SHOP' else None
    if user.role=='SELLER':
        seller=db.scalar(select(Seller).where(Seller.user_id==user.id))
        if not seller or not shop or shop.seller_id!=seller.id:raise HTTPException(404,'Không tìm thấy voucher thuộc cửa hàng của bạn.')
    if followers_only and not shop:raise HTTPException(422,'Voucher follower phải thuộc một cửa hàng.')
    existing=db.get(VoucherPublication,voucher_id)
    if existing:
        if existing.followers_only!=followers_only:raise HTTPException(409,'Không thay đổi đối tượng của voucher đã phát hành; hãy tạo voucher mới.')
        return existing
    if followers_only and (voucher.used_count>0 or db.scalar(select(func.count()).select_from(VoucherRedemption).where(VoucherRedemption.voucher_id==voucher_id))):
        raise HTTPException(409,'Không thêm điều kiện follower cho voucher đã được sử dụng; hãy tạo voucher mới.')
    row=VoucherPublication(voucher_id=voucher_id,followers_only=followers_only,published_by=user.id)
    db.add(row);db.commit();db.refresh(row);return row


def availability(db,voucher,publication,user):
    now=datetime.now(timezone.utc).replace(tzinfo=None)
    if (not voucher.is_active or (voucher.starts_at and voucher.starts_at>now)
            or (voucher.ends_at and voucher.ends_at<now)
            or (voucher.usage_limit is not None and voucher.used_count>=voucher.usage_limit)):
        return 'UNAVAILABLE'
    if voucher.scope=='SHOP':
        shop=db.get(Shop,voucher.shop_id)
        if not shop or shop.status!='ACTIVE':return 'UNAVAILABLE'
    used=db.scalar(select(func.count()).select_from(VoucherRedemption).where(
        VoucherRedemption.voucher_id==voucher.id,VoucherRedemption.customer_id==user.id))
    if used>=voucher.per_customer_limit:return 'USAGE_LIMIT'
    if publication.followers_only and not following(db,user.id,voucher.shop_id):return 'FOLLOW_REQUIRED'
    terms=commercial_vouchers.get_terms(db,voucher.id)
    if terms:
        if not terms['enabled']:return 'UNAVAILABLE'
        if terms['funded_by'] in {'PLATFORM','CO_FUNDED'} and not commercial_vouchers.funding_policy(db,voucher):return 'FUNDING_PENDING'
        try:commercial_vouchers.require_segment(db,voucher,terms,user.id)
        except HTTPException:return 'SEGMENT_INELIGIBLE'
    return 'AVAILABLE_TO_SAVE'


def voucher_view(db,voucher,publication,user):
    terms=commercial_vouchers.get_terms(db,voucher.id)
    return {'id':voucher.id,'code':voucher.code,'name':voucher.name,'scope':voucher.scope,'shop_id':voucher.shop_id,
        'discount_type':voucher.discount_type,'discount_value':str(voucher.discount_value),
        'max_discount':str(voucher.max_discount) if voucher.max_discount is not None else None,
        'min_subtotal':str(voucher.min_subtotal),'starts_at':voucher.starts_at,'ends_at':voucher.ends_at,
        'followers_only':publication.followers_only,'status':availability(db,voucher,publication,user),
        'saved':db.get(CustomerVoucher,(user.id,voucher.id)) is not None,
        'product_ids':terms['product_ids'] if terms else [],'variant_ids':terms['variant_ids'] if terms else [],
        'checkout_validation_required':True}


def save_voucher(db,user,voucher_id):
    customer(db,user)
    db.execute(select(User.id).where(User.id==user.id).with_for_update())
    voucher=db.scalar(select(Voucher).where(Voucher.id==voucher_id).with_for_update())
    publication=db.get(VoucherPublication,voucher_id)
    if not voucher or not publication:raise HTTPException(404,'Không tìm thấy voucher đã phát hành.')
    if availability(db,voucher,publication,user)!='AVAILABLE_TO_SAVE':raise HTTPException(409,'Bạn chưa đủ điều kiện lưu voucher này.')
    db.execute(insert(CustomerVoucher).values(customer_id=user.id,voucher_id=voucher_id).on_conflict_do_nothing())
    db.commit()
    return voucher_view(db,voucher,publication,user)


def require_follower_eligibility(db,voucher,customer_id):
    """Checkout hook using the existing Customer→Voucher lock order; no claim/budget mutation.

    Caller must ensure the TEST community schema before enabling publication.
    Merely entering an ordinary known code does not require saving it first.
    """
    if not getattr(settings,'marketplace_community_enabled',False):
        if not settings.commercial_live or db.get_bind().dialect.name!='postgresql':return
        footprint=db.scalar(text("SELECT to_regclass('public.marketplace_shop_follows') IS NOT NULL OR to_regclass('public.marketplace_customer_vouchers') IS NOT NULL OR to_regclass('public.marketplace_voucher_publications') IS NOT NULL OR to_regprocedure('public.protect_marketplace_publication()') IS NOT NULL"))
        if not footprint:return
        require_schema(db)
        publication=db.get(VoucherPublication,voucher.id)
        if publication and publication.followers_only:
            raise HTTPException(503,'Voucher follower tạm ngừng áp dụng khi chức năng cộng đồng chưa được mở.')
        return
    require_test(db)
    db.execute(select(User.id).where(User.id==customer_id).with_for_update())
    db.execute(select(Voucher.id).where(Voucher.id==voucher.id).with_for_update())
    publication=db.get(VoucherPublication,voucher.id)
    if publication and publication.followers_only:
        # Follow/unfollow serializes the Customer row; checkout holds it too so
        # losing follower status cannot race an accepted eligible redemption.
        if not following(db,customer_id,voucher.shop_id):raise HTTPException(409,'Voucher chỉ áp dụng khi bạn đang theo dõi cửa hàng.')
