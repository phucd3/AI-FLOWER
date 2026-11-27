from datetime import datetime, timezone
from decimal import Decimal

from app.api import routes
from app.models import DeliveryJob, OrderItem, Product
from test_cod_handoffs import cash
from test_full_demo_acceptance import demo_db


def test_catalog_storefront_and_ai_report_only_ratings_backed_by_reviews(cash, monkeypatch):
    monkeypatch.setattr(routes.settings, "ai_embedding_url", "")
    db = cash.db
    cash.order([(1, 90, 10, "ARRIVED_AT_CUSTOMER")])
    db.get(Product, 1).rating = Decimal("4.8")  # simulate a historical, unrated catalog row
    db.get(DeliveryJob, 1).picked_up_at = datetime.now(timezone.utc).replace(tzinfo=None)
    item = OrderItem(order_id=31, seller_id=1, shop_id=1, product_id=1, variant_id=1,
                     product_name="Fixture", quantity=1, unit_price=90, line_total=90)
    db.add(item)
    db.commit()
    photo = cash.photo("DELIVERY")
    assert photo.status_code == 201
    client = cash.client
    auth = cash.headers["customer"]
    actual = datetime.now(timezone.utc).isoformat()
    report = client.post("/api/v1/drivers/jobs/1/receipt/handoffs", headers=cash.headers["driver"],
                         json={"order_item_id": item.id, "quantity": 1, "photo_id": photo.json()["id"], "handoff_at": actual})
    assert report.status_code == 201
    confirmed = client.post(f"/api/v1/orders/31/receipt/handoffs/{report.json()['id']}/confirm",
                            headers=auth, json={"quantity": 1, "handoff_at": actual})
    assert confirmed.json()["status"] == "VERIFIED"
    for count in (0, 1):
        cards = [
            client.get("/api/v1/products").json()[0],
            client.get("/api/v1/products/1").json(),
            client.get("/api/v1/shops/1").json()["products"][0],
            client.post("/api/v1/ai/search", headers=auth, json={"message": "Tư vấn hoa"}).json()["products"][0],
        ]
        for card in cards:
            assert card["id"] == 1 and card["review_count"] == count
            if count:
                assert Decimal(card["rating"]) == 4
            else:
                assert card["rating"] is None
        if count == 0:
            response = client.post("/api/v1/products/1/reviews", headers=auth, json={"order_id": 31, "rating": 4})
            assert response.status_code == 201
