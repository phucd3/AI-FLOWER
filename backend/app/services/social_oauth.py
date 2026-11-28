"""Server-side OAuth exchanges. Provider credentials and tokens stay on the server."""

import base64
from dataclasses import dataclass
import hashlib
import hmac
import json
import re
import time
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

import jwt

from app.config import settings


GOOGLE_AUTH = 'https://accounts.google.com/o/oauth2/v2/auth'
GOOGLE_TOKEN = 'https://oauth2.googleapis.com/token'
GOOGLE_KEYS = 'https://www.googleapis.com/oauth2/v3/certs'
FACEBOOK_VERSION = 'v26.0'
FACEBOOK_AUTH = f'https://www.facebook.com/{FACEBOOK_VERSION}/dialog/oauth'
FACEBOOK_API = f'https://graph.facebook.com/{FACEBOOK_VERSION}'
PROVIDERS = ('google', 'facebook')


@dataclass(frozen=True)
class Credential:
    client_id: str
    secret: str


@dataclass(frozen=True)
class Profile:
    subject: str
    name: str = ''
    email: str = ''
    email_verified: bool = False
    hosted_domain: str = ''


class OAuthRejected(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def credential(provider):
    if not settings.protected_storefront or settings.recovery_mode:
        return None
    if provider == 'google' and settings.social_google_enabled:
        client = settings.social_google_client_id.strip()
        secret = settings.social_google_client_secret.get_secret_value()
        if re.fullmatch(r'[A-Za-z0-9_-]+\.apps\.googleusercontent\.com', client) and secret.strip():
            return Credential(client, secret)
    if provider == 'facebook' and settings.social_facebook_enabled:
        client = settings.social_facebook_app_id.strip()
        secret = settings.social_facebook_app_secret.get_secret_value()
        if re.fullmatch(r'[0-9]{6,32}', client) and secret.strip():
            return Credential(client, secret)
    return None


def available_providers():
    return [provider for provider in PROVIDERS if credential(provider)]


def redirect_origin(provider):
    if provider == 'google':
        return settings.social_google_redirect_origin
    return settings.frontend_origins[0]


def redirect_uri(provider):
    return f'{redirect_origin(provider)}/api/v1/auth/social/{provider}/callback'


def digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def authorization_url(provider, config, state, nonce, verifier):
    params = {'client_id': config.client_id, 'redirect_uri': redirect_uri(provider),
              'response_type': 'code', 'state': state}
    if provider == 'google':
        challenge = base64.urlsafe_b64encode(bytes.fromhex(digest(verifier))).decode().rstrip('=')
        params.update(scope='openid email profile', nonce=nonce, code_challenge=challenge,
                      code_challenge_method='S256', prompt='select_account')
        return GOOGLE_AUTH + '?' + urlencode(params)
    params.update(scope='public_profile')
    return FACEBOOK_AUTH + '?' + urlencode(params)


def fetch_json(url, *, form=None, params=None, bearer=None):
    headers = {'Accept': 'application/json'}
    if form is not None:
        headers['Content-Type'] = 'application/x-www-form-urlencoded'
    if bearer is not None:
        headers['Authorization'] = f'Bearer {bearer}'
    request = Request(url + ('?' + urlencode(params) if params else ''),
                      data=urlencode(form).encode() if form is not None else None, headers=headers)
    try:
        with build_opener(NoRedirect()).open(request, timeout=8) as response:
            data = response.read(131_073)
        if len(data) > 131_072:
            raise OAuthRejected
        parsed = json.loads(data)
    except (URLError, OSError, ValueError, RecursionError):
        raise OAuthRejected from None
    if not isinstance(parsed, dict):
        raise OAuthRejected
    return parsed


def google_profile(config, code, nonce, verifier):
    token = fetch_json(GOOGLE_TOKEN, form={
        'grant_type': 'authorization_code', 'client_id': config.client_id, 'client_secret': config.secret,
        'code': code, 'redirect_uri': redirect_uri('google'), 'code_verifier': verifier,
    }).get('id_token')
    if not isinstance(token, str) or len(token) > 16384:
        raise OAuthRejected
    try:
        header = jwt.get_unverified_header(token)
        if header.get('alg') != 'RS256' or header.get('crit') or not isinstance(header.get('kid'), str):
            raise OAuthRejected
        match = [key for key in fetch_json(GOOGLE_KEYS).get('keys', []) if isinstance(key, dict)
                 and key.get('kid') == header['kid'] and key.get('kty') == 'RSA'
                 and key.get('alg', 'RS256') == 'RS256' and key.get('use', 'sig') == 'sig']
        if len(match) != 1:
            raise OAuthRejected
        claims = jwt.decode(token, jwt.PyJWK.from_dict(match[0], algorithm='RS256').key,
                            algorithms=['RS256'], audience=config.client_id,
                            issuer=('https://accounts.google.com', 'accounts.google.com'), leeway=10,
                            options={'require': ['iss', 'aud', 'sub', 'exp', 'iat', 'nonce']})
    except (jwt.PyJWTError, TypeError, ValueError, KeyError):
        raise OAuthRejected from None
    authorized_party, audience = claims.get('azp'), claims['aud']
    if ((authorized_party is not None and authorized_party != config.client_id)
            or (isinstance(audience, list) and len(audience) > 1 and authorized_party != config.client_id)
            or not isinstance(claims['nonce'], str) or not hmac.compare_digest(claims['nonce'].encode(), nonce.encode())
            or type(claims['iat']) is not int or type(claims['exp']) is not int or claims['iat'] < time.time() - 600):
        raise OAuthRejected
    return Profile(subject=subject(claims['sub']), name=string_claim(claims, 'name'), email=string_claim(claims, 'email'),
                   email_verified=claims.get('email_verified') is True, hosted_domain=string_claim(claims, 'hd'))


def subject(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9._:-]{1,255}', value):
        raise OAuthRejected
    return value


def string_claim(payload, key):
    value = payload.get(key)
    return value if isinstance(value, str) else ''


def facebook_profile(config, code):
    token = fetch_json(FACEBOOK_API + '/oauth/access_token', params={
        'client_id': config.client_id, 'client_secret': config.secret,
        'redirect_uri': redirect_uri('facebook'), 'code': code,
    }).get('access_token')
    if not isinstance(token, str) or not 12 <= len(token) <= 4096 or not token.isascii():
        raise OAuthRejected
    debug = fetch_json(FACEBOOK_API + '/debug_token', params={'input_token': token},
                       bearer=f'{config.client_id}|{config.secret}').get('data')
    now = int(time.time())
    if (not isinstance(debug, dict) or debug.get('is_valid') is not True or debug.get('type') != 'USER'
            or str(debug.get('app_id')) != config.client_id or type(debug.get('expires_at')) is not int
            or debug['expires_at'] <= now or type(debug.get('data_access_expires_at')) is not int
            or (debug['data_access_expires_at'] != 0 and debug['data_access_expires_at'] <= now)
            or not isinstance(debug.get('scopes'), list) or 'public_profile' not in debug['scopes']):
        raise OAuthRejected
    proof = hmac.new(config.secret.encode(), token.encode(), hashlib.sha256).hexdigest()
    profile = fetch_json(FACEBOOK_API + '/me', params={'fields': 'id', 'appsecret_proof': proof}, bearer=token)
    identity = subject(debug.get('user_id'))
    if not identity.isdecimal() or profile.get('id') != identity:
        raise OAuthRejected
    return Profile(subject=identity)


def exchange(provider, config, code, transaction):
    if provider == 'google':
        return google_profile(config, code, transaction['nonce'], transaction['verifier'])
    return facebook_profile(config, code)
