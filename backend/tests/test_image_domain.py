import json
from pathlib import Path
import pytest
from app.services import image_domain_service as domain

POLICY=dict(minimum_positive_similarity=.2,minimum_positive_gap=.02,minimum_negative_gap=.02)

def test_domain_does_not_use_catalog_similarity_or_color():
 assert domain.decision_from_scores(.3,.4,POLICY).status=='OUT_OF_DOMAIN'
 assert domain.decision_from_scores(.3,.299,POLICY).status=='AMBIGUOUS'
 assert domain.decision_from_scores(.1,.01,POLICY).status=='AMBIGUOUS'
 assert domain.decision_from_scores(.4,.3,POLICY).status=='IN_DOMAIN'

@pytest.mark.parametrize('value',[float('nan'),float('inf'),True,2,-2])
def test_nonfinite_or_invalid_semantic_evidence_rejected(value):
 with pytest.raises(ValueError):domain.decision_from_scores(value,.1,POLICY)

def test_prototype_namespace_and_both_domain_groups_are_bound():
 pack,digest=domain.prototypes()
 policy=json.loads(Path(domain.__file__).with_name('image_domain_policy.json').read_text(encoding='utf8'))
 assert digest==policy['prototype_sha256']
 assert {row['domain'] for row in pack['prototypes']}=={'IN_DOMAIN','OUT_OF_DOMAIN'}
 assert len(pack['prototypes'])>=40


def test_unqualified_classifier_must_not_claim_out_of_domain(monkeypatch):
 monkeypatch.setattr(domain,'prototypes',lambda:({},'not-current-hash'))
 assert domain.classify_image_domain([1.]+[0.]*767).status=='AMBIGUOUS'


@pytest.mark.parametrize(
    ('change', 'expected_status', 'expected_reason'),
    [
        ('lf', 'IN_DOMAIN', 'flower_related_semantic_support'),
        ('crlf', 'AMBIGUOUS', 'domain_classifier_not_qualified'),
        ('changed', 'AMBIGUOUS', 'domain_classifier_not_qualified'),
        ('missing_prototypes', 'AMBIGUOUS', 'domain_classifier_unavailable'),
        ('missing_policy', 'AMBIGUOUS', 'domain_classifier_unavailable'),
        ('wrong_checksum', 'AMBIGUOUS', 'domain_classifier_not_qualified'),
    ],
)
def test_image_domain_integrity_is_identical_on_windows_and_linux(
    monkeypatch, tmp_path, change, expected_status, expected_reason,
):
    policy_path = tmp_path / 'image_domain_policy.json'
    prototype_path = tmp_path / 'image_domain_prototypes.json'
    source = Path(domain.__file__).parent
    policy = json.loads((source / policy_path.name).read_bytes())
    raw = (source / prototype_path.name).read_bytes()
    assert b'\r' not in raw
    if change == 'crlf':
        raw = raw.replace(b'\n', b'\r\n')
    elif change == 'changed':
        pack = json.loads(raw)
        pack['prototypes'].reverse()
        raw = (json.dumps(pack) + '\n').encode()
    elif change == 'wrong_checksum':
        policy['prototype_sha256'] = '0' * 64
    if change != 'missing_prototypes':
        prototype_path.write_bytes(raw)
    if change != 'missing_policy':
        policy_path.write_text(json.dumps(policy), encoding='utf-8', newline='\n')

    monkeypatch.setattr(domain, '__file__', str(tmp_path / 'image_domain_service.py'))
    monkeypatch.setattr(domain, 'domain_scores', lambda vector: (0.9, 0.1))
    domain.prototypes.cache_clear()
    try:
        decision = domain.classify_image_domain([1.] + [0.] * 767)
        assert (decision.status, decision.reason) == (expected_status, expected_reason)
    finally:
        domain.prototypes.cache_clear()


def test_strict_image_input_rejects_mime_spoof_and_low_quality_without_domain_claim():
 from io import BytesIO
 from PIL import Image
 from app.services.image_search_service import validate_search_image,ImageSearchError
 out=BytesIO();Image.new('RGB',(64,64),'red').save(out,format='PNG');raw=out.getvalue()
 assert validate_search_image(raw,'image/png')['status']=='LOW_QUALITY_IMAGE'
 with pytest.raises(ImageSearchError):validate_search_image(raw,'image/jpeg')
 with pytest.raises(ImageSearchError):validate_search_image(b'not an image','image/png')
 out=BytesIO();Image.new('RGB',(20,20)).save(out,format='PNG')
 assert validate_search_image(out.getvalue(),'image/png')['reason']=='resolution_too_low'


def test_extreme_aspect_ratio_is_low_quality_instead_of_division_by_zero():
 from io import BytesIO
 from PIL import Image
 from app.services.image_search_service import validate_search_image
 out=BytesIO();Image.linear_gradient('L').resize((48,6400)).save(out,format='PNG')
 assert validate_search_image(out.getvalue(),'image/png')['status']=='LOW_QUALITY_IMAGE'
