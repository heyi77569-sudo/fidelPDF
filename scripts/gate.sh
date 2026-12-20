#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"
PY="$ROOT_DIR/.venv/bin/python"

cmd="${1:-l2}"
if [[ $# -gt 0 ]]; then
  shift
fi

case "$cmd" in
  l1|unit)
    exec "$PY" -m pytest -q "$@"
    ;;
  l2|golden)
    "$PY" -m pytest \
      tests/test_golden_gate.py \
      tests/test_corpus_gate.py \
      tests/test_milestone2_vision_fusion.py \
      tests/test_milestone3_ocr_inpaint.py \
      tests/test_table_translation_regressions.py \
      tests/test_bilingual_and_partial_scan_fixes.py \
      tests/test_citation_paragraph_merge.py \
      tests/test_superscript_folding.py \
      tests/test_visual_and_script_fixes.py \
      tests/test_scan_fidelity_fixes.py \
      -q
    exec "$PY" scripts/golden_gate.py --mode tm --baseline corpus/golden_baseline.json "$@"
    ;;
  l2-only)
    exec "$PY" scripts/golden_gate.py --mode tm --baseline corpus/golden_baseline.json "$@"
    ;;
  l3)
    exec "$PY" scripts/corpus_gate.py --max-pages 3 "$@"
    ;;
  update-baseline)
    exec "$PY" scripts/golden_gate.py --mode tm --update-baseline "$@"
    ;;
  *)
    echo "Usage: ./scripts/gate.sh [l1|l2|l2-only|l3|update-baseline] [extra args...]" >&2
    exit 2
    ;;
esac
