"""Browser-bound social sign-in and password-confirmed account linking."""

from datetime import datetime, timedelta, timezone
import re
from secrets import token_urlsafe
from typing import Literal
from uuid import uuid4

from email_validator import EmailNotValidError, validate_email
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, SecretStr
from sqlalchemy import delete, func, select
from app.contact_validation import person_name
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.academic_limits import limit_identity
from app.api.onboarding import (
    TERMS_RESTART, canonical, commercial_terms_match, current_terms_version, lock_email, owner_signup_permitted,
)
from app.onboarding_models import Onboarding
from app.auth import (
    ACADEMIC_SESSION, SESSION_CHANGED, SESSION_HEADER, _session_from_token, create_token, current_user,
    hash_password, new_login_version, session_marker, set_academic_session, verify_password,
)
from app.config import settings
from app.database import get_db
from app.models import Cart, User
from app.services import social_oauth as oauth
from app.social_models import OAuthAttempt, SocialIdentity


router = APIRouter(prefix='/auth/social')
Provider = Literal['google', 'facebook']
BROWSER_COOKIE = '__Host-ai_flower_oauth'
LIFETIME = 300
TOKEN_PATTERN = re.compile(r'^[A-Za-z0-9_-]{43}$')
SECURITY_HEADERS = {'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'}
SOCIAL_ROLES = {'CUSTOMER', 'SELLER'}


class StartIn(BaseModel):
    action: Literal['login', 'link', 'register'] = 'login'
    password: SecretStr | None = None
    terms_version: str | None = None
    terms_document_version: str | None = None
    accept_terms: bool = False


class UnlinkIn(BaseModel):
    password: SecretStr


class Rejected(Exception):
    def __init__(self, reason='failed'):
        self.reason = reason


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def load_session(db, request, *, lock=False):
    cookie = request.cookies.get(ACADEMIC_SESSION, '')
    try:
        user_id, version = _session_from_token(cookie)
    except ValueError:
        return None
    expected = request.headers.get(SESSION_HEADER) if settings.commercial_live else None
    if expected is not None and expected != session_marker(user_id, version):
        raise HTTPException(401, SESSION_CHANGED)
    query = select(User).where(User.id == user_id, User.session_version == version, User.status == 'ACTIVE')
    return db.scalar(query.with_for_update().execution_options(populate_existing=True) if lock else query)


def confirm_password(user, password):
    if not user or user.role not in SOCIAL_ROLES:
        raise HTTPException(403, 'Phương thức này dành cho Customer và Seller')
    limit_identity('social-reauth', user.email, 5, 300)
    raw = password.get_secret_value() if password is not None else ''
    if not raw or len(raw.encode('utf-8')) > 72 or not verify_password(raw, user.password_hash):
        raise HTTPException(401, 'Mật khẩu hiện tại không chính xác')


def settings_path(user_id, db):
    user = db.get(User, user_id)
    return '/seller?tab=settings&social=' if user and user.role == 'SELLER' else '/settings?social='


def redirect(path, *, clear_cookie=True):
    response = RedirectResponse(path, status_code=303, headers=SECURITY_HEADERS)
    if clear_cookie:
        response.delete_cookie(BROWSER_COOKIE, path='/', secure=True, httponly=True, samesite='lax')
    return response


def on_provider_host(provider: Provider, request: Request) -> bool:
    # The OAuth binding cookie is host-only. Start and callback must use the same storefront.
    return f'https://{request.url.hostname}' == oauth.redirect_origin(provider)


def providers_for_host(request: Request) -> list[str]:
    if settings.demo_read_only:
        return []
    return [provider for provider in oauth.available_providers() if on_provider_host(provider, request)]


@router.get('/providers')
def providers(request: Request, response: Response):
    response.headers.update(SECURITY_HEADERS)
    return {'providers': providers_for_host(request)}


@router.get('/registration')
def registration_options(request: Request, response: Response):
    response.headers.update(SECURITY_HEADERS)
    return {'email_public': settings.public_registration_enabled and not settings.demo_read_only,
            **({'commercial_email_public': settings.public_registration_enabled and settings.commercial_public_email_signup_enabled
                and not settings.demo_read_only}
               if settings.commercial_live else {}),
            'otp_resend_seconds': settings.otp_resend_seconds,
            'google_public': settings.social_google_public_signup_enabled and 'google' in providers_for_host(request),
            'google_test': settings.social_google_signup_enabled and 'google' in providers_for_host(request),
            'terms_version': current_terms_version(),
            'terms_url': settings.commercial_terms_url if settings.commercial_live else None}


@router.get('/links')
def links(request: Request, response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    response.headers.update(SECURITY_HEADERS)
    if user.role not in SOCIAL_ROLES:
        raise HTTPException(403, 'Phương thức này dành cho Customer và Seller')
    active = providers_for_host(request)
    if not active:
        return {'providers': [], 'linked': []}
    values = db.scalars(select(SocialIdentity.provider).where(SocialIdentity.user_id == user.id)).all()
    return {'providers': active, 'linked': values}


@router.post('/{provider}/start')
def start(provider: Provider, payload: StartIn, request: Request, response: Response, db: Session = Depends(get_db)):
    config = oauth.credential(provider)
    if config is None or not on_provider_host(provider, request):
        raise HTTPException(404, 'Nhà cung cấp chưa khả dụng')
    user = load_session(db, request)
    if payload.action == 'link':
        confirm_password(user, payload.password)
    elif user is not None:
        raise HTTPException(409, 'Hãy đăng xuất trước khi đổi tài khoản')
    if (payload.action == 'register' and settings.commercial_live
            and not (payload.accept_terms and commercial_terms_match(payload))):
        raise HTTPException(403, TERMS_RESTART)
    if payload.action == 'register' and (provider != 'google' or not settings.social_google_public_signup_enabled
                                         or payload.terms_version != current_terms_version()):
        raise HTTPException(403, 'Đăng ký Google yêu cầu đồng ý điều khoản hiện hành')
    state, browser, nonce = (token_urlsafe(32) for _ in range(3))
    verifier = token_urlsafe(48)
    db.execute(delete(OAuthAttempt).where(OAuthAttempt.expires_at <= now()))
    db.add(OAuthAttempt(state_digest=oauth.digest(state), browser_digest=oauth.digest(browser), provider=provider,
                        client_id=config.client_id, nonce=nonce, verifier=verifier,
                        registration_terms=current_terms_version() if payload.action == 'register' else None,
                        user_id=user.id if user else None, expires_at=now() + timedelta(seconds=LIFETIME),
                        session_digest=oauth.digest(request.cookies[ACADEMIC_SESSION]) if user else None))
    db.commit()
    response.headers.update(SECURITY_HEADERS)
    response.set_cookie(BROWSER_COOKIE, browser, max_age=LIFETIME, secure=True, httponly=True, samesite='lax', path='/')
    return {'authorization_url': oauth.authorization_url(provider, config, state, nonce, verifier)}


def one_parameter(request, name):
    values = request.query_params.getlist(name)
    return values[0] if len(values) == 1 else ''


def consume_attempt(db, provider, client_id, request):
    state, browser = one_parameter(request, 'state'), request.cookies.get(BROWSER_COOKIE, '')
    if not TOKEN_PATTERN.fullmatch(state) or not TOKEN_PATTERN.fullmatch(browser):
        return None
    attempt = db.execute(delete(OAuthAttempt).where(
        OAuthAttempt.state_digest == oauth.digest(state), OAuthAttempt.browser_digest == oauth.digest(browser),
        OAuthAttempt.provider == provider, OAuthAttempt.client_id == client_id, OAuthAttempt.expires_at > now(),
    ).returning(*OAuthAttempt.__table__.columns)).mappings().one_or_none()
    db.commit()  # Consume before a provider network request; concurrent callbacks cannot both succeed.
    return attempt


def authoritative_google_email(profile):
    if not profile.email_verified:
        return None
    try:
        email = validate_email(profile.email, check_deliverability=False).normalized
    except EmailNotValidError:
        return None
    domain = email.rsplit('@', 1)[1].lower()
    # Google is authoritative for Gmail or a verified Workspace domain, not arbitrary third-party mail.
    if len(email) > 255 or (domain != 'gmail.com' and profile.hosted_domain.lower() != domain):
        return None
    return email


def create_google_customer(db, profile, registration_terms=None):
    email = authoritative_google_email(profile)
    if not email:
        raise Rejected('verify_email_first' if registration_terms else 'signup_unavailable')
    normalized = canonical(email)
    lock_email(db, normalized)
    existing_role = db.scalar(select(User.role).where(func.lower(User.email) == normalized))
    if existing_role is not None:
        if existing_role not in SOCIAL_ROLES:
            raise Rejected('social_role_unsupported')
        raise Rejected('link_required')
    public = settings.social_google_public_signup_enabled and registration_terms == current_terms_version()
    allowed_test = (settings.social_google_signup_enabled and normalized in settings.social_google_signup_allowlist
                    and owner_signup_permitted(normalized, 'CUSTOMER'))
    if not (public or allowed_test):
        raise Rejected('register_required' if settings.social_google_public_signup_enabled else 'signup_unavailable')
    name = ' '.join(profile.name.split())[:120] if settings.academic_demo else profile.name
    if not settings.academic_demo:
        try:
            name = person_name(name)
        except ValueError:
            # This is an editable display name. Identity remains tied to the provider subject.
            name = 'Khách hàng AI FLOWER'
    user = User(email=normalized, full_name=name if len(name) >= 2 else 'Khách hàng AI FLOWER',
                password_hash=hash_password(token_urlsafe(48)), session_version=uuid4().hex,
                role='CUSTOMER', status='ACTIVE', email_verified_at=now())
    db.add(user)
    db.flush()
    db.add(Cart(user_id=user.id))
    if public:
        db.add(Onboarding(user_id=user.id, status='APPROVED', terms_version=current_terms_version(),
                          details={'role': 'CUSTOMER', 'method': 'google'}))
    return user


def resolve(db, provider, config, attempt, profile, request):
    identity = db.get(SocialIdentity, (provider, profile.subject))
    if identity and identity.client_id != config.client_id:
        raise Rejected('conflict')
    if attempt['user_id'] is not None:
        user = load_session(db, request, lock=True)
        if (not user or user.id != attempt['user_id'] or user.role not in SOCIAL_ROLES
                or oauth.digest(request.cookies[ACADEMIC_SESSION]) != attempt['session_digest']):
            raise Rejected
        existing = db.scalar(select(SocialIdentity).where(SocialIdentity.user_id == user.id,
                                                        SocialIdentity.provider == provider))
        if (identity and identity.user_id != user.id) or (existing and existing.subject != profile.subject):
            raise Rejected('conflict')
        if provider == 'google' and not identity:
            email = authoritative_google_email(profile)
            if settings.social_google_public_signup_enabled and not email:
                try:
                    claimed = validate_email(profile.email, check_deliverability=False).normalized
                except EmailNotValidError:
                    raise Rejected('verify_email_first') from None
                if not user.email_verified_at or not profile.email_verified or canonical(claimed) != canonical(user.email):
                    raise Rejected('verify_email_first')
            if email and db.scalar(select(User.id).where(
                func.lower(User.email) == email.lower(), User.id != user.id,
            )) is not None:
                raise Rejected('link_email_conflict')
    else:
        if load_session(db, request):
            raise Rejected
        if identity:
            user = db.scalar(select(User).where(User.id == identity.user_id).with_for_update())
            identity = db.get(SocialIdentity, (provider, profile.subject), populate_existing=True)
            if not identity or not user or identity.user_id != user.id or identity.client_id != config.client_id:
                raise Rejected
            if user.role not in SOCIAL_ROLES or user.status != 'ACTIVE':
                raise Rejected
        elif provider == 'google':
            user = create_google_customer(db, profile, attempt['registration_terms'])
        else:
            raise Rejected('link_required')
    if not identity:
        db.add(SocialIdentity(provider=provider, subject=profile.subject, client_id=config.client_id, user_id=user.id))
    if settings.commercial_live and attempt['user_id'] is None:
        # Existing users were locked in resolve. Signup is still in the
        # same transaction as the new account and its identity binding.
        user.session_version = new_login_version()
    elif attempt['user_id'] is not None or not user.session_version:
        user.session_version = uuid4().hex
    db.flush()
    return user


@router.get('/{provider}/callback')
def callback(provider: Provider, request: Request, db: Session = Depends(get_db)):
    config = oauth.credential(provider)
    if not config or not on_provider_host(provider, request):
        return redirect('/login?social=disabled', clear_cookie=False)
    attempt = consume_attempt(db, provider, config.client_id, request)
    if attempt is None:
        return redirect('/login?social=invalid', clear_cookie=False)
    if (settings.commercial_live and attempt['registration_terms']
            and attempt['registration_terms'] != current_terms_version()):
        return redirect('/register?social=terms_changed')
    if attempt['user_id'] is not None:
        landing = settings_path(attempt['user_id'], db)
    else:
        landing = '/register?social=' if attempt['registration_terms'] else '/login?social='
    # Do not hold a database transaction across the two provider HTTP requests.
    db.rollback()
    try:
        code = one_parameter(request, 'code')
        if not code or len(code) > 2048 or not code.isascii() or request.query_params.getlist('error'):
            raise Rejected
        profile = oauth.exchange(provider, config, code, attempt)
        user = resolve(db, provider, config, attempt, profile, request)
        session = create_token(user)
        success = landing + 'linked' if attempt['user_id'] is not None else '/seller' if user.role == 'SELLER' else '/'
        db.commit()
    except (Rejected, oauth.OAuthRejected, IntegrityError) as error:
        db.rollback()
        cause = error.reason if isinstance(error, Rejected) else 'failed'
        return redirect(landing + cause)
    response = redirect(success)
    set_academic_session(response, session)
    return response


@router.post('/{provider}/unlink', status_code=204)
def unlink(provider: Provider, payload: UnlinkIn, request: Request, db: Session = Depends(get_db)):
    if not oauth.available_providers():
        raise HTTPException(404, 'Tùy chọn đăng nhập chưa khả dụng')
    user = load_session(db, request, lock=True)
    confirm_password(user, payload.password)
    result = db.execute(delete(SocialIdentity).where(SocialIdentity.user_id == user.id, SocialIdentity.provider == provider))
    if result.rowcount != 1:
        raise HTTPException(404, 'Nhà cung cấp chưa được liên kết')
    user.session_version = uuid4().hex
    token = create_token(user)
    db.commit()
    response = Response(status_code=204, headers=SECURITY_HEADERS)
    set_academic_session(response, token)
    return response
