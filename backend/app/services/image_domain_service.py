"""Reject-aware local-image domain admission, independent of catalog cosine.

Only transient user vectors enter this module. They are untrusted observations,
not server proof that an uploaded pixel image produced those values. Auth/RBAC,
rate limits and all catalog/business filters remain independent.
"""
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import json,math
WEIGHTS_SHA256='03e61be280fb24114facd87a1e1e6b2b654aad49845686da2f930c72740914aa'

def _vector(value):
    if (not isinstance(value,(list,tuple)) or len(value)!=768
        or any(type(x) not in (int,float) or not math.isfinite(x) for x in value)
        or abs(math.hypot(*value)-1)>.001):raise ValueError('Invalid local image vector')

@dataclass(frozen=True)
class DomainDecision:
    status:str
    reason:str

@lru_cache(maxsize=1)
def prototypes():
    path=Path(__file__).with_name('image_domain_prototypes.json')
    raw=path.read_bytes();value=json.loads(raw)
    if (value.get('image_weights_sha256')!=WEIGHTS_SHA256 or value.get('dimensions')!=768
        or value.get('shared_output')!='pooler_output'):raise ValueError('Incompatible domain prototype namespace')
    for row in value['prototypes']:
        if row['domain'] not in ('IN_DOMAIN','OUT_OF_DOMAIN'):_invalid()
        _vector(row['vector'])
    if {row['domain'] for row in value['prototypes']}!={'IN_DOMAIN','OUT_OF_DOMAIN'}:_invalid()
    return value,sha256(raw).hexdigest()

def _invalid():raise ValueError('Invalid image domain policy')

def domain_scores(vector):
    _vector(vector)
    value,_=prototypes();scores={key:-1. for key in ('IN_DOMAIN','OUT_OF_DOMAIN')}
    for row in value['prototypes']:
        score=math.fsum(x*y for x,y in zip(vector,row['vector']))
        scores[row['domain']]=max(scores[row['domain']],score)
    return scores['IN_DOMAIN'],scores['OUT_OF_DOMAIN']

def decision_from_scores(positive,negative,policy):
    # A margin means relative semantic support, never probability or flower count.
    if not all(type(x) in (int,float) and math.isfinite(x) and -1<=x<=1 for x in (positive,negative)):_invalid()
    if negative-positive>=policy['minimum_negative_gap']:
        return DomainDecision('OUT_OF_DOMAIN','unrelated_semantic_content')
    if positive>=policy['minimum_positive_similarity'] and positive-negative>=policy['minimum_positive_gap']:
        return DomainDecision('IN_DOMAIN','flower_related_semantic_support')
    return DomainDecision('AMBIGUOUS','insufficient_flower_domain_evidence')

def classify_image_domain(vector):
    try:
        policy=json.loads(Path(__file__).with_name('image_domain_policy.json').read_text(encoding='utf8'))
        _,digest=prototypes()
        if policy.get('prototype_sha256')!=digest or policy.get('qualified') is not True:
            return DomainDecision('AMBIGUOUS','domain_classifier_not_qualified')
        holdout=policy.get('holdout',{});validation=policy.get('validation',{})
        if (holdout.get('false_acceptances')!=0 or validation.get('false_acceptances')!=0
            or type(holdout.get('positive_acceptance')) not in (float,int) or holdout['positive_acceptance']<.8
            or not holdout.get('positive_images') or not holdout.get('negative_images')
            or not policy.get('evaluation_sha256') or not policy.get('manifest_sha256')):
            return DomainDecision('AMBIGUOUS','domain_classifier_not_qualified')
        for key in ('minimum_positive_similarity','minimum_positive_gap','minimum_negative_gap'):
            if type(policy.get(key)) not in (int,float) or not 0<policy[key]<1:_invalid()
        return decision_from_scores(*domain_scores(vector),policy)
    except (OSError,ValueError,KeyError,TypeError):
        return DomainDecision('AMBIGUOUS','domain_classifier_unavailable')
