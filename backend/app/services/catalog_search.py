"""Shared Vietnamese catalog matching and VND budgets, without a fixed suggestion list."""
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from heapq import nsmallest


def normalize(value):
    value = (value or '').lower().replace('đ', 'd')
    return ' '.join(''.join(c for c in unicodedata.normalize('NFD', value)
                            if unicodedata.category(c) != 'Mn').split())


_AMOUNT = r'(\d+(?:[.,]\d+)*)\s*(trieu|tr|nghin|ngan|k|vnd|dong|d)?'
_BUDGET = re.compile(r'(duoi|toi da|khong qua|<=|tren|tu|it nhat|>=|den)\s*' + _AMOUNT)
_RANGE = re.compile(_AMOUNT + r'\s*[-–]\s*' + _AMOUNT)
_FILLER = {'tim', 'mua', 'cho', 'tang', 'mau', 'bo'}


def parse_query(query):
    text = normalize(query)
    text = _RANGE.sub(lambda match: f'tu {match[1]}{match[2] or ""} den {match[3]}{match[4] or ""}', text)
    lower = upper = None

    def consume(match):
        nonlocal lower, upper
        prefix, number, unit = match.groups()
        try:
            grouped = re.fullmatch(r'\d{1,3}(?:[.,]\d{3})+', number)
            value = Decimal(re.sub(r'[.,]', '', number) if grouped else number.replace(',', '.'))
            value *= 1_000_000 if unit in {'trieu', 'tr'} else 1000 if unit in {'nghin', 'ngan', 'k'} else 1
            if unit is None and not grouped and value < 10000:
                value *= 1000  # Existing storefront shorthand: "dưới 500" means 500 nghìn.
            if value != value.to_integral_value() or value >= 10**15:
                return match.group(0)  # Not a valid VND budget; never silently widen it.
            value = int(value)
        except InvalidOperation:
            return match.group(0)
        if prefix in {'tren', 'tu', 'it nhat', '>='}:
            lower = max(lower or 0, value)
        else:
            upper = value if upper is None else min(upper, value)
        return ' '

    text = _BUDGET.sub(consume, text)
    terms = [word for word in text.split() if word not in _FILLER]
    if len(terms) > 1:
        terms = [word for word in terms if word != 'hoa']
    return terms, lower, upper


def matches(terms, fields):
    text = normalize(' '.join(str(field) for field in fields if field))
    return all(term in text for term in terms)


def relevance(terms, label, context=()):
    text = normalize(label)
    phrase = ' '.join(terms)
    if not terms:
        return 0
    if text == phrase:
        return 100
    if text.startswith(phrase):
        return 90
    if phrase in text:
        return 80
    words = text.split()
    if all(any(word.startswith(term) for word in words) for term in terms):
        return 70
    if matches(terms, (label,)):
        return 60
    return 30 if matches(terms, (label, *context)) else -1


def suggestions(rows, query, limit):
    terms, _, _ = parse_query(query)
    candidates = {}

    def add(kind, label, *, context=(), product_id=None, shop_id=None):
        if not label or not str(label).strip():
            return
        score = relevance(terms, label, context)
        if score < 0:
            return
        item = {'type': kind, 'label': label, 'query': label}
        if product_id is not None:
            item['product_id'] = product_id
        if shop_id is not None:
            item['shop_id'] = shop_id
        # Keep the best real product per ID and one best candidate per facet
        # kind. Palette variations must not occupy the entire suggestion list.
        key = (kind, product_id if kind == 'product' else 'facet')
        candidate = (-score, {'product': 0, 'shop': 1}.get(kind, 2), normalize(label), str(key), item)
        if key not in candidates or candidate[:4] < candidates[key][:4]:
            candidates[key] = candidate

    for pid, name, description, flower, occasion, color, sid, shop in rows:
        context = (name, description, flower, occasion, color, shop)
        if not matches(terms, context):
            continue
        add('product', name, context=context, product_id=pid, shop_id=sid)
        add('shop', shop, shop_id=sid)
        for kind, value in (('flower', flower), ('occasion', occasion), ('color', color)):
            add(kind, value)
        if len(candidates) > limit:
            selected = nsmallest(limit, candidates.items(), key=lambda row: row[1][:4])
            candidates = dict(selected)
    return {'query': query.strip(), 'items': [row[-1] for row in nsmallest(limit, candidates.values(), key=lambda row: row[:4])]}
