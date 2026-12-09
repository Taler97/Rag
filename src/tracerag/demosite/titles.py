"""给文档取“人话”展示名：优先人工覆盖，其次从正文首行抽取标题。

doc_id 仍然作为索引与引用键保留，只在展示层隐藏。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path

from psycopg import Connection

_NOISE = (
    r"^人\s*民\s*日\s*[报報]",
    r"^RENMIN",
    r"^CHINA\s+ENERGY\s+NEWS",
    r"^主管、主办",
    r"^《中国能源报》",
    r"^Http",
    r"^www\.",
    r"^第\s*\d+\s*期",
    r"^国内统一连续出版物号",
    r"^邮发代号",
    r"^□",
    r"^E\d",
    r"^\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日\s*$",
    r"^\d{1,2}\s*月\s*\d{1,2}\s*日\s*[，,]",
    r"^本文",
    r"^图\s*为",
)

_CJK = re.compile(r"[\u4e00-\u9fff]")
_SENTENCE_END = re.compile(r"[。！？；]")
_SPACE_BETWEEN_CJK = re.compile(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])")

# 报头、版权页、跨行断句等自动抽取不可靠的文档，按源文件名覆盖。
TITLE_OVERRIDES: dict[str, str] = {
    "arxiv_1910.02118.pdf": (
        "Stack Pressure Considerations for Room-Temperature "
        "All-Solid-State Lithium Metal Batteries"
    ),
    "arxiv_2008.10896.pdf": "Cathode Materials for Lithium-Ion Batteries: A Review",
    "arxiv_2311.12844.pdf": "MXenes: The Key to Unlocking Metal-Ion Batteries — A Review",
    "rmrb_20240708_01.pdf": "人民日报 2024-07-08 头版：上合组织阿斯塔纳峰会",
    "rmrb_20240708_02.pdf": "国际人士：“上海精神”日益深得人心",
    "rmrb_20240708_03.pdf": "中组部印发通知：在防汛救灾中发挥基层党组织作用",
    "scanned_peoples_daily_p02.pdf": "人民日报（扫描版）：“上海精神”成为共同价值遵循",
    "scanned_energy_paper_p02.pdf": "甲烷控排新政倒逼低浓度瓦斯利用提速（扫描版）",
    "zgnyb_20231120_01.pdf": "《阳光之乡声明》发布引发强烈反响",
    "zgnyb_20231120_02.pdf": "甲烷控排新政倒逼低浓度瓦斯利用提速",
    "zgnyb_20231120_04.pdf": "专访南网首席技术专家李鹏：从“摸着石头过河”到行业首创",
    "zgnyb_20240708_01.pdf": "总书记的能源足迹（中国能源报 2024-07-08）",
    "zgnyb_20240708_04.pdf": "访通威股份邢国强：任何一种技术都可能是过渡技术",
    "zgnyb_20240708_07.pdf": "44项推广、10项淘汰：两个目录指导矿山技术装备",
    "zgnyb_20240708_08.pdf": "迎峰度夏保供电：浙江措施多底气足",
}

MAX_CJK = 40
MAX_LATIN = 120
UNKNOWN = "未命名文档"


def _norm(line: str) -> str:
    line = re.sub(r"\s+", " ", line).strip()
    # 大字号标题常被抽成“纪 念 全 民 族…”，把汉字之间的空格折掉。
    line = _SPACE_BETWEEN_CJK.sub("", line)
    return line.strip("、，,。；;：:·-—|")


def _is_noise(line: str) -> bool:
    return any(re.search(pattern, line) for pattern in _NOISE)


def derive_title(texts: Sequence[str]) -> str:
    """从正文前几段里挑一个像标题的行。"""
    for text in texts:
        for raw in (text or "").splitlines():
            line = _norm(raw)
            if len(line) < 6 or _is_noise(line):
                continue
            if _CJK.search(line):
                if len(line) > MAX_CJK:
                    first = _SENTENCE_END.split(line)[0]
                    line = first[:MAX_CJK] if len(first) >= 6 else line[:MAX_CJK]
            elif len(line) > MAX_LATIN:
                line = line[:MAX_LATIN].rsplit(" ", 1)[0]
            return line.strip()
    return UNKNOWN


def title_for(source_uri: str | None, texts: Sequence[str]) -> str:
    name = Path((source_uri or "").replace("\\", "/")).name
    override = TITLE_OVERRIDES.get(name)
    if override:
        return override
    return derive_title(texts)


def backfill_titles(conn: Connection[dict], *, dry_run: bool = False) -> list[dict[str, str]]:
    """把推导出的展示名写回 ``rag.documents.title``；返回处理结果。"""
    docs = conn.execute(
        "SELECT doc_id, source_uri FROM rag.documents ORDER BY doc_id"
    ).fetchall()
    results: list[dict[str, str]] = []
    for doc in docs:
        rows = conn.execute(
            "SELECT text FROM rag.chunks WHERE doc_id = %s ORDER BY idx LIMIT 4",
            (doc["doc_id"],),
        ).fetchall()
        title = title_for(doc["source_uri"], [row["text"] or "" for row in rows])
        results.append({"doc_id": str(doc["doc_id"]), "title": title})
        if not dry_run:
            conn.execute(
                "UPDATE rag.documents SET title = %s WHERE doc_id = %s",
                (title, doc["doc_id"]),
            )
    if not dry_run:
        conn.commit()
    return results
