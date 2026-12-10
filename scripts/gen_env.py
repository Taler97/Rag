"""从 ``.env.example`` 生成 ``.env``，并为必需密钥填入随机值。

为什么要有这个脚本：
``docker compose up`` 对三个密钥使用 ``${VAR:?}`` 形式，缺失即失败。
让用户手写 ``openssl rand`` 并粘贴，是把"能不能起来"押在手工操作上。

用法：
    python scripts/gen-env.py            # 已有 .env 时报错退出
    python scripts/gen-env.py --force    # 覆盖已有 .env
"""

from __future__ import annotations

import argparse
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / ".env.example"
TARGET = ROOT / ".env"

#: 需要随机值的密钥 -> 字节数
SECRETS = {
    "GATEWAY_API_KEY": 16,
    "POSTGRES_PASSWORD": 16,
    "AUTH_JWT_SECRET": 32,
}


def render(template: str) -> str:
    lines: list[str] = []
    for line in template.splitlines():
        stripped = line.strip()
        if "=" in stripped and not stripped.startswith("#"):
            key = stripped.split("=", 1)[0].strip()
            if key in SECRETS:
                lines.append(f"{key}={secrets.token_hex(SECRETS[key])}")
                continue
        lines.append(line)
    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成带随机密钥的 .env")
    parser.add_argument("--force", action="store_true", help="覆盖已存在的 .env")
    args = parser.parse_args(argv)

    if not EXAMPLE.is_file():
        print(f"缺少模板：{EXAMPLE}", file=sys.stderr)
        return 2
    if TARGET.exists() and not args.force:
        print(f"{TARGET} 已存在；如需覆盖请加 --force", file=sys.stderr)
        return 1

    generated = render(EXAMPLE.read_text(encoding="utf-8"))
    TARGET.write_text(generated, encoding="utf-8")
    print(f"已写入 {TARGET}")
    print("提示：`tracerag init` 现在会一并生成 config.yaml 并校验模型与数据库，建议优先使用。")
    print("下一步：docker compose up -d --build")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
