"""External provider simulator for isolated tests; never installed by app startup."""
from binascii import crc_hqx
from copy import deepcopy
import re
from threading import RLock
from urllib.parse import urlsplit
from uuid import uuid4

from app.services.payos import sign_data
from app.services.payment_providers import PaymentProtocolError


class FixturePayOSProvider:
    def __init__(self, checksum_key, client_id='fixture-only', api_key='fixture-only'):
        if not checksum_key:
            raise ValueError('A synthetic provider key is required')
        self._key, self._client, self._api = checksum_key, client_id, api_key
        self._links, self._lock = {}, RLock()

    def _signed(self, data):
        return {'code':'00','data':data,'signature':sign_data(self._key,data)}

    def transport(self, method, path, payload, headers):
        if headers.get('x-client-id') != self._client or headers.get('x-api-key') != self._api:
            raise PaymentProtocolError('Invalid TEST provider credentials')
        prefix='/v2/payment-requests'
        if not path.startswith(prefix):
            raise PaymentProtocolError('Unexpected TEST provider path')
        suffix=path[len(prefix):]
        if method=='GET' and re.fullmatch(r'/[1-9][0-9]{0,15}',suffix):
            with self._lock:
                saved=deepcopy(self._links.get(int(suffix[1:])))
            if saved is None:
                raise PaymentProtocolError('Unknown TEST provider link')
            paid=sum(item['amount'] for item in saved['transfers'])
            return self._signed({'id':saved['paymentLinkId'],'orderCode':saved['orderCode'],
                'amount':saved['amount'],'currency':'VND','status':'PAID' if paid else 'PENDING',
                'amountPaid':paid,'amountRemaining':max(0,saved['amount']-paid),'transactions':saved['transfers']})
        if method!='POST' or suffix or not payload:
            raise PaymentProtocolError('No live provider calls from TEST')
        redirect=urlsplit(payload['returnUrl'])
        order=bool(re.fullmatch(r'/orders/[1-9][0-9]*/payment',redirect.path))
        kind='AFD' if order else {'/wallet':'AFV','/seller':'AFS'}.get(redirect.path)
        description=payload['description']
        if (not kind or (not order and 'funding=' not in redirect.query)
                or not re.fullmatch(kind+r'[A-Z0-9]{6}',description)
                or int(description[3:],36)+1_000_000_000_000!=payload['orderCode']):
            raise PaymentProtocolError('Unexpected TEST payment description')
        signed={key:value for key,value in payload.items() if key not in {'signature','expiredAt'}}
        if payload['signature']!=sign_data(self._key,signed):
            raise PaymentProtocolError('Invalid TEST provider request signature')
        link=format(payload['orderCode'],'032x');total=str(payload['amount'])
        qr=f'000201010212530370454{len(total):02}{total}5802VN62130809{description}6304'
        qr+=f'{crc_hqx(qr.encode(),0xffff):04X}'
        data={'orderCode':payload['orderCode'],'amount':payload['amount'],'currency':'VND',
              'status':'PENDING','paymentLinkId':link,'checkoutUrl':f'https://pay.payos.vn/web/{link}','qrCode':qr}
        with self._lock:
            old=self._links.get(payload['orderCode'])
            if old and any(old[key]!=value for key,value in {'amount':payload['amount'],'description':description}.items()):
                raise PaymentProtocolError('Conflicting TEST provider reference')
            self._links.setdefault(payload['orderCode'],{**data,'description':description,'transfers':[]})
        return self._signed(data)

    def snapshot(self):
        with self._lock:
            return [{'reference':row['orderCode'],'amount_vnd':row['amount'],
                     'description':row['description'],'transfers':len(row['transfers'])} for row in self._links.values()]

    def notification(self, reference, *, new_transfer=False):
        with self._lock:
            saved=self._links[reference]
            if not saved['transfers'] or new_transfer:
                saved['transfers'].append({'amount':saved['amount'],'reference':'W08-MOCK-'+uuid4().hex})
            transfer=saved['transfers'][-1]
            data={'orderCode':reference,'paymentLinkId':saved['paymentLinkId'],'amount':transfer['amount'],
                  'currency':'VND','code':'00','reference':transfer['reference']}
            return {'code':'00','success':True,'data':data,'signature':sign_data(self._key,data)}
