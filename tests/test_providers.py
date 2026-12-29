from types import SimpleNamespace

from openai import Omit
from openai.types.chat import ChatCompletion, ChatCompletionChunk
from tollfree import resolve_provider

from hwz_ocr.llm.providers import (
    PROVIDER_SPECS,
    Provider,
    build_params,
    build_provider,
    build_providers,
    call,
)


class FakeCompletions:
    def __init__(self, response):
        self.response = response
        self.requests = []

    def create(self, **request):
        self.requests.append(request)
        return self.response


def completion(content):
    return ChatCompletion.model_validate(
        {
            "id": "c",
            "object": "chat.completion",
            "created": 0,
            "model": "m",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
        }
    )


def chunk(content):
    return ChatCompletionChunk.model_validate(
        {
            "id": "c",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "m",
            "choices": [{"index": 0, "delta": {"content": content}}],
        }
    )


def fake_provider(name, response, *, stream=False, extra_body=None):
    completions = FakeCompletions(response)
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    chain_spec = {
        "name": name,
        "base_url": "https://fake.test/v1",
        "api_key": "k",
        "model": "m",
        "client": client,
        "stream": stream,
        "extra_body": extra_body or {},
    }
    provider = Provider(
        name=name,
        chain=resolve_provider(chain_spec, env={}),
        text_model="m",
        vision_model=None,
        daily_limit=10,
        supports_vision=False,
        max_output_tokens=123,
        stream=stream,
    )
    return provider, completions


def test_call_returns_message_text_with_json_mode_and_limits():
    provider, completions = fake_provider(
        "zai", completion("{}"), extra_body={"thinking": {"type": "disabled"}}
    )
    assert call(provider, prompt="p", image_png=None, model="m", json_mode=True) == "{}"
    [request] = completions.requests
    assert request["model"] == "m"
    assert request["messages"] == [{"role": "user", "content": "p"}]
    assert (request["temperature"], request["max_tokens"]) == (0, 123)
    assert request["response_format"] == {"type": "json_object"}
    assert request["extra_body"] == {"thinking": {"type": "disabled"}}


def test_call_sends_image_as_data_url():
    provider, completions = fake_provider("gemini", completion("ok"))
    call(provider, prompt="p", image_png=b"png", model="m", json_mode=False)
    content = completions.requests[0]["messages"][0]["content"]
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert "response_format" not in completions.requests[0]


def test_streaming_provider_collects_chunks():
    provider, completions = fake_provider("nvidia", iter([chunk("Hel"), chunk("lo")]), stream=True)
    assert call(provider, prompt="p", image_png=None, model="m", json_mode=True) == "Hello"
    assert completions.requests[0]["stream"] is True


def test_build_provider_carries_spec_into_tollfree_chain():
    nvidia = next(spec for spec in PROVIDER_SPECS if spec.name == "nvidia")
    provider = build_provider(nvidia, "key")
    assert provider.chain.base_url == "https://integrate.api.nvidia.com/v1"
    assert (provider.chain.timeout, provider.chain.max_retries, provider.chain.stream) == (
        900,
        0,
        True,
    )
    assert provider.chain.extra_body == {"chat_template_kwargs": {"enable_thinking": False}}


def test_anonymous_provider_is_opt_in_and_omits_authorization():
    assert build_providers({}) == []
    [provider] = build_providers({"OVH_ANONYMOUS": "true"})
    params = build_params(provider, json_mode=True)

    assert provider.name == "ovh"
    assert isinstance(params["extra_headers"]["Authorization"], Omit)
