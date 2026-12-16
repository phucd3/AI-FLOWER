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
