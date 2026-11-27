import asyncio
from decimal import Decimal

import httpx2
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.auth import create_token
from app.database import Base, get_db
from app.main import app
from app.models import User, Wallet, WalletTransaction


@pytest.fixture
def accounts(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'accounts.db').as_posix()}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)

    with sessions.begin() as db:
        users = [
            User(full_name="Fixture A", email="fixture-a@example.com", role="CUSTOMER", status="ACTIVE", password_hash="fixture"),
            User(full_name="Fixture B", email="fixture-b@example.com", role="CUSTOMER", status="ACTIVE", password_hash="fixture"),
            User(full_name="Fixture Seller", email="fixture-seller@example.com", role="SELLER", status="ACTIVE", password_hash="fixture"),
        ]
        db.add_all(users)
        db.flush()
        for customer, balance, reference in zip(users[:2], (100000, 50000), ("fixture-a-credit", "fixture-b-credit")):
            wallet = Wallet(user_id=customer.id, balance=Decimal(balance))
            db.add(wallet)
            db.flush()
            db.add(WalletTransaction(wallet_id=wallet.id, amount=Decimal(balance), balance_after=Decimal(balance),
                                     tx_type="REFUND", reference_id=reference))
        tokens = [create_token(user) for user in users]
        ids = [user.id for user in users]

    def session():
        with sessions() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, session)
    yield sessions, tokens, ids
    engine.dispose()


def request(path, token=None, *, method="GET"):
    async def send():
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url="https://fixture.example") as client:
            return await client.request(method, "/api/v1/" + path, headers=headers)

    return asyncio.run(send())


def test_logout_revokes_account_token_version_and_does_not_affect_another_user(accounts):
    sessions, (token_a, token_b, _), (id_a, _, _) = accounts
    assert request("auth/logout", method="POST").status_code == 401
    response = request("auth/logout", token_a, method="POST")
    assert response.status_code == 204 and not response.content
    assert response.headers["cache-control"] == "no-store"
    for path in ("auth/me", "wallet/me", "wallet/transactions", "orders"):
        assert request(path, token_a).status_code == 401
    assert request("auth/logout", token_a, method="POST").status_code == 401
    assert request("auth/me", token_b).status_code == 200
    with sessions() as db:
        user = db.scalar(select(User).where(User.id == id_a))
        assert user.session_version and request("auth/me", create_token(user)).status_code == 200


def test_wallet_and_profile_resolve_identity_from_token_not_url(accounts):
    _, (token_a, token_b, seller), (id_a, id_b, _) = accounts
    a = request(f"wallet/me?user_id={id_b}", token_a)
    assert a.status_code == 200 and a.json()["user_id"] == id_a
    assert Decimal(a.json()["balance"]) == Decimal("100000")
    history = request(f"wallet/transactions?user_id={id_b}", token_a).json()
    assert [row["reference_id"] for row in history] == ["fixture-a-credit"]
    profile = request(f"auth/me?user_id={id_b}", token_a).json()
    assert profile["id"] == id_a and profile["email"] == "fixture-a@example.com"
    assert request("wallet/transactions", token_b).json()[0]["reference_id"] == "fixture-b-credit"
    assert request("wallet/me", seller).status_code == 403
    assert request("admin/wallets", token_a).status_code == 403
