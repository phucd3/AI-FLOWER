"""OpenRouter-only zero-price adapter. No SDK, OpenAI endpoint, tools or retries.

Public model/endpoints metadata is checked before sending ANY prompt or image.
Customer uploads require reviewed private provider slugs and privacy filters;
NVIDIA trial endpoints explicitly forbid personal data and are never eligible.
Only explicitly classified public catalog inputs/research may allow logging.
"""

from decimal import Decimal, InvalidOperation
from http.client import IncompleteRead
import json
import re
from time import perf_counter
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, build_opener

from pydantic import BaseModel, ValidationError

from app.services.embedding_service import NoEmbeddingRedirect
from app.services.intent_model import FlowerVision, GeminiIntentProvider, IntentModelError, IntentQuotaError, _retry_after_seconds


API = "https://openrouter.ai/api/v1"


def _zero_pricing(pricing):
    if not isinstance(pricing, dict) or not {"prompt", "completion"} <= pricing.keys():
        return False
    try:
        return all(Decimal(str(value)).is_finite() and Decimal(str(value)) == 0 for value in pricing.values())
    except (InvalidOperation, ValueError, TypeError):
        return False


class OpenRouterFreeProvider(GeminiIntentProvider):
    provider_name = "openrouter"

    def __init__(self, model, api_key, *, allowed_models, private_provider_slugs=(),
                 public_inputs_only=False, timeout_seconds=4, vision_timeout_seconds=20,
                 structured_mode="json_schema", production_use=False):
        if (not re.fullmatch(r"(?!openai/)[a-z0-9-]+/[a-z0-9._-]+:free", model)
                or model not in allowed_models or not api_key
                or not 0 < timeout_seconds <= 20 or not 0 < vision_timeout_seconds <= 20):
            raise IntentModelError("Unreviewed zero-price provider configuration", code="free_model_unverified")
        if not public_inputs_only and (not private_provider_slugs or model.startswith("nvidia/")):
            raise IntentModelError("No reviewed private zero-price endpoint", code="private_endpoint_unavailable")
        if production_use and model.startswith('nvidia/'):
            raise IntentModelError('NVIDIA free trial is evaluation-only', code='production_terms_unverified')
        if any(not re.fullmatch(r"[a-z0-9-]+", slug) or slug == "openai" for slug in private_provider_slugs):
            raise IntentModelError("Invalid private endpoint allowlist", code="private_endpoint_unavailable")
        if not public_inputs_only and any(slug == "nvidia" or slug.startswith("nvidia-") for slug in private_provider_slugs):
            raise IntentModelError("NVIDIA trial endpoints cannot receive private inputs", code="private_endpoint_unavailable")
        if structured_mode not in {"json_schema", "json_object"} or structured_mode == "json_object" and not public_inputs_only:
            raise IntentModelError("JSON object mode is restricted to public research", code="structured_mode_unavailable")
        self.model, self.api_key = model, api_key
        self.timeout_seconds, self.vision_timeout_seconds = timeout_seconds, vision_timeout_seconds
        self.vision_max_edge = 768
        self.public_inputs_only = public_inputs_only
        self.production_use = production_use
        self.private_provider_slugs = tuple(sorted(private_provider_slugs))
        self.structured_mode = structured_mode
        self.opener = build_opener(NoEmbeddingRedirect())
        self.last_usage, self.last_request_metrics = {}, {}

    def _json(self, request, timeout, bound):
        try:
            with self.opener.open(request, timeout=timeout) as response:
                raw = response.read(bound + 1)
            if len(raw) > bound:
                raise IntentModelError("Provider response exceeded limit", code="response_size")
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError
            return data
        except HTTPError as error:
            if error.code == 429:
                raise IntentQuotaError(_retry_after_seconds(error.headers.get("Retry-After") if error.headers else None)) from None
            raise IntentModelError("OpenRouter request unavailable", code="http_error", http_status=error.code) from None
        except (URLError, OSError, TimeoutError, IncompleteRead):
            raise IntentModelError("OpenRouter transport unavailable", code="transport") from None
        except (ValueError, RecursionError):
            raise IntentModelError("OpenRouter returned invalid JSON", code="envelope_json") from None

    def _verified_endpoints(self, image):
        # No auth or input data accompanies public metadata GETs. No metadata
        # cache can outlive a pricing or privacy change between requests.
        model_list = self._json(Request(API + "/models"), 4, 4 * 1024 * 1024).get("data")
        if not isinstance(model_list, list):
            raise IntentModelError("Unavailable model metadata", code="free_model_unverified")
        matches = [item for item in model_list if isinstance(item, dict) and item.get("id") == self.model]
        if len(matches) != 1 or not _zero_pricing(matches[0].get("pricing")):
            raise IntentModelError("Model is unavailable or not zero-price", code="free_model_unverified")
        model = matches[0]
        architecture = model.get("architecture")
        if not isinstance(architecture, dict) or (image and "image" not in architecture.get("input_modalities", [])):
            raise IntentModelError("Image input unavailable", code="image_unsupported")
        endpoint_data = self._json(Request(API + "/models/" + quote(self.model, safe="/:") + "/endpoints"),
                                   4, 1024 * 1024).get("data")
        endpoints = endpoint_data.get("endpoints") if isinstance(endpoint_data, dict) else None
        private_zdr = set()
        if not self.public_inputs_only:
            # Account ZDR is necessary but does not establish endpoint policy.
            # The official registry also lists Safety Retention endpoints; an
            # explicit false is required before any private prompt/image upload.
            registry = self._json(Request(API + '/endpoints/zdr'), 4, 4 * 1024 * 1024).get('data')
            if not isinstance(registry, list):
                raise IntentModelError('Unavailable strict ZDR metadata', code='private_endpoint_unavailable')
            private_zdr = {row.get('tag') for row in registry if isinstance(row, dict)
                           and row.get('model_id') == self.model and row.get('safety_retention') is False
                           and isinstance(row.get('tag'), str) and _zero_pricing(row.get('pricing'))}
        eligible = []
        for endpoint in endpoints if isinstance(endpoints, list) else []:
            if not isinstance(endpoint, dict) or not _zero_pricing(endpoint.get("pricing")):
                continue
            slug = endpoint.get("tag")
            supported = endpoint.get("supported_parameters", [])
            if (not isinstance(slug, str) or not re.fullmatch(r"[a-z0-9-]+", slug) or slug == "openai"
                    or not isinstance(supported, list) or any(not isinstance(item, str) for item in supported)
                    or "response_format" not in supported
                    or self.structured_mode == "json_schema" and "structured_outputs" not in supported):
                continue
            if not self.public_inputs_only and slug not in self.private_provider_slugs:
                continue
            if not self.public_inputs_only and slug not in private_zdr:
                continue
            if not self.public_inputs_only and (slug == "nvidia" or slug.startswith("nvidia-")):
                continue
            if self.production_use and (slug == 'nvidia' or slug.startswith('nvidia-')):
                continue
            eligible.append(slug)
        if not eligible:
            raise IntentModelError("No eligible zero-price endpoint", code="free_endpoint_unavailable")
        return sorted(set(eligible))

    def _generate[Result: BaseModel](self, schema: type[Result], instructions: str, parts: list[dict]) -> Result:
        self.last_usage, self.last_request_metrics = {}, {}
        has_image = any("inlineData" in part for part in parts)
        endpoints = self._verified_endpoints(has_image)
        output_schema = schema.model_json_schema()
        # New provider payloads require explicit null/empty observations, while
        # the Pydantic model still reads legacy Academic records with defaults.
        output_schema["required"] = list(output_schema.get("properties", {}))
        if schema is FlowerVision:
            instructions += (
                " Xuất đầy đủ mọi trường. tones chỉ ghi màu cánh hoa nhìn thấy rõ, không lấy màu lá/nền/giấy gói. "
                "Dùng đúng mã màu red, pink, white, yellow, purple, orange, blue, green; "
                "nếu không xác định được mới để []. Không suy màu từ tên loài."
            )
        if schema.__name__ == 'CardMessageDraft':
            instructions += ' Chỉ viết một hoặc hai câu hoàn chỉnh, dưới 160 ký tự và kết thúc bằng dấu câu. Không cắt dở từ.'
        if self.structured_mode == "json_object":
            instructions += " Chỉ trả một JSON object hợp lệ theo JSON Schema này, không markdown: " + json.dumps(output_schema, ensure_ascii=False)
        content = []
        for part in parts:
            if "inlineData" in part:
                image = part["inlineData"]
                if image.get("mimeType") != "image/jpeg":
                    raise IntentModelError("Unsanitized provider input", code="image_invalid")
                content.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + image["data"]}})
            elif "text" in part:
                content.append({"type": "text", "text": part["text"]})
        provider = {"only": endpoints, "allow_fallbacks": False, "require_parameters": True,
                    "ignore": ["openai"], "max_price": {"prompt": 0, "completion": 0, "request": 0, "image": 0},
                    "data_collection": "allow" if self.public_inputs_only else "deny",
                    "zdr": not self.public_inputs_only}
        payload = {"model": self.model, "messages": [{"role": "system", "content": instructions},
                    {"role": "user", "content": content}], "temperature": 0, "max_tokens": 1024,
                    "stream": False, "provider": provider,
                    "response_format": ({"type": "json_schema", "json_schema": {
                        "name": schema.__name__, "strict": True, "schema": output_schema}}
                        if self.structured_mode == "json_schema" else {"type": "json_object"})}
        if self.model.startswith("nvidia/nemotron-3.5-super-vl"):
            payload["reasoning"] = {"enabled": False}
        if self.model == 'meta/muse-ember-1.1:free':
            # This model mandates reasoning; its default max effort consumed
            # the whole bounded output and returned length/null in real trials.
            # Minimal effort is explicitly supported. Incomplete output still
            # fails below; this never retries or changes models/pricing caps.
            payload['reasoning'] = {'effort': 'minimal', 'exclude': True}
            payload['max_tokens'] = 2048
        request = Request(API + "/chat/completions", data=json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.api_key})
        start = perf_counter()
        envelope = self._json(request, self.vision_timeout_seconds if schema is FlowerVision else self.timeout_seconds, 65_536)
        self.last_request_metrics = {"request_bytes": len(request.data), "total_ms": round((perf_counter() - start) * 1000, 3)}
        if envelope.get("model") != self.model:
            raise IntentModelError("Unexpected model substitution", code="model_substitution")
        try:
            usage = envelope.get("usage", {})
            if not isinstance(usage, dict) or Decimal(str(usage.get("cost"))) != 0:
                raise ValueError
            choices = envelope["choices"]
            if (not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict)
                    or choices[0].get("finish_reason") != "stop"):
                raise ValueError
            message = choices[0]["message"]
            if not isinstance(message, dict) or message.get("tool_calls") or not isinstance(message.get("content"), str):
                raise ValueError
            self.last_usage = {key: value for key, value in usage.items()
                               if key in {"prompt_tokens", "completion_tokens", "total_tokens"} and type(value) is int and value >= 0}
            decoded = json.loads(message['content'])
            if not isinstance(decoded, dict) or set(decoded) != set(output_schema.get('properties', {})):
                raise ValueError
            result = schema.model_validate(decoded)
            if schema.__name__ == 'CardMessageDraft' and not result.message.rstrip().endswith(('.', '!', '?', '…')):
                raise ValueError
            return result
        except (KeyError, IndexError, TypeError, ValueError, InvalidOperation, ValidationError):
            raise IntentModelError("Invalid or nonzero-cost structured response", code="response_shape") from None
