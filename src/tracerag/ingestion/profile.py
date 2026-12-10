"""语料画像：采样扫描一组文件，给出结构统计与解析建议。

只读：不写库、不调模型、不改文件。建议规则只依赖结构（页数、文本层、
段落长度、语言占比），不针对任何语料类型写分支——换一种语料，规则同样适用。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tracerag.chunking import ChunkerConfig

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LATIN_RE = re.compile(r"[A-Za-z]")

#: 采样页平均字符低于此值视为"没有文本层"（扫描件）。
NO_TEXT_CHARS = 20
#: 表格判断阈值：含表格文档占比达到 10% 时建议 docling。
TABLE_DOC_RATIO = 0.10
#: 段落长度分档（字符）：大于 LONG 建议放大切分，小于 SHORT 建议缩小。
LONG_PARAGRAPH = 400
SHORT_PARAGRAPH = 80

_PDF_SUFFIXES = {".pdf"}
_DOCX_SUFFIXES = {".docx"}
_TEXT_SUFFIXES = {".md", ".markdown", ".txt"}


@dataclass
class DocStat:
    path: str
    suffix: str
    pages: int | None  # None 表示这份文档没有分页概念
    chars: int  # 采样到的字符数（PDF 是采样页之和）
    sampled_pages: int
    paragraphs: list[int] = field(default_factory=list)
    tables: int | None = None  # 仅 --deep 时填充
    sample_text: str = ""  # 只用于语言统计，截断后不落盘
    error: str | None = None


@dataclass
class Profile:
    docs: list[DocStat] = field(default_factory=list)
    unsupported: dict[str, int] = field(default_factory=dict)
    total_bytes: int = 0


@dataclass
class Summary:
    files: int = 0
    by_suffix: dict[str, int] = field(default_factory=dict)
    total_bytes: int = 0
    pdf_docs: int = 0
    pdf_no_text: int = 0
    page_median: float | None = None
    page_p90: float | None = None
    paginated: int = 0
    non_paginated: int = 0
    median_paragraph: float | None = None
    long_paragraph_ratio: float = 0.0
    cjk_ratio: float | None = None
    latin_ratio: float | None = None
    language: str = "unknown"
    tables_docs: int = 0
    errors: int = 0
    estimated_chars: int = 0


@dataclass
class Recommendation:
    parser: str
    ocr: bool
    chunking: dict[str, int]
    warnings: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


def _paragraph_lengths(text: str) -> list[int]:
    return [len(part.strip()) for part in re.split(r"\n\s*\n", text) if part.strip()]


def _pdf_block_lengths(text: str, *, block_chars: int = 300) -> list[int]:
    """从 PDF 抽取文本重建"视觉块"长度。

    pdfplumber 抽出的文本通常只有换行、没有空行，按空行切会把整页当成一个段落
    （实测论文页码会出现"中位 6000 字符"的假象）。这里按换行累积到约 300 字符
    切一块，只用于长度分档，不声称是语义段落。
    """
    blocks: list[int] = []
    current = 0
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            if current:
                blocks.append(current)
                current = 0
            continue
        current += len(stripped)
        if current >= block_chars:
            blocks.append(current)
            current = 0
    if current:
        blocks.append(current)
    return blocks


def _scan_pdf(path: Path, *, sample_pages: int, deep: bool) -> DocStat:
    import pdfplumber

    with pdfplumber.open(str(path)) as pdf:
        total = len(pdf.pages)
        sample = pdf.pages[:sample_pages] if sample_pages > 0 else pdf.pages
        texts: list[str] = []
        tables = 0
        for page in sample:
            texts.append(page.extract_text() or "")
            if deep:
                try:
                    tables += len(page.find_tables())
                except Exception:  # noqa: BLE001 - 表格探测失败不该影响整体画像
                    tables += 0
    text = "\n".join(texts)
    return DocStat(
        path=str(path),
        suffix=".pdf",
        pages=total,
        chars=len(text),
        sampled_pages=len(sample),
        paragraphs=_pdf_block_lengths(text),
        tables=tables if deep else None,
        sample_text=text[:4000],
    )


def _scan_docx(path: Path, *, sample_pages: int, deep: bool) -> DocStat:
    from docx import Document

    document = Document(str(path))
    text = "\n".join(paragraph.text for paragraph in document.paragraphs)
    return DocStat(
        path=str(path),
        suffix=".docx",
        pages=None,
        chars=len(text),
        sampled_pages=0,
        paragraphs=_paragraph_lengths(text),
        tables=len(document.tables) if deep else None,
        sample_text=text[:4000],
    )


def _scan_text(path: Path, *, sample_pages: int, deep: bool) -> DocStat:
    text = path.read_text(encoding="utf-8", errors="ignore")
    return DocStat(
        path=str(path),
        suffix=path.suffix.lower(),
        pages=None,
        chars=len(text),
        sampled_pages=0,
        paragraphs=_paragraph_lengths(text),
        sample_text=text[:4000],
    )


def scan(
    paths: list[Path],
    *,
    sample_pages: int = 3,
    deep: bool = False,
) -> Profile:
    """对给定文件列表做采样统计；单个文件失败记入 ``error``，不中断。"""
    profile = Profile()
    for path in paths:
        suffix = path.suffix.lower()
        try:
            profile.total_bytes += path.stat().st_size
            if suffix in _PDF_SUFFIXES:
                stat = _scan_pdf(path, sample_pages=sample_pages, deep=deep)
            elif suffix in _DOCX_SUFFIXES:
                stat = _scan_docx(path, sample_pages=sample_pages, deep=deep)
            elif suffix in _TEXT_SUFFIXES:
                stat = _scan_text(path, sample_pages=sample_pages, deep=deep)
            else:
                profile.unsupported[suffix or "(无扩展名)"] = (
                    profile.unsupported.get(suffix or "(无扩展名)", 0) + 1
                )
                continue
        except Exception as exc:  # noqa: BLE001 - 一份坏文件不该让整批失败
            profile.docs.append(
                DocStat(
                    path=str(path),
                    suffix=suffix,
                    pages=None,
                    chars=0,
                    sampled_pages=0,
                    error=f"{type(exc).__name__}: {exc}",
                )
            )
            continue
        profile.docs.append(stat)
    return profile


def _quantile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return float(ordered[index])


def summarize(profile: Profile, *, unsupported: dict[str, int] | None = None) -> Summary:
    """汇总统计；``unsupported`` 是调用方在文件过滤阶段统计的扩展名分布。"""
    docs = [doc for doc in profile.docs if doc.error is None]
    extra = dict(profile.unsupported)
    extra.update(unsupported or {})
    summary = Summary(
        files=len(profile.docs) + sum(extra.values()),
        by_suffix=dict(sorted(extra.items())),
        total_bytes=profile.total_bytes,
        errors=sum(1 for doc in profile.docs if doc.error is not None),
        tables_docs=sum(1 for doc in docs if (doc.tables or 0) > 0),
    )

    # 各扩展名计数（含不支持的类型）
    for doc in profile.docs:
        key = doc.suffix or "(无扩展名)"
        summary.by_suffix[key] = summary.by_suffix.get(key, 0) + 1
    summary.by_suffix = dict(sorted(summary.by_suffix.items()))

    pdfs = [doc for doc in docs if doc.suffix == ".pdf"]
    summary.pdf_docs = len(pdfs)
    summary.pdf_no_text = sum(
        1
        for doc in pdfs
        if doc.sampled_pages and doc.chars / doc.sampled_pages < NO_TEXT_CHARS
    )
    pages = [float(doc.pages) for doc in pdfs if doc.pages]
    summary.page_median = _quantile(pages, 0.5)
    summary.page_p90 = _quantile(pages, 0.9)

    summary.paginated = sum(1 for doc in docs if doc.pages is not None)
    summary.non_paginated = sum(1 for doc in docs if doc.pages is None)

    paragraphs = [length for doc in docs for length in doc.paragraphs]
    summary.median_paragraph = _quantile([float(v) for v in paragraphs], 0.5)
    if paragraphs:
        summary.long_paragraph_ratio = round(
            sum(1 for length in paragraphs if length > LONG_PARAGRAPH * 2) / len(paragraphs), 4
        )

    cjk = latin = 0
    for doc in docs:
        cjk += len(_CJK_RE.findall(doc.sample_text))
        latin += len(_LATIN_RE.findall(doc.sample_text))
    total_symbols = cjk + latin
    if total_symbols:
        summary.cjk_ratio = round(cjk / total_symbols, 4)
        summary.latin_ratio = round(latin / total_symbols, 4)
        if summary.cjk_ratio >= 0.7:
            summary.language = "zh"
        elif summary.cjk_ratio <= 0.2:
            summary.language = "en"
        else:
            summary.language = "mixed"

    # 字符数外推：PDF 按采样页比例放大
    estimated = 0.0
    for doc in docs:
        if doc.suffix == ".pdf" and doc.sampled_pages and doc.pages:
            estimated += doc.chars / doc.sampled_pages * doc.pages
        else:
            estimated += doc.chars
    summary.estimated_chars = int(estimated)
    return summary


def recommend(summary: Summary, *, current: ChunkerConfig) -> Recommendation:
    reasons: list[str] = []
    warnings: list[str] = []

    ocr = summary.pdf_no_text > 0
    if ocr:
        reasons.append(
            f"{summary.pdf_no_text} 份 PDF 采样页平均字符 < {NO_TEXT_CHARS}，疑似扫描件"
        )

    parser = "auto"
    if summary.pdf_docs:
        parser = "pdfplumber"
        if summary.pdf_docs and summary.tables_docs / summary.pdf_docs >= TABLE_DOC_RATIO:
            parser = "docling"
            reasons.append(
                f"{summary.tables_docs}/{summary.pdf_docs} 份 PDF 采样页检测到表格"
            )
        else:
            reasons.append("未观察到表格占比超过阈值，pdfplumber 足够")

    if summary.non_paginated:
        warnings.append(
            f"{summary.non_paginated} 份文档没有分页，引用只能定位到 p.1"
        )
    if summary.language == "en":
        warnings.append("语料以英文为主，而闸门/生成提示词目前是中文，建议先做英文提示词评估")
    if summary.errors:
        warnings.append(f"{summary.errors} 个文件读取失败，已跳过")
    if summary.by_suffix:
        unsupported = {k: v for k, v in summary.by_suffix.items() if k not in _SUPPORTED_SUFFIXES}
        if unsupported:
            detail = ", ".join(f"{k}×{v}" for k, v in sorted(unsupported.items()))
            warnings.append(f"不支持的扩展名会被跳过：{detail}")

    chunking = {
        "target_tokens": current.target_tokens,
        "max_tokens": current.max_tokens,
        "overlap_tokens": current.overlap_tokens,
        "parent_target_tokens": current.parent_target_tokens,
    }
    median = summary.median_paragraph
    if median is not None and median > LONG_PARAGRAPH:
        chunking = {
            "target_tokens": 768,
            "max_tokens": 1200,
            "overlap_tokens": 96,
            "parent_target_tokens": 2304,
        }
        reasons.append(f"段落长度中位数 {median:.0f} 字符，偏长，建议放大切分")
    elif median is not None and median < SHORT_PARAGRAPH:
        chunking = {
            "target_tokens": 384,
            "max_tokens": 640,
            "overlap_tokens": 48,
            "parent_target_tokens": 1152,
        }
        reasons.append(f"段落长度中位数 {median:.0f} 字符，偏短，建议缩小切分")
    else:
        reasons.append("段落长度在常用区间，保持默认切分")

    return Recommendation(
        parser=parser,
        ocr=ocr,
        chunking=chunking,
        warnings=warnings,
        reasons=reasons,
    )


_SUPPORTED_SUFFIXES = _PDF_SUFFIXES | _DOCX_SUFFIXES | _TEXT_SUFFIXES


def render(profile: Profile, summary: Summary, rec: Recommendation) -> str:
    def _num(value: float | None, digits: int = 0) -> str:
        return "—" if value is None else f"{value:.{digits}f}"

    suffixes = " / ".join(f"{k} {v}" for k, v in summary.by_suffix.items()) or "—"
    lines = [
        f"文件 {summary.files} 个（{suffixes}），共 {summary.total_bytes / 1024 / 1024:.1f} MB",
    ]
    if summary.pdf_docs:
        lines.append(
            f"PDF：{summary.pdf_docs} 份，页数中位 {_num(summary.page_median)}、"
            f"p90 {_num(summary.page_p90)}；无文本层 {summary.pdf_no_text} 份"
        )
    lines.append(
        f"语言：CJK {_ratio(summary.cjk_ratio)} / 拉丁 {_ratio(summary.latin_ratio)}"
        f" → {summary.language}"
    )
    lines.append(
        f"段落：中位 {_num(summary.median_paragraph)} 字符，"
        f"超长（>{LONG_PARAGRAPH * 2}）占 {summary.long_paragraph_ratio:.0%}"
    )
    lines.append("建议：")
    lines.append(f"  - parser: {rec.parser}")
    lines.append(f"  - ocr:    {'需要' if rec.ocr else '不需要'}")
    lines.append(
        "  - chunking: "
        + " ".join(f"{key}={value}" for key, value in rec.chunking.items())
    )
    if rec.warnings:
        for warning in rec.warnings:
            lines.append(f"  - 警告：{warning}")
    if rec.reasons:
        lines.append("依据：")
        for reason in rec.reasons:
            lines.append(f"  - {reason}")
    lines.append("提示：以上是结构推断，落地前请用 L1/L2 评测确认。")
    return "\n".join(lines)


def _ratio(value: float | None) -> str:
    return "—" if value is None else f"{value:.0%}"


def to_payload(profile: Profile, summary: Summary, rec: Recommendation) -> dict[str, Any]:
    return {
        "summary": {
            "files": summary.files,
            "by_suffix": summary.by_suffix,
            "total_bytes": summary.total_bytes,
            "pdf": {
                "documents": summary.pdf_docs,
                "no_text_layer": summary.pdf_no_text,
                "page_median": summary.page_median,
                "page_p90": summary.page_p90,
            },
            "paginated": summary.paginated,
            "non_paginated": summary.non_paginated,
            "language": summary.language,
            "cjk_ratio": summary.cjk_ratio,
            "latin_ratio": summary.latin_ratio,
            "median_paragraph_chars": summary.median_paragraph,
            "long_paragraph_ratio": summary.long_paragraph_ratio,
            "tables_docs": summary.tables_docs,
            "errors": summary.errors,
            "estimated_chars": summary.estimated_chars,
        },
        "recommend": {
            "parser": rec.parser,
            "ocr": rec.ocr,
            "chunking": rec.chunking,
            "warnings": rec.warnings,
            "reasons": rec.reasons,
        },
        "documents": [
            {
                "path": doc.path,
                "suffix": doc.suffix,
                "pages": doc.pages,
                "sampled_pages": doc.sampled_pages,
                "chars": doc.chars,
                "tables": doc.tables,
                "error": doc.error,
            }
            for doc in profile.docs
        ],
    }


def dump_json(profile: Profile, summary: Summary, rec: Recommendation) -> str:
    return json.dumps(to_payload(profile, summary, rec), ensure_ascii=False, indent=2)
