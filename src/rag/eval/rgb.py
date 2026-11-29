"""RGB 答案匹配辅助。"""

from __future__ import annotations

import re


def normalize(text: str) -> str:
    return re.sub(r"\s+", "", text.strip().lower())


def answer_matches(gold: str, answer: str) -> bool:
    """启发式判分：数字按独立 token，多答案按分隔符拆分，文本按包含关系。"""
    a = normalize(answer)
    if not a:
        return False
    alternatives = [part for part in re.split(r"[；;、,，/]", gold) if part.strip()]
    for part in alternatives or [gold]:
        g = normalize(part)
        if not g:
            continue
        if g.isdigit():
            if re.search(rf"(?<!\d){re.escape(g)}(?!\d)", a):
                return True
        elif g in a or a in g:
            return True
    return False


__all__ = ["answer_matches", "normalize"]
