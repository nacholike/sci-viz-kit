#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
vizkit.py — publication-grade scientific figure toolkit (offline, deterministic).

Subcommands
-----------
  profile   Inspect a data file / directory / sqlite db -> profile.json
  plan      Turn profile (+ task text) into a chart-selection plan.json
  render    Render one figure from spec.json -> PNG(300dpi) + SVG + PDF + stats + manifest
  assemble  Assemble result.json, dynamically aligned to the case output_contract

Only numpy / pandas / matplotlib / Pillow are required. No network access.
"""

import argparse
import hashlib
import json
import math
import os
import traceback
import re
import shutil
import sqlite3
import sys
from datetime import datetime, timezone

import numpy as np
import pandas as pd

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

try:  # optional, used only for exact t / p values
    from scipy import stats as _sps  # type: ignore
except Exception:  # pragma: no cover
    _sps = None

# --------------------------------------------------------------------------
# Constants (color-blind safe: Okabe-Ito; greyscale: secondary encoding)
# --------------------------------------------------------------------------
PALETTE = ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7", "#56B4E9", "#F0E442", "#333333"]
HATCHES = ["", "//", "..", "xx", "++", "\\\\", "oo", "**"]
MARKERS = ["o", "s", "^", "D", "v", "P", "X", "*"]
CJK_FONTS = ["Noto Sans CJK SC", "Noto Sans CJK JP", "WenQuanYi Zen Hei", "SimHei", "DejaVu Sans"]

CHART_TYPES = ["box", "bar_mean_sd", "bar_count", "scatter", "hist", "corr_heatmap", "line"]
DATA_EXT = (".csv", ".tsv", ".txt", ".xlsx", ".xls", ".json", ".parquet", ".db", ".sqlite", ".sqlite3")
MM_PER_INCH = 25.4


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------
def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _jsonable(x):
    """Make numpy / pandas scalars JSON safe."""
    if isinstance(x, (np.floating, float)):
        if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
            return None
        return float(x)
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (np.bool_,)):
        return bool(x)
    if isinstance(x, (pd.Timestamp, datetime)):
        return x.isoformat()
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    if x is pd.NA or x is pd.NaT:
        return None
    return x


def write_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(_jsonable(obj), f, ensure_ascii=False, indent=2)


def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# --------------------------------------------------------------------------
# data loading
# --------------------------------------------------------------------------
def load_table(path, table=None, sheet=None, sql=None):
    """Load a tabular data file (csv/tsv/xlsx/xls/json/parquet/sqlite)."""
    if not os.path.exists(path):
        raise FileNotFoundError(f"data file not found: {path}")
    ext = os.path.splitext(path)[1].lower()
    if ext == ".csv":
        df = pd.read_csv(path)
    elif ext in (".tsv", ".txt"):
        df = pd.read_csv(path, sep=None, engine="python")
    elif ext in (".xlsx", ".xls"):
        df = pd.read_excel(path, sheet_name=(sheet if sheet not in (None, "") else 0))
    elif ext == ".json":
        obj = json.load(open(path, "r", encoding="utf-8"))
        if isinstance(obj, dict):
            for k in ("data", "rows", "records"):
                if k in obj and isinstance(obj[k], list):
                    obj = obj[k]
                    break
        df = pd.DataFrame(obj)
    elif ext == ".parquet":
        df = pd.read_parquet(path)
    elif ext in (".db", ".sqlite", ".sqlite3"):
        conn = sqlite3.connect(path)
        try:
            if sql:
                df = pd.read_sql_query(sql, conn)
            else:
                if not table:
                    cur = conn.execute(
                        "SELECT name FROM sqlite_master WHERE type IN ('table','view') ORDER BY name"
                    )
                    tbls = [r[0] for r in cur.fetchall()]
                    if not tbls:
                        raise ValueError(f"no table found in sqlite db: {path}")
                    table = tbls[0]
                df = pd.read_sql_query(f'SELECT * FROM "{table}"', conn)
        finally:
            conn.close()
    else:
        raise ValueError(f"unsupported data file type: {ext}")
    return df


def list_data_files(input_path):
    if os.path.isfile(input_path):
        return [input_path]
    out = []
    for root, _dirs, files in os.walk(input_path):
        for fn in sorted(files):
            if fn.lower().endswith(DATA_EXT):
                out.append(os.path.join(root, fn))
    return out


# --------------------------------------------------------------------------
# data dictionary (field semantics) parsing
# --------------------------------------------------------------------------
_DICT_EXT = (".json", ".yaml", ".yml", ".csv", ".tsv", ".md", ".txt")
_UNIT_IN_TEXT = re.compile(r"(?:单位|unit)\s*[:：=]\s*([^，,;；。\s)]+)", re.I)
_ALLOWED_IN_TEXT = re.compile(r"(?:允许取值|allowed[_ ]values?|取值|values)\s*[:：=]\s*([^。;；]+)", re.I)


def _norm_hint(col, unit=None, description=None, allowed_values=None, source=None, allowed_only=None):
    h = {}
    if unit:
        h["unit"] = str(unit).strip().strip("()（）[]")
    if description:
        h["description"] = str(description).strip()
    if allowed_values:
        h["allowed_values"] = list(allowed_values)
    if allowed_only:
        h["allowed_values"] = list(allowed_only)
    if source:
        h["source"] = source
    return h


def parse_data_dictionary(path):
    """Best-effort structured hints (unit / description / allowed_values) keyed by column name.

    Supports json (dict col->{...} or {"columns": {...}} or list of {name, unit, ...}), csv/tsv with a
    name-like column, and md/txt lines like "- col (unit): description (unit: x; allowed: a, b)".
    Returns {} when nothing parseable; never raises.
    """
    hints = {}
    try:
        low = path.lower()
        if low.endswith(".json"):
            obj = json.load(open(path, "r", encoding="utf-8"))
            if isinstance(obj, dict):
                for _key in ("columns", "fields", "variables", "字段", "列"):
                    if isinstance(obj.get(_key), (dict, list)):
                        obj = obj[_key]; break
            if isinstance(obj, dict):
                for k, v in obj.items():
                    if isinstance(v, dict):
                        hints[str(k)] = _norm_hint(k, v.get("unit") or v.get("units"), v.get("description") or v.get("desc"),
                                                    v.get("allowed_values") or v.get("allowed"), os.path.basename(path))
                    elif isinstance(v, str):
                        h = _norm_hint(k, None, v, None, os.path.basename(path))
                        mu = _UNIT_IN_TEXT.search(v)
                        if mu:
                            h["unit"] = mu.group(1)
                        hints[str(k)] = h
            elif isinstance(obj, list):
                for it in obj:
                    if isinstance(it, dict):
                        nm = it.get("name") or it.get("column") or it.get("field") or it.get("字段") or it.get("列名")
                        if nm:
                            hints[str(nm)] = _norm_hint(nm, it.get("unit") or it.get("单位"),
                                                        it.get("description") or it.get("desc") or it.get("说明"),
                                                        it.get("allowed_values") or it.get("allowed") or it.get("允许取值"),
                                                        os.path.basename(path))
        elif low.endswith((".yaml", ".yml")):
            import yaml  # optional
            obj = yaml.safe_load(open(path, "r", encoding="utf-8"))
            if isinstance(obj, dict):
                for _key in ("columns", "fields", "variables"):
                    if isinstance(obj.get(_key), (dict, list)):
                        obj = obj[_key]; break
            if isinstance(obj, dict):
                for k, v in obj.items():
                    if isinstance(v, dict):
                        hints[str(k)] = _norm_hint(k, v.get("unit") or v.get("units"), v.get("description") or v.get("desc"),
                                                    v.get("allowed_values") or v.get("allowed"), os.path.basename(path))
        elif low.endswith((".csv", ".tsv")):
            dfd = load_table(path)
            cols = [str(c) for c in dfd.columns]
            name_col = next((c for c in cols if c.lower() in ("name", "column", "field", "column_name", "field_name") or c in ("列名", "字段", "字段名", "变量") ), None)
            if name_col:
                for _, row in dfd.iterrows():
                    nm = row.get(name_col)
                    if nm is None or (isinstance(nm, float) and pd.isna(nm)):
                        continue
                    def g(*keys):
                        for kk in keys:
                            for c in cols:
                                if c.lower() == kk.lower() and c in dfd.columns:
                                    val = row.get(c)
                                    if isinstance(val, float) and pd.isna(val):
                                        return None
                                    return val
                        return None
                    allowed = g("allowed_values", "allowed", "允许取值", "values")
                    av = None
                    if allowed is not None:
                        av = [x.strip() for x in re.split(r"[,;，；|]", str(allowed)) if x.strip()]
                    hints[str(nm)] = _norm_hint(nm, g("unit", "units", "单位"), g("description", "desc", "说明", "含义"),
                                                av, os.path.basename(path))
        elif low.endswith((".md", ".txt")):
            for line in open(path, "r", encoding="utf-8", errors="ignore"):
                raw = line.strip()
                if not raw or raw.startswith("#"):
                    continue
                raw = re.sub(r"^[-*•]\s*", "", raw)
                m = re.match(r"^`?([A-Za-z_\u4e00-\u9fff][\w\u4e00-\u9fff]*)\s*`?\s*(?:\(([^)]{1,20})\)|（([^）]{1,20})）)?\s*[:：]\s*(.+)$", raw)
                if not m:
                    continue
                col = m.group(1); unit = m.group(2) or m.group(3); desc = m.group(4)
                h = _norm_hint(col, unit, desc.strip(), None, os.path.basename(path))
                mu = _UNIT_IN_TEXT.search(desc)
                if mu and not h.get("unit"):
                    h["unit"] = mu.group(1)
                ma = _ALLOWED_IN_TEXT.search(desc)
                if ma:
                    h["allowed_values"] = [x.strip() for x in re.split(r"[,，/;；|]", ma.group(1)) if x.strip()]
                if unit and "unit" not in h:
                    h["unit"] = unit
                hints[col] = h
    except Exception:
        return {}
    return {k: v for k, v in hints.items() if v}


def discover_dictionaries(input_dir):
    out = []
    if input_dir and os.path.isdir(input_dir):
        for fn in sorted(os.listdir(input_dir)):
            fp = os.path.join(input_dir, fn)
            if os.path.isfile(fp) and fn.lower().endswith(_DICT_EXT):
                nm = fn.lower()
                if any(k in nm for k in ("dict", "schema", "dictionary", "fields", "columns", "字段", "数据字典", "说明")):
                    out.append(fp)
    return out


def collect_field_semantics(profile_path=None, input_dir="/input", extra_paths=None):
    hints, sources = {}, []
    paths = []
    if profile_path and os.path.exists(profile_path):
        try:
            prof = read_json(profile_path)
            for k, v in (prof.get("data_dictionary") or {}).items():
                hints.setdefault(k, {}).update(v)
            for d in prof.get("input_documents", []) or []:
                if d.get("path") and any(k in os.path.basename(d["path"]).lower() for k in ("dict", "schema", "dictionary", "fields", "columns", "字段", "数据字典")):
                    paths.append(d["path"])
            if hints:
                sources.append("profile.json:data_dictionary")
        except Exception:
            pass
    paths += discover_dictionaries(input_dir)
    for ep in (extra_paths or []):
        if ep and os.path.isfile(ep):
            paths.append(ep)
    for fp in dict.fromkeys(paths):
        h = parse_data_dictionary(fp)
        for k, v in h.items():
            merged = hints.setdefault(k, {})
            for kk, vv in v.items():
                merged.setdefault(kk, vv)
            sources.append(os.path.basename(fp))
    return hints, sorted(set(sources))


# --------------------------------------------------------------------------
# profile
# --------------------------------------------------------------------------
_UNIT_RE = re.compile(r"[\(\[（]\s*([^\)\]）]{1,16})\s*[\)\]）]\s*$")
_UNIT_SUFFIX_RE = re.compile(r"_(cm|mm|nm|um|µm|μm|kg|mg|g|m|s|ms|h|hr|min|day|days|pct|percent|kpa|mpa|gpa|pa|°c|%)$", re.I)
_MISSING_TOKENS = {"", "na", "n/a", "nan", "null", "none", "-", "?", "--", "—", "缺失", "无"}


def unit_from_name(name):
    s = str(name).strip()
    m = _UNIT_RE.search(s)
    if m:
        return m.group(1).strip()
    m2 = _UNIT_SUFFIX_RE.search(s)
    if m2:
        return m2.group(1).lower()
    return None


def guess_role(s, name):
    if pd.api.types.is_datetime64_any_dtype(s):
        return "datetime"
    if pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s):
        nun = int(s.nunique(dropna=True))
        if nun <= 2:
            return "binary"
        return "numeric"
    nun = int(s.nunique(dropna=True))
    n = max(len(s), 1)
    if nun <= 20 and nun <= max(20, int(0.05 * n)) and nun < n:
        return "categorical"
    if nun <= 20:
        return "categorical"
    return "text"


def profile_table(path, table=None, sheet=None, sql=None):
    df = load_table(path, table=table, sheet=sheet, sql=sql)
    n_rows, n_cols = int(df.shape[0]), int(df.shape[1])
    cols = []
    warnings = []
    for c in df.columns:
        s = df[c]
        miss = int(s.isna().sum())
        miss_rate = round(miss / max(n_rows, 1), 6)
        role = guess_role(s, c)
        item = {
            "name": str(c),
            "dtype": str(s.dtype),
            "role": role,
            "unit": unit_from_name(c),
            "missing": miss,
            "missing_rate": miss_rate,
            "n_unique": int(s.nunique(dropna=True)),
        }
        if role in ("numeric", "binary") and pd.api.types.is_numeric_dtype(s):
            v = pd.to_numeric(s, errors="coerce").dropna()
            if len(v):
                item.update({
                    "min": float(v.min()), "max": float(v.max()),
                    "mean": float(v.mean()), "std": float(v.std(ddof=1)) if len(v) > 1 else 0.0,
                    "median": float(v.median()),
                    "q1": float(v.quantile(0.25)), "q3": float(v.quantile(0.75)),
                })
        # suspicious literal missing tokens in object columns
        if s.dtype == object:
            lv = s.dropna().astype(str).str.strip().str.lower()
            hit = int(lv.isin(_MISSING_TOKENS - {""}).sum())
            if hit:
                item["literal_missing_tokens"] = hit
                warnings.append(f"column '{c}': {hit} values look like literal missing tokens (NA/-/?)")
        if miss_rate > 0.3:
            warnings.append(f"column '{c}': missing_rate={miss_rate:.1%} (>30%)")
        if item["n_unique"] <= 1:
            warnings.append(f"column '{c}': constant column (n_unique={item['n_unique']})")
        if item["n_unique"] == n_rows and n_rows > 20:
            item["note"] = "n_unique == n_rows (possible row identifier)"
        if role == "categorical":
            vc = s.astype(str).value_counts().head(15)
            item["top_values"] = [{"value": str(k), "count": int(v)} for k, v in vc.items()]
        cols.append(item)
    dup = int(df.duplicated().sum())
    if dup:
        warnings.append(f"{dup} duplicated rows detected; decide and document a rule before plotting")
    return {
        "path": os.path.abspath(path),
        "table": table,
        "sheet": sheet,
        "n_rows": n_rows,
        "n_cols": n_cols,
        "columns": cols,
        "duplicate_rows": dup,
        "warnings": warnings,
        "sha256": sha256_file(path),
    }


def cmd_profile(args):
    scan_dir = args.input if os.path.isdir(args.input) else os.path.dirname(os.path.abspath(args.input))
    dict_files = discover_dictionaries(scan_dir)
    files = list_data_files(args.input)
    if not files:
        print(json.dumps({"error": f"no data file found under {args.input}"}, ensure_ascii=False))
        return 2
    tables = []
    for fp in files:
        if os.path.abspath(fp) in {os.path.abspath(d) for d in dict_files}:
            continue
        if fp.lower().endswith(".json"):
            try:
                obj = json.load(open(fp, "r", encoding="utf-8"))
                tabular = isinstance(obj, list) or (
                    isinstance(obj, dict) and any(isinstance(v, list) and v and isinstance(v[0], dict) for v in obj.values()))
                if not tabular:
                    tables.append({"path": os.path.abspath(fp), "skipped": "non-tabular JSON (metadata such as case.json); not profiled as data"})
                    continue
            except Exception:
                pass
        try:
            tables.append(profile_table(fp))
        except Exception as e:  # keep going, report honestly
            tables.append({"path": os.path.abspath(fp), "error": repr(e)})
    docs = []
    if os.path.isdir(scan_dir):
        for fn in sorted(os.listdir(scan_dir)):
            fp = os.path.join(scan_dir, fn)
            if os.path.isfile(fp) and (not fn.lower().endswith(DATA_EXT) or fp in dict_files):
                docs.append({"name": fn, "path": os.path.abspath(fp), "size": os.path.getsize(fp)})
    dict_hints, dict_sources = {}, []
    for fp in dict_files:
        h = parse_data_dictionary(fp)
        if h:
            dict_hints.update(h); dict_sources.append(os.path.basename(fp))
    out = {"generated_at": now_iso(), "input_path": os.path.abspath(args.input),
           "input_documents": docs, "data_dictionary_sources": dict_sources,
           "data_dictionary": dict_hints, "tables": tables}
    write_json(args.out, out)
    for t in tables:
        if "skipped" in t:
            print(f"[profile] skipped {os.path.basename(t['path'])}: {t['skipped']}")
            continue
        if "error" in t:
            print(f"[profile] ERROR {t['path']}: {t['error']}")
            continue
        print(f"[profile] {os.path.basename(t['path'])}: {t['n_rows']} rows x {t['n_cols']} cols, "
              f"{len(t['warnings'])} warning(s)")
        for c in t["columns"]:
            rng = ""
            if "min" in c:
                rng = f" range=[{c['min']:.4g}, {c['max']:.4g}]"
            print(f"    - {c['name']} | {c['role']} | missing={c['missing']} | n_unique={c['n_unique']}{rng}")
        for w in t["warnings"]:
            print(f"    ! {w}")
    if docs:
        print("[profile] other input documents (read them for data dictionary / field constraints / task rules): " + ", ".join(d["name"] for d in docs))
    if dict_hints:
        print("[profile] data dictionary hints: " + "; ".join(f"{k}={ {kk: vv for kk, vv in v.items() if kk in ('unit','allowed_values')} }" for k, v in dict_hints.items()))
    print(f"[profile] wrote {args.out}")
    return 0


# --------------------------------------------------------------------------
# plan (chart selection rules)
# --------------------------------------------------------------------------
INTENT_KW = [
    ("correlation", ["相关", "关系", "关联", "correl", "relationship", "association"]),
    ("trend", ["趋势", "随时间", "时间序列", "变化趋势", "trend", "over time", "time series"]),
    ("distribution", ["分布", "直方图", "正态", "distribution", "histogram"]),
    ("composition", ["占比", "构成", "比例", "份额", "composition", "share", "proportion"]),
    ("comparison", ["比较", "对比", "差异", "组间", "区别", "comparison", "compare", "difference", "group"]),
]


def detect_intent(task_text, profile):
    low = (task_text or "").lower()
    for intent, kws in INTENT_KW:
        if any(k.lower() in low for k in kws):
            return intent, f"matched keywords for '{intent}' in task text"
    # fall back to structure
    cols = []
    for t in profile.get("tables", []):
        cols += t.get("columns", [])
    cats = [c for c in cols if c.get("role") == "categorical" and 2 <= c.get("n_unique", 0) <= 20]
    nums = [c for c in cols if c.get("role") == "numeric"]
    if cats and len(nums) >= 1:
        return "comparison", "no keyword match; categorical + numeric columns found -> group comparison"
    if cats and not nums:
        return "composition", "no keyword match; categorical column(s) without numeric measure -> count/composition"
    if len(nums) >= 2:
        return "correlation", "no keyword match; >=2 numeric columns found -> association"
    return "distribution", "default: single-variable distribution"


def cmd_plan(args):
    profile = read_json(args.profile)
    task_text = ""
    if args.task:
        # accept either a path to a task file or the task text itself
        if os.path.isfile(args.task):
            task_text = open(args.task, "r", encoding="utf-8", errors="ignore").read()
        else:
            task_text = args.task
    if not task_text:
        for cand in ("/input/task.md", os.path.join(os.path.dirname(os.path.abspath(args.profile)), "task.md")):
            if os.path.isfile(cand):
                task_text = open(cand, "r", encoding="utf-8", errors="ignore").read()
                break
    intent = args.intent
    reason = "explicit --intent"
    if not intent or intent == "auto":
        intent, reason = detect_intent(task_text, profile)
    all_cols = []
    for t in profile.get("tables", []):
        for c in t.get("columns", []):
            all_cols.append(dict(c, table=t.get("path")))
    cat_cols = [c for c in all_cols if c.get("role") in ("categorical", "binary") and 2 <= c.get("n_unique", 0) <= 20]
    cats = [c["name"] for c in cat_cols]
    _uniq = {c["name"]: c.get("n_unique", 0) for c in cat_cols}

    def _rank_cat(names, keywords, prefer_high_card):
        def key(n):
            hit = 0 if any(k in n.lower() for k in keywords) else 1
            card = -_uniq.get(n, 0) if prefer_high_card else _uniq.get(n, 0)
            return (hit, card)
        return sorted(names, key=key)

    cats_comp = _rank_cat(cats, ("分类", "类别", "category", "class", "species", "type", "种类", "状态", "stage"), True)
    cats_cmp = _rank_cat(cats, ("处理", "组", "group", "treatment", "condition", "species", "类别"), False)
    nums = [c["name"] for c in all_cols if c.get("role") == "numeric"]
    dates = [c["name"] for c in all_cols if c.get("role") == "datetime"]
    recs, rej = [], []
    if intent == "comparison":
        recs = [
            {"chart": "box", "why": "show full distribution + median/IQR per group; individual points overlaid", "needs": {"x": cats_cmp[:1], "y": nums[:1]}},
            {"chart": "bar_mean_sd", "why": "summary bar of mean with sd/sem error bars (bars must start at 0)", "needs": {"x": cats_cmp[:1], "y": nums[:1]}},
        ]
        if cats and not nums:
            recs = [{"chart": "bar_count", "why": "only categorical data available: count/percent per category", "needs": {"x": cats_comp[:1]}}]
        rej = [
            {"chart": "pie", "why": "pie encodes magnitude by angle/area; unsuitable for comparing distributions"},
            {"chart": "3d_bar", "why": "perspective distorts heights"},
            {"chart": "truncated_axis_bar", "why": "bar length must start at zero; truncated baseline exaggerates differences"},
        ]
    elif intent == "distribution":
        recs = [
            {"chart": "hist", "why": "show shape/centre/spread of one continuous variable with honest counts", "needs": {"y": nums[:1]}},
            {"chart": "box", "why": "compact distribution summary with median/IQR", "needs": {"y": nums[:1]}},
        ]
        rej = [{"chart": "pie", "why": "not a categorical composition"}]
    elif intent == "correlation":
        recs = [
            {"chart": "scatter", "why": "two continuous variables: position encodes values directly; add r, P, n and a fitted line", "needs": {"x": nums[:1], "y": nums[1:2]}},
            {"chart": "corr_heatmap", "why": ">=3 continuous variables: full pairwise Pearson r matrix with colorbar", "needs": {"columns": nums[:8]}},
        ]
        rej = [{"chart": "dual_axis", "why": "two y axes invite visual artefact; use two panels instead"}]
    elif intent == "trend":
        xcand = (dates + nums)[:1]
        ycand = [n for n in nums if n not in xcand][:1]
        recs = [{"chart": "line", "why": "x is ordered/time; show mean and dispersion band", "needs": {"x": xcand, "y": ycand}}]
        rej = [{"chart": "bar", "why": "bars imply discrete categories, not continuous trend"}]
    else:  # composition
        recs = []
        if cats:
            recs.append({"chart": "bar_count", "why": "counts/percent of category composition when there is no separate numeric measure; offers value_mode='percent'", "needs": {"x": cats_comp[:1]}})
        if cats and nums:
            recs.append({"chart": "bar_mean_sd", "why": "mean of a numeric measure per category with error bars (if the task asks to compare a measure rather than raw counts)", "needs": {"x": cats_comp[:1], "y": nums[:1]}})
        if not recs:
            recs = [{"chart": "hist", "why": "no categorical column found; fall back to distribution of a numeric column", "needs": {"y": nums[:1]}}]
        rej = [{"chart": "pie", "why": "avoid unless <=4 categories and the task explicitly asks for part-to-whole"}]
    plan = {
        "generated_at": now_iso(),
        "intent": intent,
        "intent_reason": reason,
        "categorical_columns": cats,
        "numeric_columns": nums,
        "recommended": recs,
        "rejected": rej,
        "required_elements": [
            "坐标轴标目与刻度 (axis label + ticks)", "单位 (units)", "图例 (legend)",
            "误差线定义与显著性标记 (error bar definition; significance only if a test was run)",
            "色标范围 (colorbar range if color encodes a value)", "图注 (self-contained caption with n)",
            "面板编号 (panel labels A/B/C when multi-panel)", "比例尺 (scale bar if micrograph/map)",
            "导出格式与分辨率 (PNG>=300dpi + SVG/PDF)",
        ],
        "cautions": profile.get("warnings", []) + [
            "report honestly: no fabricated numbers, no invented benchmark scores",
            "if a column is missing or a check fails, write it in uncertainty instead of hiding it",
        ],
    }
    write_json(args.out, plan)
    print(f"[plan] intent={intent} ({reason}); recommended={[r['chart'] for r in recs]}")
    print(f"[plan] wrote {args.out}")
    return 0


# --------------------------------------------------------------------------
# color / palette audit
# --------------------------------------------------------------------------
def _hex2rgb(h):
    h = h.lstrip("#")
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)]) / 255.0


def _srgb_to_lin(c):
    c = np.asarray(c, dtype=float)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _lin_to_srgb(c):
    c = np.clip(np.asarray(c, dtype=float), 0, 1)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * (c ** (1 / 2.4)) - 0.055)


def _rgb_to_lab(rgb):
    rgb = _srgb_to_lin(rgb)
    M = np.array([[0.4124564, 0.3575761, 0.1804375],
                  [0.2126729, 0.7151522, 0.0721750],
                  [0.0193339, 0.1191920, 0.9503041]])
    xyz = M @ rgb
    white = np.array([0.95047, 1.0, 1.08883])
    t = xyz / white
    f = np.where(t > 0.008856, np.cbrt(t), 7.787 * t + 16 / 116)
    L = 116 * f[1] - 16
    a = 500 * (f[0] - f[1])
    b = 200 * (f[1] - f[2])
    return np.array([L, a, b])


_MACHADO = {
    "deutan": np.array([[0.367322, 0.860646, -0.227968],
                        [0.280085, 0.672501, 0.047413],
                        [-0.011820, 0.042940, 0.968881]]),
    "protan": np.array([[0.152286, 1.052583, -0.204868],
                        [0.114503, 0.786281, 0.099216],
                        [-0.003882, -0.048116, 1.051998]]),
}


def simulate_cvd(rgb, kind):
    lin = _srgb_to_lin(rgb)
    sim = _MACHADO[kind] @ lin
    return _lin_to_srgb(sim)


def palette_audit(colors):
    """Return pairwise min DeltaE (normal, deutan, protan) and greyscale L* min gap."""
    cols = [_hex2rgb(c) for c in colors]
    labs = [_rgb_to_lab(c) for c in cols]
    d = [_rgb_to_lab(simulate_cvd(c, "deutan")) for c in cols]
    p = [_rgb_to_lab(simulate_cvd(c, "protan")) for c in cols]
    def mind(ls):
        if len(ls) < 2:
            return None
        best = 1e9
        for i in range(len(ls)):
            for j in range(i + 1, len(ls)):
                best = min(best, float(np.linalg.norm(ls[i] - ls[j])))
        return round(best, 3)
    Ls = sorted([float(l[0]) for l in labs])
    gap = round(min([Ls[i + 1] - Ls[i] for i in range(len(Ls) - 1)]), 3) if len(Ls) > 1 else None
    return {
        "colors": list(colors),
        "n_colors": len(colors),
        "min_deltaE_normal": mind(labs),
        "min_deltaE_deutan": mind(d),
        "min_deltaE_protan": mind(p),
        "min_greyscale_L_gap": gap,
        "thresholds": {"cvd_deltaE_min": 12.0, "greyscale_L_gap_min": 10.0},
    }


def palette_pass(audit, secondary_encoding):
    cvd = min([v for v in (audit.get("min_deltaE_deutan"), audit.get("min_deltaE_protan")) if v is not None] or [999])
    gray = audit.get("min_greyscale_L_gap")
    gray_ok = gray is None or gray >= audit["thresholds"]["greyscale_L_gap_min"]
    cvd_ok = cvd is None or cvd >= audit["thresholds"]["cvd_deltaE_min"]
    if cvd_ok and gray_ok:
        return True
    return bool(secondary_encoding)


# --------------------------------------------------------------------------
# statistics helpers
# --------------------------------------------------------------------------
def _tcrit(n):
    if n <= 1:
        return float("nan")
    if _sps is not None:
        return float(_sps.t.ppf(0.975, n - 1))
    return 1.96


def _summ(v):
    n = int(len(v))
    if n == 0:
        return None
    sd = float(v.std(ddof=1)) if n > 1 else 0.0
    sem = sd / math.sqrt(n) if n else float("nan")
    tc = _tcrit(n)
    ci = [float(v.mean() - tc * sem), float(v.mean() + tc * sem)] if n > 1 else [float(v.mean()), float(v.mean())]
    return {
        "n": n, "mean": float(v.mean()), "sd": sd, "sem": float(sem),
        "median": float(v.median()), "q1": float(v.quantile(0.25)), "q3": float(v.quantile(0.75)),
        "min": float(v.min()), "max": float(v.max()), "ci95": ci,
    }


def _group_key(g):
    if isinstance(g, tuple):
        return [str(x) for x in g]
    return [str(g)]


def group_stats(df, x, y, hue=None):
    cols = [x] + ([hue] if hue else [])
    out = []
    gb = df.groupby(cols, dropna=True, sort=True, observed=True)
    for key, g in gb:
        v = pd.to_numeric(g[y], errors="coerce").dropna()
        if len(v) == 0:
            continue
        s = _summ(v)
        s["key"] = _group_key(key)
        out.append(s)
    return out


# --------------------------------------------------------------------------
# render
# --------------------------------------------------------------------------
def _apply_style():
    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": CJK_FONTS,
        "axes.unicode_minus": False,
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
        "svg.fonttype": "path",
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.labelsize": 9,
        "xtick.labelsize": 8,
        "ytick.labelsize": 8,
        "legend.fontsize": 8,
        "axes.titlesize": 9.5,
        "figure.dpi": 300,
        "savefig.dpi": 300,
    })


def compute_stats(spec, df):
    chart = spec["chart_type"]
    y = spec.get("y")
    x = spec.get("x")
    hue = spec.get("hue")
    units = spec.get("units", {}) or {}
    st = {"chart_type": chart, "y": y, "x": x, "hue": hue, "units": units}
    if chart in ("box", "bar_mean_sd", "line"):
        st["groups"] = group_stats(df, x, y, hue)
        st["n_total"] = int(pd.to_numeric(df[y], errors="coerce").notna().sum())
    elif chart == "scatter":
        d = df[[c for c in [x, y, hue] if c]].copy()
        for c in [x, y]:
            d[c] = pd.to_numeric(d[c], errors="coerce")
        d = d.dropna(subset=[x, y])
        st["n_total"] = int(len(d))
        if len(d) > 2:
            r = float(np.corrcoef(d[x], d[y])[0, 1])
            p = float(_sps.pearsonr(d[x], d[y]).pvalue) if _sps is not None else None
            slope, intercept = np.polyfit(d[x].astype(float), d[y].astype(float), 1)
            st.update({"pearson_r": r, "pearson_p": p,
                       "slope": float(slope), "intercept": float(intercept)})
        if hue:
            st["groups"] = []
            for k, g in d.groupby(hue, sort=True, observed=True):
                st["groups"].append({"key": [str(k)], "n": int(len(g)),
                                     "x_mean": float(g[x].mean()), "y_mean": float(g[y].mean())})
    elif chart == "hist":
        v = pd.to_numeric(df[y], errors="coerce").dropna()
        bins = int(spec.get("bins") or (min(30, max(5, int(round(math.sqrt(len(v))))))))
        counts, edges = np.histogram(v, bins=bins)
        st.update({"n_total": int(len(v)), "bins": bins,
                   "counts": [int(c) for c in counts], "edges": [float(e) for e in edges]})
    elif chart == "corr_heatmap":
        cols = spec.get("columns")
        if not cols:
            cols = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])][:8]
        d = df[cols].apply(pd.to_numeric, errors="coerce").dropna()
        st["columns"] = list(cols)
        st["n_columns"] = int(len(cols))
        st["n_total"] = int(len(d))
        st["corr"] = [[float(v) for v in row] for row in d.corr().values]
        if _sps is not None and len(d) > 2:
            pv = [[None] * len(cols) for _ in cols]
            for i in range(len(cols)):
                for j in range(len(cols)):
                    if i != j:
                        pv[i][j] = float(_sps.pearsonr(d[cols[i]], d[cols[j]]).pvalue)
            st["p_values"] = pv
    elif chart == "bar_count":
        if not x:
            raise ValueError("bar_count requires spec.x (categorical column)")
        hue = spec.get("hue")
        if hue:
            if hue not in df.columns:
                raise ValueError(f"bar_count hue column {hue!r} not in data")
            sub = df[[x, hue]].dropna().astype(str)
            vc = sub[x].value_counts()
            cats = sorted(vc.index.tolist(), key=lambda k: (-int(vc[k]), k))
            hv = sub[hue].value_counts()
            hues = sorted(hv.index.tolist(), key=lambda k: (-int(hv[k]), k))
            total = int(len(sub))
            table = [[int(((sub[x] == c) & (sub[hue] == h)).sum()) for h in hues] for c in cats]
            row_tot = [sum(row) for row in table]
            st["categories"] = cats
            st["hue_categories"] = hues
            st["counts"] = [int(vc[c]) for c in cats]
            st["percent"] = [float(100.0 * int(vc[c]) / total) if total else 0.0 for c in cats]
            st["value_mode"] = spec.get("value_mode", "count")
            st["n_total"] = total
            st["contingency_table"] = table
            st["counts_by_hue"] = [[int(v) for v in row] for row in table]
            st["percent_within_x"] = [[float(100.0 * v / rt) if rt else 0.0 for v in row] for row, rt in zip(table, row_tot)]
            st["hue_n"] = [int(hv[h]) for h in hues]
            st["groups"] = [{"key": [c], "n": int(vc[c]), "count": int(vc[c]),
                             "percent": float(100.0 * int(vc[c]) / total) if total else 0.0} for c in cats]
            if len(cats) >= 2 and len(hues) >= 2 and _sps is not None:
                try:
                    chi2, pval, dof, expected = _sps.chi2_contingency(np.asarray(table, dtype=float), correction=False)
                    n_tot = sum(row_tot)
                    kmin = min(len(cats), len(hues)) - 1
                    cramers = math.sqrt(float(chi2) / (n_tot * kmin)) if n_tot > 0 and kmin > 0 else None
                    st["chi_square_independence"] = {
                        "method": "Pearson chi-square test of independence (scipy.stats.chi2_contingency, correction=False)",
                        "statistic": float(chi2), "df": int(dof), "p_value": float(pval),
                        "cramers_v": float(cramers) if cramers is not None else None,
                        "min_expected": float(np.min(expected)),
                        "assumption_min_expected_ge_5": bool(float(np.min(expected)) >= 5.0),
                        "n": n_tot,
                        "note": "expected count < 5 in some cells: interpret with caution (consider Fisher exact for 2x2)" if float(np.min(expected)) < 5.0 else "all expected counts >= 5",
                    }
                except Exception:
                    st["chi_square_independence"] = None
        else:
            vc = df[x].dropna().astype(str).value_counts()
            cats = sorted(vc.index.tolist(), key=lambda k: (-int(vc[k]), k))
            total = int(sum(vc.values))
            st["categories"] = cats
            st["counts"] = [int(vc[c]) for c in cats]
            st["percent"] = [float(100.0 * int(vc[c]) / total) if total else 0.0 for c in cats]
            st["value_mode"] = spec.get("value_mode", "count")
            st["n_total"] = total
            st["groups"] = [{"key": [c], "n": int(vc[c]), "count": int(vc[c]),
                             "percent": float(100.0 * int(vc[c]) / total) if total else 0.0} for c in cats]
    return st


def _palette_for(spec, n_groups):
    pal = spec.get("palette") or PALETTE
    return [pal[i % len(pal)] for i in range(max(n_groups, 1))]


def _line_x(raw_keys):
    """Map group keys to numeric x positions: numeric -> float, ISO datetime -> matplotlib date numbers, else category order."""
    import datetime as _dt
    try:
        vals = [float(k) for k in raw_keys]
        return vals, None, "numeric"
    except Exception:
        pass
    try:
        dts = []
        for k in raw_keys:
            dts.append(_dt.datetime.fromisoformat(str(k).replace("Z", "+00:00")))
        import matplotlib.dates as _mdates
        return [_mdates.date2num(d) for d in dts], [str(k) for k in raw_keys], "datetime"
    except Exception:
        pass
    return list(range(len(raw_keys))), [str(k) for k in raw_keys], "category"


def draw_figure(spec, df, stats, outdir, secondary=True):
    """Draw one figure and return fig + metadata."""
    _apply_style()
    chart = spec["chart_type"]
    y, x, hue = spec.get("y"), spec.get("x"), spec.get("hue")
    units = spec.get("units", {}) or {}
    w_mm = float(spec.get("width_mm") or 85.0)
    h_mm = float(spec.get("height_mm") or (w_mm * (0.95 if chart == "corr_heatmap" else 0.72)))
    fig, ax = plt.subplots(figsize=(w_mm / MM_PER_INCH, h_mm / MM_PER_INCH))
    colors_used = []
    err_def = None

    if chart in ("box", "bar_mean_sd"):
        groups = stats["groups"]
        if hue:
            # group order: primary x keys then hue keys
            xs = sorted({g["key"][0] for g in groups})
            hs = sorted({g["key"][1] for g in groups})
            nser = len(hs)
            colors_used = _palette_for(spec, nser)
            width = 0.8 / max(nser, 1)
            for j, hk in enumerate(hs):
                vals, poss = [], []
                for i, xk in enumerate(xs):
                    g = next((g for g in groups if g["key"] == [xk, hk]), None)
                    vals.append(g)
                    poss.append(i + (j - (nser - 1) / 2) * width)
                if chart == "box":
                    data = [np.asarray(pd.to_numeric(df[(df[x].astype(str) == xk) & (df[hue].astype(str) == hk)][y], errors="coerce").dropna()) for xk in xs]
                    bp = ax.boxplot(data, positions=poss, widths=width * 0.85, patch_artist=True, showfliers=False,
                                    medianprops=dict(color="black", linewidth=1.0))
                    for k, box in enumerate(bp["boxes"]):
                        box.set_facecolor(colors_used[j])
                        box.set_alpha(0.75)
                        box.set_edgecolor("#333333")
                        if secondary:
                            box.set_hatch(HATCHES[j % len(HATCHES)])
                    for k, xk in enumerate(xs):
                        d = data[k]
                        if len(d):
                            jit = (np.random.RandomState(7 + j).rand(len(d)) - 0.5) * width * 0.35
                            ax.scatter(np.full(len(d), poss[k]) + jit, d, s=5, color="#333333",
                                       alpha=0.35, linewidths=0, marker=MARKERS[j % len(MARKERS)] if secondary else "o")
                    # legend proxy
                    ax.plot([], [], color=colors_used[j], lw=6, alpha=0.75, label=str(hk), marker=MARKERS[j % len(MARKERS)] if secondary else "")
                else:
                    means = [g["mean"] if g else np.nan for g in vals]
                    errs = []
                    for g in vals:
                        if not g:
                            errs.append(0.0); continue
                        if spec.get("error_bar") == "sem":
                            errs.append(g["sem"])
                        elif spec.get("error_bar") == "ci95":
                            errs.append(g["mean"] - g["ci95"][0])
                        else:
                            errs.append(g["sd"])
                    ax.bar(poss, means, width=width * 0.85, color=colors_used[j], alpha=0.8,
                           hatch=HATCHES[j % len(HATCHES)] if secondary else None,
                           edgecolor="#333333", linewidth=0.5,
                           yerr=errs, capsize=2, error_kw=dict(lw=0.8, ecolor="#333333"))
                    ax.plot([], [], color=colors_used[j], lw=6, alpha=0.8, label=str(hk),
                            marker=MARKERS[j % len(MARKERS)] if secondary else "")
                ax.set_xticks(range(len(xs)))
                ax.set_xticklabels(xs)
                err_def = spec.get("error_bar") or "sd"
            ax.legend(title=hue, frameon=False)
        else:
            colors_used = _palette_for(spec, len(groups))
            xs = [g["key"][0] for g in groups]
            pos = list(range(len(groups)))
            if chart == "box":
                data = [np.asarray(pd.to_numeric(df[df[x].astype(str) == k][y], errors="coerce").dropna()) for k in xs]
                bp = ax.boxplot(data, positions=pos, widths=0.55, patch_artist=True, showfliers=False,
                                medianprops=dict(color="black", linewidth=1.0))
                for i, box in enumerate(bp["boxes"]):
                    box.set_facecolor(colors_used[i]); box.set_alpha(0.75); box.set_edgecolor("#333333")
                    if secondary:
                        box.set_hatch(HATCHES[i % len(HATCHES)])
                for i, d in enumerate(data):
                    if len(d):
                        jit = (np.random.RandomState(3 + i).rand(len(d)) - 0.5) * 0.25
                        ax.scatter(np.full(len(d), pos[i]) + jit, d, s=5, color="#333333", alpha=0.35,
                                   linewidths=0, marker=MARKERS[i % len(MARKERS)] if secondary else "o")
            else:
                means = [g["mean"] for g in groups]
                errs = []
                for g in groups:
                    if spec.get("error_bar") == "sem":
                        errs.append(g["sem"])
                    elif spec.get("error_bar") == "ci95":
                        errs.append(g["mean"] - g["ci95"][0])
                    else:
                        errs.append(g["sd"])
                ax.bar(pos, means, width=0.55, color=colors_used, alpha=0.8,
                       hatch=HATCHES[:len(groups)] if secondary else None,
                       edgecolor="#333333", linewidth=0.5,
                       yerr=errs, capsize=2, error_kw=dict(lw=0.8, ecolor="#333333"))
                # n labels
                for i, g in enumerate(groups):
                    ax.text(pos[i], means[i] + errs[i], f"n={g['n']}", ha="center", va="bottom", fontsize=7)
                err_def = spec.get("error_bar") or "sd"
            ax.set_xticks(pos); ax.set_xticklabels(xs)
            if chart == "bar_mean_sd":
                ax.axhline(0, color="#999999", lw=0.6)
        ax.set_xlabel(spec.get("x_label", "") or str(x))
        ax.set_ylabel(spec.get("y_label", "") or (f"{y} ({units.get('y')})" if units.get("y") else str(y)))
        ax.set_title(spec.get("title", ""))

    elif chart == "scatter":
        d = df[[c for c in [x, y, hue] if c]].copy()
        d[x] = pd.to_numeric(d[x], errors="coerce"); d[y] = pd.to_numeric(d[y], errors="coerce")
        d = d.dropna(subset=[x, y])
        if hue:
            hs = list(pd.unique(d[hue].astype(str)))
            colors_used = _palette_for(spec, len(hs))
            for i, hk in enumerate(hs):
                g = d[d[hue].astype(str) == hk]
                ax.scatter(g[x], g[y], s=18, color=colors_used[i], alpha=0.8, linewidths=0.3,
                           edgecolors="#333333", marker=MARKERS[i % len(MARKERS)] if secondary else "o", label=str(hk))
            ax.legend(title=hue, frameon=False, loc="best")
        else:
            colors_used = _palette_for(spec, 1)
            ax.scatter(d[x], d[y], s=18, color=colors_used[0], alpha=0.8, linewidths=0.3, edgecolors="#333333")
        if spec.get("regression_line", True) and "slope" in stats:
            xx = np.linspace(float(d[x].min()), float(d[x].max()), 100)
            ax.plot(xx, stats["slope"] * xx + stats["intercept"], color="#333333", lw=1.0, ls="--")
            txt = f"r = {stats['pearson_r']:.3f}, n = {stats['n_total']}"
            if stats.get("pearson_p") is not None:
                p = stats["pearson_p"]
                ptxt = "P < 0.001" if p < 0.001 else f"P = {p:.3g}"
                txt += f", {ptxt}"
            ax.text(0.02, 0.98, txt, transform=ax.transAxes, ha="left", va="top", fontsize=7,
                    bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="#bbbbbb", lw=0.5))
        ax.set_xlabel(spec.get("x_label", "") or (f"{x} ({units.get('x')})" if units.get("x") else str(x)))
        ax.set_ylabel(spec.get("y_label", "") or (f"{y} ({units.get('y')})" if units.get("y") else str(y)))
        ax.set_title(spec.get("title", ""))

    elif chart == "hist":
        v = pd.to_numeric(df[y], errors="coerce").dropna()
        edges = np.asarray(stats["edges"]); counts = np.asarray(stats["counts"])
        colors_used = _palette_for(spec, 1)
        ax.bar(edges[:-1], counts, width=np.diff(edges), align="edge", color=colors_used[0],
               alpha=0.8, edgecolor="#333333", linewidth=0.5,
               hatch="//" if secondary else None)
        ax.text(0.98, 0.98, f"n = {stats['n_total']}", transform=ax.transAxes, ha="right", va="top", fontsize=7)
        ax.set_xlabel(spec.get("x_label", "") or (f"{y} ({units.get('x')})" if units.get("x") else str(y)))
        ax.set_ylabel(spec.get("y_label", "Count"))
        ax.set_title(spec.get("title", ""))

    elif chart == "corr_heatmap":
        cols = stats["columns"]; C = np.asarray(stats["corr"])
        im = ax.imshow(C, vmin=-1, vmax=1, cmap=spec.get("cmap", "RdBu_r"))
        ax.set_xticks(range(len(cols))); ax.set_yticks(range(len(cols)))
        ax.set_xticklabels(cols, rotation=45, ha="right", fontsize=6.5)
        ax.set_yticklabels(cols, fontsize=6.5)
        for i in range(len(cols)):
            for j in range(len(cols)):
                val = C[i, j]
                ax.text(j, i, f"{val:.2f}", ha="center", va="center", fontsize=6,
                        color="white" if abs(val) > 0.6 else "black")
        cb = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
        cb.set_label("Pearson r", fontsize=7); cb.ax.tick_params(labelsize=6)
        ax.set_title(spec.get("title", ""))
        ax.spines[:].set_visible(True)
        colors_used = ["#0072B2", "#D55E00"]  # diverging endpoints (not used for series)

    elif chart == "line":
        groups = stats["groups"]
        raw_keys = [g["key"][0] for g in groups]
        xs, tick_labels, x_mode = _line_x(raw_keys)
        order = np.argsort(np.asarray(xs, dtype=float)) if x_mode != "category" else list(range(len(groups)))
        groups = [groups[i] for i in order]; xs = [xs[i] for i in order]
        if tick_labels is not None:
            tick_labels = [tick_labels[i] for i in order]
        means = np.array([g["mean"] for g in groups])
        if spec.get("error_bar") == "sem":
            errs = np.array([g["sem"] for g in groups])
        elif spec.get("error_bar") == "ci95":
            errs = np.array([g["mean"] - g["ci95"][0] for g in groups])
        else:
            errs = np.array([g["sd"] for g in groups])
        colors_used = _palette_for(spec, 1)
        ax.errorbar(xs, means, yerr=errs, color=colors_used[0], marker=MARKERS[0], ms=4, lw=1.2, capsize=2)
        if x_mode == "category":
            ax.set_xticks(list(range(len(tick_labels))))
            ax.set_xticklabels(tick_labels, rotation=30 if max(len(str(t)) for t in tick_labels) > 8 else 0,
                               ha="right" if max(len(str(t)) for t in tick_labels) > 8 else "center")
        elif x_mode == "datetime":
            import matplotlib.dates as _mdates
            ax.xaxis.set_major_formatter(_mdates.DateFormatter(spec.get("date_format", "%Y-%m-%d")))
            fig.autofmt_xdate(rotation=30, ha="right")
        ax.set_xlabel(spec.get("x_label", "") or (f"{x} ({units.get('x')})" if units.get("x") else str(x)))
        ax.set_ylabel(spec.get("y_label", "") or (f"{y} ({units.get('y')})" if units.get("y") else str(y)))
        ax.set_title(spec.get("title", ""))
        err_def = spec.get("error_bar") or "sd"

    elif chart == "bar_count":
        cats = stats["categories"]
        mode = spec.get("value_mode", "count")
        hues = stats.get("hue_categories")
        if hues:
            table = np.asarray(stats["percent_within_x"] if mode == "percent" else stats["counts_by_hue"], dtype=float)
            ncat, nh = len(cats), len(hues)
            colors_used = _palette_for(spec, nh)
            pos = np.arange(ncat, dtype=float)
            width = 0.8 / nh
            vmax = float(table.max()) if table.size else 1.0
            for j in range(nh):
                xs = pos - 0.4 + width * (j + 0.5)
                ax.bar(xs, table[:, j], width=width * 0.92, color=colors_used[j], alpha=0.85,
                       edgecolor="#333333", linewidth=0.5,
                       hatch=(HATCHES[j % len(HATCHES)] if secondary else None), label=str(hues[j]))
                for i in range(ncat):
                    nv = int(stats["counts_by_hue"][i][j])
                    lab = f"{int(nv)}" if mode == "count" else f"{stats['percent_within_x'][i][j]:.1f}%"
                    ax.text(xs[i], table[i, j] + vmax * 0.015, lab, ha="center", va="bottom", fontsize=6.0)
            ax.set_xticks(pos)
            ax.set_xticklabels(cats, rotation=30 if max(len(c) for c in cats) > 8 else 0,
                               ha="right" if max(len(c) for c in cats) > 8 else "center")
            ax.legend(title=str(spec.get("hue_label") or spec.get("hue")), fontsize=6.5, title_fontsize=6.5, frameon=False)
        else:
            vals = np.asarray(stats["percent"] if mode == "percent" else stats["counts"], dtype=float)
            colors_used = _palette_for(spec, len(cats))
            pos = list(range(len(cats)))
            ax.bar(pos, vals, width=0.65, color=colors_used, alpha=0.85,
                   edgecolor="#333333", linewidth=0.5,
                   hatch=[HATCHES[i % len(HATCHES)] if secondary else None for i in range(len(cats))])
            vmax = float(vals.max()) if len(vals) else 1.0
            for i, c in enumerate(cats):
                lab = f"n={stats['counts'][i]}" if mode == "count" else f"{stats['percent'][i]:.1f}% (n={stats['counts'][i]})"
                ax.text(pos[i], vals[i] + vmax * 0.015, lab, ha="center", va="bottom", fontsize=6.5)
            ax.set_xticks(pos)
            ax.set_xticklabels(cats, rotation=30 if max(len(c) for c in cats) > 8 else 0,
                               ha="right" if max(len(c) for c in cats) > 8 else "center")
        ax.set_xlabel(spec.get("x_label", "") or str(x))
        if mode == "percent":
            ax.set_ylabel(spec.get("y_label", "") or "Percent (%)")
            if units.get("y") is None and units.get("percent") is None:
                units = dict(units, y="%")
        else:
            ax.set_ylabel(spec.get("y_label", "") or "Count")
        ax.set_title(spec.get("title", ""))
        ax.set_ylim(0, vmax * 1.18 if vmax > 0 else 1.0)
        err_def = None

    fig.tight_layout()
    os.makedirs(os.path.join(outdir, "figures"), exist_ok=True)
    fid = spec["figure_id"]
    base = os.path.join(outdir, "figures", fid)
    fig.savefig(base + ".png", dpi=300)
    fig.savefig(base + ".svg")
    fig.savefig(base + ".pdf")
    # matplotlib writes SVG dimensions in pt; rewrite the root width/height to mm for journal specs
    try:
        svg_txt = open(base + ".svg", "r", encoding="utf-8").read()
        m = re.search(r'width="([0-9.]+)pt"\s+height="([0-9.]+)pt"', svg_txt)
        if m:
            wpt, hpt = float(m.group(1)), float(m.group(2))
            new_attrs = 'width="%.2fmm" height="%.2fmm"' % (wpt / 72.0 * MM_PER_INCH, hpt / 72.0 * MM_PER_INCH)
            svg_txt = svg_txt[:m.start()] + new_attrs + svg_txt[m.end():]
            open(base + ".svg", "w", encoding="utf-8").write(svg_txt)
    except Exception:
        pass
    plt.close(fig)
    return {
        "colors_used": colors_used,
        "error_bar_definition": err_def,
        "width_mm": w_mm, "height_mm": h_mm,
    }


def make_code_file(spec, outdir, fid, snapshot_name, secondary=True):
    """Write code/<fid>_plot.py: a self-contained copy of this renderer with the spec embedded.

    It loads the per-figure CSV snapshot next to it and reproduces the exact same figure
    (same statistical computation, grouping, palette, secondary encoding, annotations),
    so R14 can compare pixels, not just exit status.
    """
    src_path = os.path.abspath(__file__)
    src = open(src_path, "r", encoding="utf-8").read()
    cut = src.find("\ndef main(argv=None):")
    if cut > 0:
        src = src[:cut]
    # drop the CLI-only imports that are harmless anyway; keep everything else intact
    embed = dict(spec)
    embed["data"] = {"path": snapshot_name}
    spec_lit = repr(json.dumps(embed, ensure_ascii=False))
    runner = """

# ---------------------------------------------------------------------------
# Reproducer entry point appended by vizkit.make_code_file
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import os as _os, json as _json, tempfile as _tf, shutil as _sh
    _here = _os.path.dirname(_os.path.abspath(__file__))
    SPEC = _json.loads(%s)
    SPEC["data"] = {"path": _os.path.join(_here, %r)}
    _df = load_table(SPEC["data"]["path"])
    _stats = compute_stats(SPEC, _df)
    _tmp = _tf.mkdtemp(prefix="repro_")
    draw_figure(SPEC, _df, _stats, _tmp, secondary=%r)
    _out = _os.path.join(_here, "reproduced_%s.png")
    _sh.copyfile(_os.path.join(_tmp, "figures", SPEC["figure_id"] + ".png"), _out)
    print("reproduced_%s.png written")
""" % (spec_lit, snapshot_name, bool(secondary), fid, fid)
    code = ('#!/usr/bin/env python3\n'
            '"""Standalone reproduction code for figure %s (generated by vizkit).\n\n'
            'Run in this directory:  python3 %s_plot.py  -> writes reproduced_%s.png\n'
            'The script embeds the figure spec and the same drawing implementation used for the main figure.\n"""\n'
            % (fid, fid, fid)) + src + runner
    os.makedirs(os.path.join(outdir, "code"), exist_ok=True)
    p = os.path.join(outdir, "code", f"{fid}_plot.py")
    with open(p, "w", encoding="utf-8") as f:
        f.write(code)
    return p


def fig_used_columns(spec):
    chart = spec.get("chart_type")
    if chart in ("box", "bar_mean_sd", "line"):
        cols = [spec.get("x"), spec.get("y")] + ([spec.get("hue")] if spec.get("hue") else [])
        num = [spec.get("y")]
    elif chart == "scatter":
        cols = [spec.get("x"), spec.get("y")] + ([spec.get("hue")] if spec.get("hue") else [])
        num = [spec.get("x"), spec.get("y")]
    elif chart == "hist":
        cols = [spec.get("y")]; num = [spec.get("y")]
    elif chart == "corr_heatmap":
        cols = list(spec.get("columns") or []); num = list(cols)
    elif chart == "bar_count":
        cols = [spec.get("x")] + ([spec.get("hue")] if spec.get("hue") else []); num = []
    else:
        cols, num = [], []
    return [c for c in cols if c], [c for c in num if c]


def cleaned_dataframe(spec, df):
    """Return (cleaned_df, info). Complete-case filter on the columns this figure uses; no imputation."""
    cols, num = fig_used_columns(spec)
    if not cols:
        return df.copy(), {"rows_in": int(len(df)), "rows_used": int(len(df)), "removed_row_numbers_1based": []}
    mask = pd.Series(True, index=df.index)
    for c in cols:
        if c in num:
            mask &= pd.to_numeric(df[c], errors="coerce").notna()
        else:
            mask &= df[c].notna()
    cleaned = df.loc[mask].copy()
    removed = [int(i) + 1 for i in df.index[~mask]]
    return cleaned, {"rows_in": int(len(df)), "rows_used": int(len(cleaned)), "removed_row_numbers_1based": removed}


def _cleaning_summary(spec, df, stats):
    chart = spec["chart_type"]
    cols, num = fig_used_columns(spec)
    extra_cols = list(spec.get("columns") or []) if chart == "corr_heatmap" else []
    if chart == "corr_heatmap" and not extra_cols:
        extra_cols = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])][:8]
    all_used = list(dict.fromkeys(cols + extra_cols))
    miss, nonnumeric = {}, {}
    for c in all_used:
        if c in df.columns:
            miss[c] = int(df[c].isna().sum())
            if c in num:
                nonnumeric[c] = int((df[c].notna() & pd.to_numeric(df[c], errors="coerce").isna()).sum())
    cleaned, cinfo = cleaned_dataframe(spec, df)
    rows_in = int(len(df))
    if chart in ("box", "bar_mean_sd", "line"):
        used_n = int(sum(g["n"] for g in stats.get("groups", [])))
    else:
        used_n = stats.get("n_total")
    # dictionary allowed-value check (if a data dictionary supplied allowed_values for a used column)
    outside = {}
    for c, sem in (spec.get("field_semantics") or {}).items():
        av = sem.get("allowed_values") if isinstance(sem, dict) else None
        if av and c in df.columns:
            bad = sorted({str(v) for v in df[c].dropna().unique() if str(v) not in {str(a) for a in av}})
            if bad:
                outside[c] = {"allowed_values": av, "observed_outside": bad[:20], "n_outside": int(len(bad))}
    return {
        "figure_id": spec.get("figure_id"),
        "rows_in": rows_in,
        "rows_used": used_n,
        "rows_dropped": (rows_in - int(used_n)) if used_n is not None else None,
        "cleaned_rows": int(len(cleaned)),
        "removed_row_numbers_1based": cinfo["removed_row_numbers_1based"],
        "columns_used_by_figure": all_used,
        "missing_by_column_used_here": miss,
        "nonnumeric_in_numeric_columns": nonnumeric,
        "duplicate_rows_in_source": int(df.duplicated().sum()),
        "missing_tokens_treated_as_NA": list(_MISSING_TOKENS),
        "allowed_values_violations": outside,
        "decisions": [
            "complete-case per figure: rows with missing/non-numeric values in the columns used by this figure are dropped for this figure only; no imputation is performed",
            "literal missing tokens are read as NA (pandas defaults + configured token list)",
            "duplicate rows are kept as-is unless the analyst documents a different rule in change_log",
            "the cleaned table actually used by this figure is written to cleaned/cleaned_<figure_id>.csv; code/clean_<figure_id>.py regenerates it from code/data_<figure_id>.csv",
        ],
    }


def make_clean_code(outdir, fid, snapshot_name):
    """Write code/clean_<fid>.py: self-contained copy of vizkit + runner that regenerates cleaned_<fid>.csv."""
    src = open(os.path.abspath(__file__), "r", encoding="utf-8").read()
    cut = src.find("\ndef main(argv=None):")
    if cut > 0:
        src = src[:cut]
    spec = read_json(os.path.join(outdir, f"spec_{fid}.json"))
    embed = json.loads(json.dumps(spec)); embed["data"] = {"path": snapshot_name}
    runner = """

if __name__ == "__main__":
    import os as _os, json as _json
    _here = _os.path.dirname(_os.path.abspath(__file__))
    SPEC = _json.loads(%s)
    _df = load_table(_os.path.join(_here, %s))
    _clean, _info = cleaned_dataframe(SPEC, _df)
    _out = _os.path.join(_here, "..", "cleaned", "cleaned_%s.csv")
    _os.makedirs(_os.path.dirname(_out), exist_ok=True)
    _clean.to_csv(_out, index=False)
    print("cleaned %%d rows -> %s" %% len(_clean))
""" % (repr(json.dumps(embed, ensure_ascii=False)), json.dumps(snapshot_name), fid, fid)
    hdr = ('#!/usr/bin/env python3\n"""Standalone cleaning code for figure %s (generated by vizkit).\n\n'
           'Run in code/:  python3 clean_%s.py  -> writes ../cleaned/cleaned_%s.csv\n"""\n' % (fid, fid, fid))
    os.makedirs(os.path.join(outdir, "code"), exist_ok=True)
    p = os.path.join(outdir, "code", f"clean_{fid}.py")
    with open(p, "w", encoding="utf-8") as f:
        f.write(hdr + src + runner)
    return p


def cmd_render(args):
    """Top-level wrapper: never leave the output directory without an explicit result.json."""
    outdir = getattr(args, "out", None) or "."
    try:
        return _cmd_render(args)
    except Exception as e:  # noqa: BLE001
        os.makedirs(outdir, exist_ok=True)
        tb = traceback.format_exc()
        log_path = os.path.join(outdir, "render_error.log")
        try:
            with open(log_path, "w", encoding="utf-8") as f:
                f.write(tb)
        except Exception:
            pass
        rp = os.path.join(outdir, "result.json")
        if not os.path.exists(rp):
            case = None
            for cp in [getattr(args, "case", None), "/input/case.json"]:
                if cp and os.path.exists(cp):
                    try:
                        case = read_json(cp); break
                    except Exception:
                        pass
            cid = (case or {}).get("case_id") or (case or {}).get("id") or "unknown"
            try:
                flags = contract_field_names(case) if case else []
            except Exception:
                flags = []
            res = {
                "case_id": cid,
                "status": "failed",
                "error": repr(e),
                "error_trace_tail": tb.strip().splitlines()[-3:],
                "figures": [], "captions": [], "captions_by_figure": [], "plotting_code": [],
                "stats": {"figure_count": 0, "by_figure": {}},
                "verification": {"note": "not run: render failed"},
                "anomalies": [f"render failed with {e!r}; see render_error.log"],
                "uncertainty": [f"render failed: {e!r}; this is a partial deliverable written so the failure is explicit, not hidden"],
                "sources": [],
                "change_log": [{"at": now_iso(), "change": "render crashed; failed partial result.json written by the wrapper"}],
                "contract_gaps": [{"field": n, "reason": "render failed before this field could be produced"} for n in flags],
                "output_contract_fields": flags,
                "output_contract_coverage": {n: "gap_reported_render_failed" for n in flags},
                "error_log": "render_error.log",
            }
            try:
                write_json(rp, res)
            except Exception:
                pass
        print(f"[render] ERROR {e!r}; partial result recorded at {rp}; full traceback in {log_path}")
        return 1


def _cmd_render(args):
    spec = read_json(args.spec)
    if "figure_id" not in spec:
        spec["figure_id"] = "fig1"
    fid = str(spec["figure_id"])
    chart = spec.get("chart_type")
    if chart not in CHART_TYPES:
        print(f"[render] ERROR unknown chart_type={chart!r}; supported: {CHART_TYPES}")
        return 2
    data_cfg = spec["data"]
    df = load_table(data_cfg["path"], table=data_cfg.get("table"), sheet=data_cfg.get("sheet"), sql=data_cfg.get("sql"))
    need_cols = [c for c in ([spec.get("x"), spec.get("y"), spec.get("hue")] + list(spec.get("columns") or [])) if c]
    missing_cols = [c for c in need_cols if c not in df.columns]
    if missing_cols:
        print(f"[render] ERROR column(s) {missing_cols} not in data; available columns: {list(df.columns)}")
        return 2
    # --- field semantics from data dictionary (profile.json / /input dictionary docs / --dictionary) ---
    extra = []
    for cand in (getattr(args, "dictionary", None),):
        if cand:
            extra.append(cand)
    hints, hint_sources = collect_field_semantics(getattr(args, "profile", None), "/input", extra)
    if not isinstance(spec.get("units"), dict):
        spec["units"] = {}
    units_src = {k: "spec" for k in (spec.get("units") or {})}
    used_cols = [c for c in [spec.get("x"), spec.get("y"), spec.get("hue")] if c]
    for axis, col in (("x", spec.get("x")), ("y", spec.get("y"))):
        if axis not in spec["units"] and col and hints.get(col, {}).get("unit"):
            spec["units"][axis] = hints[col]["unit"]; units_src[axis] = "data_dictionary:" + str(hints[col].get("source", ""))
    if chart == "bar_count":
        if spec.get("value_mode", "count") == "percent":
            spec.setdefault("y_label", "Percent (%)")
            if "y" not in spec["units"]:
                spec["units"]["y"] = "%"; units_src["y"] = "default:percent"
        else:
            spec.setdefault("y_label", "Count")
    spec["field_semantics"] = {c: dict(hints[c], source=hints[c].get("source")) for c in used_cols if c in hints}
    spec["units_source"] = units_src
    stats = compute_stats(spec, df)
    stats["figure_id"] = fid
    stats["field_semantics"] = spec.get("field_semantics", {})
    stats["data_source"] = os.path.abspath(data_cfg["path"])
    stats["data_source_sha256"] = sha256_file(data_cfg["path"])
    stats["data_sha256"] = stats["data_source_sha256"]
    stats["generated_at"] = now_iso()
    outdir = args.out
    os.makedirs(outdir, exist_ok=True)
    os.makedirs(os.path.join(outdir, "figures"), exist_ok=True)
    os.makedirs(os.path.join(outdir, "code"), exist_ok=True)

    # per-figure snapshot: always CSV of the loaded table so the generated code re-runs for any input format
    ext = os.path.splitext(data_cfg["path"])[1].lower()
    snap_name = f"data_{fid}.csv"
    snap_path = os.path.join(outdir, "code", snap_name)
    if ext == ".csv":
        shutil.copyfile(data_cfg["path"], snap_path)
    else:
        df.to_csv(snap_path, index=False)
    stats["data_sha256"] = sha256_file(snap_path)

    # palette / secondary encoding
    sec_req = spec.get("secondary_encoding")
    probe = _palette_for(spec, max(len(stats.get("groups") or []), 1))
    audit = palette_audit(probe)
    secondary = bool(sec_req) if sec_req is not None else True

    info = draw_figure(spec, df, stats, outdir, secondary=secondary)
    used = [c for c in info["colors_used"] if c and c.startswith("#")]
    audit = palette_audit(used) if used else palette_audit(["#0072B2"])
    audit["pass_without_secondary"] = palette_pass(audit, False)
    audit["secondary_encoding"] = secondary
    audit["pass"] = palette_pass(audit, secondary)

    # per-figure state files (no shared overwrite between figures)
    stats_path = os.path.join(outdir, f"stats_{fid}.json")
    spec_path = os.path.join(outdir, f"spec_{fid}.json")
    cleaning = _cleaning_summary(spec, df, stats)
    cleaned_df, _cinfo = cleaned_dataframe(spec, df)
    os.makedirs(os.path.join(outdir, "cleaned"), exist_ok=True)
    cleaned_csv = os.path.join(outdir, "cleaned", f"cleaned_{fid}.csv")
    cleaned_df.to_csv(cleaned_csv, index=False)
    write_json(spec_path, spec)
    clean_code_path = make_clean_code(outdir, fid, snap_name)
    cleaning.update({"cleaned_csv": os.path.abspath(cleaned_csv),
                     "clean_code_path": os.path.abspath(clean_code_path)})
    cleaning_path = os.path.join(outdir, f"cleaning_{fid}.json")
    write_json(stats_path, stats)
    write_json(spec_path, spec)
    write_json(cleaning_path, cleaning)
    # aggregate views (rebuilt from all figures currently present in the output dir)
    fig_files = sorted([f for f in os.listdir(outdir) if f.startswith("stats_") and f.endswith(".json")])
    agg = {"generated_at": now_iso(), "figure_count": len(fig_files), "by_figure": {}}
    for fn in fig_files:
        key = fn[len("stats_"):-len(".json")]
        agg["by_figure"][key] = read_json(os.path.join(outdir, fn))
    write_json(os.path.join(outdir, "stats.json"), agg)
    cl_files = sorted([f for f in os.listdir(outdir) if f.startswith("cleaning_") and f.endswith(".json")])
    cl_agg = {"generated_at": now_iso(), "by_figure": {fn[len("cleaning_"):-len(".json")]: read_json(os.path.join(outdir, fn)) for fn in cl_files}}
    write_json(os.path.join(outdir, "cleaning_report.json"), cl_agg)

    code_path = make_code_file(spec, outdir, fid, snap_name, secondary=secondary)

    from PIL import Image
    png = os.path.join(outdir, "figures", fid + ".png")
    im = Image.open(png)
    w_px, h_px = im.size
    dpi = im.info.get("dpi", (300, 300))
    dpi_x = float(dpi[0]) if isinstance(dpi, (tuple, list)) else float(dpi)

    entry = {
        "figure_id": fid,
        "chart_type": chart,
        "title": spec.get("title", ""),
        "files": {
            "png": os.path.abspath(png),
            "svg": os.path.abspath(os.path.join(outdir, "figures", fid + ".svg")),
            "pdf": os.path.abspath(os.path.join(outdir, "figures", fid + ".pdf")),
        },
        "png_px": [w_px, h_px], "dpi": dpi_x,
        "width_mm": info["width_mm"], "height_mm": info["height_mm"],
        "x_label": spec.get("x_label") or spec.get("x") or "",
        "y_label": (spec.get("y_label") or ("Percent (%)" if (chart == "bar_count" and spec.get("value_mode", "count") == "percent") else ("Count" if chart == "bar_count" else (spec.get("y") or "")))),
        "caption": spec.get("caption", ""),
        "error_bar_definition": info["error_bar_definition"],
        "error_bar": spec.get("error_bar"),
        "units": spec.get("units", {}),
        "units_source": spec.get("units_source", {}),
        "field_semantics": spec.get("field_semantics", {}),
        "palette_used": used,
        "palette_audit": audit,
        "secondary_encoding": secondary,
        "data_source": os.path.abspath(data_cfg["path"]),
        "data_source_sha256": stats.get("data_source_sha256"),
        "data_sha256": stats["data_sha256"],
        "data_snapshot": os.path.abspath(snap_path),
        "stats_path": os.path.abspath(stats_path),
        "spec_path": os.path.abspath(spec_path),
        "cleaning_path": os.path.abspath(cleaning_path),
        "code_path": os.path.abspath(code_path),
        "cleaned_csv": os.path.abspath(cleaned_csv),
        "clean_code_path": os.path.abspath(clean_code_path),
        "reproduce_cmd": f"cd {os.path.join(outdir, 'code')} && python3 {fid}_plot.py",
        "plotted_values": _plotted_values(chart, stats),
    }
    man_path = os.path.join(outdir, "figures_manifest.json")
    man = read_json(man_path) if os.path.exists(man_path) else {"figures": []}
    man["figures"] = [f for f in man.get("figures", []) if f.get("figure_id") != fid] + [entry]
    man["generated_at"] = now_iso()
    write_json(man_path, man)
    print(f"[render] {fid} ({chart}) -> {png} [{w_px}x{h_px}px @ {dpi_x}dpi], "
          f"palette_pass={audit['pass']}, secondary={secondary}")
    return 0


def _plotted_values(chart, stats):
    if chart in ("box", "bar_mean_sd", "line"):
        return [{k: g.get(k) for k in ("key", "n", "mean", "sd", "sem", "median", "q1", "q3", "min", "max", "ci95")} for g in stats.get("groups", [])]
    if chart == "scatter":
        return {k: stats.get(k) for k in ("n_total", "pearson_r", "pearson_p", "slope", "intercept")}
    if chart == "hist":
        return {"n": stats.get("n_total"), "counts": stats.get("counts"), "edges": stats.get("edges"), "bins": stats.get("bins")}
    if chart == "corr_heatmap":
        return {"n": stats.get("n_total"), "corr": stats.get("corr"), "p_values": stats.get("p_values")}
    if chart == "bar_count":
        pv = {"n": stats.get("n_total"), "categories": stats.get("categories"),
              "counts": stats.get("counts"), "percent": stats.get("percent")}
        if stats.get("hue_categories"):
            pv["hue_categories"] = stats.get("hue_categories")
            pv["counts_by_hue"] = stats.get("counts_by_hue")
            pv["percent_within_x"] = stats.get("percent_within_x")
        if stats.get("chi_square_independence"):
            c = stats["chi_square_independence"]
            pv["chi_square_independence"] = {k: c.get(k) for k in ("statistic", "df", "p_value", "cramers_v")}
        return pv
    return {}


# --------------------------------------------------------------------------
# assemble (result.json dynamic alignment)
# --------------------------------------------------------------------------
def contract_field_names(case):
    oc = case.get("output_contract")
    names = []
    if isinstance(oc, dict):
        for k in ("fields", "required", "properties", "keys"):
            v = oc.get(k)
            if isinstance(v, list):
                for x in v:
                    if isinstance(x, str):
                        names.append(x)
                    elif isinstance(x, dict):
                        nm = x.get("name") or x.get("field") or x.get("key")
                        if nm:
                            names.append(str(nm))
            elif isinstance(v, dict):
                names += [str(kk) for kk in v.keys()]
        if not names:
            names = [str(kk) for kk in oc.keys() if kk not in ("version", "description", "notes")]
    elif isinstance(oc, list):
        for x in oc:
            if isinstance(x, str):
                names.append(x)
            elif isinstance(x, dict):
                nm = x.get("name") or x.get("field") or x.get("key")
                if nm:
                    names.append(str(nm))
    seen, out = set(), []
    for n in names:
        if n not in seen:
            seen.add(n); out.append(n)
    return out


def _versions():
    import platform
    out = {"python": platform.python_version()}
    for mod in ("numpy", "pandas", "matplotlib", "scipy", "PIL"):
        try:
            m = __import__(mod)
            out[mod] = getattr(m, "__version__", None)
        except Exception:
            out[mod] = None
    return out


def _local_file(outdir, p):
    if not p:
        return None
    if os.path.exists(p):
        return p
    for sub in ("code", "figures", "cleaned", ""):
        cand = os.path.join(outdir, sub, os.path.basename(p)) if sub else os.path.join(outdir, os.path.basename(p))
        if os.path.exists(cand):
            return cand
    return None


def _safe(fn, *a, **k):
    try:
        return fn(*a, **k)
    except Exception:
        return None


def _summary_tests(stats_by_fig, figs, outdir):
    """Statistical tests actually computed from the cleaned data of each figure (raw values reloaded from the snapshot)."""
    from scipy import stats as sps
    out = {}
    by_id = {f.get("figure_id"): f for f in figs}
    for fid, st in stats_by_fig.items():
        f = by_id.get(fid, {})
        ct = st.get("chart_type")
        spec = None
        df = None
        try:
            sp_path = _local_file(outdir, f.get("spec_path") or os.path.join(outdir, f"spec_{fid}.json"))
            sn_path = _local_file(outdir, f.get("data_snapshot") or os.path.join(outdir, "code", f"data_{fid}.csv"))
            if sp_path:
                spec = read_json(sp_path)
            if spec and sn_path:
                df = cleaned_dataframe(spec, load_table(sn_path))[0]
        except Exception:
            df = None
        rec = None
        if ct in ("box", "bar_mean_sd", "line") and df is not None and spec is not None:
            x, y, hue = spec.get("x"), spec.get("y"), spec.get("hue")
            keys = [g["key"] for g in st.get("groups", [])]
            groups = {}
            for k in keys:
                m = df[x].astype(str) == k[0]
                if hue and len(k) > 1:
                    m &= df[hue].astype(str) == k[1]
                vals = pd.to_numeric(df.loc[m, y], errors="coerce").dropna().to_numpy(dtype=float)
                if len(vals) >= 1:
                    groups[" | ".join(k)] = vals
            names = list(groups.keys())
            rec = {"test_family": "group comparison", "groups": names, "alpha": 0.05}
            if len(names) == 2:
                a, b = groups[names[0]], groups[names[1]]
                if len(a) >= 2 and len(b) >= 2:
                    t = _safe(sps.ttest_ind, a, b, equal_var=False)
                    mw = _safe(sps.mannwhitneyu, a, b, alternative="two-sided")
                    rec["welch_t_test"] = {"method": "Welch two-sample t-test", "t": float(t.statistic) if t else None,
                                           "p_value": float(t.pvalue) if t else None, "n": [len(a), len(b)]}
                    rec["mann_whitney_u"] = {"method": "Mann-Whitney U two-sided (non-parametric)",
                                              "U": float(mw.statistic) if mw else None,
                                              "p_value": float(mw.pvalue) if mw else None,
                                              "method_detail": "asymptotic normal approximation with tie correction (scipy default)"}
                    rec["primary_p_value"] = rec["welch_t_test"]["p_value"]
            elif len(names) > 2:
                arrs = [groups[k] for k in names]
                f_an = _safe(sps.f_oneway, *arrs)
                kw = _safe(sps.kruskal, *arrs)
                lev = _safe(sps.levene, *arrs, center="median")
                rec["one_way_anova"] = {"method": "One-way ANOVA (scipy.stats.f_oneway on raw values)",
                                         "statistic_F": float(f_an.statistic) if f_an else None,
                                         "p_value": float(f_an.pvalue) if f_an else None,
                                         "df_between": len(names) - 1, "df_within": sum(len(a) for a in arrs) - len(names)}
                rec["kruskal_wallis"] = {"method": "Kruskal-Wallis H (non-parametric)", "H": float(kw.statistic) if kw else None,
                                          "p_value": float(kw.pvalue) if kw else None}
                rec["levene_equal_variance"] = {"method": "Levene test (median-centered)", "W": float(lev.statistic) if lev else None,
                                                 "p_value": float(lev.pvalue) if lev else None}
                # Tukey HSD (Tukey-Kramer for unequal n) from group statistics
                ns = [len(a) for a in arrs]; means = [float(a.mean()) for a in arrs]
                N = sum(ns); k = len(arrs)
                ssw = sum(float(((a - a.mean()) ** 2).sum()) for a in arrs)
                dfw = N - k
                msw = ssw / dfw if dfw > 0 else float("nan")
                post = []
                for ii in range(k):
                    for jj in range(ii + 1, k):
                        q = abs(means[ii] - means[jj]) / math.sqrt((msw / 2.0) * (1.0 / ns[ii] + 1.0 / ns[jj])) if msw > 0 else float("nan")
                        pv = float(sps.studentized_range.sf(q, k, dfw))
                        post.append({"pair": [names[ii], names[jj]], "mean_difference": means[ii] - means[jj],
                                     "q": float(q), "p_value_tukey_adjusted": pv, "significant_at_0_05": bool(pv < 0.05)})
                rec["post_hoc_tukey_hsd"] = {"method": "Tukey HSD (Tukey-Kramer, studentized range)", "df_within": dfw,
                                              "mse_within": float(msw), "comparisons": post}
                # Dunn post-hoc after Kruskal-Wallis with Holm adjustment (tie-corrected normal approximation)
                try:
                    all_vals = np.concatenate(arrs)
                    ranks = sps.rankdata(all_vals, method="average")
                    rank_idx, off = [], 0
                    for a in arrs:
                        rank_idx.append(ranks[off:off + len(a)]); off += len(a)
                    mean_ranks = [float(r.mean()) for r in rank_idx]
                    _, tie_counts = np.unique(all_vals, return_counts=True)
                    tie_term = float(np.sum(tie_counts ** 3 - tie_counts))
                    n_all = int(sum(ns))
                    var_base = (n_all * (n_all + 1) / 12.0) - tie_term / (12.0 * (n_all - 1)) if n_all > 1 else float("nan")
                    dunn = []
                    for ii in range(k):
                        for jj in range(ii + 1, k):
                            se = math.sqrt(var_base * (1.0 / ns[ii] + 1.0 / ns[jj])) if var_base > 0 else float("nan")
                            z = (mean_ranks[ii] - mean_ranks[jj]) / se if se and se > 0 else float("nan")
                            raw_p = float(2.0 * sps.norm.sf(abs(z))) if np.isfinite(z) else float("nan")
                            dunn.append({"pair": [names[ii], names[jj]], "mean_rank_difference": mean_ranks[ii] - mean_ranks[jj],
                                         "z": float(z), "p_value_unadjusted": raw_p})
                    m = len(dunn)
                    order = sorted(range(m), key=lambda q: dunn[q]["p_value_unadjusted"])
                    running = 0.0
                    for rank_i, q in enumerate(order):
                        adj = min(1.0, max(running, (m - rank_i) * dunn[q]["p_value_unadjusted"]))
                        running = adj
                        dunn[q]["p_value_holm"] = float(adj)
                        dunn[q]["significant_at_0_05"] = bool(adj < 0.05)
                    rec["post_hoc_dunn_holm"] = {"method": "Dunn post-hoc after Kruskal-Wallis (tie-corrected normal approximation, Holm adjustment)",
                                                 "comparisons": dunn}
                except Exception:
                    pass
                rec["shapiro_wilk_normality"] = {nm: ({"W": float(sw.statistic), "p_value": float(sw.pvalue)}
                                                       if (sw := _safe(sps.shapiro, groups[nm])) is not None else None) for nm in names}
                rec["primary_p_value"] = rec["one_way_anova"]["p_value"]
        if ct == "scatter" and df is not None and spec is not None and len(df) > 2:
            x, y = spec.get("x"), spec.get("y")
            xv = pd.to_numeric(df[x], errors="coerce"); yv = pd.to_numeric(df[y], errors="coerce")
            ok = xv.notna() & yv.notna()
            pr = _safe(sps.pearsonr, xv[ok], yv[ok]); sr = _safe(sps.spearmanr, xv[ok], yv[ok])
            rec = {"test_family": "association", "n": int(ok.sum()),
                   "pearson": {"r": float(pr.statistic) if pr else st.get("pearson_r"), "p_value": float(pr.pvalue) if pr else st.get("pearson_p")},
                   "spearman": {"rho": float(sr.statistic) if sr else None, "p_value": float(sr.pvalue) if sr else None,
                                 "method": "Spearman rank correlation (non-parametric)"},
                   "primary_p_value": float(pr.pvalue) if pr else st.get("pearson_p")}
        if ct == "corr_heatmap" and st.get("p_values"):
            rec = {"test_family": "pairwise association", "method": "Pearson correlation per pair (scipy.stats.pearsonr)",
                   "columns": st.get("columns"), "p_values": st.get("p_values"), "n": st.get("n_total")}
        if ct == "hist" and df is not None and spec is not None:
            v = pd.to_numeric(df[spec.get("y")], errors="coerce").dropna().to_numpy(dtype=float)
            if 3 <= len(v) <= 5000:
                sw = _safe(sps.shapiro, v)
                rec = {"test_family": "distribution shape", "n": int(len(v)),
                       "shapiro_wilk_normality": {"W": float(sw.statistic), "p_value": float(sw.pvalue)} if sw else None,
                       "note": "Shapiro-Wilk tests normality of the single variable; no group comparison applies to a histogram"}
        if ct == "bar_count" and df is not None and spec is not None and st.get("counts"):
            vc = np.asarray(st["counts"], dtype=float)
            exp = np.full_like(vc, vc.sum() / len(vc))
            cs = _safe(sps.chisquare, vc, exp)
            rec = {"test_family": "categorical counts",
                   "chi_square_goodness_of_fit_uniform": {"statistic": float(cs.statistic) if cs else None,
                                                           "p_value": float(cs.pvalue) if cs else None,
                                                           "df": len(vc) - 1,
                                                           "null": "categories are equally frequent (uniform expectation); change the null if the task provides expected proportions"},
                   "note": "uniform-expectation goodness-of-fit; a second categorical variable (spec.hue) enables chi-square test of independence"}
            if st.get("chi_square_independence"):
                rec["chi_square_test_of_independence"] = st["chi_square_independence"]
                rec["note"] = "both tests reported: goodness-of-fit vs uniform for x, and chi-square independence between x and hue (correction=False); check min_expected assumption"
        if rec:
            rec["assumptions_note"] = "parametric tests assume independent observations; normality / equal-variance checks are reported where computed (Shapiro-Wilk per group, Levene); non-parametric alternatives are listed alongside."
            out[fid] = rec
    return out


def _build_findings(stats_by_fig, tests, figs):
    """Short factual statements derived only from computed numbers (no interpretation beyond the stated alpha)."""
    lines = []
    for fid in stats_by_fig:
        t = tests.get(fid)
        st = stats_by_fig[fid]
        ct = st.get("chart_type")
        if not t:
            lines.append(f"{fid} ({ct}): descriptive statistics only; no hypothesis test computed.")
            continue
        if "one_way_anova" in t:
            a = t["one_way_anova"]
            lines.append(f"{fid}: one-way ANOVA F({a['df_between']}, {a['df_within']}) = {a['statistic_F']:.4g}, p = {a['p_value']:.3g}; "
                         f"Kruskal-Wallis H = {t['kruskal_wallis']['H']:.4g}, p = {t['kruskal_wallis']['p_value']:.3g}.")
            pc = t.get("post_hoc_tukey_hsd", {}).get("comparisons", [])
            sig = [c for c in pc if c["significant_at_0_05"]]
            if sig:
                lines.append(f"{fid}: Tukey HSD pairwise comparisons significant at alpha=0.05: " +
                             "; ".join(f"{c['pair'][0]} vs {c['pair'][1]} (mean diff {c['mean_difference']:.4g}, adjusted p = {c['p_value_tukey_adjusted']:.3g})" for c in sig) + ".")
            elif pc:
                lines.append(f"{fid}: no Tukey HSD pairwise comparison reached p < 0.05 (adjusted).")
            dn = t.get("post_hoc_dunn_holm", {}).get("comparisons", [])
            dsig = [c for c in dn if c.get("significant_at_0_05")]
            if dsig:
                lines.append(f"{fid}: Dunn post-hoc after Kruskal-Wallis (Holm-adjusted) significant at alpha=0.05: " +
                             "; ".join(f"{c['pair'][0]} vs {c['pair'][1]} (z = {c['z']:.4g}, adjusted p = {c['p_value_holm']:.3g})" for c in dsig) + ".")
            elif dn:
                lines.append(f"{fid}: no Dunn post-hoc comparison after Kruskal-Wallis reached Holm-adjusted p < 0.05.")
            lev = t.get("levene_equal_variance") or {}
            if lev.get("p_value") is not None:
                lines.append(f"{fid}: Levene equal-variance test p = {lev['p_value']:.3g} (p < 0.05 indicates unequal variances).")
        elif "welch_t_test" in t:
            w = t["welch_t_test"]; mw = t["mann_whitney_u"]
            lines.append(f"{fid}: Welch t = {w['t']:.4g}, p = {w['p_value']:.3g} ({t['groups'][0]} vs {t['groups'][1]}, n = {w['n'][0]} vs {w['n'][1]}); "
                         f"Mann-Whitney U p = {mw['p_value']:.3g}.")
        elif "pearson" in t:
            p = t["pearson"]; s = t["spearman"]
            lines.append(f"{fid}: Pearson r = {p['r']:.4g}, p = {p['p_value']:.3g}; Spearman rho = {s['rho']:.4g}, p = {s['p_value']:.3g}; n = {t['n']}.")
        elif "chi_square_goodness_of_fit_uniform" in t:
            c = t["chi_square_goodness_of_fit_uniform"]
            lines.append(f"{fid}: chi-square goodness-of-fit vs uniform counts = {c['statistic']:.4g}, df = {c['df']}, p = {c['p_value']:.3g}.")
            ci = t.get("chi_square_test_of_independence")
            if ci:
                lines.append(f"{fid}: chi-square test of independence chi2 = {ci['statistic']:.4g}, df = {ci['df']}, p = {ci['p_value']:.3g}, Cramer's V = {ci['cramers_v']:.3g} (min expected = {ci['min_expected']:.3g}).")
        elif "shapiro_wilk_normality" in t:
            s = t["shapiro_wilk_normality"]
            lines.append(f"{fid}: Shapiro-Wilk W = {s['W']:.4g}, p = {s['p_value']:.3g} (n = {t['n']}).")
        elif ct == "corr_heatmap":
            lines.append(f"{fid}: pairwise Pearson correlation matrix with per-pair p-values computed on n = {t.get('n')} complete rows.")
    return lines


def cmd_assemble(args):
    case = read_json(args.case)
    outdir = args.out
    man_path = os.path.join(outdir, "figures_manifest.json")
    manifest = read_json(man_path) if os.path.exists(man_path) else {"figures": []}
    figs = manifest.get("figures", [])

    stats_by_fig, cleaning_by_fig = {}, {}
    for f in figs:
        fid = f.get("figure_id")
        sp = f.get("stats_path") or os.path.join(outdir, f"stats_{fid}.json")
        if os.path.exists(sp):
            stats_by_fig[fid] = read_json(sp)
        cp = f.get("cleaning_path") or os.path.join(outdir, f"cleaning_{fid}.json")
        if os.path.exists(cp):
            cleaning_by_fig[fid] = read_json(cp)

    captions = [f.get("caption", "") for f in figs]
    code_files = [f.get("code_path") for f in figs if f.get("code_path")]
    plot_values = {f["figure_id"]: f.get("plotted_values") for f in figs}
    tests = _summary_tests(stats_by_fig, figs, outdir)
    findings = _build_findings(stats_by_fig, tests, figs)
    anomalies = []
    unc = list(case.get("uncertainty") or [])
    unc.append("本结果仅依据本次 /input 中实际提供的数据与 case.json 约定生成；未对未提供的数据、未运行的对照或平台评分作任何假设。")
    for f in figs:
        if not f.get("caption"):
            anomalies.append(f"{f.get('figure_id')}: caption missing")
        if f.get("palette_audit") and not f.get("palette_audit", {}).get("pass", True):
            anomalies.append(f"{f.get('figure_id')}: palette audit failed")
        for k in ("png", "svg", "pdf"):
            if not (f.get("files") or {}).get(k):
                anomalies.append(f"{f.get('figure_id')}: missing output {k}")
    summary_line = "; ".join([f"{f.get('figure_id')} = {f.get('chart_type')} ({f.get('title') or 'no title'})" for f in figs])
    result = {
        "case_id": case.get("case_id") or case.get("id") or "unknown",
        "status": args.status,
        "summary": f"Rendered {len(figs)} figure(s): {summary_line}" if figs else "No figures were rendered.",
        "figures": figs,
        "captions": captions,
        "captions_by_figure": [{"figure_id": f.get("figure_id"), "caption": f.get("caption", "")} for f in figs],
        "caption": "\n\n".join([c for c in captions if c]),
        "plotting_code": code_files,
        "stats": {"figure_count": len(stats_by_fig), "by_figure": stats_by_fig},
        "statistical_tests": {
            "performed": bool(tests),
            "by_figure": tests if tests else {},
            "alpha": 0.05,
            "multiple_comparisons": "pairwise post-hoc comparisons after a multi-group omnibus test use Tukey HSD (Tukey-Kramer) adjusted p-values; two-group tests are unadjusted and labelled so",
            "not_computed": ["chi-square test of independence (computed when bar_count has hue; otherwise needs two categorical variables)",
                             "Dunn post-hoc (computed after Kruskal-Wallis when >2 groups); Bayesian / equivalence tests"],
            "note": "Only tests actually computed from the cleaned data are listed; every p-value comes from scipy.stats on the same values plotted by the figure." if tests else "No hypothesis test was computed by this run.",
            "findings": findings,
        },
        "findings": findings,
        "conclusion": " ".join(findings),
        "cleaning_report": {
            "by_figure": cleaning_by_fig,
            "summary": "Per-figure complete-case handling; cleaned tables are written to cleaned/cleaned_<figure_id>.csv and regenerated by code/clean_<figure_id>.py. No imputation was performed.",
        },
        "cleaned_datasets": [{"figure_id": fid, "cleaned_csv": c.get("cleaned_csv"), "clean_code_path": c.get("clean_code_path"),
                              "rows_in": c.get("rows_in"), "rows_used": c.get("rows_used"), "rows_dropped": c.get("rows_dropped"),
                              "removed_row_numbers_1based": c.get("removed_row_numbers_1based", [])[:200]}
                             for fid, c in cleaning_by_fig.items()],
        "plotted_values": plot_values,
        "methods": {
            "descriptive": "group n, mean, SD (ddof=1), SEM=SD/sqrt(n), median, quartiles (linear interpolation), min/max, 95% CI = mean +/- t(0.975, n-1)*SEM",
            "scatter": "Pearson r and two-sided p (scipy.stats.pearsonr); OLS line via numpy.polyfit(deg=1)",
            "hist": "bin count = spec.bins or round(sqrt(n)) clipped to [5, 30]; numpy.histogram",
            "corr_heatmap": "Pearson correlation matrix on complete cases of the listed numeric columns",
            "line": "group mean +/- SD/SEM/95%CI per x value; x may be numeric, ISO date, or categorical",
        },
        "verification": read_json(os.path.join(outdir, "verify_report.json")) if os.path.exists(os.path.join(outdir, "verify_report.json")) else {"note": "verify_output.py has not been run yet"},
        "anomalies": anomalies,
        "uncertainty": unc,
        "sources": [{"path": f.get("data_source"), "source_sha256": f.get("data_source_sha256"),
                     "snapshot": f.get("data_snapshot"), "snapshot_sha256": f.get("data_sha256")} for f in figs],
        "change_log": [{"at": now_iso(), "change": args.message or "initial assembly by vizkit assemble"}],
        "environment": _versions(),
    }
    names = contract_field_names(case)
    result["output_contract_fields"] = names

    def pick(name):
        n = str(name).lower()
        if ("case" in n and "id" in n) or n in ("id",):
            return result["case_id"]
        if n == "status" or "status" in n or "状态" in n:
            return result["status"]
        if any(k in n for k in ("caption", "图注", "说明文")):
            return result["caption"]
        if any(k in n for k in ("code", "script", "代码", "reproduc")):
            return result["plotting_code"]
        if any(k in n for k in ("clean", "preprocess", "清洗", "预处理")):
            return {"cleaned_csv_by_figure": [x.get("cleaned_csv") for x in result["cleaned_datasets"]],
                    "clean_code_by_figure": [x.get("clean_code_path") for x in result["cleaned_datasets"]],
                    "rows": [{k: x.get(k) for k in ("figure_id", "rows_in", "rows_used", "rows_dropped")} for x in result["cleaned_datasets"]],
                    "decisions_and_counts": result["cleaning_report"]}
        if any(k in n for k in ("conclusion", "finding", "interpret", "结论", "解读", "发现")):
            return {"findings": result["findings"], "conclusion": result["conclusion"],
                    "statistical_tests": result["statistical_tests"]}
        # tests MUST be checked before generic 'stat'
        if any(k in n for k in ("test", "hypothes", "p_value", "p-value", "pvalue", "significan", "检验", "显著性")):
            return result["statistical_tests"] if tests else None
        if any(k in n for k in ("uncertain", "limitation", "不确定", "局限")):
            return result["uncertainty"]
        if any(k in n for k in ("anomal", "exception", "missing", "异常", "缺失")):
            return result["anomalies"]
        if any(k in n for k in ("method", "方法", "approach")):
            return result["methods"]
        if any(k in n for k in ("summary", "abstract", "摘要", "概述")):
            return result["summary"]
        if any(k in n for k in ("verif", "check", "qc", "质量", "核验", "校验")):
            return result["verification"]
        if any(k in n for k in ("source", "来源", "data")):
            return result["sources"]
        if any(k in n for k in ("change", "log", "变更", "记录")):
            return result["change_log"]
        if any(k in n for k in ("stat", "summar", "统计", "数值", "result")):
            return result["stats"]
        if any(k in n for k in ("fig", "chart", "plot", "image", "图", "视觉")):
            return result["figures"]
        return None

    coverage, gaps = {}, []
    for nm in names:
        if nm in result:
            coverage[nm] = "present"
            continue
        val = pick(nm)
        if val is not None:
            result[nm] = val
            coverage[nm] = "mapped_from_generated_output"
        else:
            result[nm] = {"status": "not_generated",
                          "reason": f"sci-viz-kit did not produce content for contract field '{nm}' from the loaded data; do not treat this as a filled value",
                          "field": nm}
            coverage[nm] = "gap_reported"
            gaps.append({"field": nm, "reason": "no matching generated artifact; left explicitly marked as not_generated"})
    result["contract_gaps"] = gaps
    if gaps:
        if result["status"] == "complete":
            result["status"] = "partial"
        result["uncertainty"].append("output_contract 字段未能生成：" + ", ".join(g["field"] for g in gaps) + "（已在 result 中标记 status=not_generated，未伪造内容）")
    result["output_contract_coverage"] = coverage
    rp = os.path.join(outdir, "result.json")
    write_json(rp, result)
    n_mapped = sum(1 for v in coverage.values() if v != "gap_reported")
    print(f"[assemble] wrote {rp} (contract fields: {len(names)}, filled: {n_mapped}/{len(names)}, gaps: {len(gaps)})")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="vizkit.py", description="publication-grade scientific figure toolkit")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("profile"); p.add_argument("--input", required=True); p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_profile)

    p = sub.add_parser("plan"); p.add_argument("--profile", required=True); p.add_argument("--task", default=None)
    p.add_argument("--intent", default="auto"); p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("render"); p.add_argument("--spec", required=True); p.add_argument("--out", required=True)
    p.add_argument("--case", default=None, help="optional case.json for writing a failed partial result on error")
    p.add_argument("--profile", default=None, help="optional profile.json (field semantics from data dictionary)")
    p.add_argument("--dictionary", default=None, help="optional data dictionary file (md/txt/csv/json/yaml)")
    p.set_defaults(func=cmd_render)

    p = sub.add_parser("assemble"); p.add_argument("--case", required=True); p.add_argument("--out", required=True)
    p.add_argument("--status", default="complete"); p.add_argument("--message", default=None)
    p.set_defaults(func=cmd_assemble)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
