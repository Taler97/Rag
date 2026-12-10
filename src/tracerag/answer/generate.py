"""生成层：只依据证据作答，引用编号由后端分配。"""

from __future__ import annotations

from tracerag.prompts import get_prompt
from tracerag.providers.llm import Generator


def generate_answer(
    generator: Generator,
    query: str,
    context: str,
    *,
    partial: bool = False,
) -> str:
    hint = "证据只覆盖部分内容，请在回答中明确说明不完整的部分。" if partial else ""
    user = f"证据片段：\n{context}\n\n问题：{query}\n\n{hint}请依据上述片段作答。"
    return generator.complete(
        [
            {"role": "system", "content": get_prompt("answer")},
            {"role": "user", "content": user},
        ],
        temperature=0.1,
        max_tokens=1200,
    )


__all__ = ["generate_answer"]
