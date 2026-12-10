"""parser 子模块。"""

from __future__ import annotations

import argparse

from .commands.control import (
    _cmd_autopilot,
    _cmd_canary,
    _cmd_dashboard,
    _cmd_params,
    _cmd_probe,
    _cmd_rebuild,
    _cmd_shadow,
)
from .commands.eval import (
    _cmd_eval,
    _cmd_eval_gate,
    _cmd_eval_l1,
    _cmd_eval_l2,
    _cmd_eval_rgb,
    _cmd_regress,
)
from .commands.ingest import (
    _cmd_documents,
    _cmd_gold,
    _cmd_index_terms,
    _cmd_ingest,
    _cmd_ingest_ir,
    _cmd_ingest_legacy,
    _cmd_ingest_rgb,
    _cmd_profile,
    _cmd_retitle,
)
from .commands.query import (
    _cmd_attribute,
    _cmd_jobs,
    _cmd_report_daily,
    _cmd_search,
    _cmd_source,
    _cmd_trace_get,
)
from .commands.system import (
    _cmd_activate_spec,
    _cmd_config_dispatch,
    _cmd_db_set_embedding_dim,
    _cmd_init,
    _cmd_migrate,
)
from .common import _cli_version


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tracerag", description="traceRag CLI")
    parser.add_argument("--config", default=None, help="YAML 配置文件路径")
    parser.add_argument(
        "--version",
        action="version",
        version=f"tracerag {_cli_version()}",
        help="显示版本后退出",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    p_config = sub.add_parser("config", help="查看配置 / 配置版本 / 环境自检")
    p_config.add_argument(
        "config_command", choices=["show", "create", "activate", "list", "check"]
    )
    p_config.add_argument("--version", default="")
    p_config.add_argument("--dsn", default=None)
    p_config.add_argument("--skip-models", action="store_true", help="自检时跳过模型探测")
    p_config.add_argument("--json", action="store_true", help="自检结果输出 JSON")
    p_config.set_defaults(func=_cmd_config_dispatch)

    p_migrate = sub.add_parser("migrate", help="执行 SQL 迁移")
    p_migrate.add_argument("--dsn", default=None)
    p_migrate.add_argument("--dir", default=None, help="迁移目录，默认 migrations/")
    p_migrate.add_argument("--dry-run", action="store_true")
    p_migrate.set_defaults(func=_cmd_migrate)

    p_init = sub.add_parser("init", help="初始化：生成配置并校验环境")
    p_init.add_argument("--answers", default=None, help="非交互：YAML 答案文件")
    p_init.add_argument("--dir", default=".", help="生成文件所在目录，默认当前目录")
    p_init.add_argument("--dsn", default=None, help="覆盖生成的本地 DSN")
    p_init.add_argument("--dry-run", action="store_true", help="只打印将写入的内容")
    p_init.add_argument("--force", action="store_true", help="覆盖已有文件（先备份）")
    p_init.add_argument("--fix-dim", action="store_true", help="维度不一致时清空向量并改列")
    p_init.add_argument("--yes", action="store_true", help="非交互，使用默认答案")
    p_init.set_defaults(func=_cmd_init)

    p_db = sub.add_parser("db", help="数据库维护（向量维度）")
    p_db_sub = p_db.add_subparsers(dest="db_command", required=True)
    p_dim = p_db_sub.add_parser(
        "set-embedding-dim", help="设置向量列维度并重建 HNSW（安装期执行）"
    )
    p_dim.add_argument("--dim", type=int, required=True)
    p_dim.add_argument("--dsn", default=None)
    p_dim.add_argument(
        "--drop-embeddings",
        action="store_true",
        help="已有向量时允许清空（chunks / documents 不受影响）",
    )
    p_dim.add_argument("--dry-run", action="store_true")
    p_dim.add_argument("--force", action="store_true", help="跳过与配置维度的核对")
    p_dim.set_defaults(func=_cmd_db_set_embedding_dim)

    p_profile = sub.add_parser("profile", help="语料体检：格式/结构/语言统计与解析建议")
    p_profile.add_argument("paths", nargs="+")
    p_profile.add_argument("--glob", default=None, help="目录内匹配模式，默认 *")
    p_profile.add_argument("--limit", type=int, default=None, help="最多体检多少个文件")
    p_profile.add_argument("--sample-pages", type=int, default=3, help="每份 PDF 采样页数")
    p_profile.add_argument("--deep", action="store_true", help="对采样页检测表格（较慢）")
    p_profile.add_argument("--out", default=None, help="把完整结果写成 JSON")
    p_profile.set_defaults(func=_cmd_profile)

    p_trace = sub.add_parser("trace", help="查看请求 trace")
    p_trace_sub = p_trace.add_subparsers(dest="trace_command", required=True)
    p_trace_get = p_trace_sub.add_parser("get")
    p_trace_get.add_argument("request_id")
    p_trace_get.add_argument("--dsn", default=None)
    p_trace_get.set_defaults(func=_cmd_trace_get)

    p_jobs = sub.add_parser("jobs", help="后台任务")
    p_jobs_sub = p_jobs.add_subparsers(dest="jobs_command", required=True)
    p_jobs_stats = p_jobs_sub.add_parser("stats")
    p_jobs_stats.add_argument("--dsn", default=None)
    p_jobs_stats.set_defaults(func=_cmd_jobs)
    p_jobs_enqueue = p_jobs_sub.add_parser("enqueue")
    p_jobs_enqueue.add_argument("--kind", required=True, choices=["ingest", "eval", "autopilot"])
    p_jobs_enqueue.add_argument("--payload", default="{}")
    p_jobs_enqueue.add_argument("--max-attempts", type=int, default=3)
    p_jobs_enqueue.add_argument("--dsn", default=None)
    p_jobs_enqueue.set_defaults(func=_cmd_jobs)

    p_eval = sub.add_parser("eval", help="评测骨架")
    p_eval.add_argument("--dataset", required=True)
    p_eval.add_argument("--qrels", default=None)
    p_eval.add_argument("--dry-run", action="store_true")
    p_eval.set_defaults(func=_cmd_eval)

    p_ingest_ir = sub.add_parser("ingest-ir", help="从单份 IR JSON 入库")
    p_ingest_ir.add_argument("--ir", required=True)
    p_ingest_ir.add_argument("--source", default=None, help="原始 PDF 路径（可选）")
    p_ingest_ir.add_argument("--activate", action="store_true", help="入库后切换到该向量空间")
    p_ingest_ir.add_argument("--dsn", default=None)
    p_ingest_ir.set_defaults(func=_cmd_ingest_ir)

    p_ingest = sub.add_parser(
        "ingest", help="端到端入库：文件/目录 → 解析 → 切块 → 向量 → 探针 → 激活"
    )
    p_ingest.add_argument("paths", nargs="+", help="文件或目录（目录递归）")
    p_ingest.add_argument("--glob", default=None, help="目录内的匹配模式，如 '*.pdf'")
    p_ingest.add_argument("--limit", type=int, default=None)
    p_ingest.add_argument("--dry-run", action="store_true", help="只解析并统计，不写库")
    p_ingest.add_argument("--activate", action="store_true", help="入库后切换到该向量空间")
    p_ingest.add_argument(
        "--force", action="store_true", help="内容未变也重新入库（默认跳过）"
    )
    p_ingest.add_argument("--archive", action="store_true", help="把原件归档到 storage/")
    p_ingest.add_argument(
        "--parser",
        choices=["auto", "text", "pdf", "docling", "docx"],
        default="auto",
        help="强制解析器：pdf=pdfplumber（快、单栏），docling=版面/表格（重）",
    )
    p_ingest.add_argument(
        "--require",
        default="",
        help="要求解析器具备的能力（逗号分隔）：text_layer,columns,tables,ocr",
    )
    p_ingest.add_argument(
        "--ocr",
        action="store_true",
        help="对没有文本层的页面（扫描件）启用 OCR；默认关闭",
    )
    p_ingest.add_argument(
        "--ocr-provider",
        choices=["rapidocr", "cloud"],
        default="rapidocr",
        help="OCR 引擎：rapidocr=本地（默认）；cloud=预留（尚未实现）",
    )
    p_ingest.add_argument("--fail-fast", action="store_true", help="首个失败即停止")
    p_ingest.add_argument("--probe-queries", default=None)
    p_ingest.add_argument("--probe-baseline", default=None)
    p_ingest.add_argument("--probe-top-k", type=int, default=8)
    p_ingest.add_argument("--block-on-degraded", action="store_true")
    p_ingest.add_argument("--dsn", default=None)
    p_ingest.set_defaults(func=_cmd_ingest)

    p_docs = sub.add_parser("documents", help="文档列表 / 软删 / 恢复 / 单份重建")
    p_docs_sub = p_docs.add_subparsers(dest="documents_command", required=True)

    p_docs_list = p_docs_sub.add_parser("list", help="列出文档（默认不含已删除）")
    p_docs_list.add_argument("--limit", type=int, default=50)
    p_docs_list.add_argument("--all", action="store_true", help="包含已软删的文档")
    p_docs_list.add_argument("--dsn", default=None)
    p_docs_list.set_defaults(func=_cmd_documents)

    p_docs_delete = p_docs_sub.add_parser("delete", help="软删：不再被检索，历史 trace 仍可回查")
    p_docs_delete.add_argument("doc_ids", nargs="+")
    p_docs_delete.add_argument("--dsn", default=None)
    p_docs_delete.set_defaults(func=_cmd_documents)

    p_docs_restore = p_docs_sub.add_parser("restore", help="撤销软删")
    p_docs_restore.add_argument("doc_ids", nargs="+")
    p_docs_restore.add_argument("--dsn", default=None)
    p_docs_restore.set_defaults(func=_cmd_documents)

    p_docs_reindex = p_docs_sub.add_parser("reindex", help="用归档原件按当前配置重建一份文档")
    p_docs_reindex.add_argument("doc_id")
    p_docs_reindex.add_argument("--dsn", default=None)
    p_docs_reindex.set_defaults(func=_cmd_documents)

    p_gold = sub.add_parser("gold", help="金标冷启动")
    p_gold_sub = p_gold.add_subparsers(dest="gold_command", required=True)
    p_gold_boot = p_gold_sub.add_parser(
        "bootstrap", help="从语料生成候选金标（合成问题，需人工确认）"
    )
    p_gold_boot.add_argument("--limit", type=int, default=20, help="最多生成多少条")
    p_gold_boot.add_argument("--per-doc", type=int, default=1, help="每份文档取几个块")
    p_gold_boot.add_argument("--top-k", type=int, default=10, help="回捞名次上限")
    p_gold_boot.add_argument("--min-chars", type=int, default=80, help="跳过过短的块")
    p_gold_boot.add_argument("--out", default="gold_candidates.jsonl")
    p_gold_boot.add_argument("--dsn", default=None)
    p_gold_boot.set_defaults(func=_cmd_gold)

    p_terms = sub.add_parser("index-terms", help="为已有语料补建 BM25 词频索引")
    p_terms.add_argument("--batch", type=int, default=500)
    p_terms.add_argument("--dsn", default=None)
    p_terms.set_defaults(func=_cmd_index_terms)

    p_source = sub.add_parser("source", help="按引用（chunk_id）还原原文与位置")
    p_source.add_argument("chunk_id")
    p_source.add_argument("--context", type=int, default=1, help="前后各取几个兄弟块")
    p_source.add_argument("--dsn", default=None)
    p_source.set_defaults(func=_cmd_source)

    p_regress = sub.add_parser("regress", help="回答质量回归夹具（拒答/错答/漏引用/截断）")
    p_regress.add_argument("--cases", default="bench/regress/cases.jsonl")
    p_regress.add_argument("--only", default="", help="只跑某个 class，逗号分隔")
    p_regress.add_argument("--dsn", default=None)
    p_regress.set_defaults(func=_cmd_regress)

    p_ingest_legacy = sub.add_parser("ingest-legacy", help="批量导入旧项目 IR")
    p_ingest_legacy.add_argument("--runs", required=True)
    p_ingest_legacy.add_argument("--storage", required=True)
    p_ingest_legacy.add_argument("--archive", default=None, help="原件归档目录（可选）")
    p_ingest_legacy.add_argument("--limit", type=int, default=None)
    p_ingest_legacy.add_argument("--activate", action="store_true", help="入库后切换到该向量空间")
    p_ingest_legacy.add_argument("--probe-queries", default=None)
    p_ingest_legacy.add_argument("--probe-baseline", default=None)
    p_ingest_legacy.add_argument("--probe-top-k", type=int, default=8)
    p_ingest_legacy.add_argument("--block-on-degraded", action="store_true")
    p_ingest_legacy.add_argument("--dsn", default=None)
    p_ingest_legacy.set_defaults(func=_cmd_ingest_legacy)

    p_ingest_rgb = sub.add_parser("ingest-rgb", help="导入 RGB zh_fact passage")
    p_ingest_rgb.add_argument("--path", required=True)
    p_ingest_rgb.add_argument("--limit", type=int, default=None)
    p_ingest_rgb.add_argument("--activate", action="store_true")
    p_ingest_rgb.add_argument("--probe-queries", default=None)
    p_ingest_rgb.add_argument("--probe-baseline", default=None)
    p_ingest_rgb.add_argument("--probe-top-k", type=int, default=8)
    p_ingest_rgb.add_argument("--block-on-degraded", action="store_true")
    p_ingest_rgb.add_argument("--dsn", default=None)
    p_ingest_rgb.set_defaults(func=_cmd_ingest_rgb)

    p_rebuild = sub.add_parser("rebuild", help="blue-green：写入新库并跑探针")
    p_rebuild.add_argument("--target-dsn", required=True)
    p_rebuild.add_argument("--runs", default=None)
    p_rebuild.add_argument("--storage", default=None)
    p_rebuild.add_argument("--rgb", default=None, help="RGB JSONL 蓝绿重建")
    p_rebuild.add_argument("--archive", default=None)
    p_rebuild.add_argument("--limit", type=int, default=None)
    p_rebuild.add_argument("--activate", action="store_true")
    p_rebuild.add_argument("--allow-existing", action="store_true")
    p_rebuild.add_argument("--probe-queries", default=None)
    p_rebuild.add_argument("--probe-baseline", default=None)
    p_rebuild.add_argument("--probe-top-k", type=int, default=8)
    p_rebuild.set_defaults(func=_cmd_rebuild)

    p_search = sub.add_parser("search", help="检索证据")
    p_search.add_argument("query")
    p_search.add_argument("--top-k", type=int, default=None)
    p_search.add_argument("--recall-k", type=int, default=None)
    p_search.add_argument("--rerank-top-n", type=int, default=None)
    p_search.add_argument("--no-rerank", action="store_true")
    p_search.add_argument("--json", action="store_true")
    p_search.add_argument("--dsn", default=None)
    p_search.set_defaults(func=_cmd_search)

    p_retitle = sub.add_parser("retitle", help="按正文推导文档展示名（doc_id 不变）")
    p_retitle.add_argument("--dsn", default=None)
    p_retitle.add_argument("--config", default=None)
    p_retitle.add_argument("--dry-run", action="store_true")
    p_retitle.set_defaults(func=_cmd_retitle)

    p_eval_l1 = sub.add_parser("eval-l1", help="用旧 queries.jsonl 复现 L1 指标")
    p_eval_l1.add_argument("--queries", required=True)
    p_eval_l1.add_argument("--out", default="bench/reports/l1_m1.json")
    p_eval_l1.add_argument("--limit", type=int, default=None)
    p_eval_l1.add_argument("--top-k", type=int, default=10)
    p_eval_l1.add_argument("--recall-k", type=int, default=50)
    p_eval_l1.add_argument("--rerank-top-n", type=int, default=50)
    p_eval_l1.add_argument("--no-rerank", action="store_true")
    p_eval_l1.add_argument(
        "--max-unresolved-rate",
        type=float,
        default=None,
        help="可选：qrels 未解析比例超过该值时返回非 0（默认只报告，不失败）",
    )
    p_eval_l1.add_argument(
        "--qrels",
        default=None,
        help="可选：locator 格式 qrels；使用后不再依赖 queries.jsonl 的 chunk_id",
    )
    p_eval_l1.add_argument("--dsn", default=None)
    p_eval_l1.set_defaults(func=_cmd_eval_l1)


    p_eval_l2 = sub.add_parser("eval-l2", help="可答性闸门评测")
    p_eval_l2.add_argument("--dataset", required=True)
    p_eval_l2.add_argument("--out", default="bench/reports/l2.json")
    p_eval_l2.add_argument("--limit", type=int, default=None)
    p_eval_l2.add_argument("--top-k", type=int, default=8)
    p_eval_l2.add_argument("--recall-k", type=int, default=50)
    p_eval_l2.add_argument("--rerank-top-n", type=int, default=30)
    p_eval_l2.add_argument("--no-rerank", action="store_true")
    p_eval_l2.add_argument("--delay", type=float, default=0.0, help="每次判定后休眠秒数")
    p_eval_l2.add_argument("--dsn", default=None)
    p_eval_l2.set_defaults(func=_cmd_eval_l2)

    p_eval_gate = sub.add_parser(
        "eval-gate",
        help="用已有 L2 raw decision 重放 gate 策略（不调用 LLM）",
    )
    p_eval_gate.add_argument("--report", required=True)
    p_eval_gate.add_argument("--out", default="bench/reports/gate_sweep.json")
    p_eval_gate.add_argument("--sweep", action="store_true")
    p_eval_gate.add_argument("--partial-min-coverage", type=float, default=0.0)
    p_eval_gate.add_argument("--response-mode", default="balanced")
    p_eval_gate.add_argument("--refuse-on-conflict", action="store_true")
    p_eval_gate.add_argument("--degraded-action", default="answer")
    p_eval_gate.set_defaults(func=_cmd_eval_gate)

    p_eval_rgb = sub.add_parser("eval-rgb", help="在 RGB zh_fact 上评测检索与答案")
    p_eval_rgb.add_argument("--path", required=True)
    p_eval_rgb.add_argument("--out", default="bench/reports/rgb_m2.json")
    p_eval_rgb.add_argument("--limit", type=int, default=None)
    p_eval_rgb.add_argument("--top-k", type=int, default=5)
    p_eval_rgb.add_argument("--recall-k", type=int, default=50)
    p_eval_rgb.add_argument("--rerank-top-n", type=int, default=30)
    p_eval_rgb.add_argument("--no-rerank", action="store_true")
    p_eval_rgb.add_argument("--delay", type=float, default=0.0, help="每条样本后休眠秒数")
    p_eval_rgb.add_argument("--no-answer", action="store_false", dest="answer")
    p_eval_rgb.add_argument("--llm-judge", action="store_true")
    p_eval_rgb.add_argument(
        "--nli-support", action="store_true", help="对生成答案做句子级 NLI 引用支持"
    )
    p_eval_rgb.add_argument(
        "--no-counterfactual", action="store_false", dest="counterfactual"
    )
    p_eval_rgb.add_argument("--dsn", default=None)
    p_eval_rgb.set_defaults(func=_cmd_eval_rgb, answer=True, counterfactual=True)






    p_shadow = sub.add_parser("shadow", help="用 trace 候选集回放 RRF，不改线上流量")
    p_shadow.add_argument("--dsn", default=None)
    p_shadow.add_argument("--limit", type=int, default=100)
    p_shadow.add_argument("--top-k", type=int, default=8)
    p_shadow.add_argument("--out", default="bench/reports/shadow.json")
    p_shadow.set_defaults(func=_cmd_shadow)

    p_canary = sub.add_parser("canary", help="创建实验或手动跑一次 canary 护栏 tick")
    p_canary.add_argument("action", choices=("start", "tick"))
    p_canary.add_argument("--dsn", default=None)
    p_canary.add_argument("--param", default="retrieval.rerank_fusion")
    p_canary.add_argument("--from-value", type=float, default=0.0)
    p_canary.add_argument("--to-value", type=float, default=1.0)
    p_canary.add_argument("--hypothesis", default="")
    p_canary.set_defaults(func=_cmd_canary)

    p_params = sub.add_parser("params", help="参数注册表")
    p_params.add_argument("action", choices=("seed", "list"))
    p_params.add_argument("--dsn", default=None)
    p_params.set_defaults(func=_cmd_params)

    p_autopilot = sub.add_parser("autopilot", help="控制器建议 / canary 手动 tick")
    p_autopilot.add_argument(
        "autopilot_command", choices=("propose", "tick", "escalate")
    )
    p_autopilot.set_defaults(func=_cmd_autopilot)

    p_probe = sub.add_parser("probe", help="语料增长探针")
    p_probe.add_argument("--queries", required=True)
    p_probe.add_argument("--dsn", default=None)
    p_probe.add_argument("--out", default="bench/reports/probe.json")
    p_probe.add_argument("--top-k", type=int, default=8)
    p_probe.add_argument("--baseline", default=None)
    p_probe.set_defaults(func=_cmd_probe)

    p_dashboard = sub.add_parser("dashboard", help="生成 M2/M3 单文件 HTML 面板")
    p_dashboard.add_argument("--dsn", default=None)
    p_dashboard.add_argument("--reports-dir", default="bench/reports")
    p_dashboard.add_argument("--out", default="bench/reports/dashboard.html")
    p_dashboard.set_defaults(func=_cmd_dashboard)


    p_activate = sub.add_parser("activate-spec", help="切换当前生效向量空间")
    p_activate.add_argument("--spec-id", required=True)
    p_activate.add_argument("--dsn", default=None)
    p_activate.set_defaults(func=_cmd_activate_spec)

    p_report = sub.add_parser("report", help="日报告与抽样")
    p_report_sub = p_report.add_subparsers(dest="report_command", required=True)
    p_report_daily = p_report_sub.add_parser("daily")
    p_report_daily.add_argument("--date", default=None, help="YYYY-MM-DD，默认今天")
    p_report_daily.add_argument("--out", default=None)
    p_report_daily.add_argument("--random-n", type=int, default=40)
    p_report_daily.add_argument("--negative-n", type=int, default=30)
    p_report_daily.add_argument("--dsn", default=None)
    p_report_daily.set_defaults(func=_cmd_report_daily)

    p_attribute = sub.add_parser("attribute", help="对单条 trace 做失败归因")
    p_attribute.add_argument("--request-id", required=True)
    p_attribute.add_argument(
        "--gold",
        default=None,
        help="逗号分隔的 gold chunk_id；有 gold 才能区分召回/排序/生成",
    )
    p_attribute.add_argument("--gold-answer", default=None, help="标准答案；用于 LLM 判分反事实")
    p_attribute.add_argument(
        "--deep", action="store_true", help="执行 gold 证据/关闭 rerank/闸门复测反事实"
    )
    p_attribute.add_argument("--gate-threshold", type=float, default=None)
    p_attribute.add_argument("--dsn", default=None)
    p_attribute.set_defaults(func=_cmd_attribute)

    return parser
