"""离线生成器：把检索到的证据原样拼回，用于没有 LLM 的链路联调。

用途只有一个：让 ``/v1/query`` 在完全离线的环境（CI 冒烟、新同事第一跑）里
走完整条链路并留下 trace。

它**不是**小模型，也不假装会生成：答案就是证据片段本身，闸门固定判定
``partial``（离线模式无从判断证据完整性）。因此它不能用于质量评测，
配置项里也只在 ``provider=echo`` 时启用。
"""

from __future__ import annotations

import json

_EVIDENCE_MARKER = "证据片段："
_QUESTION_MARKER = "\n\n问题："


class EchoGenerator:
    """零依赖、确定性、可断言的兜底生成器。"""

    def __init__(self, *, model_id: str = "echo", max_chars: int = 600) -> None:
        self.model_id = model_id
        self.max_chars = max_chars
        self.last_usage: dict[str, int] = {}

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        json_mode: bool = False,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> str:
        prompt = "\n".join(str(message.get("content", "")) for message in messages)
        if json_mode:
            # 闸门（answer/gate.py）要求 {"verdict": ...}；离线时如实说"判不了"。
            text = json.dumps(
                {
                    "verdict": "partial",
                    "confidence": 0.5,
                    "covered_facts": [],
                    "missing_facts": ["offline_echo: 未接入真实 LLM，无法判断证据完整性"],
                },
                ensure_ascii=False,
            )
            self.last_usage = {"input_tokens": len(prompt), "output_tokens": len(text)}
            return text

        context = self._evidence(prompt)
        text = f"（离线模式）检索到的相关片段：\n{context[: self.max_chars]}"
        self.last_usage = {"input_tokens": len(prompt), "output_tokens": len(text)}
        return text

    @staticmethod
    def _evidence(prompt: str) -> str:
        """从生成 prompt 里截出证据段，保留 ``[1]`` 这类引用编号以便引用校验通过。"""
        if _EVIDENCE_MARKER in prompt:
            body = prompt.split(_EVIDENCE_MARKER, 1)[1]
            return body.split(_QUESTION_MARKER, 1)[0].strip()
        return prompt.strip()


__all__ = ["EchoGenerator"]
