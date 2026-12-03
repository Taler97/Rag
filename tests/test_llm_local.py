from __future__ import annotations

import json

import httpx

from tracerag.providers.llm.openai_compatible import OpenAICompatibleGenerator


def test_local_llm_does_not_require_api_key_and_records_usage() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("Authorization") is None
        payload = json.loads(request.content)
        assert payload["model"] == "local-model"
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "本地答案 [1]"}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 4},
            },
        )

    client = httpx.Client(
        transport=httpx.MockTransport(handler), base_url="http://127.0.0.1:8001/v1"
    )
    generator = OpenAICompatibleGenerator(
        model="local-model", base_url="http://127.0.0.1:8001/v1", client=client
    )
    assert generator.complete([{"role": "user", "content": "问"}]) == "本地答案 [1]"
    assert generator.last_usage == {"prompt_tokens": 12, "completion_tokens": 4}
