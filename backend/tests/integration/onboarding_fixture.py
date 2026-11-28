"""Disposable Academic PostgreSQL checks. Fixture mail never leaves the container."""
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from http.client import HTTPConnection
from itertools import count
import json
import os
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from sqlalchemy import func, select, text

from app.api import onboarding
from app.config import settings
from app.database import SessionLocal
from app.models import DriverProfile, EmailOtp, Seller, Shop, User
from app.onboarding_models import OnboardingDecision, PendingRegistration
from app.services.email_service import EmailDeliveryError


ORIGIN = 'https://www.academic.test'
MAIL = Path('/tmp/onboarding-fixture-mail')
TERMS = onboarding.TERMS_VERSION
BASE = '/api/v1'
PWD = 'publicFixture-123'
OTHER = 'secondFixture-456'
CLIENT_ADDRESSES = count(28)


def install():
    MAIL.mkdir(exist_ok=True)
    original = onboarding.send_otp_email

    def send(email, code, purpose):
        assert purpose == onboarding.PURPOSE
        if email == 'outage@example.com' and not (MAIL / 'recovered').exists():
            raise EmailDeliveryError('isolated fixture outage')
        (MAIL / email).write_text(code, encoding='ascii')

    onboarding.send_otp_email = send
    assert original is not send


class Client:
    def __init__(self):
        self.cookies = {}
        self.ip = f'198.51.100.{next(CLIENT_ADDRESSES)}'

    def request(self, method, path, data=None, *, origin=ORIGIN, want=None):
        fixed_headers = {'Host': 'www.academic.test', 'X-Forwarded-Proto': 'https',
                         'X-Academic-Proxy-Key': settings.academic_proxy_secret.get_secret_value(),
                         'X-Academic-Client-IP': self.ip, 'Content-Type': 'application/json'}
        if origin is not None:
            fixed_headers['Origin'] = origin
        if self.cookies:
            fixed_headers['Cookie'] = '; '.join(f'{k}={v}' for k, v in self.cookies.items())
        connection = HTTPConnection('127.0.0.1', 8000, timeout=10)
        try:
            connection.request(method, BASE + path, json.dumps(data) if data is not None else None, fixed_headers)
            response = connection.getresponse()
            body = response.read()
            for name, value in response.getheaders():
                if name.lower() == 'set-cookie':
                    key, content = value.split(';', 1)[0].split('=', 1)
                    self.cookies[key] = content
            if want is not None:
                assert response.status == want, (method, path.split('?')[0], response.status, body[:200])
            return response.status, json.loads(body) if body else {}, response.getheader('Location')
        finally:
            connection.close()

    def post(self, path, data, status, **kwargs):
        return self.request('POST', path, data, want=status, **kwargs)[1]

    def get(self, path, status):
        return self.request('GET', path, want=status)[1]


def registration(email, role='CUSTOMER', password=PWD, **overrides):
    profiles = {'SELLER': {'phone': '0901000001', 'business_name': 'Synthetic Shop', 'shop_address': 'Fixture only'},
                'DRIVER': {'phone': '0901000002', 'vehicle_type': 'MOTORBIKE',
                           'vehicle_number': 'FIXTURE', 'service_area': 'Fixture only'}}
    return ({'full_name': 'Synthetic User', 'email': email, 'role': role, 'password': password,
             'confirm_password': password, 'accept_terms': True, 'terms_version': TERMS}
            | profiles.get(role, {}) | overrides)


def verify(client, email, status=200, code=None, password=PWD):
    if code is None:
        code = (MAIL / email.lower()).read_text(encoding='ascii')
    return client.post('/auth/verify-email', {'email': email, 'password': password, 'code': code}, status)


def otp_age(email, *, expire=False):
    with SessionLocal.begin() as db:
        otp = onboarding.latest_otp(db, email)
        otp.created_at -= timedelta(minutes=6)
        if expire:
            otp.expires_at = onboarding.now() - timedelta(seconds=1)


def sign_in(client, email, password=PWD):
    client.post('/auth/login', {'username': email, 'password': password}, 204)
    return client.get('/auth/me', 200)


def oauth(client, email, subject, action='register', claimed_role='ADMIN', test=None):
    payload = {'action': action, 'role': claimed_role}
    if action == 'register':
        payload['terms_version'] = TERMS
    if action == 'link':
        payload['password'] = PWD
    started = client.post('/auth/social/google/start', payload, 200)
    query = parse_qs(urlsplit(started['authorization_url']).query)
    fixture = json.dumps({'challenge': query['code_challenge'][0], 'nonce': query['nonce'][0],
                          'email': email, 'subject': subject, 'test': test}).encode()
    code = base64.urlsafe_b64encode(fixture).decode().rstrip('=')
    path = '/auth/social/google/callback?' + urlencode({'code': code, 'state': query['state'][0], 'role': claimed_role})
    return client.request('GET', path, want=303)[2]


def main():
    assert settings.public_registration_enabled and settings.social_google_public_signup_enabled
    with SessionLocal() as db:
        assert db.execute(text('SELECT current_database(), current_user')).one() == (
            'ai_flower_academic_demo', 'flower_academic_api')
        assert settings.database_url.split('@')[1].startswith('db.railway.internal/')
        assert not db.scalar(select(func.count()).select_from(PendingRegistration))

    client = Client()
    client.post('/auth/register', registration('admin@gmail.com', 'ADMIN'), 422)
    client.post('/auth/register', registration('role@gmail.com', 'INVALID'), 422)
    client.post('/auth/register', registration('bad@gmail.com', password='1111111111!!'), 422)
    client.post('/auth/register', registration('origin@gmail.com'), 403, origin='https://wrong.example.com')
    gmail = 'new@gmail.com'
    client.post('/auth/register', registration('NEW@gmail.com'), 202)
    with SessionLocal() as db:
        assert not db.scalar(select(User.id).where(User.email == gmail))
    old = (MAIL / gmail).read_text(encoding='ascii')
    client.post('/auth/resend-verification', {'email': gmail, 'password': PWD}, 429)
    otp_age(gmail, expire=True)
    verify(client, gmail, 400, old)
    client.post('/auth/resend-verification', {'email': gmail, 'password': OTHER}, 200)
    assert (MAIL / gmail).read_text(encoding='ascii') == old
    client.post('/auth/resend-verification', {'email': gmail, 'password': PWD}, 200)
    new = (MAIL / gmail).read_text(encoding='ascii')
    assert old != new
    verify(client, gmail, 400, old)
    verify(client, gmail, 400, new, OTHER)
    verify(client, gmail, code=new)
    verify(client, gmail, 400, new)
    assert sign_in(client, 'NEW@gmail.com')['role'] == 'CUSTOMER'
    client.post('/auth/register', registration('NEW@gmail.com'), 409)

    outage = 'outage@example.com'
    client.post('/auth/register', registration(outage), 503)
    with SessionLocal() as db:
        assert not db.get(PendingRegistration, outage)
    (MAIL / 'recovered').touch()
    client.post('/auth/register', registration(outage), 202)
    assert not verify(client, outage)['approval_required']
    print('PASS Gmail, external-domain registration, origin, invalid roles, duplicate, OTP expiry, rotation, replay and provider recovery', flush=True)

    roles = ['seller', 'driver']
    for role in roles:
        email = f'public-{role}@example.com'
        client.post('/auth/register', registration(email, role.upper()), 202)
        assert verify(client, email)['approval_required']
    seller, driver, admin = Client(), Client(), Client()
    seller_id = sign_in(seller, 'public-seller@example.com')['id']
    driver_id = sign_in(driver, 'public-driver@example.com')['id']
    for account, role, endpoint in ((seller, 'SELLER', '/seller/products'), (driver, 'DRIVER', '/drivers/jobs')):
        account.get(endpoint, 403)
        assert account.get('/auth/onboarding', 200)['role'] == role
        account.get('/admin/onboarding', 403)
    with SessionLocal() as db:
        assert db.scalar(select(DriverProfile.status).where(DriverProfile.user_id == driver_id)) == 'SUSPENDED'
        assert db.scalar(select(Shop.id).join(Seller).where(Seller.user_id == seller_id)) is None
    sign_in(admin, 'academic-admin@example.com', os.environ['ONBOARDING_FIXTURE_ADMIN'])
    listed = admin.get('/admin/onboarding', 200)
    assert {item['id'] for item in listed} == {seller_id, driver_id}
    seller_path = f'/admin/onboarding/{seller_id}/decision'
    driver_path = f'/admin/onboarding/{driver_id}/decision'
    admin.post(seller_path, {'status': 'REJECTED', 'expected_status': 'PENDING'}, 422)
    admin.post(seller_path, {'status': 'NEEDS_INFORMATION', 'expected_status': 'PENDING', 'reason': 'Thông tin thử nghiệm'}, 200)
    admin.post(seller_path, {'status': 'APPROVED', 'expected_status': 'PENDING'}, 409)
    admin.post(seller_path, {'status': 'REJECTED', 'expected_status': 'NEEDS_INFORMATION', 'reason': 'Từ chối thử nghiệm'}, 200)
    assert seller.get('/auth/onboarding', 200)['reason'] == 'Từ chối thử nghiệm'
    seller.get('/seller/products', 403)
    admin.post(driver_path, {'status': 'APPROVED', 'expected_status': 'PENDING'}, 200)
    driver.get('/drivers/jobs', 200)
    admin.post(driver_path, {'status': 'LOCKED', 'expected_status': 'APPROVED', 'reason': 'Khóa thử nghiệm'}, 200)
    driver.get('/drivers/jobs', 401)
    driver.post('/auth/login', {'username': 'public-driver@example.com', 'password': PWD}, 403)
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(OnboardingDecision)) == 4
        assert db.scalar(select(DriverProfile.status).where(DriverProfile.user_id == driver_id)) == 'SUSPENDED'
    print('PASS Seller and Driver pending API restrictions, Admin review, reasons, stale decision, audit and lock', flush=True)

    exhausted = 'exhausted@example.com'
    client = Client()
    client.post('/auth/register', registration(exhausted), 202)
    real = (MAIL / exhausted).read_text(encoding='ascii')
    for _ in range(5):
        verify(client, exhausted, 400, '000000' if real != '000000' else '111111')
    verify(client, exhausted, 429, real)

    raced = 'raced@example.com'
    with ThreadPoolExecutor(2) as workers:
        def begin(_):
            return Client().request('POST', '/auth/register', registration(raced))[0]
        assert sorted(workers.map(begin, range(2))) == [202, 429]
        def check(_):
            code = (MAIL / raced).read_text(encoding='ascii')
            return Client().request('POST', '/auth/verify-email', {'email': raced, 'code': code, 'password': PWD})[0]
        assert sorted(workers.map(check, range(2))) == [200, 400]
    with SessionLocal() as db:
        assert db.scalar(select(func.count(User.id)).where(User.email == raced)) == 1
    print('PASS five wrong-OTP attempts and concurrent registration/verification', flush=True)

    for claimed_role in ('SELLER', 'DRIVER', 'ADMIN'):
        google = Client()
        email = f'public-oauth-{claimed_role.lower()}@gmail.com'
        subject = f'public-fixture-{claimed_role}'
        assert oauth(google, email, subject, claimed_role=claimed_role, test='role') == '/'
        assert google.get('/auth/me', 200)['role'] == 'CUSTOMER'
        linked = Client()
        assert oauth(linked, email, subject, action='login') == '/'
        assert linked.get('/auth/me', 200)['role'] == 'CUSTOMER'
    assert oauth(Client(), 'new-login@gmail.com', 'login-only', action='login') == '/login?social=signup_unavailable'
    assert oauth(Client(), 'other@thirdparty.com', 'thirdparty', test='external') == '/login?social=verify_email_first'
    assert oauth(Client(), 'academic-seller@example.com', 'collision') == '/login?social=link_required'
    assert oauth(Client(), 'unverified@gmail.com', 'unverified', test='email') == '/login?social=verify_email_first'
    verified_external = Client()
    assert sign_in(verified_external, outage)['role'] == 'CUSTOMER'
    assert oauth(verified_external, outage, 'verified-external', action='link', test='external') == '/settings?social=linked'
    assert oauth(Client(), outage, 'verified-external', action='login', test='external') == '/'
    print('PASS public Google enrollment, linked login, all forged roles, unverified/third-party/collision guards', flush=True)

    other_seller = 'another-seller@example.com'
    new_seller = Client()
    client.post('/auth/register', registration(other_seller, 'SELLER', phone='0901000004', full_name='Second Seller'), 202)
    verify(client, other_seller)
    other_seller_id = sign_in(new_seller, other_seller)['id']
    new_seller.get('/seller/products', 403)
    other_path = f'/admin/onboarding/{other_seller_id}/decision'
    admin.post(other_path, {'status': 'APPROVED', 'expected_status': 'PENDING'}, 200)
    new_seller.get('/seller/products', 200)
    admin.post(other_path, {'status': 'LOCKED', 'expected_status': 'APPROVED', 'reason': 'Fixture lock'}, 200)
    new_seller.get('/seller/products', 401)
    with SessionLocal() as db:
        assert db.scalar(select(Shop.status).join(Seller).where(Seller.user_id == other_seller_id)) == 'INACTIVE'
    client.post('/auth/register', registration('last-budget@example.com'), 202)
    client.post('/auth/register', registration('over-budget@example.com'), 429)
    assert not (MAIL / 'over-budget@example.com').exists()
    limited = Client()
    for index in range(10):
        limited.post('/auth/register', registration(f'ip-test-{index}@example.com', 'ADMIN'), 422)
    limited.post('/auth/register', registration('ip-next@example.com', 'ADMIN'), 429)
    print('PASS Seller approval and lock, shared send budget and independent IP rate limit', flush=True)


if __name__ == '__main__':
    main()
