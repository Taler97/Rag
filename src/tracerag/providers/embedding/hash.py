"""确定性哈希嵌入，仅用于测试与无模型环境的链路联调。"""

from __future__ import annotations

import hashlib
import math
import re

from tracerag.core.contracts import EmbeddingSpec

_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")


class HashEmbedder:
    def __init__(self, spec: EmbeddingSpec) -> None:
        self.spec = spec

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)

    def _embed(self, text: str) -> list[float]:
        vec = [0.0] * self.spec.dim
        tokens = list(text) if _CJK.search(text) else text.split()
        for token in tokens:
            digest = hashlib.sha256(token.encode()).digest()
            idx = int.from_bytes(digest[:4], "big") % self.spec.dim
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(value * value for value in vec))
        if norm == 0:
            return [0.0] * self.spec.dim
        return [value / norm for value in vec]


__all__ = ["HashEmbedder"]
