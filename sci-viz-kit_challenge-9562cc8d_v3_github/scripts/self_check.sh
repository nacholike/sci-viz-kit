#!/usr/bin/env bash
# Reproducible end-to-end self-check for sci-viz-kit using ONLY the synthetic examples/tiny_demo.csv.
# Steps: profile -> plan -> render -> assemble -> verify (expect 16/16) -> clean code rerun -> fault injection.
# Usage: bash scripts/self_check.sh
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
K="$HERE/vizkit.py"
V="$HERE/verify_output.py"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
cp "$ROOT/examples/tiny_demo.csv" "$TMP/tiny_demo.csv"
cp "$ROOT/examples/example_spec_box.json" "$TMP/spec_fig1.json"
python3 - "$TMP" <<'PY'
import json, sys
tmp = sys.argv[1]
p = f"{tmp}/spec_fig1.json"
s = json.load(open(p, encoding="utf-8"))
s["data"]["path"] = f"{tmp}/tiny_demo.csv"
json.dump(s, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
json.dump({"case_id": "self-check-synthetic", "output_contract": {"fields": [{"name": k} for k in (
    "case_id", "status", "figures", "captions", "plotting_code", "stats", "verification",
    "anomalies", "uncertainty", "sources", "change_log")]}}, open(f"{tmp}/case.json", "w"))
PY
echo "== 1) profile"
python3 "$K" profile --input "$TMP/tiny_demo.csv" --out "$TMP/profile.json" | tail -1
echo "== 2) plan"
python3 "$K" plan --profile "$TMP/profile.json" --task "Compare plant height across three fertilizer treatments and summarise the result." --out "$TMP/plan.json" | tail -1
echo "== 3) render"
python3 "$K" render --spec "$TMP/spec_fig1.json" --out "$TMP/out" --profile "$TMP/profile.json" | tail -1
echo "== 4) assemble"
python3 "$K" assemble --case "$TMP/case.json" --out "$TMP/out" | tail -1
echo "== 5) verify"
python3 "$V" --case "$TMP/case.json" --out "$TMP/out"
echo "== 6) regenerate cleaned dataset from its own code and compare"
cp "$TMP/out/cleaned/cleaned_fig1.csv" "$TMP/cleaned_ref.csv"
python3 "$TMP/out/code/clean_fig1.py"
python3 - "$TMP" <<'PY'
import sys, pandas as pd
tmp = sys.argv[1]
a = pd.read_csv(f"{tmp}/cleaned_ref.csv")
b = pd.read_csv(f"{tmp}/out/cleaned/cleaned_fig1.csv")
print(f"cleaned rows={len(a)} columns={list(a.columns)} equal_after_rerun={a.equals(b)}")
assert a.equals(b)
PY
echo "== 7) fault injection (17 sabotages)"
python3 "$HERE/fault_injection_test.py" | tail -3
echo "SELF-CHECK OK"