"""本地 NLI 服务 HTTP 客户端。"""

from __future__ import annotations

import httpx

from tracerag.providers.nli.base import NliLabel, NliResult


class LocalHttpNli:
    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8773",
        *,
        timeout: float = 120.0,
        client: httpx.Client | None = None,
    ) -> None:
        self._client = client or httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout)

    def classify(self, pairs: list[tuple[str, str]]) -> list[NliResult]:
        if not pairs:
            return []
        resp = self._client.post(
            "/nli",
            json={
                "pairs": [
                    {"premise": premise, "hypothesis": hypothesis}
                    for premise, hypothesis in pairs
                ]
            },
        )
        resp.raise_for_status()
        data = resp.json()
        results = data.get("results")
        if not isinstance(results, list) or len(results) != len(pairs):
            raise ValueError(
                f"NLI 返回 {len(results) if isinstance(results, list) else '非列表'} 条，"
                f"期望 {len(pairs)} 条"
            )
        parsed: list[NliResult] = []
        for item in results:
            label = NliLabel(str(item["label"]).lower())
            scores = {str(k).lower(): float(v) for k, v in item.get("scores", {}).items()}
            parsed.append(NliResult(label=label, scores=scores))
        return parsed


__all__ = ["LocalHttpNli"]
