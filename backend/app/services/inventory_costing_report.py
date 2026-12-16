"""Shop cost reporting by settlement and movement timestamps (Vietnam business days)."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select, text

from app.models import FinancialCase, SellerOrder, SellerSettlement
from app.services import commercial_subsidies
from app.services.inventory_service import business_date

VN = timezone(timedelta(hours=7))
ZERO = Decimal(0)


def _bound(value):
    return datetime.combine(value, datetime.min.time(), VN).astimezone(timezone.utc).replace(tzinfo=None)


def _business_day(value):
    return (value + timedelta(hours=7)).date().isoformat()


def _series(start, end):
    return {(start + timedelta(days=offset)).isoformat(): {"revenue": ZERO, "cogs": ZERO, "known": True, "revenue_known":True}
            for offset in range((end - start).days)}


def _expenses(db, values, start, end):
    declarations = list(db.execute(text("""
        SELECT period_start,period_end,packing,seller_freight,operations FROM inventory_period_expenses
        WHERE shop_id=:shop AND period_start >= :day_start AND period_end <= :day_end ORDER BY period_start
    """), values).mappings())
    amounts = dict.fromkeys(("packing", "seller_freight", "operations"), ZERO)
    next_day = start
    for row in declarations:
        if row["period_start"] != next_day:
            return None
        next_day = row["period_end"]
        for field in amounts:
            value=row[field]
            if value is None or not value.is_finite() or value<ZERO:return None
            amounts[field] += value
    return amounts if next_day == end else None


def build(db, shop_id, start, end):
    values = {"shop": shop_id, "start": _bound(start), "end": _bound(end), "day_start": start, "day_end": end,
              "today": business_date()}
    days = _series(start, end)
    from app.services.external_claims import return_cost_basis_ready
    basis_ready=return_cost_basis_ready(db)
    # The table is optional on older readers. Never manufacture a missing proof.
    prior_return_join=("""LEFT JOIN LATERAL (
      SELECT coalesce(sum(m.quantity),0) AS quantity FROM public.inventory_movements m
      JOIN public.external_return_cost_basis c ON c.movement_id=m.id
      WHERE c.parcel_id=p.id AND c.observed_settlement_id IS NULL
        AND m.order_item_id=i.id AND m.batch_id=x.batch_id AND m.action IN ('RETURN','RETURN_WASTE')
    ) prior_return ON true""" if basis_ready else "LEFT JOIN LATERAL(SELECT 0 AS quantity) prior_return ON true")
    basis_join=("LEFT JOIN public.external_return_cost_basis cb ON cb.movement_id=m.id" if basis_ready else
      "LEFT JOIN LATERAL(SELECT NULL::integer AS movement_id,NULL::integer AS observed_settlement_id,NULL::timestamp AS recorded_at) cb ON true")
    sales = list(db.execute(select(SellerSettlement, SellerOrder).join(SellerOrder).where(
        SellerOrder.shop_id == shop_id, SellerSettlement.created_at >= values["start"],
        SellerSettlement.created_at < values["end"])))
    entries = db.execute(text(f"""
        SELECT i.id AS item_id,i.product_name,i.quantity,i.variant_id,i.line_total,v.sku,
               s.created_at,s.goods,s.commission,x.quantity AS issued,x.unit_cost,
               CASE WHEN p.fulfillment_method='EXTERNAL' THEN prior_return.quantity ELSE 0 END AS excluded_units,
               l.supplier_id,u.name AS supplier
        FROM seller_settlements s JOIN seller_orders p ON p.id=s.seller_order_id
        JOIN order_items i ON i.order_id=p.order_id AND i.shop_id=p.shop_id
        JOIN product_variants v ON v.id=i.variant_id
        LEFT JOIN inventory_issues x ON x.order_item_id=i.id
        {prior_return_join}
        LEFT JOIN inventory_lot_details l ON l.batch_id=x.batch_id
        LEFT JOIN inventory_suppliers u ON u.id=l.supplier_id
        WHERE p.shop_id=:shop AND s.created_at>=:start AND s.created_at<:end
        ORDER BY i.id,x.batch_id
    """), values).mappings()
    sku, supplier = {}, {}
    measured = total = excluded_units = 0
    day_unknown = set()
    lines = {}
    cogs = revenue = seller_refund = carrier_income = carrier_refund = carrier_cost = ZERO
    carrier_income_known = carrier_cost_known = True
    revenue_unknown = False
    funding = commercial_subsidies.for_parcels(db, [parcel.id for _, parcel in sales])
    for settlement, parcel in sales:
        base = settlement.goods - settlement.commission + funding.get(parcel.id, commercial_subsidies.Funding()).platform
        if parcel.fulfillment_method=='EXTERNAL':
            fee,cost=Decimal(settlement.shipping_charge),Decimal(settlement.shipping_cost)
            if not fee.is_finite() or fee<0 or fee!=fee.to_integral_value():
                carrier_income_known=False;revenue_unknown=True;day_unknown.add(_business_day(settlement.created_at));days[_business_day(settlement.created_at)]['revenue_known']=False
            else:base+=fee;carrier_income+=fee
            if not cost.is_finite() or cost<0 or cost!=cost.to_integral_value():carrier_cost_known=False
            else:carrier_cost+=cost
        revenue += base
        days[_business_day(settlement.created_at)]["revenue"] += base
    for row in entries:
        item_id = row["item_id"]
        day = _business_day(row["created_at"])
        sku_row = sku.setdefault(row["variant_id"], {
            "variant_id": row["variant_id"], "sku": row["sku"], "product": row["product_name"],
            "sold_units": 0, "costed_units": 0, "returned_units": 0, "waste_units": 0,
            "cogs": ZERO, "gross_sales": ZERO, "known": True, "waste_cost": ZERO, "waste_known": True,
        })
        line = lines.setdefault(item_id, {"counted": False, "costed": 0, "quantity": row["quantity"],
                                          "sku": sku_row, "day": day})
        if not line["counted"]:
            line["counted"] = True
            total += row["quantity"]
            sku_row["sold_units"] += row["quantity"]
            sku_row["gross_sales"] += row["line_total"]
        if row["unit_cost"] is None:
            continue
        count = row["issued"]
        excluded=row["excluded_units"] or 0
        if excluded>count:day_unknown.add(day);sku_row["known"]=False;continue
        excluded_units+=excluded
        cost = (count-excluded) * row["unit_cost"]
        measured += count
        line["costed"] += count
        cogs += cost
        days[day]["cogs"] += cost
        sku_row["cogs"] += cost
        sku_row["costed_units"] += count
        source = supplier.setdefault(row["supplier_id"], {"name": row["supplier"], "units": 0, "cogs": ZERO, "known": True})
        source["units"] += count
        source["cogs"] += cost
    for line in lines.values():
        if line["costed"] != line["quantity"]:
            line["sku"]["known"] = False
            day_unknown.add(line["day"])
    for settlement, parcel in sales:
        if not any(item.shop_id == parcel.shop_id for item in parcel.order.items):
            day_unknown.add(_business_day(settlement.created_at))

    refunds = db.execute(select(FinancialCase, SellerSettlement, SellerOrder).join(SellerOrder, SellerOrder.id == FinancialCase.parcel_id)
        .join(SellerSettlement, SellerSettlement.seller_order_id == SellerOrder.id)
        .where(SellerOrder.shop_id == shop_id, FinancialCase.kind == "REFUND", FinancialCase.status == "APPLIED",
               FinancialCase.reviewed_at < values["end"], SellerSettlement.created_at < values["end"],
               (FinancialCase.reviewed_at >= values["start"]) | (SellerSettlement.created_at >= values["start"])))
    for case, settlement, parcel in refunds:
        day = _business_day(max(case.reviewed_at, settlement.created_at))
        if case.details.get("seller_share") is None:
            revenue_unknown = True
            days[day]["revenue_known"]=False
            day_unknown.add(day)
            continue
        amount = Decimal(case.details["seller_share"]) + commercial_subsidies.recovered(case) - commercial_subsidies.commission_relief(case)
        if parcel.fulfillment_method=='EXTERNAL':
            raw=case.details.get('seller_freight_share')
            try:freight=Decimal(raw) if raw is not None else None
            except (ValueError,TypeError,ArithmeticError):freight=None
            if freight is None or not freight.is_finite() or freight<0 or freight!=freight.to_integral_value():
                revenue_unknown=True;carrier_income_known=False;day_unknown.add(day);days[day]["revenue_known"]=False;continue
            amount+=freight;carrier_refund+=freight
        seller_refund += amount
        days[day]["revenue"] -= amount
    revenue -= seller_refund
    legacy_days = db.execute(text("""
        SELECT DISTINCT GREATEST(t.created_at,s.created_at)
        FROM seller_orders p JOIN seller_settlements s ON s.seller_order_id=p.id
        JOIN orders o ON o.id=p.order_id JOIN wallets w ON w.user_id=o.customer_id
        JOIN wallet_transactions t ON t.wallet_id=w.id AND t.tx_type='REFUND' AND t.status='COMPLETED'
        LEFT JOIN deliveries d ON d.seller_order_id=p.id LEFT JOIN delivery_jobs j ON j.delivery_id=d.id
        WHERE p.shop_id=:shop
          AND t.reference_id IN (CAST(o.id AS text),'order:'||o.id||chr(58)||'seller-cancel:'||p.id,'order:'||o.id||chr(58)||'delivery:'||j.id)
          AND GREATEST(t.created_at,s.created_at)>=:start AND GREATEST(t.created_at,s.created_at)<:end
    """), values).scalars()
    for day in legacy_days:
        revenue_unknown = True
        days[_business_day(day)]["revenue_known"]=False
        day_unknown.add(_business_day(day))

    waste = ZERO
    unknown_waste = 0
    returns_value = ZERO
    movements = db.execute(text(f"""
        SELECT m.action,m.quantity,m.created_at,i.product_name,v.id AS variant_id,v.sku,
               x.unit_cost AS issued_cost,l.unit_cost AS lot_cost,l.supplier_id,u.name AS supplier,
               CASE WHEN s.created_at<:end THEN s.created_at END AS sold_at,x.order_item_id AS issue_id,
               sale.fulfillment_method,cb.movement_id AS cost_basis_id,cb.observed_settlement_id,cb.recorded_at AS cost_recorded_at
        FROM inventory_movements m JOIN inventory_batches b ON b.id=m.batch_id
        JOIN product_variants v ON v.id=b.variant_id JOIN products p ON p.id=v.product_id
        LEFT JOIN order_items i ON i.id=m.order_item_id
        LEFT JOIN inventory_issues x ON x.order_item_id=m.order_item_id AND x.batch_id=m.batch_id
        LEFT JOIN inventory_lot_details l ON l.batch_id=b.id LEFT JOIN inventory_suppliers u ON u.id=l.supplier_id
        LEFT JOIN seller_orders sale ON sale.id=x.parcel_id
        LEFT JOIN seller_settlements s ON s.seller_order_id=x.parcel_id
        {basis_join}
        WHERE p.shop_id=:shop AND m.action IN ('WASTE','COUNT_OUT','RETURN','RETURN_WASTE')
          AND coalesce(cb.recorded_at,m.created_at)>=:start AND coalesce(cb.recorded_at,m.created_at)<:end
    """), values).mappings()
    for row in movements:
        carrier=row['fulfillment_method']=='EXTERNAL'
        day = _business_day(row['cost_recorded_at'] if carrier and row['cost_basis_id'] is not None else row['created_at'])
        action = row["action"]
        count = row["quantity"]
        returned = action.startswith("RETURN")
        value = row["issued_cost"] if returned else row["lot_cost"]
        sku_row = sku.setdefault(row["variant_id"], {
            "variant_id": row["variant_id"], "sku": row["sku"], "product": row["product_name"],
            "sold_units": 0, "returned_units": 0, "costed_units": 0, "waste_units": 0,
            "cogs": ZERO, "gross_sales": ZERO, "known": True, "waste_cost": ZERO, "waste_known": True,
        })
        if returned:
            sku_row["returned_units"] += count
        if carrier and returned and row['cost_basis_id'] is None:
            day_unknown.add(day);sku_row['known']=False
            if action=='RETURN_WASTE':sku_row['waste_units']+=count;sku_row['waste_known']=False
            continue
        sold_before_return=row['observed_settlement_id'] is not None if carrier else bool(row['sold_at'])
        if action == "RETURN_WASTE" and sold_before_return:
            # Physical waste is still counted; its cost already belongs to COGS.
            sku_row['waste_units']+=count
        if action == "RETURN" and sold_before_return:
            if value is None:
                day_unknown.add(day)
                sku_row["known"] = False
            else:
                adjustment = value * count
                returns_value += adjustment
                cogs -= adjustment
                days[day]["cogs"] -= adjustment
                sku_row["cogs"] -= adjustment
                source = supplier.setdefault(row["supplier_id"], {"name": row["supplier"], "units": 0, "cogs": ZERO, "known": True})
                source["cogs"] -= adjustment
        elif (action in {"WASTE", "COUNT_OUT"} or (action == "RETURN_WASTE" and not sold_before_return)):
            sku_row["waste_units"] += count
            if value is None:
                unknown_waste += 1
                sku_row["waste_known"] = False
            else:
                waste += value * count
                sku_row["waste_cost"] += value * count

    # Non-BATCH physical facts are known even while original acquisition cost is
    # absent. Project quantities without manufacturing a batch, supplier or COGS.
    if db.scalar(text("SELECT to_regclass('public.external_nonbatch_returns') IS NOT NULL")):
        physical=db.execute(text("""SELECT r.quantity,r.condition,r.created_at,i.product_name,i.variant_id,v.sku
          FROM public.external_nonbatch_returns r JOIN public.external_claim_events e ON e.id=r.inspection_event_id AND e.action='VERIFY_RETURN'
          JOIN public.order_items i ON i.id=r.order_item_id JOIN public.product_variants v ON v.id=i.variant_id
          JOIN public.seller_orders p ON p.id=e.parcel_id AND p.order_id=i.order_id AND p.shop_id=i.shop_id
          WHERE p.shop_id=:shop AND r.created_at>=:start AND r.created_at<:end"""),values).mappings()
        for row in physical:
            sku_row=sku.setdefault(row['variant_id'],dict(variant_id=row['variant_id'],sku=row['sku'],product=row['product_name'],
              sold_units=0,returned_units=0,costed_units=0,waste_units=0,cogs=ZERO,gross_sales=ZERO,known=False,waste_cost=ZERO,waste_known=True))
            sku_row['returned_units']+=row['quantity'];sku_row['known']=False
            day_unknown.add(_business_day(row['created_at']))
            if row['condition']!='GOOD':
                sku_row['waste_units']+=row['quantity'];sku_row['waste_known']=False;unknown_waste+=1

    stock = db.execute(text("""
        SELECT COALESCE(SUM(b.available_quantity),0),
           COALESCE(SUM(b.available_quantity) FILTER (WHERE d.unit_cost IS NOT NULL),0),
           COALESCE(SUM(b.available_quantity*d.unit_cost),0)
        FROM inventory_batches b JOIN product_variants v ON v.id=b.variant_id JOIN products p ON p.id=v.product_id
        LEFT JOIN inventory_lot_details d ON d.batch_id=b.id
        WHERE p.shop_id=:shop AND b.expires_at>=:today AND b.status='ACTIVE'
          AND (b.sale_date IS NULL AND v.availability_type!='SAME_DAY' OR b.sale_date=:today)
    """), values).one()
    held_sale_stock = db.execute(text("""
        SELECT
          COALESCE(SUM(b.available_quantity) FILTER (WHERE b.status='SALE_CLOSED' OR b.sale_date<:today),0),
          COALESCE(SUM(b.available_quantity) FILTER (WHERE (b.status='SALE_CLOSED' OR b.sale_date<:today) AND d.unit_cost IS NOT NULL),0),
          COALESCE(SUM(b.available_quantity*d.unit_cost) FILTER (WHERE b.status='SALE_CLOSED' OR b.sale_date<:today),0),
          COALESCE(SUM(b.available_quantity) FILTER (WHERE b.status='ACTIVE' AND b.sale_date>:today),0),
          COALESCE(SUM(b.available_quantity) FILTER (WHERE b.status='ACTIVE' AND b.sale_date>:today AND d.unit_cost IS NOT NULL),0),
          COALESCE(SUM(b.available_quantity*d.unit_cost) FILTER (WHERE b.status='ACTIVE' AND b.sale_date>:today),0)
        FROM inventory_batches b JOIN product_variants v ON v.id=b.variant_id JOIN products p ON p.id=v.product_id
        LEFT JOIN inventory_lot_details d ON d.batch_id=b.id
        WHERE p.shop_id=:shop AND b.expires_at>=:today AND b.status IN ('ACTIVE','DEPLETED','SALE_CLOSED')
    """),values).one()
    uncosted_stock = db.scalar(text("""
        SELECT COALESCE(SUM(v.stock_quantity),0) FROM product_variants v JOIN products p ON p.id=v.product_id
        WHERE p.shop_id=:shop AND v.availability_type='IN_STOCK'
        AND NOT EXISTS (SELECT 1 FROM inventory_batches b WHERE b.variant_id=v.id)
    """), values)
    legacy_waste = db.scalar(text("""
        SELECT EXISTS(
            SELECT 1 FROM inventory_batches b JOIN product_variants v ON v.id=b.variant_id JOIN products p ON p.id=v.product_id
            WHERE p.shop_id=:shop AND b.wasted_quantity > COALESCE((
                SELECT sum(quantity) FROM inventory_movements m WHERE m.batch_id=b.id AND m.action IN ('WASTE','RETURN_WASTE')),0))
    """), values)
    # A recorded allocation is charged once on approval, even if Driver payment is reported in a later period.
    fee_cost = db.scalar(text("""
        SELECT COALESCE(SUM(CAST(r.details->'inputs'->>'seller_fee' AS numeric)),0)
        FROM cod_failed_advance_events v JOIN cod_failed_advance_events r ON r.id=CAST(v.details->>'request_id' AS integer)
        JOIN delivery_jobs j ON j.id=v.job_id JOIN deliveries d ON d.id=j.delivery_id
        JOIN seller_orders p ON p.id=d.seller_order_id
        WHERE p.shop_id=:shop AND v.action='APPROVE' AND v.created_at>=:start AND v.created_at<:end
    """), values)
    # No historical backfill: a missing observation is not a recorded NULL.
    # Both the movement period and a later settlement period remain unknown.
    timing = db.execute(text(f"""
        SELECT m.created_at AS returned_at,s.created_at AS settled_at,x.order_item_id,i.variant_id,l.supplier_id,u.name AS supplier
        FROM inventory_movements m JOIN inventory_issues x ON x.order_item_id=m.order_item_id AND x.batch_id=m.batch_id
        JOIN seller_orders p ON p.id=x.parcel_id
        JOIN order_items i ON i.id=x.order_item_id
        LEFT JOIN inventory_lot_details l ON l.batch_id=x.batch_id
        LEFT JOIN inventory_suppliers u ON u.id=l.supplier_id
        LEFT JOIN seller_settlements s ON s.seller_order_id=p.id
        {basis_join}
        WHERE p.shop_id=:shop AND p.fulfillment_method='EXTERNAL' AND m.action IN ('RETURN','RETURN_WASTE')
          AND cb.movement_id IS NULL
          AND (m.created_at>=:start AND m.created_at<:end OR s.created_at>=:start AND s.created_at<:end)
    """),values).mappings().all()
    for row in timing:
        if row['variant_id'] in sku:sku[row['variant_id']]['known']=False
        source=supplier.setdefault(row['supplier_id'],dict(name=row['supplier'],units=0,cogs=ZERO,known=False));source['known']=False
        for stamp in (row['returned_at'],row['settled_at']):
            if stamp is not None and _business_day(stamp) in days:day_unknown.add(_business_day(stamp))
    expenses = _expenses(db, values, start, end)
    verified_freight_floor=fee_cost+carrier_cost if carrier_cost_known else None
    freight_covered=expenses['seller_freight']>=verified_freight_floor if expenses is not None and verified_freight_floor is not None else None
    known = not day_unknown and not revenue_unknown
    gross = revenue - cogs if known else None
    profit = gross - waste - sum(expenses.values(), ZERO) if (
        gross is not None and expenses is not None and freight_covered is True
        and not unknown_waste and not legacy_waste
    ) else None
    margin = profit * 100 / revenue if profit is not None and revenue > 0 else None
    forecast = db.execute(text("""
        SELECT SUM(i.quantity),
               COALESCE(SUM(i.quantity) FILTER (WHERE lots.priced_units=i.quantity),0),
               SUM(lots.cost)
        FROM seller_orders p JOIN orders o ON o.id=p.order_id
        LEFT JOIN seller_settlements s ON s.seller_order_id=p.id
        JOIN order_items i ON i.order_id=p.order_id AND i.shop_id=p.shop_id
        LEFT JOIN LATERAL (
            SELECT SUM(CAST(lot->>'quantity' AS integer)) AS priced_units,
                   SUM(d.unit_cost*CAST(lot->>'quantity' AS integer)) AS cost
            FROM json_array_elements(CASE WHEN i.inventory_reservation->>'source'='BATCH'
                          AND i.inventory_reservation->>'released' IS DISTINCT FROM 'true'
                     THEN i.inventory_reservation->'lots' ELSE '[]'::json END) lot
            JOIN inventory_lot_details d ON d.batch_id=CAST(lot->>'batch_id' AS integer)
        ) lots ON true
        WHERE p.shop_id=:shop AND o.created_at>=:start AND o.created_at<:end AND s.seller_order_id IS NULL
          AND p.status IN ('CONFIRMED','PREPARING','READY','READY_FOR_PICKUP','DELIVERING','DELIVERED')
    """), values).one()
    pending_revenue = db.scalar(text("""
        SELECT SUM(p.seller_payout) FROM seller_orders p JOIN orders o ON o.id=p.order_id
        WHERE p.shop_id=:shop AND o.created_at>=:start AND o.created_at<:end
          AND p.status IN ('CONFIRMED','PREPARING','READY','READY_FOR_PICKUP','DELIVERING','DELIVERED')
          AND NOT EXISTS (SELECT 1 FROM seller_settlements s WHERE s.seller_order_id=p.id)
    """), values)
    forecast_gross = pending_revenue - forecast[2] if forecast[0] and forecast[0] == forecast[1] and pending_revenue is not None else None
    for key in day_unknown:
        days[key]["known"] = False
    for collection in (sku,supplier):
        for row in collection.values():
            row['known_cogs_vnd']=row['cogs']
            if row.get('known') is False:row['cogs']=None
    return {
        "inventory_as_of_date": values["today"].isoformat(),
        "units_costed": measured, "units_observed": total, "units_returned_before_settlement":excluded_units, "known_cogs_vnd": cogs,
        "cogs_vnd": cogs if known else None, "returned_cogs_adjustment_vnd": returns_value,
        "available_units": int(stock[0] + uncosted_stock), "costed_available_units": int(stock[1]),
        "known_available_value_vnd": stock[2],
        "inventory_value_vnd": stock[2] if stock[0] + uncosted_stock == stock[1] else None,
        "closed_sale_units":int(held_sale_stock[0]), "closed_sale_costed_units":int(held_sale_stock[1]),
        "closed_sale_value_vnd":held_sale_stock[2] if held_sale_stock[0]==held_sale_stock[1] else None,
        "upcoming_sale_units":int(held_sale_stock[3]), "upcoming_sale_costed_units":int(held_sale_stock[4]),
        "upcoming_sale_value_vnd":held_sale_stock[5] if held_sale_stock[3]==held_sale_stock[4] else None,
        "recorded_waste_cost_vnd": waste, "unpriced_waste_events": unknown_waste, "has_untracked_waste": legacy_waste,
        "gross_profit_vnd": gross, "seller_net_revenue_vnd": revenue if not revenue_unknown else None,
        "forecast_gross_vnd": forecast_gross, "forecast_revenue_vnd": pending_revenue,
        "operating_profit_vnd": profit, "margin_pct": margin.quantize(Decimal(".01")) if margin is not None else None,
        "seller_failed_freight_vnd": fee_cost, "seller_refund_vnd": seller_refund,
        "carrier_freight_income_vnd":carrier_income-carrier_refund if carrier_income_known else None,
        "carrier_freight_refund_vnd":carrier_refund if carrier_income_known else None,
        "carrier_invoice_cost_vnd":carrier_cost if carrier_cost_known else None,
        "verified_seller_freight_floor_vnd":verified_freight_floor,
        "declared_freight_covers_verified":freight_covered,
        "return_timing_review_required":bool(timing),
        "declared_expenses": expenses, "skus": list(sku.values()), "suppliers": list(supplier.values()),
        "days": [{"date": day, "revenue": row["revenue"] if row["revenue_known"] else None, "gross": row["revenue"] - row["cogs"] if row["known"] else None}
                 for day, row in days.items()],
    }
