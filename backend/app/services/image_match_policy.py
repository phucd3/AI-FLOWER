"""Precision admission for local catalogue-image similarity, not species recognition."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import json, math, re


@dataclass(frozen=True)
class ImageMatchDecision:
    status: str
    matches: tuple
    reason: str


@lru_cache(maxsize=1)
def policy():
    from app.services.image_vector_store import WEIGHTS_SHA256
    value=json.loads(Path(__file__).with_name('image_match_policy.json').read_text(encoding='utf-8'))
    if (value.get('weights_sha256') != WEIGHTS_SHA256
            or value.get('holdout_false_positives') != 0 or value.get('holdout_queries',0)<1
            or not re.fullmatch('[0-9a-f]{64}',value.get('calibration_sha256',''))
            or not 0<value.get('minimum_similarity',0)<=1
            or not 0<value.get('minimum_gap',0)<=1):
        raise ValueError('Unqualified visual acceptance policy')
    return value


def accept_candidates(rows, *, image_sha256=None, limit=6):
    """Admit an evidenced image family, never fill a fixed number of slots.

    Multiple shops may publish the same public image; those rows form one
    family. A competing visually different image must be separated by the
    validation gap. All business eligibility runs before this function.
    """
    if image_sha256 is not None and not re.fullmatch('[0-9a-f]{64}',image_sha256):
        raise ValueError('Invalid query image fingerprint')
    if type(limit) is not int or not 1<=limit<=20:
        raise ValueError('Image result limit must be bounded')
    criteria=policy();groups={}
    for pid,similarity,fingerprint in rows:
        if (type(pid) is not int or pid<=0 or type(similarity) not in (int,float)
                or not math.isfinite(similarity) or not -1.001<=similarity<=1.001
                or not isinstance(fingerprint,str) or not re.fullmatch('[0-9a-f]{64}',fingerprint)):
            raise ValueError('Invalid indexed image candidate')
        group=groups.setdefault(fingerprint,{})
        group[pid]=max(group.get(pid,-1),min(1.,float(similarity)))
    order=sorted(groups,key=lambda key:(-max(groups[key].values()),key))
    if not order:
        return ImageMatchDecision('NO_MATCH',(),'no_eligible_indexed_image')
    top=order[0];score=max(groups[top].values())
    if score<criteria['minimum_similarity']:
        return ImageMatchDecision('NO_MATCH',(),'below_calibrated_similarity')
    runner=max(groups[order[1]].values()) if len(order)>1 else -1.
    if score-runner<criteria['minimum_gap']:
        return ImageMatchDecision('AMBIGUOUS',(),'insufficient_image_family_separation')
    matches=tuple((pid,value) for pid,value in sorted(groups[top].items(),key=lambda row:(-row[1],row[0]))
                  if value>=criteria['minimum_similarity'])[:limit]
    status='EXACT_MATCH' if image_sha256==top else 'HIGH_CONFIDENCE_SIMILAR'
    return ImageMatchDecision(status,matches,'matching_public_image_fingerprint' if status=='EXACT_MATCH'
                              else 'calibrated_image_family_similarity')


def _declared_tones(value):
    from app.services.catalog_search import normalize,COLOR_ALIASES,_whole
    color=normalize(value)
    aliases={**COLOR_ALIASES,'blue':'xanh duong','green':'xanh la'}
    for alias,canonical in aliases.items():
        color=re.sub(r'(?<!\w)'+re.escape(alias)+r'(?!\w)',canonical,color)
    declared={x for x in ('do','hong','trang','kem','vang','tim','cam') if _whole(color,x)}
    if _whole(color,'xanh la'):declared.add('green')
    if _whole(color,'xanh duong') or _whole(color,'xanh bien'):declared.add('blue')
    if _whole(color,'xanh') and not declared.intersection({'green','blue'}):declared.update({'green','blue'})
    return declared


def image_family_metadata_conflict(rows):
    """Reject contradictory current declarations for identical public pixels.

    This is a consistency boundary, not visual species/color recognition.
    Unknown metadata stays unknown; it must never establish flower purity.
    """
    from app.services.catalog_search import product_taxonomy,normalize,_whole
    species=set();tones=[];shapes=set();materials=set()
    if not isinstance(rows,list) or not rows:raise ValueError('Missing image family metadata')
    for row in rows:
        if not isinstance(row,dict) or any(value is not None and not isinstance(value,str)
            for key,value in row.items() if key in {'flower_type','color','category','material_type'}):
            raise ValueError('Invalid image family metadata')
        taxonomy=product_taxonomy('',row.get('flower_type'),row.get('color') or '')
        if taxonomy['species']:species.add(tuple(taxonomy['species']))
        declared=_declared_tones(row.get('color'))
        if declared:tones.append(declared)
        category=normalize(row.get('category'))
        shape={canonical for canonical,aliases in {
            'bouquet':('bo hoa','hoa bo','bouquet'),'basket':('gio hoa','hoa gio','basket'),
            'box':('hop hoa','hoa hop','flower box'),'vase':('binh hoa','hoa binh','vase'),
            'plant':('chau hoa','hoa chau','potted plant'),
            'stand':('ke hoa','hoa ke','lang hoa','flower stand')}.items()
            if any(_whole(category,alias) for alias in aliases)}
        if shape:shapes.add(tuple(sorted(shape)))
        material=row.get('material_type')
        if material in {'FRESH','WAX','DRIED','ARTIFICIAL','GIFT'}:materials.add(material)
    if len(species)>1:return 'conflicting_declared_flower_composition'
    if any(a.isdisjoint(b) for i,a in enumerate(tones) for b in tones[i+1:]):
        return 'conflicting_declared_color'
    if len(shapes)>1:return 'conflicting_declared_arrangement'
    if len(materials)>1:return 'conflicting_declared_material'
    return None


def image_family_metadata_reason(rows):
    """Require minimal declared flower/color evidence, without visual inference.

    Compatible duplicates remain separate offers. Optional material/category is
    not inferred. Unknown evidence withholds a family rather than making its
    otherwise eligible rows look verified merely because the photo matches.
    """
    from app.services.catalog_search import product_taxonomy
    conflict=image_family_metadata_conflict(rows)
    if conflict:return conflict
    if any(not product_taxonomy('',row.get('flower_type'),'')['species']
           or not _declared_tones(row.get('color')) for row in rows):
        return 'insufficient_declared_flower_or_color'
    return None
