from __future__ import annotations

from tracerag.demosite.titles import UNKNOWN, derive_title, title_for


def test_picks_headline_after_masthead() -> None:
    text = "人民日報 RENMIN RIBAO 人 民 网 网 址 ：http：// www. people. com. cn 第 27757期\n" \
        "甲烷控排新政倒逼低浓度瓦斯利用提速\n本报记者 渠沛然"
    assert derive_title([text]) == "甲烷控排新政倒逼低浓度瓦斯利用提速"


def test_skips_pure_date_line() -> None:
    text = "□ 2024年7月8日\n任何一种技术都可能是过渡技术——访通威股份光伏首席技术官邢国强"
    assert derive_title([text]).startswith("任何一种技术都可能是过渡技术")


def test_skips_noise_in_first_chunk_and_uses_next_chunk() -> None:
    texts = ["主管、主办 CHINA ENERGY NEWS □出版", "总书记的能源足迹"]
    assert derive_title(texts) == "总书记的能源足迹"


def test_truncates_long_chinese_at_sentence() -> None:
    sentence = "储能是新型电力系统的关键支撑" * 4
    title = derive_title([sentence + "。后半句不应出现"])
    assert len(title) <= 40
    assert "后半句" not in title


def test_collapses_spaces_inside_headline() -> None:
    text = "纪 念 全 民 族 抗 战 爆 发 八 十 七 周 年 仪 式 在 京 举 行"
    assert derive_title([text]) == "纪念全民族抗战爆发八十七周年仪式在京举行"


def test_keeps_english_title_intact() -> None:
    title = "Kinetics of lithium electrodeposition and stripping Shashank Sripad and others"
    assert title_for("e:/x/arxiv.pdf", [title]).startswith("Kinetics of lithium electrodeposition")


def test_override_by_source_basename() -> None:
    source = r"e:\Ragagent\bench\samples\real\zh\rmrb_20240708_01.pdf"
    assert title_for(source, ["人 民 网 网 址 ：http：// www. people. com. cn"]).startswith(
        "人民日报 2024-07-08 头版"
    )


def test_degenerate_text_falls_back() -> None:
    assert derive_title([]) == UNKNOWN
    assert derive_title(["□", "www.example.com"]) == UNKNOWN
