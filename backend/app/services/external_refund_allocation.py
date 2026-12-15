"""Integer VND unit reversals from immutable checkout facts, without live prices.

Economic reversals and voucher budget restoration are separate. This calculator
does not approve or execute a refund, and cannot prove a provider transfer.
"""
from dataclasses import dataclass


def integer(value, name):
    if type(value) is not int or value < 0:
        raise ValueError(f'{name} must be a nonnegative integer')
    return value


def rounded_ratio(amount, numerator, denominator):
    """Exact positive HALF_UP; no float, ambient Decimal precision or banker rounding."""
    if denominator <= 0 or not 0 <= numerator <= denominator:
        raise ValueError('invalid cumulative allocation')
    return (2 * amount * numerator + denominator) // (2 * denominator)


@dataclass(frozen=True)
class CheckoutLine:
    item_id: int
    quantity: int
    cash_vnd: int
    seller_discount_vnd: int = 0
    platform_voucher_vnd: int = 0
    loyalty_vnd: int = 0
    taxable_voucher_vnd: int = 0
    taxable_loyalty_vnd: int = 0
    refund_budget: str = 'RETAIN'

    def __post_init__(self):
        for name in self.__dataclass_fields__:
            if name != 'refund_budget':integer(getattr(self, name), name)
        if not self.item_id or not self.quantity:
            raise ValueError('positive item ID and original quantity required')
        if self.taxable_voucher_vnd > self.platform_voucher_vnd or self.taxable_loyalty_vnd > self.loyalty_vnd:
            raise ValueError('taxable funding exceeds original funding')
        if self.refund_budget not in {'RETAIN', 'PRORATE_VERIFIED_LINES'}:
            raise ValueError('unknown checkout budget policy')


def allocate(lines, original_commission_vnd, applied_quantities, requested_quantities):
    """Allocate only new quantities; caller must serialize and verify authorization.

    First attribute the original commission across taxable sources in stable item
    order, closing exactly to the parcel snapshot. For each source, commission
    follows its allocated whole VND rather than an independent unit rounding:
    a zero-cash unit can never acquire a positive cash commission/recovery.
    """
    integer(original_commission_vnd, 'commission')
    ordered=sorted(lines,key=lambda line:line.item_id)
    by_id={line.item_id:line for line in ordered}
    if not ordered or len(by_id)!=len(ordered):raise ValueError('unique checkout lines required')
    for quantities in (applied_quantities,requested_quantities):
        if not isinstance(quantities,dict):raise ValueError('item quantities required')
        for item,qty in quantities.items():
            integer(item,'item ID');integer(qty,'quantity')
            if item not in by_id:raise ValueError('foreign item')
    if not requested_quantities or not any(requested_quantities.values()):raise ValueError('positive requested quantity required')
    weights=[(line.item_id,source,weight) for line in ordered for source,weight in (
        ('cash',line.cash_vnd),('voucher',line.taxable_voucher_vnd),('loyalty',line.taxable_loyalty_vnd))]
    taxable=sum(weight for _,_,weight in weights)
    if original_commission_vnd>taxable:raise ValueError('commission exceeds taxable checkout sources')
    commissions={};prior_weight=prior_commission=0
    for item,source,weight in weights:
        prior_weight+=weight
        target=rounded_ratio(original_commission_vnd,prior_weight,taxable) if taxable else 0
        commissions[item,source]=target-prior_commission;prior_commission=target
    result=[]
    for line in ordered:
        before=applied_quantities.get(line.item_id,0);count=requested_quantities.get(line.item_id,0);after=before+count
        if after>line.quantity:raise ValueError('quantity exceeds original purchased units')
        if not count:continue
        def targets(q):
            source={key:rounded_ratio(value,q,line.quantity) for key,value in (
                ('cash_vnd',line.cash_vnd),('seller_discount_vnd',line.seller_discount_vnd),
                ('platform_voucher_vnd',line.platform_voucher_vnd),('loyalty_vnd',line.loyalty_vnd))}
            # The taxable funding can be a subset; allocate its commission only
            # as that source becomes economically reversed.
            cash_comm=rounded_ratio(commissions[line.item_id,'cash'],source['cash_vnd'],line.cash_vnd) if line.cash_vnd else 0
            voucher_comm=rounded_ratio(commissions[line.item_id,'voucher'],source['platform_voucher_vnd'],line.platform_voucher_vnd) if line.platform_voucher_vnd else 0
            loyalty_comm=rounded_ratio(commissions[line.item_id,'loyalty'],source['loyalty_vnd'],line.loyalty_vnd) if line.loyalty_vnd else 0
            source.update(cash_commission_vnd=cash_comm,funding_commission_vnd=voucher_comm+loyalty_comm)
            return source
        old,new=targets(before),targets(after)
        row={key:new[key]-old[key] for key in old}
        row.update(item_id=line.item_id,quantity=count)
        row['commission_vnd']=row['cash_commission_vnd']+row['funding_commission_vnd']
        row['seller_recovery_vnd']=row['cash_vnd']+row['platform_voucher_vnd']+row['loyalty_vnd']-row['commission_vnd']
        restore=line.refund_budget=='PRORATE_VERIFIED_LINES'
        row['budget_seller_vnd']=row['seller_discount_vnd'] if restore else 0
        row['budget_platform_vnd']=row['platform_voucher_vnd'] if restore else 0
        if min(row.values())<0:raise ValueError('negative reversal allocation')
        result.append(row)
    return result


def checkout_facts(db, parcel):
    """Read historic item/funding/commission facts; never join live SKU or Seller prices."""
    from decimal import Decimal
    from sqlalchemy import text
    def whole(value):
        number=Decimal(value)
        if not number.is_finite() or number<0 or number!=number.to_integral_value():
            raise ValueError('non-whole checkout snapshot')
        return int(number)
    records=db.execute(text("""
        SELECT i.id,i.product_id,i.variant_id,i.shop_id,i.quantity,i.line_total,f.gross_vnd,f.discount_vnd,
          coalesce(f.seller_vnd,0) AS seller_discount,coalesce(f.platform_vnd,0) AS platform_voucher,
          f.terms,coalesce(l.discount_vnd,0) AS loyalty
        FROM public.order_items i LEFT JOIN public.commercial_voucher_item_funding f ON f.order_item_id=i.id
        LEFT JOIN public.commercial_loyalty_item_discount l ON l.order_item_id=i.id
        WHERE i.order_id=:order AND i.shop_id=:shop AND i.seller_id=:seller ORDER BY i.id
    """),dict(order=parcel.order_id,shop=parcel.shop_id,seller=parcel.seller_id)).mappings().all()
    snap=db.execute(text('SELECT taxable_voucher,taxable_points FROM public.commercial_parcel_subsidy_commission WHERE parcel_id=:id'),dict(id=parcel.id)).mappings().one_or_none()
    # Funding terms are immutable checkout facts. A zero rounded voucher-share
    # item has no funding row of its own, but its original eligibility still
    # follows the same order-level snapshot, never today's voucher settings.
    policies=list(db.execute(text("""SELECT DISTINCT f.terms FROM public.commercial_voucher_item_funding f
        JOIN public.order_items i ON i.id=f.order_item_id WHERE i.order_id=:order"""),dict(order=parcel.order_id)).scalars())
    if len(policies)>1:raise ValueError('contradictory original voucher policies')
    policy=policies[0] if policies else None
    def original_terms(row):
        if not policy:return False,'RETAIN'
        products,variants=policy.get('product_ids',[]),policy.get('variant_ids',[])
        if not isinstance(products,list) or not isinstance(variants,list):raise ValueError('invalid original voucher scope')
        eligible=(policy.get('scope')=='PLATFORM' or policy.get('scope')=='SHOP' and policy.get('shop_id')==row['shop_id']) and (not products and not variants or row['product_id'] in products or row['variant_id'] in variants)
        taxed=eligible and policy.get('commission_basis')=='SELLER_GOODS_BEFORE_COMMISSION'
        return taxed,policy.get('refund_budget','RETAIN')
    from app.external_shipping_models import ExternalShipment
    shipment=db.get(ExternalShipment,parcel.id)
    pricing=(shipment.snapshot or {}).get('refund_pricing') if shipment else None
    original={}
    if pricing is not None:
        if not isinstance(pricing,dict) or type(pricing.get('version')) is not int or pricing['version']!=1 or type(pricing.get('commission_vnd')) is not int or pricing['commission_vnd']!=whole(parcel.commission_amount):raise ValueError('invalid frozen commission snapshot')
        if not isinstance(pricing.get('lines'),list):raise ValueError('invalid frozen checkout lines')
        try:original={row['item_id']:CheckoutLine(**row) for row in pricing['lines']}
        except (TypeError,KeyError):raise ValueError('malformed frozen checkout line') from None
        if len(original)!=len(pricing['lines']) or set(original)!={row['id'] for row in records}:raise ValueError('incomplete frozen item pricing')
    lines=[]
    for row in records:
        terms=row['terms'] or {};cash=whole(row['line_total']);seller=whole(row['seller_discount']);voucher=whole(row['platform_voucher']);points=whole(row['loyalty'])
        if row['gross_vnd'] is not None and (whole(row['gross_vnd'])!=cash+seller+voucher+points or whole(row['discount_vnd'])!=seller+voucher):
            raise ValueError('funding snapshot does not match original net cash')
        if original:
            line=original[row['id']]
            if (line.quantity,line.cash_vnd,line.seller_discount_vnd,line.platform_voucher_vnd,line.loyalty_vnd)!=(row['quantity'],cash,seller,voucher,points):raise ValueError('frozen pricing disagrees with checkout sources')
            taxed,budget=original_terms(row)
            if line.refund_budget!=budget:raise ValueError('frozen budget policy disagrees with original funding terms')
            if (line.taxable_voucher_vnd,line.taxable_loyalty_vnd)!=(voucher if taxed else 0,points if taxed else 0):raise ValueError('frozen taxable funding disagrees with original eligibility')
        else:
            taxed=bool(snap and terms.get('commission_basis')=='SELLER_GOODS_BEFORE_COMMISSION')
            line=CheckoutLine(row['id'],row['quantity'],cash,seller,voucher,points,voucher if taxed else 0,points if taxed else 0,terms.get('refund_budget','RETAIN'))
        lines.append(line)
    if sum(line.cash_vnd for line in lines)!=whole(parcel.subtotal):raise ValueError('parcel/item checkout cash mismatch')
    if (sum(line.taxable_voucher_vnd for line in lines)!=whole(snap['taxable_voucher'] if snap else 0) or sum(line.taxable_loyalty_vnd for line in lines)!=whole(snap['taxable_points'] if snap else 0)):
        raise ValueError('original per-item taxable funding is ambiguous; reconciliation required')
    commission=whole(parcel.commission_amount)
    if sum(line.cash_vnd+line.platform_voucher_vnd+line.loyalty_vnd for line in lines)-commission!=whole(parcel.seller_payout):
        raise ValueError('original Seller entitlement mismatch')
    return lines,commission
