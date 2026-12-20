"""Automated translation quality evaluation suite (L2 deterministic + L3 LLM judge + HTML report)."""

from __future__ import annotations

import ast
import html
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from fidelpdf.errors import WARN_TERM_MISS, WARN_TRANSLATE_FALLBACK
from fidelpdf.ir.schema import BlockIR, IRDocument, TRANSLATABLE_CHANNELS
from fidelpdf.langs import is_cjk_target, target_language_name
from fidelpdf.passes.pass6_translator import (
    TranslatorProvider,
    _contains_term,
    _extract_json_object,
    _looks_translatable,
    _visual_weight,
    looks_like_untranslated_echo,
    validate_translation_detail,
)

JUDGE_DIMS: tuple[str, ...] = ("faithfulness", "fluency", "terminology", "formatting")

_KEEP_RE = re.compile(r"\{\{KEEP_\d+\}\}")
_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_ACRONYM_RE = re.compile(r"\b[A-Z]{2,}[A-Z0-9\-/]*\b")
_MODEL_CODE_RE = re.compile(r"\b[A-Za-z]*\d+[A-Za-z0-9\-/.]*\b")
_LATIN_LETTER_RE = re.compile(r"[A-Za-z]")
_CJK_IDEOGRAPH_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_CJK_FLANKED_PUNCT_RE = re.compile(
    r"(?<=[\u3400-\u4dbf\u4e00-\u9fff])[,.?!](?=[\u3400-\u4dbf\u4e00-\u9fff])"
)
_NUMERIC_TOKEN_RE = re.compile(r"(?<![A-Za-z_\d.])\d+(?:,\d{3})*(?:\.\d+)?")
_PROSE_BLOCK_TYPES = frozenset({"paragraph", "caption", "list_item"})

COMPOSITE_WEIGHTS: dict[str, float] = {
    "keep_token_fidelity": 0.20,
    "numeric_fidelity": 0.15,
    "no_fallback": 0.15,
    "no_echo": 0.15,
    "no_source_leak": 0.10,
    "glossary_adherence": 0.10,
    "term_consistency": 0.05,
    "length_ok": 0.05,
    "cjk_punct_score": 0.05,
}


class BlockQualityIssue(BaseModel):
    page_index: int
    block_id: str
    block_type: str
    severity: int
    issues: list[str] = Field(default_factory=list)
    src_text: str = ""
    dst_text: str = ""


class DocTranslationQuality(BaseModel):
    job_id: str
    source_lang: str
    target_lang: str
    blocks_total: int = 0
    translatable_blocks: int = 0
    translated_blocks: int = 0
    fallback_count: int = 0
    fallback_rate: float = 0.0
    echo_count: int = 0
    echo_rate: float = 0.0
    source_leak_count: int = 0
    source_leak_rate: float = 0.0
    keep_token_total: int = 0
    keep_token_preserved: int = 0
    keep_token_fidelity: float = 1.0
    numeric_checked: int = 0
    numeric_passed: int = 0
    numeric_fidelity: float = 1.0
    glossary_matched: int = 0
    glossary_passed: int = 0
    glossary_adherence: float = 1.0
    term_consistency: float = 1.0
    length_anomaly_count: int = 0
    length_anomaly_rate: float = 0.0
    cjk_punct_anomaly_count: int = 0
    cjk_punct_score: float = 1.0
    composite_score: float = 100.0
    worst_blocks: list[BlockQualityIssue] = Field(default_factory=list)
    translation_stats: Optional[dict[str, Any]] = None


class SampleBlock(BaseModel):
    page_index: int
    block_id: str
    block_type: str
    bucket: str
    src_text: str
    dst_text: str
    has_protected_tokens: bool = False


class PairwiseJudgeItem(BaseModel):
    page_index: int
    block_id: str
    block_type: str
    bucket: str
    src_text: str
    dst_a: str
    dst_b: str
    presented_order: Literal["AB", "BA"]
    winner: Literal["A", "B", "tie"]
    scores_a: dict[str, float] = Field(default_factory=dict)
    scores_b: dict[str, float] = Field(default_factory=dict)
    reason: str = ""
    skipped_identical: bool = False


class PairwiseJudgeSummary(BaseModel):
    sample_count: int = 0
    judged_count: int = 0
    identical_ties: int = 0
    a_wins: int = 0
    b_wins: int = 0
    ties: int = 0
    a_win_rate: float = 0.0
    b_win_rate: float = 0.0
    mean_scores_a: dict[str, float] = Field(default_factory=dict)
    mean_scores_b: dict[str, float] = Field(default_factory=dict)
    items: list[PairwiseJudgeItem] = Field(default_factory=list)


class SingleJudgeItem(BaseModel):
    page_index: int
    block_id: str
    block_type: str
    bucket: str
    src_text: str
    dst_text: str
    scores: dict[str, float] = Field(default_factory=dict)
    mean_score: float = 0.0
    reason: str = ""


class SingleJudgeSummary(BaseModel):
    sample_count: int = 0
    judged_count: int = 0
    mean_scores: dict[str, float] = Field(default_factory=dict)
    overall_mean: float = 0.0
    items: list[SingleJudgeItem] = Field(default_factory=list)


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _cap_text(text: str, limit: int = 240) -> str:
    return (text or "")[:limit]


def _strip_glossary_targets(text: str, glossary_targets: list[str]) -> str:
    out = text
    for tgt in glossary_targets:
        if tgt:
            out = re.sub(re.escape(tgt), " ", out, flags=re.IGNORECASE)
    return out


def _has_source_leak(dst_text: str, target_lang: str, glossary_targets: list[str]) -> bool:
    if not dst_text or not dst_text.strip():
        return False
    cleaned = _KEEP_RE.sub(" ", dst_text)
    cleaned = _URL_RE.sub(" ", cleaned)
    cleaned = _strip_glossary_targets(cleaned, glossary_targets)
    if is_cjk_target(target_lang):
        cleaned = _ACRONYM_RE.sub(" ", cleaned)
        cleaned = _MODEL_CODE_RE.sub(" ", cleaned)
        total_letters = sum(1 for ch in cleaned if ch.isalpha())
        if total_letters < 12:
            return False
        latin_letters = len(_LATIN_LETTER_RE.findall(cleaned))
        return (latin_letters / total_letters) > 0.45
    return bool(_CJK_IDEOGRAPH_RE.search(cleaned))


def _has_numeric_in_src(src_text: str) -> bool:
    cleaned = _KEEP_RE.sub(" ", src_text or "")
    return bool(_NUMERIC_TOKEN_RE.search(cleaned))


def _check_numeric_ok(blk: BlockIR, src_text: str, dst_text: str) -> bool:
    ok, _, reason = validate_translation_detail(
        src_text, dst_text, protected_tokens=blk.protected_tokens, glossary=None
    )
    if ok:
        return True
    if "missing numeric" in reason:
        return False
    # If placeholder or echo failed before numeric check ran, verify numbers on keep-stripped text.
    src_no_keep = _KEEP_RE.sub(" ", src_text)
    dst_no_keep = _KEEP_RE.sub(" ", dst_text)
    ok2, _, reason2 = validate_translation_detail(
        src_no_keep, dst_no_keep, protected_tokens=None, glossary=None
    )
    if not ok2 and "missing numeric" in reason2:
        return False
    return True


def _extract_translation_stats(ir: IRDocument) -> Optional[dict[str, Any]]:
    raw = getattr(ir.doc_meta, "translation_stats", None)
    if raw is None:
        return None
    if hasattr(raw, "model_dump"):
        return raw.model_dump()
    if isinstance(raw, dict):
        return dict(raw)
    return None


def _iter_unlocked_translatable_pages(ir: IRDocument) -> list[tuple[int, BlockIR]]:
    rows: list[tuple[int, BlockIR]] = []
    for page in ir.pages:
        if page.preflight.route_channel not in TRANSLATABLE_CHANNELS:
            continue
        for blk in page.blocks:
            if not blk.locked:
                rows.append((page.page_index, blk))
    return rows


def evaluate_ir_translation_quality(ir: IRDocument) -> DocTranslationQuality:
    """Zero-token deterministic L2 translation quality audit on an IRDocument."""
    target_lang = (ir.doc_meta.target_lang or "zh").strip()
    source_lang = (ir.doc_meta.source_lang or "auto").strip()
    cjk_target = is_cjk_target(target_lang)
    glossary = ir.doc_meta.glossary or {}
    glossary_items = [
        (str(k).strip(), str(v).strip())
        for k, v in glossary.items()
        if str(k).strip() and str(v).strip() and not (len(str(k).strip()) == 1 and str(k).strip().isascii())
    ]
    glossary_targets = sorted({v for _, v in glossary_items}, key=len, reverse=True)

    rows = _iter_unlocked_translatable_pages(ir)
    blocks_total = len(rows)
    translatable_blocks = 0
    translated_blocks = 0
    fallback_count = 0
    echo_count = 0
    source_leak_count = 0
    keep_token_total = 0
    keep_token_preserved = 0
    numeric_checked = 0
    numeric_passed = 0
    glossary_matched = 0
    glossary_passed = 0
    length_checked = 0
    length_anomaly_count = 0
    cjk_punct_anomaly_count = 0

    block_issues: dict[tuple[int, str], BlockQualityIssue] = {}
    repeat_groups: dict[str, list[tuple[tuple[int, str], str]]] = defaultdict(list)

    def _add_issue(p_idx: int, blk: BlockIR, msg: str, sev: int) -> None:
        key = (p_idx, blk.id)
        entry = block_issues.get(key)
        if entry is None:
            entry = BlockQualityIssue(
                page_index=p_idx,
                block_id=blk.id,
                block_type=blk.block_type,
                severity=0,
                issues=[],
                src_text=_cap_text(blk.src_text),
                dst_text=_cap_text(blk.dst_text or ""),
            )
            block_issues[key] = entry
        entry.severity += sev
        entry.issues.append(msg)

    for p_idx, blk in rows:
        src = blk.src_text or ""
        dst = blk.dst_text or ""
        if not _looks_translatable(src):
            continue
        translatable_blocks += 1
        has_dst = bool(dst.strip())
        if has_dst:
            translated_blocks += 1
            repeat_groups[_norm_ws(src)].append(((p_idx, blk.id), _norm_ws(dst)))
        else:
            _add_issue(p_idx, blk, "missing_translation", 5)

        if WARN_TRANSLATE_FALLBACK in blk.warnings:
            fallback_count += 1
            _add_issue(p_idx, blk, "fallback", 4)
        if has_dst and looks_like_untranslated_echo(src, dst):
            echo_count += 1
            _add_issue(p_idx, blk, "untranslated_echo", 4)
        if has_dst and _has_source_leak(dst, target_lang, glossary_targets):
            source_leak_count += 1
            _add_issue(p_idx, blk, "source_leak", 3)

        expected_keeps = _KEEP_RE.findall(src)
        if expected_keeps:
            keep_token_total += len(expected_keeps)
            dst_keep_counts = Counter(_KEEP_RE.findall(dst))
            missing_keeps: list[str] = []
            for tok in expected_keeps:
                if dst_keep_counts[tok] > 0:
                    dst_keep_counts[tok] -= 1
                    keep_token_preserved += 1
                else:
                    missing_keeps.append(tok)
            if missing_keeps:
                _add_issue(p_idx, blk, f"missing_keep:{','.join(missing_keeps[:4])}", 5 * len(missing_keeps))

        if has_dst and _has_numeric_in_src(src):
            numeric_checked += 1
            if _check_numeric_ok(blk, src, dst):
                numeric_passed += 1
            else:
                _add_issue(p_idx, blk, "numeric_mismatch", 3)

        if has_dst and glossary_items:
            src_fold, dst_fold = src.casefold(), dst.casefold()
            for s_term, d_term in glossary_items:
                if _contains_term(s_term.casefold(), src_fold):
                    glossary_matched += 1
                    if _contains_term(d_term.casefold(), dst_fold):
                        glossary_passed += 1
                    else:
                        _add_issue(p_idx, blk, f"glossary_miss:{s_term}->{d_term}", 2)
        if WARN_TERM_MISS in blk.warnings and not any(
            i.startswith("glossary_miss:") for i in (block_issues.get((p_idx, blk.id)).issues if (p_idx, blk.id) in block_issues else [])
        ):
            _add_issue(p_idx, blk, "term_miss_warning", 1)

        if has_dst and blk.block_type in _PROSE_BLOCK_TYPES and len(src.strip()) >= 16:
            src_w = sum(_visual_weight(ch) for ch in _KEEP_RE.sub("", src).strip())
            dst_w = sum(_visual_weight(ch) for ch in _KEEP_RE.sub("", dst).strip())
            if src_w > 0:
                length_checked += 1
                ratio = dst_w / src_w
                if ratio < 0.25 or ratio > 2.8:
                    length_anomaly_count += 1
                    _add_issue(p_idx, blk, f"length_anomaly:{ratio:.2f}", 1)

        if has_dst and cjk_target:
            punct_hits = len(_CJK_FLANKED_PUNCT_RE.findall(_KEEP_RE.sub("", dst)))
            if punct_hits > 0:
                cjk_punct_anomaly_count += punct_hits
                _add_issue(p_idx, blk, f"cjk_ascii_punct:{punct_hits}", 1)

    repeat_total = 0
    repeat_consistent = 0
    blk_lookup = {(p_idx, blk.id): blk for p_idx, blk in rows}
    for _norm_src, entries in repeat_groups.items():
        if len(entries) < 2:
            continue
        counts = Counter(norm_dst for _, norm_dst in entries)
        majority_dst, majority_cnt = counts.most_common(1)[0]
        repeat_total += len(entries)
        repeat_consistent += majority_cnt
        for key, norm_dst in entries:
            if norm_dst != majority_dst and key in blk_lookup:
                _add_issue(key[0], blk_lookup[key], "inconsistent_term", 1)

    denom = max(translatable_blocks, 1)
    fallback_rate = fallback_count / denom
    echo_rate = echo_count / denom
    source_leak_rate = source_leak_count / denom
    keep_token_fidelity = keep_token_preserved / keep_token_total if keep_token_total > 0 else 1.0
    numeric_fidelity = numeric_passed / numeric_checked if numeric_checked > 0 else 1.0
    glossary_adherence = glossary_passed / glossary_matched if glossary_matched > 0 else 1.0
    term_consistency = repeat_consistent / repeat_total if repeat_total > 0 else 1.0
    length_anomaly_rate = length_anomaly_count / max(length_checked, 1) if length_checked > 0 else 0.0
    cjk_punct_score = max(0.0, 1.0 - cjk_punct_anomaly_count / denom) if cjk_target else 1.0

    raw_score = (
        COMPOSITE_WEIGHTS["keep_token_fidelity"] * keep_token_fidelity
        + COMPOSITE_WEIGHTS["numeric_fidelity"] * numeric_fidelity
        + COMPOSITE_WEIGHTS["no_fallback"] * max(0.0, 1.0 - fallback_rate)
        + COMPOSITE_WEIGHTS["no_echo"] * max(0.0, 1.0 - echo_rate)
        + COMPOSITE_WEIGHTS["no_source_leak"] * max(0.0, 1.0 - source_leak_rate)
        + COMPOSITE_WEIGHTS["glossary_adherence"] * glossary_adherence
        + COMPOSITE_WEIGHTS["term_consistency"] * term_consistency
        + COMPOSITE_WEIGHTS["length_ok"] * max(0.0, 1.0 - length_anomaly_rate)
        + COMPOSITE_WEIGHTS["cjk_punct_score"] * cjk_punct_score
    ) * 100.0
    composite_score = round(max(0.0, min(100.0, raw_score)), 2)

    worst_blocks = sorted(
        block_issues.values(),
        key=lambda x: (-x.severity, x.page_index, x.block_id),
    )[:20]

    return DocTranslationQuality(
        job_id=ir.job_id,
        source_lang=source_lang,
        target_lang=target_lang,
        blocks_total=blocks_total,
        translatable_blocks=translatable_blocks,
        translated_blocks=translated_blocks,
        fallback_count=fallback_count,
        fallback_rate=round(fallback_rate, 4),
        echo_count=echo_count,
        echo_rate=round(echo_rate, 4),
        source_leak_count=source_leak_count,
        source_leak_rate=round(source_leak_rate, 4),
        keep_token_total=keep_token_total,
        keep_token_preserved=keep_token_preserved,
        keep_token_fidelity=round(keep_token_fidelity, 4),
        numeric_checked=numeric_checked,
        numeric_passed=numeric_passed,
        numeric_fidelity=round(numeric_fidelity, 4),
        glossary_matched=glossary_matched,
        glossary_passed=glossary_passed,
        glossary_adherence=round(glossary_adherence, 4),
        term_consistency=round(term_consistency, 4),
        length_anomaly_count=length_anomaly_count,
        length_anomaly_rate=round(length_anomaly_rate, 4),
        cjk_punct_anomaly_count=cjk_punct_anomaly_count,
        cjk_punct_score=round(cjk_punct_score, 4),
        composite_score=composite_score,
        worst_blocks=worst_blocks,
        translation_stats=_extract_translation_stats(ir),
    )


_BUCKET_ORDER: tuple[str, ...] = (
    "title",
    "table_cell",
    "protected_tokens",
    "long_paragraph",
    "caption_or_list",
)


def _classify_bucket(blk: BlockIR) -> str:
    if blk.protected_tokens or _KEEP_RE.search(blk.src_text or ""):
        return "protected_tokens"
    if blk.block_type == "title":
        return "title"
    if blk.block_type == "table_cell":
        return "table_cell"
    if blk.block_type in ("caption", "list_item"):
        return "caption_or_list"
    return "long_paragraph"


def _stratified_pick(
    candidates: list[tuple[int, BlockIR]],
    max_samples: int,
    seed: int,
) -> list[tuple[int, BlockIR, str]]:
    if max_samples <= 0 or not candidates:
        return []
    rng = random.Random(seed)
    buckets: dict[str, list[tuple[int, BlockIR]]] = {b: [] for b in _BUCKET_ORDER}
    for p_idx, blk in candidates:
        buckets[_classify_bucket(blk)].append((p_idx, blk))
    for b_name, items in buckets.items():
        if b_name == "long_paragraph":
            # Prefer longer prose first with deterministic seeded tie-breaking.
            items.sort(key=lambda pair: (pair[0], pair[1].id))
            rng.shuffle(items)
            items.sort(key=lambda pair: -len(pair[1].src_text or ""))
        else:
            items.sort(key=lambda pair: (pair[0], pair[1].id))
            rng.shuffle(items)

    picked: list[tuple[int, BlockIR, str]] = []
    seen: set[tuple[int, str]] = set()
    # Round-robin across buckets so every category is represented.
    while len(picked) < max_samples:
        progressed = False
        for b_name in _BUCKET_ORDER:
            if len(picked) >= max_samples:
                break
            pool = buckets[b_name]
            while pool:
                p_idx, blk = pool.pop(0)
                key = (p_idx, blk.id)
                if key in seen:
                    continue
                seen.add(key)
                picked.append((p_idx, blk, b_name))
                progressed = True
                break
        if not progressed:
            break
    return picked


def select_stratified_sample(
    ir: IRDocument,
    max_samples: int = 18,
    seed: int = 42,
) -> list[SampleBlock]:
    """Deterministically sample unlocked translatable blocks across structural buckets."""
    candidates = [
        (p_idx, blk)
        for p_idx, blk in _iter_unlocked_translatable_pages(ir)
        if _looks_translatable(blk.src_text or "") and (blk.dst_text or "").strip()
    ]
    picked = _stratified_pick(candidates, max_samples=max_samples, seed=seed)
    return [
        SampleBlock(
            page_index=p_idx,
            block_id=blk.id,
            block_type=blk.block_type,
            bucket=bucket,
            src_text=blk.src_text or "",
            dst_text=blk.dst_text or "",
            has_protected_tokens=bool(blk.protected_tokens or _KEEP_RE.search(blk.src_text or "")),
        )
        for p_idx, blk, bucket in picked
    ]


def _parse_judge_json(raw: str) -> dict[str, Any]:
    txt = (raw or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.S).strip()
    for cand in (txt,):
        try:
            parsed = json.loads(cand)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    m = re.search(r"\{.*\}", txt, re.S)
    if m:
        try:
            parsed = json.loads(m.group(0))
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    try:
        flat = _extract_json_object(txt)
        out: dict[str, Any] = dict(flat)
        for key in ("scores", "scores_1", "scores_2"):
            val = flat.get(key)
            if isinstance(val, str) and val.startswith("{"):
                try:
                    out[key] = ast.literal_eval(val)
                except Exception:
                    pass
        return out
    except Exception:
        return {}


def _coerce_scores(raw_scores: Any) -> dict[str, float]:
    out: dict[str, float] = {}
    if not isinstance(raw_scores, dict):
        return out
    for dim in JUDGE_DIMS:
        val = raw_scores.get(dim)
        if val is None:
            continue
        try:
            f = float(val)
            out[dim] = round(max(1.0, min(5.0, f)), 2)
        except (TypeError, ValueError):
            continue
    return out


def _mean_dim_scores(score_list: list[dict[str, float]]) -> dict[str, float]:
    means: dict[str, float] = {}
    for dim in JUDGE_DIMS:
        vals = [s[dim] for s in score_list if dim in s]
        if vals:
            means[dim] = round(sum(vals) / len(vals), 3)
    return means


def _extract_winner_fallback(raw: str) -> str:
    m = re.search(r'["\']?winner["\']?\s*[:=]\s*["\']?([12]|tie)["\']?', raw or "", re.IGNORECASE)
    return m.group(1).lower() if m else "tie"


def _normalize_winner(val: Any, raw: str = "") -> str:
    s = str(val or "").strip().lower()
    if s in ("1", "option 1", "option_1"):
        return "1"
    if s in ("2", "option 2", "option_2"):
        return "2"
    if s == "tie":
        return "tie"
    return _extract_winner_fallback(raw)


async def judge_pairwise_blind(
    ir_a: IRDocument,
    ir_b: IRDocument,
    provider: TranslatorProvider,
    *,
    max_samples: int = 16,
    seed: int = 42,
) -> PairwiseJudgeSummary:
    """Blind pairwise LLM-as-a-Judge comparing aligned blocks from two IRDocument runs."""
    target_lang = ir_a.doc_meta.target_lang or ir_b.doc_meta.target_lang or "zh"
    lang_name = target_language_name(target_lang)
    map_a = {
        (p_idx, blk.id): blk
        for p_idx, blk in _iter_unlocked_translatable_pages(ir_a)
        if _looks_translatable(blk.src_text or "") and (blk.dst_text or "").strip()
    }
    map_b = {
        (p_idx, blk.id): blk
        for p_idx, blk in _iter_unlocked_translatable_pages(ir_b)
        if _looks_translatable(blk.src_text or "") and (blk.dst_text or "").strip()
    }
    shared_keys = sorted(set(map_a.keys()) & set(map_b.keys()))
    candidates = [(k[0], map_a[k]) for k in shared_keys]
    picked = _stratified_pick(candidates, max_samples=max_samples, seed=seed)

    rng = random.Random(seed + 101)
    sys_prompt = (
        f"You are an expert translation quality evaluator for technical documents translated into {lang_name}. "
        "Compare two candidate translations (Option 1 and Option 2) against the source text. "
        "Score each on 1-5 for: faithfulness, fluency, terminology, formatting (preserving {{KEEP_n}} tokens & numbers). "
        'Respond ONLY with JSON: {"winner": "1"|"2"|"tie", '
        '"scores_1": {"faithfulness": 1-5, "fluency": 1-5, "terminology": 1-5, "formatting": 1-5}, '
        '"scores_2": {"faithfulness": 1-5, "fluency": 1-5, "terminology": 1-5, "formatting": 1-5}, '
        '"reason": "brief explanation"}.'
    )

    items: list[PairwiseJudgeItem] = []
    a_wins = b_wins = ties = identical_ties = judged_count = 0
    scores_a_all: list[dict[str, float]] = []
    scores_b_all: list[dict[str, float]] = []

    for p_idx, blk_a, bucket in picked:
        blk_b = map_b[(p_idx, blk_a.id)]
        src = blk_a.src_text or ""
        dst_a = blk_a.dst_text or ""
        dst_b = blk_b.dst_text or ""
        if _norm_ws(dst_a) == _norm_ws(dst_b):
            identical_ties += 1
            ties += 1
            items.append(
                PairwiseJudgeItem(
                    page_index=p_idx,
                    block_id=blk_a.id,
                    block_type=blk_a.block_type,
                    bucket=bucket,
                    src_text=src,
                    dst_a=dst_a,
                    dst_b=dst_b,
                    presented_order="AB",
                    winner="tie",
                    reason="identical_output_skipped",
                    skipped_identical=True,
                )
            )
            continue

        order: Literal["AB", "BA"] = "AB" if rng.random() < 0.5 else "BA"
        opt1, opt2 = (dst_a, dst_b) if order == "AB" else (dst_b, dst_a)
        user_prompt = (
            f"SOURCE:\n{src}\n\n"
            f"OPTION 1:\n{opt1}\n\n"
            f"OPTION 2:\n{opt2}\n"
        )
        try:
            raw = await provider.complete(sys_prompt, user_prompt)
            data = _parse_judge_json(raw)
        except Exception as exc:
            raw, data = "", {"winner": "tie", "reason": f"judge_error:{exc}"}

        raw_w = _normalize_winner(data.get("winner"), raw)
        s1 = _coerce_scores(data.get("scores_1"))
        s2 = _coerce_scores(data.get("scores_2"))
        if order == "AB":
            winner: Literal["A", "B", "tie"] = "A" if raw_w == "1" else ("B" if raw_w == "2" else "tie")
            sa, sb = s1, s2
        else:
            winner = "B" if raw_w == "1" else ("A" if raw_w == "2" else "tie")
            sa, sb = s2, s1

        judged_count += 1
        if winner == "A":
            a_wins += 1
        elif winner == "B":
            b_wins += 1
        else:
            ties += 1
        if sa:
            scores_a_all.append(sa)
        if sb:
            scores_b_all.append(sb)
        reason = str(data.get("reason") or ("unparseable_judge_response" if not data else "")).strip()
        items.append(
            PairwiseJudgeItem(
                page_index=p_idx,
                block_id=blk_a.id,
                block_type=blk_a.block_type,
                bucket=bucket,
                src_text=src,
                dst_a=dst_a,
                dst_b=dst_b,
                presented_order=order,
                winner=winner,
                scores_a=sa,
                scores_b=sb,
                reason=reason,
                skipped_identical=False,
            )
        )

    total = len(items)
    return PairwiseJudgeSummary(
        sample_count=total,
        judged_count=judged_count,
        identical_ties=identical_ties,
        a_wins=a_wins,
        b_wins=b_wins,
        ties=ties,
        a_win_rate=round(a_wins / total, 4) if total > 0 else 0.0,
        b_win_rate=round(b_wins / total, 4) if total > 0 else 0.0,
        mean_scores_a=_mean_dim_scores(scores_a_all),
        mean_scores_b=_mean_dim_scores(scores_b_all),
        items=items,
    )


async def judge_single_run(
    ir: IRDocument,
    provider: TranslatorProvider,
    *,
    max_samples: int = 16,
    seed: int = 42,
) -> SingleJudgeSummary:
    """Single-run LLM-as-a-Judge scoring stratified blocks on 4 dimensions (1-5)."""
    target_lang = ir.doc_meta.target_lang or "zh"
    lang_name = target_language_name(target_lang)
    samples = select_stratified_sample(ir, max_samples=max_samples, seed=seed)
    sys_prompt = (
        f"You are an expert translation quality evaluator for technical documents translated into {lang_name}. "
        "Rate the candidate translation against the source text on 1-5 for: faithfulness, fluency, terminology, formatting. "
        'Respond ONLY with JSON: {"scores": {"faithfulness": 1-5, "fluency": 1-5, '
        '"terminology": 1-5, "formatting": 1-5}, "reason": "brief explanation"}.'
    )
    items: list[SingleJudgeItem] = []
    all_scores: list[dict[str, float]] = []
    for sb in samples:
        user_prompt = f"SOURCE:\n{sb.src_text}\n\nTRANSLATION:\n{sb.dst_text}\n"
        try:
            raw = await provider.complete(sys_prompt, user_prompt)
            data = _parse_judge_json(raw)
        except Exception as exc:
            data = {"reason": f"judge_error:{exc}"}
        scores = _coerce_scores(data.get("scores"))
        if scores:
            all_scores.append(scores)
        mean_val = round(sum(scores.values()) / len(scores), 3) if scores else 0.0
        reason = str(data.get("reason") or ("unparseable_judge_response" if not data else "")).strip()
        items.append(
            SingleJudgeItem(
                page_index=sb.page_index,
                block_id=sb.block_id,
                block_type=sb.block_type,
                bucket=sb.bucket,
                src_text=sb.src_text,
                dst_text=sb.dst_text,
                scores=scores,
                mean_score=mean_val,
                reason=reason,
            )
        )
    mean_scores = _mean_dim_scores(all_scores)
    overall = round(sum(mean_scores.values()) / len(mean_scores), 3) if mean_scores else 0.0
    return SingleJudgeSummary(
        sample_count=len(items),
        judged_count=len(all_scores),
        mean_scores=mean_scores,
        overall_mean=overall,
        items=items,
    )


def _esc(val: Any) -> str:
    return html.escape("" if val is None else str(val), quote=True)


def _fmt_pct(val: Any) -> str:
    try:
        return f"{float(val) * 100:.1f}%"
    except (TypeError, ValueError):
        return "-"


def _render_stats_card(stats: Optional[dict[str, Any]], label: str = "") -> str:
    if not stats:
        return ""
    heading = f"Token &amp; Cache Bill ({_esc(label)})" if label else "Token &amp; Cache Bill"
    rows = "".join(
        f"<tr><th>{_esc(k)}</th><td>{_esc(v)}</td></tr>"
        for k, v in stats.items()
    )
    return f'<section class="card"><h2>{heading}</h2><table class="kv">{rows}</table></section>'


def _render_l2_metrics_table(l2: dict[str, Any], l2_b: Optional[dict[str, Any]] = None) -> str:
    metrics = [
        ("Blocks (translatable / total)", lambda d: f"{d.get('translatable_blocks', 0)} / {d.get('blocks_total', 0)}"),
        ("Translated Blocks", lambda d: str(d.get("translated_blocks", 0))),
        ("Composite Score", lambda d: f"{float(d.get('composite_score', 0.0)):.2f}"),
        ("Fallback Rate", lambda d: f"{_fmt_pct(d.get('fallback_rate', 0))} ({d.get('fallback_count', 0)})"),
        ("Echo Rate", lambda d: f"{_fmt_pct(d.get('echo_rate', 0))} ({d.get('echo_count', 0)})"),
        ("Source Leak Rate", lambda d: f"{_fmt_pct(d.get('source_leak_rate', 0))} ({d.get('source_leak_count', 0)})"),
        ("KEEP Token Fidelity", lambda d: f"{_fmt_pct(d.get('keep_token_fidelity', 1))} ({d.get('keep_token_preserved', 0)}/{d.get('keep_token_total', 0)})"),
        ("Numeric Fidelity", lambda d: f"{_fmt_pct(d.get('numeric_fidelity', 1))} ({d.get('numeric_passed', 0)}/{d.get('numeric_checked', 0)})"),
        ("Glossary Adherence", lambda d: f"{_fmt_pct(d.get('glossary_adherence', 1))} ({d.get('glossary_passed', 0)}/{d.get('glossary_matched', 0)})"),
        ("Term Consistency", lambda d: _fmt_pct(d.get("term_consistency", 1))),
        ("Length Anomaly Rate", lambda d: f"{_fmt_pct(d.get('length_anomaly_rate', 0))} ({d.get('length_anomaly_count', 0)})"),
        ("CJK Punct Score", lambda d: f"{_fmt_pct(d.get('cjk_punct_score', 1))} ({d.get('cjk_punct_anomaly_count', 0)} hits)"),
    ]
    if l2_b is None:
        hdr = "<tr><th>Metric</th><th>Value</th></tr>"
        body = "".join(f"<tr><td>{_esc(name)}</td><td>{_esc(fn(l2))}</td></tr>" for name, fn in metrics)
    else:
        hdr = "<tr><th>Metric</th><th>Run A</th><th>Run B</th><th>Delta (B-A)</th></tr>"
        body_parts: list[str] = []
        for name, fn in metrics:
            delta = ""
            if name == "Composite Score":
                diff = float(l2_b.get("composite_score", 0.0)) - float(l2.get("composite_score", 0.0))
                delta = f"{diff:+.2f}"
            body_parts.append(
                f"<tr><td>{_esc(name)}</td><td>{_esc(fn(l2))}</td><td>{_esc(fn(l2_b))}</td><td>{_esc(delta)}</td></tr>"
            )
        body = "".join(body_parts)
    return f'<section class="card"><h2>L2 Deterministic Quality Metrics</h2><table><thead>{hdr}</thead><tbody>{body}</tbody></table></section>'


def _render_judge_section(judge: Optional[dict[str, Any]]) -> str:
    if not judge:
        return ""
    if "a_wins" in judge:
        dim_rows = "".join(
            f"<tr><td>{_esc(d)}</td><td>{_esc(judge.get('mean_scores_a', {}).get(d, '-'))}</td>"
            f"<td>{_esc(judge.get('mean_scores_b', {}).get(d, '-'))}</td></tr>"
            for d in JUDGE_DIMS
        )
        items_rows = "".join(
            "<tr>"
            f"<td>p{int(it.get('page_index', 0)) + 1} / {_esc(it.get('block_id'))}</td>"
            f"<td>{_esc(it.get('bucket'))}</td>"
            f"<td><span class='badge'>{_esc(it.get('winner'))}</span>"
            f"{' (skip)' if it.get('skipped_identical') else ''}</td>"
            f"<td class='pre'>{_esc(it.get('src_text'))}</td>"
            f"<td class='pre'>{_esc(it.get('dst_a'))}</td>"
            f"<td class='pre'>{_esc(it.get('dst_b'))}</td>"
            f"<td>{_esc(it.get('reason'))}</td>"
            "</tr>"
            for it in judge.get("items", [])
        )
        return (
            '<section class="card"><h2>L3 Pairwise Blind Judge</h2>'
            f"<p>Samples: <b>{_esc(judge.get('sample_count', 0))}</b> | "
            f"Judged: <b>{_esc(judge.get('judged_count', 0))}</b> | "
            f"Identical Ties: <b>{_esc(judge.get('identical_ties', 0))}</b> | "
            f"A Wins: <b>{_esc(judge.get('a_wins', 0))}</b> ({_fmt_pct(judge.get('a_win_rate', 0))}) | "
            f"B Wins: <b>{_esc(judge.get('b_wins', 0))}</b> ({_fmt_pct(judge.get('b_win_rate', 0))}) | "
            f"Ties: <b>{_esc(judge.get('ties', 0))}</b></p>"
            f"<table><thead><tr><th>Dimension</th><th>Mean A</th><th>Mean B</th></tr></thead><tbody>{dim_rows}</tbody></table>"
            "<h3>Judged Pairs</h3>"
            "<table><thead><tr><th>Block</th><th>Bucket</th><th>Winner</th><th>Source</th><th>A</th><th>B</th><th>Reason</th></tr></thead>"
            f"<tbody>{items_rows}</tbody></table></section>"
        )
    dim_rows = "".join(
        f"<tr><td>{_esc(d)}</td><td>{_esc(judge.get('mean_scores', {}).get(d, '-'))}</td></tr>"
        for d in JUDGE_DIMS
    )
    items_rows = "".join(
        "<tr>"
        f"<td>p{int(it.get('page_index', 0)) + 1} / {_esc(it.get('block_id'))}</td>"
        f"<td>{_esc(it.get('bucket'))}</td>"
        f"<td>{_esc(it.get('mean_score'))}</td>"
        f"<td class='pre'>{_esc(it.get('src_text'))}</td>"
        f"<td class='pre'>{_esc(it.get('dst_text'))}</td>"
        f"<td>{_esc(it.get('reason'))}</td>"
        "</tr>"
        for it in judge.get("items", [])
    )
    return (
        '<section class="card"><h2>L3 Single-Run LLM Judge</h2>'
        f"<p>Samples: <b>{_esc(judge.get('sample_count', 0))}</b> | "
        f"Judged: <b>{_esc(judge.get('judged_count', 0))}</b> | "
        f"Overall Mean: <b>{_esc(judge.get('overall_mean', 0.0))}</b> / 5.0</p>"
        f"<table><thead><tr><th>Dimension</th><th>Mean Score</th></tr></thead><tbody>{dim_rows}</tbody></table>"
        "<h3>Judged Blocks</h3>"
        "<table><thead><tr><th>Block</th><th>Bucket</th><th>Mean</th><th>Source</th><th>Translation</th><th>Reason</th></tr></thead>"
        f"<tbody>{items_rows}</tbody></table></section>"
    )


def _render_worst_blocks(l2: dict[str, Any], label: str = "") -> str:
    worst = l2.get("worst_blocks") or []
    heading = f"Worst L2 Blocks ({_esc(label)})" if label else "Worst L2 Blocks"
    if not worst:
        return f'<section class="card"><h2>{heading}</h2><p>No L2 defects detected.</p></section>'
    rows = "".join(
        "<tr>"
        f"<td>p{int(b.get('page_index', 0)) + 1} / {_esc(b.get('block_id'))}</td>"
        f"<td>{_esc(b.get('block_type'))}</td>"
        f"<td>{_esc(b.get('severity'))}</td>"
        f"<td>{_esc(', '.join(b.get('issues') or []))}</td>"
        f"<td class='pre'>{_esc(b.get('src_text'))}</td>"
        f"<td class='pre'>{_esc(b.get('dst_text'))}</td>"
        "</tr>"
        for b in worst
    )
    return (
        f'<section class="card"><h2>{heading}</h2>'
        "<table><thead><tr><th>Block</th><th>Type</th><th>Severity</th><th>Issues</th><th>Source</th><th>Translation</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></section>"
    )


_REPORT_CSS = """
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;margin:0;padding:24px;background:#f5f7fa;color:#1f2937}
h1{margin:0 0 8px;font-size:22px}
h2{margin:0 0 12px;font-size:17px;border-bottom:1px solid #e5e7eb;padding-bottom:6px}
h3{margin:16px 0 8px;font-size:14px}
.sub{color:#6b7280;margin:0 0 20px;font-size:13px}
.grid{display:flex;gap:14px;flex-wrap:wrap;margin-bottom:18px}
.kpi{background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:14px 18px;min-width:160px;box-shadow:0 1px 2px rgba(0,0,0,.04)}
.kpi .label{font-size:12px;color:#6b7280}
.kpi .val{font-size:24px;font-weight:700;margin-top:4px}
.card{background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:16px 18px;margin-bottom:18px;box-shadow:0 1px 2px rgba(0,0,0,.04);overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{border:1px solid #e5e7eb;padding:7px 9px;text-align:left;vertical-align:top}
th{background:#f9fafb;font-weight:600}
table.kv th{width:220px}
.pre{white-space:pre-wrap;word-break:break-word;max-width:340px}
.badge{display:inline-block;padding:2px 7px;border-radius:999px;background:#e0f2fe;color:#0369a1;font-weight:600}
"""


def _render_single_doc_html(doc: dict[str, Any]) -> str:
    l2 = doc.get("l2") or {}
    l2_b = doc.get("l2_b")
    judge = doc.get("judge")
    l1 = doc.get("l1")
    title = doc.get("name") or l2.get("job_id") or "Document"

    kpis = [
        ("Composite Score", f"{float(l2.get('composite_score', 0.0)):.2f}"),
        ("Translatable", f"{l2.get('translated_blocks', 0)}/{l2.get('translatable_blocks', 0)}"),
        ("KEEP Fidelity", _fmt_pct(l2.get("keep_token_fidelity", 1.0))),
        ("Glossary", _fmt_pct(l2.get("glossary_adherence", 1.0))),
    ]
    if l2_b is not None:
        kpis.append(("Score B", f"{float(l2_b.get('composite_score', 0.0)):.2f}"))
    if judge:
        if "a_wins" in judge:
            kpis.append(("Judge Win A/B", f"{judge.get('a_wins', 0)} / {judge.get('b_wins', 0)}"))
        else:
            kpis.append(("Judge Mean", f"{judge.get('overall_mean', 0.0)} / 5"))
    kpi_html = "".join(
        f'<div class="kpi"><div class="label">{_esc(lbl)}</div><div class="val">{_esc(val)}</div></div>'
        for lbl, val in kpis
    )

    l1_html = ""
    if l1:
        rows = "".join(f"<tr><th>{_esc(k)}</th><td>{_esc(v)}</td></tr>" for k, v in l1.items() if k != "pages")
        l1_html = f'<section class="card"><h2>L1 Layout &amp; Render QA</h2><table class="kv">{rows}</table></section>'

    stats_html = _render_stats_card(l2.get("translation_stats"), "A" if l2_b else "")
    if l2_b is not None:
        stats_html += _render_stats_card(l2_b.get("translation_stats"), "B")
    worst_html = _render_worst_blocks(l2, "A" if l2_b else "")
    if l2_b is not None:
        worst_html += _render_worst_blocks(l2_b, "B")

    return (
        f"<h2>{_esc(title)}</h2>"
        f'<div class="grid">{kpi_html}</div>'
        f"{_render_l2_metrics_table(l2, l2_b)}"
        f"{stats_html}"
        f"{l1_html}"
        f"{_render_judge_section(judge)}"
        f"{worst_html}"
    )


def build_quality_html_report(report_data: dict[str, Any], out_path: Path) -> Path:
    """Write a self-contained HTML translation quality report (no external CDN)."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    title = report_data.get("title") or "FidelPDF Translation Quality Report"
    meta = report_data.get("generated_at") or ""
    mode = report_data.get("mode") or ""
    docs = report_data.get("documents")
    if isinstance(docs, list) and docs:
        body_html = "<hr/>".join(_render_single_doc_html(d) for d in docs)
    else:
        body_html = _render_single_doc_html(report_data)

    doc_html = (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'/>"
        f"<title>{_esc(title)}</title><style>{_REPORT_CSS}</style></head><body>"
        f"<h1>{_esc(title)}</h1>"
        f"<p class='sub'>Mode: {_esc(mode)} | Generated: {_esc(meta)}</p>"
        f"{body_html}</body></html>"
    )
    out.write_text(doc_html, encoding="utf-8")
    return out
