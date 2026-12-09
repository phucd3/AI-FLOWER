"""Provider contract tests use synthetic metadata, never paid or real inference."""

from base64 import b64decode
from io import BytesIO
import json
import sys

from PIL import Image
import pytest

from app.config import settings
from app.services import embedding_service, generation_provider
from app.services.intent_model import CardMessageDraft, IntentModelError, IntentQuotaError
from app.services.openrouter_free import API, OpenRouterFreeProvider, _zero_pricing
from test_vision_customer_core import attributes, photo


MODEL = "nvidia/nemotron-3.5-super-vl:free"


def provider(**changes):
    return OpenRouterFreeProvider(MODEL, "fixture-key", allowed_models={MODEL}, public_inputs_only=True, **changes)


def mock_transport(monkeypatch, client, *, price="0", endpoint_price="0", response_changes=None, endpoint_changes=None, zdr_entries=None):
    calls = []
    def open_(request, timeout):
        calls.append(request)
        if request.full_url == API + "/models":
            assert request.get_header("Authorization") is None and request.data is None
            body = {"data": [{"id": MODEL, "architecture": {"input_modalities": ["text", "image"]},
                              "pricing": {"prompt": price, "completion": "0"}}]}
        elif request.full_url == API + '/endpoints/zdr':
            assert request.get_header('Authorization') is None and request.data is None
            body = {'data': zdr_entries}
        elif request.full_url.endswith("/endpoints"):
            assert request.get_header("Authorization") is None and request.data is None
            endpoint = {"tag": "nvidia", "pricing": {"prompt": endpoint_price, "completion": "0"},
                        "supported_parameters": ["response_format", "structured_outputs", "reasoning"]}
            endpoint.update(endpoint_changes or {})
            body = {"data": {"endpoints": [endpoint]}}
        else:
            assert request.full_url == "https://openrouter.ai/api/v1/chat/completions"
            assert request.get_header("Authorization") == "Bearer fixture-key"
            assert timeout == 20
            body = {"model": MODEL, "usage": {"cost": 0, "prompt_tokens": 100, "completion_tokens": 50},
                    "choices": [{"finish_reason": "stop", "message": {"content": attributes().model_dump_json()}}]}
            body.update(response_changes or {})
        return BytesIO(json.dumps(body).encode())
    monkeypatch.setattr(client.opener, "open", open_)
    return calls


def test_public_licensed_benchmark_request_is_zero_price_no_fallback_sanitized_and_structured(monkeypatch):
    client = provider()
    calls = mock_transport(monkeypatch, client)
    result = client.analyze_evaluation_image(photo(), "image/png")
    assert result.primary_species == "rose" and len(calls) == 3
    payload = json.loads(calls[-1].data)
    routing = payload["provider"]
    assert routing["max_price"] == {"prompt": 0, "completion": 0, "request": 0, "image": 0}
    assert routing["allow_fallbacks"] is False and routing["require_parameters"] is True
    assert routing["only"] == ["nvidia"] and routing["ignore"] == ["openai"]
    assert "models" not in payload and "tools" not in payload
    assert payload["response_format"]["json_schema"]["strict"] is True
    assert payload["reasoning"] == {"enabled": False}
    url = payload["messages"][1]["content"][0]["image_url"]["url"]
    clean = b64decode(url.split(",", 1)[1])
    assert b"fixture-address-and-owner" not in clean
    with Image.open(BytesIO(clean)) as image:
        assert image.format == "JPEG" and image.size == (768, 256) and not image.getexif()
    assert client.last_usage == {"prompt_tokens": 100, "completion_tokens": 50}


@pytest.mark.parametrize("price", ["0.001", "NaN", "Infinity", None, "-1", "invalid"])
def test_nonzero_or_unverifiable_model_price_blocks_before_any_prompt_upload(monkeypatch, price):
    client = provider()
    calls = mock_transport(monkeypatch, client, price=price)
    with pytest.raises(IntentModelError):
        client.analyze_evaluation_image(photo(), "image/png")
    assert all(call.data is None for call in calls)


@pytest.mark.parametrize("changes", [dict(endpoint_price="0.1"), dict(endpoint_changes={"tag": "openai"}),
    dict(endpoint_changes={"supported_parameters": []}), dict(endpoint_changes={"supported_parameters": [None]})])
def test_endpoint_price_capability_and_provider_allowlist_fail_closed(monkeypatch, changes):
    client = provider()
    calls = mock_transport(monkeypatch, client, **changes)
    with pytest.raises(IntentModelError):
        client.analyze_evaluation_image(photo(), "image/png")
    assert all(call.data is None for call in calls)


@pytest.mark.parametrize("changes", [dict(model="paid/model"), dict(usage={"cost": 0.1}), dict(usage={}),
    dict(choices=[]), dict(choices=["bad"]), dict(choices=[{"finish_reason": "length"}]),
    dict(choices=[{"finish_reason": "stop", "message": {"content": "{not-json}"}}])])
def test_nonzero_missing_cost_substitution_truncation_and_bad_output_are_not_accepted_or_retried(monkeypatch, changes):
    client = provider()
    calls = mock_transport(monkeypatch, client, response_changes=changes)
    with pytest.raises(IntentModelError):
        client.analyze_evaluation_image(photo(), "image/png")
    assert len([call for call in calls if call.data is not None]) == 1


def test_nvidia_trial_never_accepts_customer_private_uploads_even_with_consent_allowlist():
    with pytest.raises(IntentModelError, match="private"):
        OpenRouterFreeProvider(MODEL, "fixture", allowed_models={MODEL}, private_provider_slugs={"nvidia"})


@pytest.mark.parametrize("slug", ["nvidia", "nvidia-trial"])
def test_non_nvidia_model_cannot_route_private_inputs_to_nvidia_trial_endpoint(slug):
    model = "qwen/example-vl:free"
    with pytest.raises(IntentModelError, match="NVIDIA"):
        OpenRouterFreeProvider(model, "fixture", allowed_models={model}, private_provider_slugs={slug})


@pytest.mark.parametrize("model", ["openai/gpt-example:free", "qwen/paid-vl", "openrouter/auto", "https://evil.example/model:free"])
def test_paid_automatic_openai_and_unreviewed_ids_are_never_constructed(model):
    with pytest.raises(IntentModelError):
        OpenRouterFreeProvider(model, "fixture", allowed_models={model}, public_inputs_only=True)


def test_retired_qwen_metadata_is_unavailable_without_inventing_quality(monkeypatch):
    model = "qwen/qwen2.5-vl-32b-instruct:free"
    client = OpenRouterFreeProvider(model, "fixture", allowed_models={model}, public_inputs_only=True)
    calls = mock_transport(monkeypatch, client)
    with pytest.raises(IntentModelError, match="unavailable"):
        client.analyze_evaluation_image(photo(), "image/png")
    assert len(calls) == 1 and calls[0].data is None


def test_commercial_gemini_generation_and_embedding_require_verified_free_eligibility(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    monkeypatch.setattr(settings, "ai_generation_provider", "gemini")
    monkeypatch.setattr(settings, "ai_gemini_free_tier_verified", False)
    with pytest.raises(IntentModelError, match="free eligibility"):
        generation_provider.configured_generation_provider()
    assert embedding_service.configured_embedding_provider() is None


def test_customer_openrouter_requires_verified_strict_account_zdr_before_any_network(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "commercial_live")
    monkeypatch.setattr(settings, "ai_generation_provider", "openrouter_free")
    monkeypatch.setattr(settings, "ai_openrouter_production_terms_verified", True)
    monkeypatch.setattr(settings, "ai_openrouter_zdr_only_verified", False)
    with pytest.raises(IntentModelError, match="ZDR"):
        generation_provider.configured_generation_provider()


def test_zero_pricing_requires_all_price_components_zero():
    assert _zero_pricing({"prompt": "0", "completion": "0", "request": "0", "image": "0"})
    assert not _zero_pricing({"prompt": "0", "completion": "0", "image": "0.001"})


def test_json_object_mode_is_explicit_public_only_and_still_validates_strict_schema(monkeypatch):
    client = provider(structured_mode="json_object")
    calls = mock_transport(monkeypatch, client, endpoint_changes={"supported_parameters": ["response_format"]})
    assert client.analyze_evaluation_image(photo(), "image/png").primary_species == "rose"
    payload=json.loads(calls[-1].data)
    assert payload["response_format"] == {"type":"json_object"}
    assert 'JSON Schema' in payload['messages'][0]['content']
    assert 'red, pink, white, yellow, purple, orange, blue, green' in payload['messages'][0]['content']
    assert payload['provider']['max_price']['prompt'] == 0 and payload['provider']['allow_fallbacks'] is False
    model='google/example:free'
    with pytest.raises(IntentModelError,match='public research'):
        OpenRouterFreeProvider(model,'fixture',allowed_models={model},private_provider_slugs={'private'},structured_mode='json_object')


def test_new_json_schema_requires_every_observation_explicitly(monkeypatch):
    client=provider()
    calls=mock_transport(monkeypatch,client)
    client.analyze_evaluation_image(photo(),'image/png')
    schema=json.loads(calls[-1].data)['response_format']['json_schema']['schema']
    assert set(schema['required']) == set(schema['properties'])


@pytest.mark.parametrize('changes', [None, {}, {'safety_retention': True}, {'safety_retention': None},
    {'model_id':'different/model:free'}, {'tag':'another'}, {'pricing':{'prompt':'0.01','completion':'0'}}])
def test_private_input_requires_current_model_endpoint_strict_zdr_and_zero_price(monkeypatch, changes):
    model='qwen/reviewed-vl:free'
    monkeypatch.setattr(sys.modules[__name__], 'MODEL', model)
    client=OpenRouterFreeProvider(model,'fixture-key',allowed_models={model},private_provider_slugs={'private'})
    entry={'model_id':model,'tag':'private','safety_retention':False,'pricing':{'prompt':'0','completion':'0'}}
    if changes is None:
        entries=[]
    else:
        entry.update(changes)
        if changes=={}:entry.pop('safety_retention')
        entries=[entry]
    calls=mock_transport(monkeypatch,client,endpoint_changes={'tag':'private'},zdr_entries=entries)
    with pytest.raises(IntentModelError):
        client.analyze_evaluation_image(photo(),'image/png')
    assert all(call.data is None for call in calls)


def test_verified_private_endpoint_sets_zdr_and_no_collection_without_paid_fallback(monkeypatch):
    model='qwen/reviewed-vl:free'
    monkeypatch.setattr(sys.modules[__name__], 'MODEL', model)
    client=OpenRouterFreeProvider(model,'fixture-key',allowed_models={model},private_provider_slugs={'private'})
    entry={'model_id':model,'tag':'private','safety_retention':False,'pricing':{'prompt':'0','completion':'0'}}
    calls=mock_transport(monkeypatch,client,endpoint_changes={'tag':'private'},zdr_entries=[entry])
    assert client.analyze_evaluation_image(photo(),'image/png').primary_species=='rose'
    assert len(calls)==4
    payload=json.loads(calls[-1].data)
    assert payload['provider']['zdr'] is True and payload['provider']['data_collection']=='deny'
    assert payload['provider']['only']==['private'] and payload['provider']['allow_fallbacks'] is False


def test_mandatory_reasoning_free_model_keeps_bounded_room_for_complete_schema(monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], 'MODEL', 'meta/muse-ember-1.1:free')
    client = provider()
    calls = mock_transport(monkeypatch, client, endpoint_changes={'tag': 'meta'})
    assert client.analyze_evaluation_image(photo(), 'image/png').primary_species == 'rose'
    payload = json.loads(calls[-1].data)
    assert payload['reasoning'] == {'effort': 'minimal', 'exclude': True}
    assert payload['max_tokens'] == 2048
    assert payload['provider']['max_price']['prompt'] == 0
    assert payload['provider']['allow_fallbacks'] is False


def test_commercial_openrouter_requires_reviewed_production_terms_before_any_network(monkeypatch):
    monkeypatch.setattr(settings, 'app_env', 'commercial_live')
    monkeypatch.setattr(settings, 'ai_generation_provider', 'openrouter_free')
    monkeypatch.setattr(settings, 'ai_openrouter_production_terms_verified', False)
    with pytest.raises(IntentModelError, match='Production provider terms'):
        generation_provider.configured_generation_provider(public_inputs_only=True)


def test_nvidia_trial_cannot_be_enabled_for_production_public_prompts():
    with pytest.raises(IntentModelError, match='evaluation-only'):
        provider(production_use=True)


def test_other_models_cannot_route_public_production_inputs_to_nvidia(monkeypatch):
    # A different model ID cannot bypass endpoint production restrictions.
    client = provider()
    client.production_use = True
    calls = mock_transport(monkeypatch, client)
    with pytest.raises(IntentModelError, match='eligible'):
        client.analyze_evaluation_image(photo(), 'image/png')
    assert all(call.data is None for call in calls)


def test_response_must_explicitly_include_all_observation_fields(monkeypatch):
    payload = attributes().model_dump(mode='json')
    del payload['primary_species']
    client = provider()
    mock_transport(monkeypatch, client, response_changes={
        'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(payload)}}]})
    with pytest.raises(IntentModelError, match='structured response'):
        client.analyze_evaluation_image(photo(), 'image/png')


@pytest.mark.parametrize('message,valid', [('Chúc bạn luôn hạnh ph', False), ('Chúc bạn luôn hạnh phúc!', True)])
def test_complete_vietnamese_card_sentence_required_even_when_provider_claims_stop(monkeypatch, message, valid):
    client = provider(timeout_seconds=20)
    calls = mock_transport(monkeypatch, client, response_changes={
        'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({'message': message})}}]})
    if valid:
        assert client._generate(CardMessageDraft, 'Viết thiệp', [{'text': 'sinh nhật'}]).message == message
    else:
        with pytest.raises(IntentModelError, match='structured response'):
            client._generate(CardMessageDraft, 'Viết thiệp', [{'text': 'sinh nhật'}])
    assert len([call for call in calls if call.data is not None]) == 1
