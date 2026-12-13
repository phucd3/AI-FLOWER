"""Exercise saved-address writes against the isolated loopback PostgreSQL HTTP fixture."""

import os
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from threading import Barrier, Event
from urllib.parse import urlsplit
from uuid import uuid4

import httpx2
import pytest
from sqlalchemy import delete, event, select

from app.auth import create_token
from app.database import SessionLocal, engine
from app.models import CustomerAddress, User


PATH = "/api/v1/customer/addresses"


@pytest.fixture
def actors():
    roles = {"owner": "CUSTOMER", "other": "CUSTOMER", "seller": "SELLER",
             "driver": "DRIVER", "admin": "ADMIN"}
    with SessionLocal.begin() as db:
        users = {
            key: User(
                full_name="Nguyễn An", email=f"address-test-{uuid4().hex}@example.org",
                password_hash="unused", role=role, status="ACTIVE",
            ) for key, role in roles.items()
        }
        db.add_all(users.values())
        db.flush()
        principals = {key: (user.id, create_token(user)) for key, user in users.items()}
    try:
        yield principals
    finally:
        with SessionLocal.begin() as db:
            db.execute(delete(User).where(User.id.in_([row[0] for row in principals.values()])))


def send(actor, method, path=PATH, payload=None):
    base = os.environ["TEST_API_URL"]
    target = urlsplit(base)
    assert target.scheme == "http" and target.hostname == "127.0.0.1"
    headers = {"Authorization": f"Bearer {actor[1]}"}
    with httpx2.Client(base_url=base, timeout=20, trust_env=False) as client:
        return client.request(method, path, json=payload, headers=headers)


def address(name, **changes):
    return {
        "recipient_name": "Nguyễn An", "recipient_phone": "0901234567",
        "address": name, "city": "Hà Nội", "district": "Hai Bà Trưng",
        "latitude": "21.04", "longitude": "105.86", "is_default": False,
        **changes,
    }


def persisted(*actors):
    with SessionLocal() as db:
        return [tuple(row) for row in db.execute(select(*CustomerAddress.__table__.columns).where(
            CustomerAddress.customer_id.in_([actor[0] for actor in actors]),
        ).order_by(CustomerAddress.id))]


def defaults(actor):
    with SessionLocal() as db:
        return list(db.scalars(select(CustomerAddress.id).where(
            CustomerAddress.customer_id == actor[0], CustomerAddress.is_default.is_(True),
        )))


def test_address_write_requires_both_coordinates_or_neither_and_preserves_owner_scope(actors):
    owner, other = actors["owner"], actors["other"]
    baseline = send(owner, "POST", payload=address("12 Phố Huế"))
    assert baseline.status_code == 201, baseline.text
    existing = baseline.json()
    target = f"{PATH}/{existing['id']}"
    original = persisted(owner, other)
    denied = [(other, 404), (actors["seller"], 403), (actors["driver"], 403), (actors["admin"], 403)]
    for actor, expected in denied:
        reply = send(actor, "PUT", target, address("12 Phố Huế", latitude=None, longitude=None))
        assert reply.status_code == expected, reply.text
        assert persisted(owner, other) == original
    for changes in ({"latitude": None}, {"longitude": None}):
        for method, path, name in (("POST", PATH, "14 Phố Huế"), ("PUT", target, "12 Phố Huế")):
            reply = send(owner, method, path, address(name, **changes))
            assert reply.status_code == 422, reply.text
            assert persisted(owner, other) == original
    missing_pin = send(owner, "POST", payload=address("16 Phố Huế", latitude=None, longitude=None))
    assert missing_pin.status_code == 201, missing_pin.text
    assert missing_pin.json()["latitude"] is None and missing_pin.json()["longitude"] is None
    # Historical incomplete pins remain readable and can be corrected by the owner.
    with SessionLocal.begin() as db:
        db.get(CustomerAddress, existing["id"]).longitude = None
    response = send(owner, "GET")
    assert response.status_code == 200
    assert next(row for row in response.json() if row["id"] == existing["id"])["longitude"] is None
    repaired = send(owner, "PUT", target, address("12 Phố Huế"))
    assert repaired.status_code == 200, repaired.text
    assert repaired.json()["longitude"] is not None


def test_concurrent_initial_defaults_serialize_per_customer(actors):
    owner, other = actors["owner"], actors["other"]
    first_at_clear = Event()
    release_first = Event()

    def pause_first_after_clearing_defaults(conn, cursor, statement, parameters, context, executemany):
        if (statement.lstrip().lower().startswith("update customer_addresses set")
                and isinstance(parameters, dict)
                and parameters.get("customer_id_1") == owner[0]
                and not first_at_clear.is_set()):
            first_at_clear.set()
            assert release_first.wait(timeout=16), "address TEST never released the first transaction"

    event.listen(engine, "after_cursor_execute", pause_first_after_clearing_defaults)
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            first = pool.submit(send, owner, "POST", PATH, address("21 Phố Huế", is_default=True))
            try:
                assert first_at_clear.wait(timeout=8), "missing default-clearing SQL"
                second = pool.submit(send, owner, "POST", PATH, address("23 Phố Huế", is_default=True))
                disjoint = pool.submit(send, other, "POST", PATH, address("25 Phố Huế", is_default=True))
                independent = disjoint.result(timeout=8)
                assert independent.status_code == 201, independent.text
                # Before the fix second can commit while first is paused after
                # clearing zero rows. After the fix it waits on the owner row.
                try:
                    second.result(timeout=2)
                except TimeoutError:
                    pass
            finally:
                release_first.set()
            replies = [first.result(timeout=10), second.result(timeout=10)]
        assert [r.status_code for r in replies] == [201, 201], [r.text for r in replies]
        assert len(persisted(owner)) == 2
        assert len(defaults(owner)) == 1
        assert defaults(other) == [independent.json()["id"]]
    finally:
        event.remove(engine, "after_cursor_execute", pause_first_after_clearing_defaults)


def test_default_promotion_and_updates_keep_only_one_default_for_the_owner(actors):
    owner, other = actors["owner"], actors["other"]
    first = address("31 Phố Huế", is_default=True)
    second = address("33 Phố Huế")
    a, b = (send(owner, "POST", payload=body) for body in (first, second))
    unrelated = send(other, "POST", payload=first)
    assert [r.status_code for r in (a, b, unrelated)] == [201, 201, 201]
    a, b = a.json()["id"], b.json()["id"]
    other_snapshot = persisted(other)
    promoted = send(owner, "POST", payload={**second, "is_default": True})
    assert promoted.status_code == 201 and promoted.json()["id"] == b
    assert len(persisted(owner)) == 2 and defaults(owner) == [b]

    def race(*requests):
        start = Barrier(2, timeout=8)

        def submit(method, path, body):
            start.wait()
            return send(owner, method, path, {**body, "is_default": True})

        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = [pool.submit(submit, *request) for request in requests]
            return [reply.result(timeout=20) for reply in replies]

    updates = race(("PUT", f"{PATH}/{a}", first), ("PUT", f"{PATH}/{b}", second))
    assert [r.status_code for r in updates] == [200, 200], [r.text for r in updates]
    assert len(persisted(owner)) == 2 and len(defaults(owner)) == 1
    mixed = race(("POST", PATH, address("35 Phố Huế")), ("PUT", f"{PATH}/{b}", second))
    assert [r.status_code for r in mixed] == [201, 200], [r.text for r in mixed]
    assert len(persisted(owner)) == 3 and len(defaults(owner)) == 1
    assert persisted(other) == other_snapshot
