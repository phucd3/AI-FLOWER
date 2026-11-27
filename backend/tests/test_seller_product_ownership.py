from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import routes


class SellerSession:
    def __init__(self, seller, product=None):
        self.responses = [seller, product]
        self.statements = []
        self.commits = 0

    def scalar(self, statement):
        self.statements.append(statement)
        return self.responses.pop(0)

    def commit(self):
        self.commits += 1


def test_seller_cannot_hide_another_sellers_product():
    db = SellerSession(SimpleNamespace(id=3), None)
    actor = SimpleNamespace(id=7, role="SELLER")

    with pytest.raises(HTTPException) as error:
        routes.delete_seller_product(412, actor, db)

    assert error.value.status_code == 404
    assert db.commits == 0
    statement = db.statements[1].compile()
    assert "shops.seller_id" in str(statement)
    assert 412 in statement.params.values()
    assert 3 in statement.params.values()


def test_seller_hide_is_a_soft_status_change():
    product = SimpleNamespace(id=412, status="ACTIVE")
    db = SellerSession(SimpleNamespace(id=3), product)
    actor = SimpleNamespace(id=7, role="SELLER")

    result = routes.delete_seller_product(412, actor, db)

    assert product.status == "INACTIVE"
    assert result["message"] == "Đã ẩn sản phẩm"
    assert db.commits == 1
