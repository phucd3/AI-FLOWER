from datetime import datetime, timezone

import pytest

from app.models import DeliveryJob, OrderItem, Review, ReviewImage
from test_cod_handoffs import cash
from test_full_demo_acceptance import demo_db


@pytest.fixture
def purchased(cash):
    cash.order([(1, 90, 10, "ARRIVED_AT_CUSTOMER")])
    cash.db.get(DeliveryJob, 1).picked_up_at = datetime.now(timezone.utc).replace(tzinfo=None)
    item = OrderItem(order_id=31, seller_id=1, shop_id=1, product_id=1, variant_id=1,
                     product_name="Fixture flowers", quantity=1, unit_price=90, line_total=90)
    cash.db.add(item)
    cash.db.commit()
    photo = cash.photo("DELIVERY")
    assert photo.status_code == 201
    moment = datetime.now(timezone.utc).isoformat()
    report = cash.client.post("/api/v1/drivers/jobs/1/receipt/handoffs", headers=cash.headers["driver"],
                              json=dict(order_item_id=item.id, quantity=1, handoff_at=moment, photo_id=photo.json()["id"]))
    assert report.status_code == 201
    confirmation = cash.client.post(f"/api/v1/orders/31/receipt/handoffs/{report.json()['id']}/confirm",
                                    headers=cash.headers["customer"], json=dict(quantity=1, handoff_at=moment))
    assert confirmation.json()["status"] == "VERIFIED"
    return cash


def test_review_photo_count_size_content_and_atomic_changes(purchased):
    cash = purchased
    client = cash.client
    create = "/api/v1/products/1/reviews/with-images"
    customer = cash.headers["customer"]
    fields = {"order_id": "31", "rating": "4", "comment": "Original"}
    photo = ("images", ("sample.png", cash.image, "image/png"))
    for files in [[photo] * 6, [photo, ("images", ("bad.png", b"invalid", "image/png"))],
                  [("images", ("large.png", b"0" * (5 * 1024 * 1024 + 1), "image/png"))]]:
        assert client.post(create, headers=customer, data=fields, files=files).status_code == 422
    assert cash.db.query(Review).count() == cash.db.query(ReviewImage).count() == 0
    created = client.post(create, headers=customer, data=fields, files=[photo] * 5)
    assert created.status_code == 201
    row = created.json()
    review_id, ids = row["id"], row["image_ids"]
    assert len(ids) == len(set(ids)) == 5
    first_url = f"/api/v1/reviews/{review_id}/images/{ids[0]}"
    response = client.get(first_url)
    assert response.content == cash.image and "no-store" in response.headers["cache-control"]
    edit_url = f"/api/v1/reviews/{review_id}/with-images"
    update = dict(original_ids=",".join(map(str, ids)), keep_ids=str(ids[1]), rating="5", comment="Replacement")
    replaced = client.patch(edit_url, headers=customer, data=update, files=[photo])
    assert replaced.status_code == 200
    assert replaced.json()["image_ids"] == [ids[1], max(ids) + 1]
    assert client.get(first_url).status_code == 404
    assert client.patch(edit_url, headers=customer, data={**update, "rating": "1"}, files=[photo]).status_code == 409
    uri = f"/api/v1/reviews/{review_id}/images/{ids[1]}"
    decision = f"/api/v1/admin/reviews/{review_id}/moderate"
    assert client.post(decision, headers=cash.headers["admin"], json={"action": "HIDE", "reason": "Inspect image"}).status_code == 200
    assert client.get(uri).status_code == 404
    assert client.get(uri + "/preview", headers=cash.headers["seller"]).status_code == 404
    assert client.get(uri + "/preview", headers=cash.headers["admin"]).content == cash.image
    assert client.post(decision, headers=cash.headers["admin"], json={"action": "RESTORE", "reason": "Checked image"}).status_code == 200
    assert client.get(uri).content == cash.image
    public = client.get("/api/v1/products/1/reviews").json()
    assert public[0]["image_ids"] == replaced.json()["image_ids"] and public[0]["rating"] == 5
