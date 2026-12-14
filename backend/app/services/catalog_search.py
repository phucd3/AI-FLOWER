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
PURE_SPECIES = '__pure_species__'
EXCLUDED_PREFIX = '__exclude_species__:'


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
FLOWER_LABELS = {
    'hoa hong':'Hoa hồng', 'hoa ly':'Hoa ly', 'hoa lan':'Hoa lan', 'hoa cuc':'Hoa cúc',
    'hoa tulip':'Hoa tulip', 'hoa baby':'Hoa baby', 'hoa huong duong':'Hoa hướng dương',
    'hoa cam chuong':'Hoa cẩm chướng', 'hoa mau don':'Hoa mẫu đơn',
    'hoa cam tu cau':'Hoa cẩm tú cầu', 'hoa sen':'Hoa sen', 'hoa dong tien':'Hoa đồng tiền',
    'hoa cat tuong':'Hoa cát tường', 'canh thong':'Cành thông',
}
COLOR_ALIASES = {'pink':'hong', 'red':'do', 'white':'trang', 'yellow':'vang',
                 'purple':'tim', 'blue':'xanh', 'orange':'cam', 'cream':'kem'}
_MIX = r'(?:hoa\s+)?(?:mix|hon\s+hop|pha\s+tron)'

def _whole(text, phrase):
    return re.search(r'(?<!\w)' + re.escape(phrase) + r'(?!\w)', text) is not None

def flower_components(value):
    return re.split(r"[,;/+&]|\b(?:và|va|and|với|voi|kết hợp|ket hop)\b", value or "", flags=re.I)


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
    declared=flower_species(flower)
    if declared:
        return declared
    inferred=flower_species(name, product_name=True)
    if not str(flower or '').strip() and re.search(r'\b(?:bo|gio|lang|hop)\s+hong\b',normalize(name)):
        inferred.add('hoa hong')
    return inferred


def product_taxonomy(name, flower, color='', occasion=''):
    """Canonical read projection of existing metadata, never marketing prose.

    Unclassified constituents are retained so an explicit single-species query
    cannot turn incomplete composition metadata into a promise of purity.
    """
    components = [part.strip() for part in flower_components(flower) if part.strip()]
    species = product_species(name, flower)
    unclassified = [part for part in components if not flower_species(part)]
    declared = normalize(str(flower or '') + ' ' + str(name or ''))
    declared = re.sub(r'\b(?:khong|no)\s+' + _MIX + r'\b', ' ', declared)
    return {'species': sorted(species),
            'colors': [item for item in COLORS if _whole(normalize(color), item)],
            'occasion': normalize(occasion), 'components': components,
            'unclassified_components': unclassified,
            'mixed': len(species) > 1 or re.search(r'\b' + _MIX + r'\b', declared) is not None}


def _one_edit(left, right):
    """Conservative one-edit typo repair, including one adjacent transposition."""
    if abs(len(left)-len(right)) > 1: return False
    if len(left) == len(right):
        differences = [i for i,(a,b) in enumerate(zip(left,right)) if a!=b]
        return (len(differences) == 1 or len(differences) == 2
                and differences[1] == differences[0]+1
                and left[differences[0]] == right[differences[1]]
                and left[differences[1]] == right[differences[0]])
    shorter,longer = sorted((left,right),key=len)
    return any(longer[:i]+longer[i+1:]==shorter for i in range(len(longer)))


def _repair_species_typo(text):
    # Repair only an explicit "hoa ..." constituent or an entire one-word
    # species alias. Ordinary product/shop prose is never fuzzy evidence.
    aliases = [(alias,canonical) for canonical,values in FLOWERS.items() for alias in values]
    if any(text==alias for alias,_ in aliases):return text
    replacements = []
    words = list(re.finditer(r'\w+',text))
    for index,word in enumerate(words):
        if word.group()!='hoa': continue
        candidates=[];exact=False
        for count in range(2,5):
            if index+count>len(words): break
            end=words[index+count-1].end();fragment=text[word.start():end]
            for alias,canonical in aliases:
                if not alias.startswith('hoa '): continue
                if fragment==alias:exact=True
                elif _one_edit(fragment,alias):candidates.append((fragment,alias,canonical,end))
        if exact:continue
        if candidates and len({candidate[2] for candidate in candidates})==1:
            fragment,alias,_,end=max(candidates,key=lambda value:len(value[0]))
            replacements.append((word.start(),end,alias))
    if not replacements and len(words)==1 and len(text)>=3:
        found=[(alias,canonical) for alias,canonical in aliases
               if ' ' not in alias and len(alias)>=4 and _one_edit(text,alias)]
        if found and len({canonical for _,canonical in found})==1:
            return min(found,key=lambda item:(abs(len(item[0])-len(text)),item[0]))[0]
    for start,end,alias in reversed(replacements):text=text[:start]+alias+text[end:]
    return text

def parse_query(query):
    text = _repair_species_typo(normalize(query))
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
    excluded = []
    pure = re.search(r'\b(?:khong|ko|no|without)\s+' + _MIX + r'\b',text) is not None
    text = re.sub(r'\b(?:khong|ko|no|without)\s+' + _MIX + r'\b',' ',text)
    aliases = sorted(((alias, canonical) for canonical, values in FLOWERS.items() for alias in values),
                     key=lambda pair: len(pair[0]), reverse=True)
    for alias,canonical in aliases:
        pattern = (r'\b(?:khong\s+(?:(?:chon|lay|muon|mua|can|co)\s+)?|loai\s+tru\s+|'
                   r'tru\s+|bo\s+qua\s+|without\s+|no\s+)' + re.escape(alias) + r'(?!\w)')
        if re.search(pattern,text):
            if canonical not in excluded:excluded.append(canonical)
            text=re.sub(pattern,' ',text)
    # "Ly hồng" identifies lily + pink, whereas "Ly, hồng" explicitly names
    # two constituents. The same constituent rule is used for product metadata.
    parts=flower_components(text)
    for index,part in enumerate(parts):
        if (not _whole(part,'hoa hong') and part.strip()!='hong'
                and any(_whole(part,alias) for canonical,values in FLOWERS.items()
                        if canonical!='hoa hong' for alias in values)):
            parts[index]=re.sub(r'(?<!mau )(?<!\w)hong(?!\w)','mau hong',part)
    text=', '.join(parts)
    for alias,canonical in COLOR_ALIASES.items():
        text=re.sub(r'\b(?:mau\s+)?'+alias+r'\b','mau '+canonical,text)
    for color in COLORS:
        phrase = 'mau ' + color
        if _whole(text, phrase):
            terms.append(phrase); text = re.sub(r'(?<!\w)' + phrase + r'(?!\w)', ' ', text)
    if (_whole(text,'tim') and (re.search(r'\btím\b',str(query or '').casefold())
                               or _whole(text,'hoa tim'))):
        terms.append('mau tim');text=re.sub(r'(?<!\w)tim(?!\w)',' ',text)
    for alias, canonical in aliases:
        if _whole(text, alias):
            if canonical not in terms: terms.append(canonical)
            text = re.sub(r'(?<!\w)' + re.escape(alias) + r'(?!\w)', ' ', text)
    if _whole(text, 'hoa mix') or _whole(text, 'mix'):
        terms.append('hoa mix'); text = re.sub(r'(?<!\w)(?:hoa\s+)?mix(?!\w)', ' ', text)
    if any(term in FLOWERS for term in terms) and re.search(r'\b(?:chi|thuan|only|pure|thoi)\b',text):
        pure=True
    if pure:
        terms.append(PURE_SPECIES)
        text=re.sub(r'\b(?:chi|thuan|only|pure|thoi)\b',' ',text)
    terms += [EXCLUDED_PREFIX+canonical for canonical in excluded]
    if pure or excluded:
        text=re.sub(r'\b(?:toi|muon|can|mot|co|loai)\b',' ',text)
    text=re.sub(r'[,;:!?]+',' ',text)
    terms += [word for word in text.split() if word not in _FILLER and word not in {'hoa', 'ngan', 'sach'}]
    return terms, lower, upper

def matches(terms, fields, *, flower=None, color=None):
    fields = tuple(fields)
    name = str(fields[0] or '') if fields else ''
    if flower is None: flower = fields[2] if len(fields) > 2 else ''
    if color is None: color = fields[4] if len(fields) > 4 else ''
    # Ordinary text and explicit palette searches need no species inference.
    # Avoid scanning every taxonomy alias for every row in a large catalog.
    needs_species = any(term in FLOWERS or term in ('hoa mix',PURE_SPECIES)
                        or term.startswith(EXCLUDED_PREFIX) for term in terms)
    species = product_species(name, flower) if needs_species else set()
    palette_terms = any(term in FLOWERS for term in terms) or len(terms)==1
    text = normalize(' '.join(str(field) for field in fields if field))
    words = re.findall(r'\w+', text)
    for term in terms:
        if term in FLOWERS:
            if term not in species: return False
        elif term.startswith(EXCLUDED_PREFIX):
            if term[len(EXCLUDED_PREFIX):] in species:return False
        elif term == PURE_SPECIES:
            taxonomy=product_taxonomy(name,flower,color)
            required={item for item in terms if item in FLOWERS}
            if (not species or not taxonomy['components'] or taxonomy['mixed'] or taxonomy['unclassified_components']
                    or required and species!=required):return False
        elif term == 'hoa mix':
            if len(species) < 2 and not _whole(normalize(str(flower or '') + ' ' + name), 'mix'): return False
        elif term.startswith('mau '):
            if not _whole(normalize(color), term[4:]): return False
        elif palette_terms and term in COLORS:
            if not _whole(normalize(color),term):return False
        elif not all(any(word.startswith(part) for word in words) for part in term.split()):
            return False
    return True


def query_intent(query):
    terms,minimum,maximum=parse_query(query)
    return {'terms':terms, 'required_species':[term for term in terms if term in FLOWERS],
            'excluded_species':[term[len(EXCLUDED_PREFIX):] for term in terms if term.startswith(EXCLUDED_PREFIX)],
            'pure_species':PURE_SPECIES in terms,
            'colors':[term[4:] for term in terms if term.startswith('mau ')]
                     +[term for term in terms if term in COLORS and
                       (len(terms)==1 or any(item in FLOWERS for item in terms))],
            'min_vnd':minimum,'max_vnd':maximum}


def matches_constraints(intent, fields, *, flower=None, color=None):
    """Shared hard species/color constraints for semantic and hybrid retrieval.

    A relevance score or model recommendation never grants an exemption. Date,
    stock, location and monetary constraints still run in their owning services.
    """
    terms=[*intent.get('required_species',()),
           *(EXCLUDED_PREFIX+value for value in intent.get('excluded_species',())),
           *('mau '+value for value in intent.get('colors',()))]
    if intent.get('pure_species'):terms.append(PURE_SPECIES)
    return matches(terms,fields,flower=flower,color=color)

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
                    label = FLOWER_LABELS[canonical]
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
