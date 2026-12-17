import json
from pathlib import Path
import pytest
from app.services.image_match_policy import accept_candidates, policy


def test_one_exact_image_family_excludes_unrelated_top_k_and_allows_other_shops():
    result=accept_candidates([(1,1.,'1'*64),(7,1.,'1'*64),(2,.91,'2'*64),(3,.88,'3'*64)],image_sha256='1'*64)
    assert result.status=='EXACT_MATCH' and [pid for pid,_ in result.matches]==[1,7]


def test_similarity_below_absolute_threshold_does_not_fill_result_slots():
    result=accept_candidates([(1,policy()['minimum_similarity']-.001,'1'*64),(2,.5,'2'*64)])
    assert result.status=='NO_MATCH' and not result.matches


def test_competing_families_with_insufficient_gap_ask_for_clarification():
    result=accept_candidates([(1,.99,'1'*64),(2,.99-policy()['minimum_gap']/2,'2'*64)])
    assert result.status=='AMBIGUOUS' and not result.matches


def test_identity_fingerprint_cannot_promote_low_score_or_override_competing_image():
    assert not accept_candidates([(1,.4,'1'*64)],image_sha256='1'*64).matches
    assert accept_candidates([(1,.99,'1'*64),(2,.98,'2'*64)],image_sha256='1'*64).status=='AMBIGUOUS'


@pytest.mark.parametrize('score',[float('nan'),float('inf'),True,-2,2])
def test_invalid_score_is_not_a_confidence(score):
    with pytest.raises(ValueError):accept_candidates([(1,score,'1'*64)])


def test_calibration_policy_is_bound_to_holdout_receipt_and_disjoint_source_families():
    report=Path(__file__).with_name('fixtures')/'image_match_calibration.json'
    from hashlib import sha256
    assert sha256(report.read_bytes()).hexdigest()==policy()['calibration_sha256']
    value=json.loads(report.read_text())
    assert not set(value['validation_groups'])&set(value['holdout_groups'])
    for row in value['observations']:
        if row['relevant']:
            assert row['relevant'] in value[row['split']+'_groups']
    assert value['validation']['false_positives']==value['holdout']['false_positives']==0


def test_result_limit_keeps_distinct_merchant_product_ids_in_same_photo_family():
    rows=[(pid,1.,'a'*64) for pid in range(1,9)]
    result=accept_candidates(rows,image_sha256='a'*64,limit=6)
    assert result.status=='EXACT_MATCH'
    assert [pid for pid,_ in result.matches]==[1,2,3,4,5,6]
