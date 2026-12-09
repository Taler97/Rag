from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from gen_env import SECRETS, render  # noqa: E402


def test_render_fills_secrets_and_keeps_the_rest() -> None:
    template = "\n".join(
        [
            "# 注释保留",
            "GATEWAY_API_KEY=",
            "POSTGRES_PASSWORD=",
            "AUTH_JWT_SECRET=",
            "TRACERAG_MODELS__LLM__PROVIDER=deepseek",
        ]
    )

    output = render(template)

    lines = output.splitlines()
    assert lines[0] == "# 注释保留"
    assert "TRACERAG_MODELS__LLM__PROVIDER=deepseek" in lines
    for key, size in SECRETS.items():
        match = re.search(rf"^{key}=([0-9a-f]+)$", output, re.MULTILINE)
        assert match is not None, key
        assert len(match.group(1)) == size * 2


def test_render_is_random() -> None:
    template = "GATEWAY_API_KEY=\n"

    assert render(template) != render(template)


def test_env_example_covers_every_secret() -> None:
    template = (ROOT / ".env.example").read_text(encoding="utf-8")

    for key in SECRETS:
        assert re.search(rf"^{key}=\s*$", template, re.MULTILINE), key
