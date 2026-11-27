"""Local outbound transport for the disposable HTTPS social login test runner."""

import base64
import hashlib
import hmac
import json
import time
from urllib.parse import urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key

from app.services import social_oauth as oauth


def unpack(value):
    return json.loads(base64.urlsafe_b64decode(value + '=' * (-len(value) % 4)))


def install():
    key = generate_private_key(public_exponent=65537, key_size=2048)
    wrong_key = generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update(kid='isolated-key', use='sig', alg='RS256')

    def fetch(url, *, form=None, params=None, bearer=None):
        if url == oauth.GOOGLE_KEYS:
            return {'keys': [jwk]}
        if url == oauth.GOOGLE_TOKEN:
            config = oauth.credential('google')
            code = unpack(form['code'])
            actual_challenge = base64.urlsafe_b64encode(hashlib.sha256(form['code_verifier'].encode()).digest()).decode().rstrip('=')
            if (form['client_secret'] != config.secret or form['client_id'] != config.client_id
                    or form['redirect_uri'] != oauth.redirect_uri('google') or code['challenge'] != actual_challenge):
                raise oauth.OAuthRejected
            now = int(time.time())
            claims = {'iss': 'https://accounts.google.com', 'aud': config.client_id, 'sub': code['subject'],
                      'iat': now, 'exp': now + 180, 'nonce': code['nonce'], 'email': code['email'],
                      'email_verified': True, 'hd': 'example.com', 'name': 'Social Demo Customer'}
            changes = {'nonce': {'nonce': 'wrong'}, 'audience': {'aud': 'other-client'},
                       'issuer': {'iss': 'https://invalid.example.com'}, 'expired': {'exp': now - 30},
                       'email': {'email_verified': False}, 'external': {'hd': 'other.example.com'},
                       'role': {'role': 'ADMIN', 'hd': ''}}
            claims.update(changes.get(code.get('test'), {}))
            signing_key = wrong_key if code.get('test') == 'signature' else key
            return {'id_token': jwt.encode(claims, signing_key, algorithm='RS256', headers={'kid': 'isolated-key'})}
        cfg = oauth.credential('facebook')
        route = urlsplit(url).path.rsplit('/', 1)[-1]
        if route == 'access_token':
            if (params['client_id'] != cfg.client_id or params['client_secret'] != cfg.secret
                    or params['redirect_uri'] != oauth.redirect_uri('facebook')):
                raise oauth.OAuthRejected
            return {'access_token': 'facebook-fixture-' + params['code']}
        if route == 'debug_token':
            if bearer != f'{cfg.client_id}|{cfg.secret}':
                raise oauth.OAuthRejected
            payload = unpack(params['input_token'].removeprefix('facebook-fixture-'))
            now = int(time.time())
            return {'data': {'app_id': '654321' if payload.get('test') == 'app_id' else cfg.client_id,
                             'type': 'USER', 'is_valid': True, 'expires_at': now + 120,
                             'data_access_expires_at': now + 300, 'user_id': payload['subject'],
                             'scopes': ['public_profile']}}
        if route == 'me':
            proof = hmac.new(cfg.secret.encode(), bearer.encode(), hashlib.sha256).hexdigest()
            if proof != params['appsecret_proof'] or params['fields'] != 'id':
                raise oauth.OAuthRejected
            payload = unpack(bearer.removeprefix('facebook-fixture-'))
            return {'id': '123456' if payload.get('test') == 'different_subject' else payload['subject']}
        raise oauth.OAuthRejected

    oauth.fetch_json = fetch


install()
