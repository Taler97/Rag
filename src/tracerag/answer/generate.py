"""生成层：只依据证据作答，引用编号由后端分配。"""

from __future__ import annotations

from tracerag.providers.llm import Generator

SYSTEM_PROMPT = """你是检索问答系统的答案生成器。只能依据给定的证据片段回答，遵守：
1. 每个事实性陈述后必须标注来源编号，如 [1]、[2]；不得使用未提供的编号。
2. 证据不足以回答时，明确说明"资料中没有找到"，不要补充片段之外的常识。
3. 不要把多个片段的推测拼成一个确定结论。
4. 回答简洁，先给结论，再给必要依据。"""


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
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user},
        ],
        temperature=0.1,
        max_tokens=1200,
    )


__all__ = ["SYSTEM_PROMPT", "generate_answer"]
