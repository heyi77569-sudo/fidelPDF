"""语料回归门禁：新增 PDF 后自动发现并定位排版问题。

设计目标（对齐 docs/TEST_REPORT_20261215.md 的排查流程）：

1. **增量友好**：`corpus/` 下丢进新 PDF 就能跑，不需要改代码、不需要改配置。
   每个新文档自动产出页级/块级明细，失败项带「哪一页、哪个块、为什么」。
2. **只看净增**：源稿自身排版已坏的文档（SGS 双语 SDS 源稿 1,634 处碰撞）
   不会因为「绝对量高」被判失败 —— 门禁衡量我们**引入**了多少新问题。
3. **可回归**：`--baseline <summary.json>` 与历史轮次对比，任何指标恶化都会点名。
4. **可分级**：`--max-net-collisions` / `--max-overflow` 等阈值可调，默认按当前
   语料实测设成「不倒退」的水平；`--strict` 用零容忍（适合作发布门禁）。

用法：
    # 快速自检（mock 翻译，零 API 费用，每份文档前 3 页）
    .venv/bin/python scripts/corpus_gate.py --max-pages 3

    # 全量（整本，慢）
    .venv/bin/python scripts/corpus_gate.py --max-pages 0

    # 与上一轮对比（任何指标恶化即失败）
    .venv/bin/python scripts/corpus_gate.py --baseline corpus/_reports/<ts>/summary.json

    # 发布门禁：零容忍
    .venv/bin/python scripts/corpus_gate.py --strict --max-pages 0

退出码：0 通过；1 有失败项；2 无 PDF 可跑。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any, Optional

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from rich.console import Console  # noqa: E402
from rich.table import Table  # noqa: E402

try:
    from scripts.ab_benchmark import _net_collisions, _net_oob, _resolve_tm_path, run_ab
except ImportError:
    from ab_benchmark import _net_collisions, _net_oob, _resolve_tm_path, run_ab  # type: ignore

# 默认阈值：按当前 32 份语料实测值留出余量，做到「不倒退」而非「零缺陷」。
DEFAULT_MAX_NET_COLLISIONS = 60
DEFAULT_MAX_NET_OOB = 12
DEFAULT_MAX_OVERFLOW = 220

# 已知缺陷基线：仓库存放的 corpus/known_issues.json。只对这些**老文档**放宽到实测值，
# 新文档一律走默认阈值；任何老文档指标变差仍然失败（净增比较，不是绝对值放行）。
KNOWN_ISSUES_NAME = "known_issues.json"


def _load_known_issues(corpus_dir: Path) -> tuple[dict[str, dict[str, int]], Optional[int]]:
    """Return `(documents, max_pages_at_generation)`.

    基线是用某个 `--max-pages` 跑出来的实测值，换一个页数范围就不可比（3 页样本的
    缺陷数远小于整本）。所以基线自带 `max_pages`，页数不匹配时**不启用**，避免用
    「3 页的宽松阈值」放行「整本的严重问题」。
    """
    path = corpus_dir / KNOWN_ISSUES_NAME
    if not path.is_file():
        return {}, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}, None
    docs = data.get("documents")
    scope = data.get("max_pages")
    return (docs if isinstance(docs, dict) else {}), (int(scope) if isinstance(scope, int) else None)


def _num(row: dict[str, Any], key: str) -> int:
    return int(row.get(key) or 0)


def _doc_defects(row: dict[str, Any]) -> dict[str, int]:
    """Per-document defect counts, in the same units the gate compares on."""
    b = row["b"]
    return {
        "net_collisions": _net_collisions_key(b),
        "net_oob": _net_oob_key(b),
        "overflow": _num(b, "total_overflow_blocks"),
        "ghost": _num(b, "total_ghost_chars"),
        # Pixel-level residual ink (outlined copy): text-layer ghost count is blind to it.
        "ink_stalled": _num(b, "total_ink_stalled_blocks"),
        "fallback": _num(b, "total_fallback_blocks"),
        "tofu": _num(b, "total_tofu_glyphs"),
    }


def _net_collisions_key(rep: dict[str, Any]) -> int:
    return max(_num(rep, "total_rendered_collisions") - _num(rep, "source_rendered_collisions"), 0)


def _net_oob_key(rep: dict[str, Any]) -> int:
    return max(_num(rep, "total_width_oob") - _num(rep, "source_width_oob"), 0)


def _compare_baseline(
    current: list[dict[str, Any]], baseline: dict[str, dict[str, Any]]
) -> list[str]:
    """Return one message per metric that got worse than the recorded baseline."""
    problems: list[str] = []
    for row in current:
        rel = row["rel_path"]
        prev = baseline.get(rel)
        if prev is None:
            continue
        cur_d = _doc_defects(row)
        prev_b = prev["b"]
        prev_d = {
            "net_collisions": _net_collisions_key(prev_b),
            "net_oob": _net_oob_key(prev_b),
            "overflow": _num(prev_b, "total_overflow_blocks"),
            "ghost": _num(prev_b, "total_ghost_chars"),
            "ink_stalled": _num(prev_b, "total_ink_stalled_blocks"),
        }
        for key, label in (
            ("net_collisions", "净增碰撞"),
            ("net_oob", "净增越界"),
            ("overflow", "溢出块"),
            ("ghost", "重影字符"),
            ("ink_stalled", "残留轮廓块"),
        ):
            if cur_d[key] > prev_d[key]:
                problems.append(f"{rel}: {label} {prev_d[key]} -> {cur_d[key]}")
    return problems


def _threshold_failures(
    results: list[dict[str, Any]],
    args: argparse.Namespace,
    known: Optional[dict[str, dict[str, int]]] = None,
) -> list[str]:
    """Threshold + known-issue check.

    `known` 里登记过的文档，阈值取「默认阈值」与「该文档已登记值」的较大者 —— 即
    已知缺陷不被当成新问题，但**一旦变差就失败**。未登记的文档完全走默认阈值。
    """
    fails: list[str] = []
    known = known or {}
    for row in results:
        d = _doc_defects(row)
        rel = row["rel_path"]
        tol = known.get(rel) or {}
        lim_col = max(args.max_net_collisions, int(tol.get("net_collisions", 0) or 0))
        lim_oob = max(args.max_net_oob, int(tol.get("net_oob", 0) or 0))
        lim_ov = max(args.max_overflow, int(tol.get("overflow", 0) or 0))
        lim_ghost = max(0, int(tol.get("ghost", 0) or 0))
        if d["net_collisions"] > lim_col:
            fails.append(f"{rel}: 净增碰撞 {d['net_collisions']} > {lim_col}")
        if d["net_oob"] > lim_oob:
            fails.append(f"{rel}: 净增越界 {d['net_oob']} > {lim_oob}")
        if d["overflow"] > lim_ov:
            fails.append(f"{rel}: 溢出块 {d['overflow']} > {lim_ov}")
        if d["ghost"] > lim_ghost:
            fails.append(f"{rel}: 重影字符 {d['ghost']} > {lim_ghost}（clean base 残留源文字）")
        if d["ink_stalled"] > 0:
            fails.append(f"{rel}: 残留轮廓块 {d['ink_stalled']}（clean base 块内像素未变化，矢量轮廓正文未擦净）")
        if d["fallback"] > 0:
            fails.append(f"{rel}: 翻译回退 {d['fallback']} 块（未取到译文）")
        if d["tofu"] > 0:
            fails.append(f"{rel}: 缺字豆腐块 {d['tofu']} 个（/FidelF* 输出含 <0000>）")
    return fails


def _worst_pages(row: dict[str, Any], top: int = 3) -> str:
    """Point the operator at the worst pages of a failing document."""
    pages = row["b"].get("pages") or []
    ranked = sorted(
        pages,
        key=lambda m: (
            -_num(m, "rendered_glyph_collisions"),
            -_num(m, "overflow_blocks"),
            -_num(m, "width_oob_blocks"),
        ),
    )
    picked = [m for m in ranked if _num(m, "rendered_glyph_collisions") or _num(m, "overflow_blocks") or _num(m, "width_oob_blocks")][:top]
    if not picked:
        return "-"
    return ", ".join(
        f"p{_num(m, 'page_index') + 1}(col{_num(m, 'rendered_glyph_collisions')}"
        f"/ov{_num(m, 'overflow_blocks')}/oob{_num(m, 'width_oob_blocks')})"
        for m in picked
    )


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="FidelPDF 语料回归门禁（增量友好）")
    ap.add_argument("--corpus", type=Path, default=Path("corpus"))
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--max-pages", type=int, default=3, help="0 = 整本（慢，发布门禁用）")
    ap.add_argument("--provider", choices=("mock", "openai"), default="mock")
    ap.add_argument("--model", default=None)
    ap.add_argument(
        "--tm",
        default=None,
        help="SQLite TM path (default corpus/_cache/tm.sqlite for openai; 'none' disables)",
    )
    ap.add_argument("--cache-mode", choices=("reuse", "replay", "strict"), default="reuse")
    ap.add_argument("--lang", default="zh")
    ap.add_argument("--only", default=None, help="只跑匹配的样本（子串或 glob）")
    ap.add_argument("--baseline", type=Path, default=None, help="历史 summary.json，用于对比")
    ap.add_argument("--max-net-collisions", type=int, default=DEFAULT_MAX_NET_COLLISIONS)
    ap.add_argument("--max-net-oob", type=int, default=DEFAULT_MAX_NET_OOB)
    ap.add_argument("--max-overflow", type=int, default=DEFAULT_MAX_OVERFLOW)
    ap.add_argument("--strict", action="store_true", help="零容忍：任何净增缺陷或重影都失败")
    args = ap.parse_args(argv)

    if args.strict:
        args.max_net_collisions = 0
        args.max_net_oob = 0
        args.max_overflow = 0

    console = Console()
    console.print(f"[bold]FidelPDF 语料回归门禁[/bold]  corpus={args.corpus}  pages={args.max_pages or 'all'}  provider={args.provider}")

    summary = run_ab(
        args.corpus,
        args.out,
        lang=args.lang,
        max_pages=args.max_pages,
        provider=args.provider,
        model=args.model,
        images="none",
        dump_ir="none",
        only=args.only,
        tm_path=_resolve_tm_path(args.tm, args.provider),
        cache_mode=args.cache_mode,
    )
    results = summary.get("results") or []
    errors = summary.get("errors") or []
    if not results and not errors:
        console.print("[red]没有找到任何 PDF[/red] —— 把待测文档放进 corpus/01_*..05_* 再跑。")
        return 2

    tbl = Table(title="逐文档净增缺陷")
    for col, just in (("样本", "left"), ("页", "right"), ("净增碰撞", "right"), ("净增越界", "right"), ("溢出块", "right"), ("重影", "right"), ("最差页", "left")):
        tbl.add_column(col, justify=just)  # type: ignore[arg-type]
    for row in results:
        d = _doc_defects(row)
        tbl.add_row(
            row["rel_path"][:46],
            str(_num(row["b"], "pages_evaluated")),
            str(d["net_collisions"]),
            str(d["net_oob"]),
            str(d["overflow"]),
            str(d["ghost"]),
            _worst_pages(row),
        )
    console.print(tbl)

    stats_rows = [r["translation_stats_b"] for r in results if isinstance(r.get("translation_stats_b"), dict)]
    if stats_rows:
        l1 = sum(int(s.get("l1_hits", 0) or 0) for s in stats_rows)
        l2 = sum(int(s.get("l2_reuse_hits", 0) or 0) for s in stats_rows)
        dedup = sum(int(s.get("dedup_reused", 0) or 0) for s in stats_rows)
        skip = sum(int(s.get("passthrough_skipped", 0) or 0) for s in stats_rows)
        llm_b = sum(int(s.get("llm_translated", 0) or 0) for s in stats_rows)
        calls = sum(int((s.get("totals") or {}).get("calls", 0) or 0) for s in stats_rows)
        prompt_t = sum(int((s.get("totals") or {}).get("prompt_tokens", 0) or 0) for s in stats_rows)
        cached_t = sum(int((s.get("totals") or {}).get("cached_tokens", 0) or 0) for s in stats_rows)
        comp_t = sum(int((s.get("totals") or {}).get("completion_tokens", 0) or 0) for s in stats_rows)
        total_t = sum(int((s.get("totals") or {}).get("total_tokens", 0) or 0) for s in stats_rows)
        console.print(
            f"[dim]Cache & Token Bill (B): L1={l1} L2={l2} dedup={dedup} skip={skip} llm={llm_b} | "
            f"calls={calls} prompt={prompt_t} (cached={cached_t}) comp={comp_t} total={total_t}[/dim]"
        )

    known, known_scope = _load_known_issues(args.corpus)
    if known and known_scope is not None and known_scope != args.max_pages:
        console.print(
            f"[yellow]注意：{KNOWN_ISSUES_NAME} 是基于 --max-pages {known_scope} 实测的，"
            f"本次是 {args.max_pages}，页数不匹配 -> 不启用已知缺陷基线（按默认阈值判定）[/yellow]"
        )
        known = {}
    fails = _threshold_failures(results, args, known)
    if args.baseline and args.baseline.is_file():
        base = json.loads(args.baseline.read_text(encoding="utf-8"))
        prev = {r["rel_path"]: r for r in base.get("results") or []}
        regressions = _compare_baseline(results, prev)
        if regressions:
            console.print("\n[yellow]相对基线恶化：[/yellow]")
            for msg in regressions:
                console.print(f"  [yellow]{msg}[/yellow]")
            fails.extend(regressions)

    if errors:
        console.print("\n[red]解析/渲染失败的样本（必须先修掉才能出结论）：[/red]")
        for e in errors:
            console.print(f"  [red]{e['rel_path']}[/red] @ {e['stage']}: {e['error_type']}: {e['message'][:140]}")
            fails.append(f"{e['rel_path']}: {e['error_type']} @ {e['stage']}")

    if fails:
        console.print(f"\n[red]门禁未通过：{len(fails)} 项[/red]")
        for f in fails[:40]:
            console.print(f"  [red]✗[/red] {f}")
        console.print(
            "\n定位工具：\n"
            "  .venv/bin/python scripts/diagnose_pdf.py <pdf> --pages <起-止> --top 10\n"
            f"  完整报告：{(Path(summary.get('out_dir', '')) / 'report.html')}"
        )
        return 1

    console.print(f"\n[green]门禁通过：{len(results)} 份文档，无净增缺陷超标[/green]")
    console.print(f"报告：{Path(summary.get('out_dir', '')) / 'report.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
