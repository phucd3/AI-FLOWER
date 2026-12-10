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
_BUDGET = re.compile(r'(duoi|toi da|khong qua|ngan sach|khoang|tam|<=|tren|tu|it nhat|>=|den)\s*' + _AMOUNT)
_RANGE = re.compile(_AMOUNT + r'\s*[-–]\s*' + _AMOUNT)
_FILLER = {'tim', 'mua', 'cho', 'tang', 'bo', 'gia'}


# Canonical phrases are extracted BEFORE filler removal. Flower metadata and
# explicit product names establish species; palette/marketing prose never do.
FLOWERS = {
    'hoa hong': ('hoa hong', 'hong', 'rose', 'roses'),
    'hoa ly': ('hoa ly', 'ly', 'lily', 'lilies', 'lilium'),
    'hoa lan': ('hoa lan', 'lan', 'orchid', 'orchids', 'ho diep'),
    'hoa tulip': ('hoa tulip', 'tulip', 'tulips', 'uat kim huong'),
    'hoa cam chuong': ('hoa cam chuong', 'cam chuong', 'carnation'),
    'hoa mau don': ('hoa mau don', 'mau don', 'peony', 'peonies'),
    'hoa huong duong': ('hoa huong duong', 'huong duong', 'sunflower'),
    'hoa cuc': ('hoa cuc', 'cuc', 'chrysanthemum', 'daisy'),
    'hoa baby': ('hoa baby', 'baby', 'gypsophila'),
    'hoa cam tu cau': ('hoa cam tu cau', 'cam tu cau', 'hydrangea'),
    'hoa sen': ('hoa sen', 'sen', 'lotus'),
    'hoa dong tien': ('hoa dong tien', 'dong tien', 'gerbera'),
    'hoa cat tuong': ('hoa cat tuong', 'cat tuong', 'lisianthus'),
    'canh thong': ('canh thong', 'thong noel', 'thong', 'pine'),
}
COLORS = ('hong', 'do', 'trang', 'vang', 'tim', 'xanh', 'cam', 'kem', 'pastel')

def _whole(text, phrase):
    return re.search(r'(?<!\w)' + re.escape(phrase) + r'(?!\w)', text) is not None

def flower_components(value):
    return re.split(r"[,;/+&]", value or "")


def flower_species(value, *, product_name=False):
    text = normalize(value)
    # Disambiguate color only within each constituent, retaining explicit
    # comma-separated 'ly, hồng' as two declared species.
    parts=flower_components(text)
    for index,part in enumerate(parts):
        part=re.sub(r'(?<!\w)mau hong(?!\w)', ' ', part)
        parts[index]=part
        if part.strip()!='hong' and any(_whole(part,alias) for canonical,aliases in FLOWERS.items() if canonical!='hoa hong' for alias in aliases):
            parts[index]=re.sub(r'(?<!hoa )(?<!\w)hong(?!\w)',' ',part)
    text=', '.join(parts)
    found = set()
    for canonical, aliases in FLOWERS.items():
        for alias in aliases:
            # Bare Vietnamese color/name fragments are unsafe species evidence
            # in product names (e.g. "Hoa ly màu hồng"). Metadata is explicit.
            if product_name and ' ' not in alias and alias in {'hong', 'ly', 'lan', 'cuc', 'sen', 'thong'}:
                continue
            if _whole(text, alias):
                found.add(canonical); break
    return found

def product_species(name, flower):
    return flower_species(flower) or flower_species(name, product_name=True)

def parse_query(query):
    text = normalize(query)
    text = _RANGE.sub(lambda m: f'tu {m[1]}{m[2] or ""} den {m[3]}{m[4] or ""}', text)
    lower = upper = None
    def consume(match):
        nonlocal lower, upper
        prefix, number, unit = match.groups()
        try:
            grouped = re.fullmatch(r'\d{1,3}(?:[.,]\d{3})+', number)
            value = Decimal(re.sub(r'[.,]', '', number) if grouped else number.replace(',', '.'))
            value *= 1_000_000 if unit in {'trieu', 'tr'} else 1000 if unit in {'nghin', 'ngan', 'k'} else 1
            if unit is None and not grouped and value < 10000: value *= 1000
            if not value.is_finite() or value != value.to_integral_value() or value >= 10**15:
                return match.group(0)
            value = int(value)
        except InvalidOperation: return match.group(0)
        if prefix in {'tren', 'tu', 'it nhat', '>='}: lower = max(lower or 0, value)
        else: upper = value if upper is None else min(upper, value)
        return ' '
    text = _BUDGET.sub(consume, text)
    terms = []
    for color in COLORS:
        phrase = 'mau ' + color
        if _whole(text, phrase):
            terms.append(phrase); text = re.sub(r'(?<!\w)' + phrase + r'(?!\w)', ' ', text)
    aliases = sorted(((alias, canonical) for canonical, values in FLOWERS.items() for alias in values),
                     key=lambda pair: len(pair[0]), reverse=True)
    for alias, canonical in aliases:
        if _whole(text, alias):
            if canonical not in terms: terms.append(canonical)
            text = re.sub(r'(?<!\w)' + re.escape(alias) + r'(?!\w)', ' ', text)
    if _whole(text, 'hoa mix') or _whole(text, 'mix'):
        terms.append('hoa mix'); text = re.sub(r'(?<!\w)(?:hoa\s+)?mix(?!\w)', ' ', text)
    terms += [word for word in text.split() if word not in _FILLER and word not in {'hoa', 'ngan', 'sach'}]
    return terms, lower, upper

def matches(terms, fields, *, flower=None, color=None):
    fields = tuple(fields)
    name = str(fields[0] or '') if fields else ''
    if flower is None: flower = fields[2] if len(fields) > 2 else ''
    if color is None: color = fields[4] if len(fields) > 4 else ''
    # Ordinary text and explicit palette searches need no species inference.
    # Avoid scanning every taxonomy alias for every row in a large catalog.
    species = product_species(name, flower) if any(term in FLOWERS or term == 'hoa mix' for term in terms) else set()
    text = normalize(' '.join(str(field) for field in fields if field))
    words = re.findall(r'\w+', text)
    for term in terms:
        if term in FLOWERS:
            if term not in species: return False
        elif term == 'hoa mix':
            if len(species) < 2 and not _whole(normalize(str(flower or '') + ' ' + name), 'mix'): return False
        elif term.startswith('mau '):
            if not _whole(normalize(color), term[4:]): return False
        elif not all(any(word.startswith(part) for word in words) for part in term.split()):
            return False
    return True

def relevance(terms, label, context=(), *, flower=None, color=None):
    if not matches(terms, (label, *context), flower=flower, color=color): return -1
    text = normalize(label); phrase = ' '.join(terms)
    score = 0 if not terms else 100 if text == phrase else 90 if text.startswith(phrase) else 80 if phrase in text else 60
    # Matched species beats palette/description matches and ambiguous substrings.
    return score + 40 * sum(term in FLOWERS for term in terms)

def suggestions(rows, query, limit):
    terms, _, _ = parse_query(query)
    groups = {'flower': {}, 'product': {}, 'shop': {}}
    def add(kind, label, score, **ids):
        if not label or not str(label).strip(): return
        key = ids.get('product_id', ids.get('shop_id', normalize(label)))
        item = {'type':kind, 'label':label, 'query':label, **ids}
        candidate = (-score, normalize(label), str(key), item)
        if key not in groups[kind] or candidate[:3] < groups[kind][key][:3]: groups[kind][key] = candidate
        if len(groups[kind]) > limit:
            groups[kind] = dict(nsmallest(limit, groups[kind].items(), key=lambda row:row[1][:3]))
    for pid, name, description, flower, occasion, color, sid, shop in rows:
        fields = (name, description, flower, occasion, color, shop)
        if matches(terms, fields, flower=flower, color=color):
            score = relevance(terms, name, fields[1:], flower=flower, color=color)
            add('product', name, score, product_id=pid, shop_id=sid)
            for canonical in product_species(name, flower):
                if not terms or any(term in FLOWERS for term in terms) or all(_whole(canonical,t) or any(w.startswith(t) for w in canonical.split()) for t in terms):
                    label = {'hoa hong':'Hoa hồng','hoa ly':'Hoa ly','hoa lan':'Hoa lan','hoa cuc':'Hoa cúc',
                             'hoa tulip':'Hoa tulip','hoa baby':'Hoa baby','hoa huong duong':'Hoa hướng dương',
                             'hoa cam chuong':'Hoa cẩm chướng','hoa mau don':'Hoa mẫu đơn','hoa cam tu cau':'Hoa cẩm tú cầu',
                             'hoa sen':'Hoa sen','hoa dong tien':'Hoa đồng tiền','hoa cat tuong':'Hoa cát tường','canh thong':'Cành thông'}[canonical]
                    if not any(t in FLOWERS for t in terms) or canonical in terms: add('flower', label, score+5)
        # A shop suggestion matches its own name, never a product palette.
        generic = [t for t in terms if t not in FLOWERS and not t.startswith('mau ') and t!='hoa mix']
        if generic and len(generic)==len(terms) and all(any(w.startswith(t) for w in normalize(shop).split()) for t in generic):
            add('shop', shop, 70, shop_id=sid)
    # Allocate slots by group so long facet prose cannot crowd out products.
    ordered = []
    keyword = nsmallest(1, groups['flower'].values(), key=lambda row:row[:3])
    ordered += [row[-1] for row in keyword]
    products = nsmallest(max(0,limit-len(ordered)),groups['product'].values(),key=lambda row:row[:3])
    ordered += [row[-1] for row in products]
    if len(ordered)<limit: ordered += [r[-1] for r in nsmallest(limit-len(ordered),groups['shop'].values(),key=lambda row:row[:3])]
    return {'query':query.strip(),'items':ordered[:limit]}
