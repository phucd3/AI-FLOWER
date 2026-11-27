import pytest
from fastapi import HTTPException

from app.api import routes


class QueryCapture:
    def __init__(self):
        self.statement = None

    def scalar(self, statement):
        self.statement = statement
        return None


def test_public_product_detail_does_not_resolve_inactive_products():
    db = QueryCapture()

    with pytest.raises(HTTPException) as error:
        routes.product(412, db)

    assert error.value.status_code == 404
    compiled = db.statement.compile()
    assert "products.status" in str(compiled)
    assert 412 in compiled.params.values()
    assert "ACTIVE" in compiled.params.values()
