#!/usr/bin/env python3
"""Mechanical verifier for sci-viz-kit outputs (R1-R16, per figure where applicable).

Usage: python3 verify_output.py --case /input/case.json --out /app/output
Writes <out>/verify_report.json, embeds the report into <out>/result.json when present,
exits 0 only when all rules pass.
"""
import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vizkit as vk  # noqa: E402


def _resolve(out, p):
    """Resolve a manifest path inside the verified output dir (map by basename/subdir if outside)."""
    if not p:
        return p
    ap = os.path.abspath(p)
    ao = os.path.abspath(out)
    try:
        if os.path.commonpath([ap, ao]) == ao:
            return ap
    except ValueError:
        pass
    base = os.path.basename(ap)
    for root, _d, files in os.walk(out):
        if base in files:
            return os.path.join(root, base)
    norm = ap.replace("\\", "/")
    for sub in ("figures", "code"):
        if "/" + sub + "/" in norm:
            return os.path.join(ao, sub, base)
    return os.path.join(ao, base)


def _nums_deep(obj, pool):
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        if math.isfinite(float(obj)):
            pool.append(float(obj))
    elif isinstance(obj, dict):
        for v in obj.values():
            _nums_deep(v, pool)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _nums_deep(v, pool)


def _close(a, b, tol=5e-4):
    return abs(float(a) - float(b)) <= tol * max(1.0, abs(float(b)))


def _group_by_key(stats, key):
    for g in stats.get("groups", []) or []:
        k = g.get("key")
        if isinstance(k, list) and [str(x) for x in k] == [str(x) for x in key]:
            return g
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    out = args.out
    case = vk.read_json(args.case)
    rules = []

    def add(rid, ok, msg):
        rules.append({"id": rid, "pass": bool(ok), "message": msg})

    # ---------------- R1 result.json ----------------
    rp = os.path.join(out, "result.json")
    result = None
    if not os.path.exists(rp):
        add("R1", False, f"result.json missing at {rp}")
    else:
        try:
            result = vk.read_json(rp)
            cid_case = case.get("case_id") or case.get("id")
            ok = (not cid_case) or (str(result.get("case_id")) == str(cid_case))
            add("R1", ok, f"result.json parsed; case_id={result.get('case_id')!r} vs case={cid_case!r}")
        except Exception as e:  # noqa: BLE001
            add("R1", False, f"result.json unreadable: {e!r}")
    result = result or {}

    # ---------------- R2 output_contract fields (no placeholder pass) ----------------
    names = vk.contract_field_names(case)
    missing, gaps = [], []
    cov = result.get("output_contract_coverage") or {}
    for nm in names:
        if nm not in result:
            missing.append(nm)
            continue
        v = result.get(nm)
        is_placeholder = isinstance(v, dict) and v.get("status") == "not_generated"
        if is_placeholder or str(cov.get(nm, "")).startswith("gap"):
            gaps.append(nm)
    add("R2", len(missing) == 0 and len(gaps) == 0,
        f"{len(names) - len(missing)}/{len(names)} output_contract fields present; missing={missing}; unfilled_gaps={gaps}")

    # ---------------- R3 honesty fields ----------------
    miss3 = [k for k in ("status", "sources", "uncertainty", "change_log") if k not in result]
    add("R3", len(miss3) == 0, f"required honesty fields missing={miss3}")

    figs = result.get("figures") if isinstance(result.get("figures"), list) else []
    if not figs and os.path.exists(os.path.join(out, "figures_manifest.json")):
        figs = vk.read_json(os.path.join(out, "figures_manifest.json")).get("figures", [])
    figs = [f for f in figs if isinstance(f, dict)]

    def fig_stats(f):
        p = _resolve(out, f.get("stats_path") or os.path.join(out, f"stats_{f.get('figure_id')}.json"))
        if p and os.path.exists(p):
            try:
                return vk.read_json(p)
            except Exception:
                return None
        return None

    def fig_spec(f):
        p = _resolve(out, f.get("spec_path") or os.path.join(out, f"spec_{f.get('figure_id')}.json"))
        if p and os.path.exists(p):
            try:
                return vk.read_json(p)
            except Exception:
                return None
        return None

    # ---------------- R4 files exist (png/svg/pdf) ----------------
    bad4 = []
    for f in figs:
        for k in ("png", "svg", "pdf"):
            p = _resolve(out, (f.get("files") or {}).get(k))
            if not p or not os.path.exists(p) or os.path.getsize(p) == 0:
                bad4.append(f"{f.get('figure_id')}:{k}")
    add("R4", len(figs) > 0 and not bad4, f"{len(figs)} figure(s); missing/empty files={bad4}")

    # ---------------- R5 dpi ----------------
    bad5, dpi_vals = [], {}
    for f in figs:
        p = _resolve(out, (f.get("files") or {}).get("png"))
        if not p or not os.path.exists(p):
            bad5.append(f.get("figure_id")); continue
        try:
            im = Image.open(p)
            d = im.info.get("dpi", (0, 0))
            dx = float(d[0]) if isinstance(d, (tuple, list)) else float(d)
            dpi_vals[f.get("figure_id")] = round(dx, 3)
            if dx < 299.5:
                bad5.append(f"{f.get('figure_id')}:{dx:.1f}")
        except Exception as e:  # noqa: BLE001
            bad5.append(f"{f.get('figure_id')}:{e!r}")
    add("R5", len(figs) > 0 and not bad5, f"dpi={dpi_vals}; required >=300; bad={bad5}")

    # ---------------- R6 physical width ----------------
    bad6 = []
    for f in figs:
        p = _resolve(out, (f.get("files") or {}).get("png"))
        if not p or not os.path.exists(p):
            bad6.append(f.get("figure_id")); continue
        im = Image.open(p)
        d = im.info.get("dpi", (300, 300))
        dx = float(d[0]) if isinstance(d, (tuple, list)) else float(d)
        w_mm_real = im.size[0] / dx * 25.4
        w_mm_decl = float(f.get("width_mm") or 0)
        if abs(w_mm_real - w_mm_decl) > 1.0:
            bad6.append(f"{f.get('figure_id')}:{w_mm_real:.2f}mm vs {w_mm_decl}mm")
    add("R6", len(figs) > 0 and not bad6, f"width deviates by <=1mm; bad={bad6}")

    # ---------------- R7 svg valid + mm ----------------
    bad7 = []
    for f in figs:
        p = _resolve(out, (f.get("files") or {}).get("svg"))
        if not p or not os.path.exists(p):
            bad7.append(f"{f.get('figure_id')}:missing"); continue
        try:
            root = ET.parse(p).getroot()
            w = str(root.attrib.get("width", "")); h = str(root.attrib.get("height", ""))
            if not (w.endswith("mm") and h.endswith("mm")):
                bad7.append(f"{f.get('figure_id')}:{w}/{h}")
        except Exception as e:  # noqa: BLE001
            bad7.append(f"{f.get('figure_id')}:{e!r}")
    add("R7", len(figs) > 0 and not bad7, f"svg XML valid and sized in mm; bad={bad7}")

    # ---------------- R8 stats re-derived from each figure's own snapshot ----------------
    bad8 = []
    stats_map = {}
    for f in figs:
        fid = f.get("figure_id")
        stats = fig_stats(f); spec = fig_spec(f)
        if stats is None:
            bad8.append(f"{fid}: stats file missing"); continue
        stats_map[fid] = stats
        snap = _resolve(out, f.get("data_snapshot"))
        if not snap or not os.path.exists(snap):
            bad8.append(f"{fid}: snapshot missing"); continue
        if stats.get("data_sha256") and stats["data_sha256"] != vk.sha256_file(snap):
            bad8.append(f"{fid}: snapshot sha256 mismatch")
        if not spec:
            bad8.append(f"{fid}: spec file missing"); continue
        try:
            df = vk.load_table(snap)
            st2 = vk.compute_stats(spec, df)
            ct = spec.get("chart_type")
            if ct in ("box", "bar_mean_sd", "line"):
                g1, g2 = stats.get("groups", []), st2.get("groups", [])
                if len(g1) != len(g2):
                    bad8.append(f"{fid}: n_groups {len(g1)}!={len(g2)}")
                else:
                    for a, b in zip(g1, g2):
                        for k in ("n", "mean", "sd", "sem", "median", "q1", "q3", "min", "max", "ci95"):
                            if k == "ci95":
                                ca, cb = a.get("ci95"), b.get("ci95")
                                if not (isinstance(ca, (list, tuple)) and isinstance(cb, (list, tuple)) and len(ca) == 2 and len(cb) == 2
                                        and all(x is not None and y is not None and _close(x, y) for x, y in zip(ca, cb))):
                                    bad8.append(f"{fid}: group {a.get('key')} ci95: {ca} != {cb}")
                                continue
                            if a.get(k) is None or b.get(k) is None:
                                if not (a.get(k) is None and b.get(k) is None):
                                    bad8.append(f"{fid}: group {a.get('key')} {k} missing on one side"); 
                                continue
                            if k == "n":
                                if int(a[k]) != int(b[k]):
                                    bad8.append(f"{fid}: group {a.get('key')} n: {a[k]} != {b[k]}")
                            elif not _close(a[k], b[k]):
                                bad8.append(f"{fid}: group {a.get('key')} {k}: {a.get(k)} != {b.get(k)}")
            elif ct == "scatter":
                for k in ("pearson_r", "slope", "intercept"):
                    if stats.get(k) is None or st2.get(k) is None or abs(float(stats[k]) - float(st2[k])) > 1e-6 * max(1.0, abs(float(st2[k]))):
                        bad8.append(f"{fid}: {k} {stats.get(k)} != {st2.get(k)}")
                if (stats.get("pearson_p") is None) != (st2.get("pearson_p") is None) or (stats.get("pearson_p") is not None and abs(float(stats["pearson_p"]) - float(st2["pearson_p"])) > 1e-9):
                    bad8.append(f"{fid}: pearson_p mismatch")
            elif ct == "hist":
                if stats.get("counts") != st2.get("counts"):
                    bad8.append(f"{fid}: hist counts mismatch")
                if stats.get("edges") != st2.get("edges"):
                    bad8.append(f"{fid}: hist edges mismatch")
                if stats.get("bins") != st2.get("bins"):
                    bad8.append(f"{fid}: hist bins mismatch")
            elif ct == "corr_heatmap":
                c1, c2 = stats.get("corr"), st2.get("corr")
                dif = max(abs(a - b) for r1, r2 in zip(c1, c2) for a, b in zip(r1, r2)) if c1 and c2 else 9
                if dif > 1e-6:
                    bad8.append(f"{fid}: corr matrix max diff {dif}")
                if stats.get("p_values") != st2.get("p_values"):
                    p1, p2 = stats.get("p_values"), st2.get("p_values")
                    pdiff = max(abs(a - b) for r1, r2 in zip(p1, p2) for a, b in zip(r1, r2) if a is not None and b is not None) if p1 and p2 else 0
                    if pdiff > 1e-9:
                        bad8.append(f"{fid}: corr p_values max diff {pdiff}")
            elif ct == "bar_count":
                for k in ("categories", "counts", "hue_categories", "counts_by_hue"):
                    if stats.get(k) != st2.get(k):
                        bad8.append(f"{fid}: {k} mismatch")
                for k in ("percent", "percent_within_x"):
                    p1 = stats.get(k) or []
                    p2 = st2.get(k) or []
                    flat1 = [x for row in p1 for x in (row if isinstance(row, list) else [row])]
                    flat2 = [x for row in p2 for x in (row if isinstance(row, list) else [row])]
                    if len(flat1) != len(flat2) or any(abs(float(a) - float(b)) > 1e-6 for a, b in zip(flat1, flat2)):
                        bad8.append(f"{fid}: {k} mismatch")
                for k in ("contingency_table",):
                    if stats.get(k) != st2.get(k):
                        bad8.append(f"{fid}: {k} mismatch")
                c1, c2 = stats.get("chi_square_independence"), st2.get("chi_square_independence")
                if (c1 is None) != (c2 is None):
                    bad8.append(f"{fid}: chi_square_independence presence mismatch")
                elif c1 is not None:
                    for k in ("statistic", "df", "p_value", "cramers_v", "min_expected", "n"):
                        if not _close(c1.get(k) or 0.0, c2.get(k) or 0.0, 1e-7) if k != "df" else int(c1.get(k)) != int(c2.get(k)):
                            bad8.append(f"{fid}: chi_square_independence.{k} mismatch")
        except Exception as e:  # noqa: BLE001
            bad8.append(f"{fid}: {e!r}")
    add("R8", len(bad8) == 0 and len(figs) > 0, f"stats re-derived from each figure's snapshot; mismatches={bad8}")

    # ---------------- R9 caption numbers traceable to THAT figure's stats ----------------
    bad9, checked = [], 0
    num_re = re.compile(r"(?<![A-Za-z0-9_])(-?\d+(?:\.\d+)?)(?![A-Za-z0-9_])")
    label_re = re.compile(r"(图|Figure|Fig\.?|Panel|表)\s*[A-Za-z]?\d+", re.I)
    for f in figs:
        fid = f.get("figure_id")
        stats = stats_map.get(fid) or fig_stats(f) or {}
        spec = fig_spec(f) or {}
        pool = []
        _nums_deep(stats, pool)
        for a in spec.get("allowed_numbers", []) or []:
            pool.append(float(a))
        cap = f.get("caption", "") or spec.get("caption", "")
        masked = label_re.sub(" ", cap)
        for mt in num_re.finditer(masked):
            tok = mt.group(1)
            val = float(tok); checked += 1
            if not any(_close(val, p) for p in pool):
                bad9.append(f"{fid}: {tok}")
        # optional explicit structured claims: {"group": "setosa", "metric": "mean", "value": 5.006}
        for cl in spec.get("caption_claims", []) or []:
            g = _group_by_key(stats, [cl.get("group")])
            metric = cl.get("metric")
            if g is None or metric not in g:
                bad9.append(f"{fid}: claim group/metric not in stats: {cl}")
                continue
            claimed = cl.get("value")
            actual = g.get(metric)
            tol = max(0.5 * 10 ** (-len(str(claimed).split(".")[1]) if "." in str(claimed) else 0), 1e-9)
            if abs(float(actual) - float(claimed)) > tol:
                bad9.append(f"{fid}: claim {cl.get('group')}.{metric}={claimed} but stats say {actual}")
    add("R9", len(figs) > 0 and checked > 0 and not bad9,
        f"{checked} numeric token(s) checked against each figure's own stats (+allowed_numbers +caption_claims); untraceable={bad9}")

    # ---------------- R10 caption length / error bar definition ----------------
    bad10 = []
    er_re = re.compile(r"(\bSD\b|标准差|standard deviation|\bSEM\b|标准误|standard error|95\s*%\s*CI|95%\s*置信区间|confidence interval)", re.I)
    for f in figs:
        cap = f.get("caption", "") or ""
        if len(cap.strip()) < 20:
            bad10.append(f"{f.get('figure_id')}: caption shorter than 20 chars")
        needs_er = bool(f.get("error_bar_definition")) or f.get("chart_type") in ("bar_mean_sd", "line")
        if needs_er and not er_re.search(cap):
            bad10.append(f"{f.get('figure_id')}: caption does not define error bars")
    add("R10", len(figs) > 0 and not bad10, f"caption length/error-bar definition; problems={bad10}")

    # ---------------- R11 axis labels carry units ----------------
    bad11 = []
    for f in figs:
        fid = f.get("figure_id")
        units = f.get("units") or {}
        xl = f.get("x_label") or ""; yl = f.get("y_label") or ""
        u = units.get("y")
        if u and yl and u not in yl:
            bad11.append(f"{fid}: unit {u!r} missing from y_label {yl!r}")
        if u and not yl:
            bad11.append(f"{fid}: y_label missing")
        ux = units.get("x")
        if ux and xl and ux not in xl:
            bad11.append(f"{fid}: unit {ux!r} missing from x_label {xl!r}")
        if f.get("chart_type") != "hist" and not xl:
            bad11.append(f"{fid}: x_label empty")
    add("R11", len(figs) > 0 and not bad11, f"axis labels carry units; problems={bad11}")

    # ---------------- R12 palette accessibility ----------------
    bad12 = []
    for f in figs:
        used = f.get("palette_used") or []
        au = vk.palette_audit(used) if used else None
        sec = bool(f.get("secondary_encoding"))
        ok = vk.palette_pass(au, sec) if au else False
        if not ok:
            bad12.append(f"{f.get('figure_id')}: deutan={au.get('min_deltaE_deutan') if au else None} "
                         f"protan={au.get('min_deltaE_protan') if au else None} "
                         f"gray={au.get('min_greyscale_L_gap') if au else None} secondary={sec}")
    add("R12", len(figs) > 0 and not bad12, f"color-blind + greyscale audit (or secondary encoding); problems={bad12}")

    # ---------------- R13 per-figure code + snapshot + hash ----------------
    bad13 = []
    for f in figs:
        fid = f.get("figure_id")
        cp = _resolve(out, f.get("code_path"))
        if not cp or not os.path.exists(cp):
            bad13.append(f"{fid}: code missing")
        sp = _resolve(out, f.get("data_snapshot"))
        if not sp or not os.path.exists(sp):
            bad13.append(f"{fid}: snapshot missing")
        elif f.get("data_sha256") and vk.sha256_file(sp) != f.get("data_sha256"):
            bad13.append(f"{fid}: snapshot sha mismatch")
        # cleaned dataset + its regenerating code must exist and match the snapshot filter
        clp = _resolve(out, f.get("cleaned_csv"))
        ccp = _resolve(out, f.get("clean_code_path"))
        if not clp or not os.path.exists(clp):
            bad13.append(f"{fid}: cleaned csv missing")
        if not ccp or not os.path.exists(ccp):
            bad13.append(f"{fid}: clean code missing")
        if clp and os.path.exists(clp) and sp and os.path.exists(sp):
            try:
                spec = fig_spec(f) or {}
                expect = vk.cleaned_dataframe(spec, vk.load_table(sp))[0]
                got = vk.load_table(clp)
                if int(len(got)) != int(len(expect)):
                    bad13.append(f"{fid}: cleaned csv rows {len(got)} != expected {len(expect)}")
                elif list(got.columns) != list(expect.columns):
                    bad13.append(f"{fid}: cleaned csv columns differ from snapshot columns")
            except Exception as e:  # noqa: BLE001
                bad13.append(f"{fid}: cleaned csv unreadable: {e!r}")
    add("R13", len(figs) > 0 and not bad13, f"plot code + snapshot + cleaned dataset present/hash/row-consistent; problems={bad13}")

    # ---------------- R14 per-figure code really reproduces the figure ----------------
    bad14 = []
    for f in figs:
        fid = f.get("figure_id")
        try:
            cp0 = _resolve(out, f.get("code_path") or "")
            cd = os.path.dirname(cp0 or "")
            if not cd or not os.path.isdir(cd):
                bad14.append(f"{fid}: code dir missing"); continue
            tmp = tempfile.mkdtemp(prefix="viz_repro_")
            dst = os.path.join(tmp, "code")
            shutil.copytree(cd, dst)
            script = os.path.basename(cp0)
            r = subprocess.run([sys.executable, script], cwd=dst, capture_output=True, text=True, timeout=120)
            if r.returncode != 0:
                bad14.append(f"{fid}: exit {r.returncode}: {(r.stderr or '')[-300:]}")
            else:
                rep = os.path.join(dst, f"reproduced_{fid}.png")
                if not os.path.exists(rep) or os.path.getsize(rep) < 1000:
                    bad14.append(f"{fid}: reproduced png missing/too small")
                else:
                    a = np.asarray(Image.open(_resolve(out, (f.get("files") or {}).get("png"))).convert("RGB"), dtype=np.int16)
                    b = np.asarray(Image.open(rep).convert("RGB"), dtype=np.int16)
                    if a.shape != b.shape:
                        bad14.append(f"{fid}: reproduced shape {b.shape} != main {a.shape}")
                    else:
                        mad = float(np.abs(a - b).mean())
                        if mad > 0.05:
                            bad14.append(f"{fid}: reproduced image differs (mean abs pixel diff {mad:.3f}/255)")
            shutil.rmtree(tmp, ignore_errors=True)
        except Exception as e:  # noqa: BLE001
            bad14.append(f"{fid}: {e!r}")
    add("R14", len(figs) > 0 and not bad14, f"generated plot code re-runs and reproduces each main PNG (pixel-compared); problems={bad14}")

    # ---------------- R15 manifest plotted_values vs that figure's stats ----------------
    bad15 = []

    def _cmp_num(a, b, tol=1e-9):
        if a is None and b is None:
            return True
        if a is None or b is None:
            return False
        return abs(float(a) - float(b)) <= tol * max(1.0, abs(float(b)))

    def _cmp_list(a, b, tol=1e-9):
        if a is None and b is None:
            return True
        if not isinstance(a, list) or not isinstance(b, list) or len(a) != len(b):
            return False
        return all(_cmp_num(x, y, tol) for x, y in zip(a, b))

    for f in figs:
        fid = f.get("figure_id")
        stats = stats_map.get(fid) or {}
        ct = f.get("chart_type")
        pv = f.get("plotted_values")
        if ct in ("box", "bar_mean_sd", "line"):
            gs = stats.get("groups", [])
            if not isinstance(pv, list) or len(pv) != len(gs):
                bad15.append(f"{fid}: group count mismatch")
            else:
                for a, b in zip(pv, gs):
                    if a.get("key") != b.get("key") or not _cmp_num(a.get("n"), b.get("n"), 0):
                        bad15.append(f"{fid}: plotted_values key/n differ for {a.get('key')}")
                    for k in ("mean", "sd", "sem", "median", "q1", "q3", "min", "max"):
                        if not _cmp_num(a.get(k), b.get(k)):
                            bad15.append(f"{fid}: plotted_values {k} differ for {a.get('key')}")
                    if not _cmp_list(a.get("ci95"), b.get("ci95")):
                        bad15.append(f"{fid}: plotted_values ci95 differ for {a.get('key')}")
        elif ct == "scatter":
            if not isinstance(pv, dict):
                bad15.append(f"{fid}: plotted_values not an object")
            else:
                if pv.get("n_total") != stats.get("n_total"):
                    bad15.append(f"{fid}: scatter n mismatch")
                for k in ("pearson_r", "pearson_p", "slope", "intercept"):
                    if not _cmp_num(pv.get(k), stats.get(k)):
                        bad15.append(f"{fid}: scatter {k} mismatch")
        elif ct == "hist":
            if not isinstance(pv, dict) or pv.get("counts") != stats.get("counts") or pv.get("n") != stats.get("n_total"):
                bad15.append(f"{fid}: hist plotted_values mismatch")
            if not isinstance(pv, dict) or not _cmp_list(pv.get("edges"), stats.get("edges")) or pv.get("bins") != stats.get("bins"):
                bad15.append(f"{fid}: hist edges/bins mismatch")
        elif ct == "corr_heatmap":
            if not isinstance(pv, dict) or pv.get("n") != stats.get("n_total") or pv.get("corr") != stats.get("corr"):
                bad15.append(f"{fid}: corr plotted_values mismatch")
            if not isinstance(pv, dict) or pv.get("p_values") != stats.get("p_values"):
                bad15.append(f"{fid}: corr p_values mismatch")
        elif ct == "bar_count":
            if not isinstance(pv, dict) or pv.get("categories") != stats.get("categories") or pv.get("counts") != stats.get("counts"):
                bad15.append(f"{fid}: bar_count categories/counts mismatch")
            elif not _cmp_list(pv.get("percent"), stats.get("percent")):
                bad15.append(f"{fid}: bar_count percent mismatch")
            elif pv.get("n") != stats.get("n_total"):
                bad15.append(f"{fid}: bar_count n mismatch")
            elif stats.get("hue_categories"):
                if pv.get("hue_categories") != stats.get("hue_categories") or pv.get("counts_by_hue") != stats.get("counts_by_hue"):
                    bad15.append(f"{fid}: bar_count hue categories/counts mismatch")
                elif not _cmp_list([v for row in (pv.get("percent_within_x") or []) for v in (row if isinstance(row, list) else [row])],
                                   [v for row in (stats.get("percent_within_x") or []) for v in (row if isinstance(row, list) else [row])]):
                    bad15.append(f"{fid}: bar_count percent_within_x mismatch")
                else:
                    c = stats.get("chi_square_independence") or {}
                    pc = pv.get("chi_square_independence") or {}
                    if any(not _cmp_num(pc.get(k), c.get(k), 1e-7) for k in ("statistic", "p_value", "cramers_v")) or pc.get("df") != c.get("df"):
                        bad15.append(f"{fid}: bar_count chi_square_independence mismatch")
        else:
            bad15.append(f"{fid}: unknown chart_type {ct!r}")
    add("R15", len(figs) > 0 and not bad15, f"manifest plotted_values match each figure's stats.json (all summary fields); problems={bad15}")

    # ---------------- R16 no credential leakage ----------------
    bad16 = []
    sec_re = re.compile(r"(asp_[0-9a-f]{16,}|sk-[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{12,})")
    for root, _d, files in os.walk(out):
        for fn in files:
            if fn.lower().endswith((".txt", ".json", ".md", ".py", ".yaml", ".yml", ".svg")):
                try:
                    t = open(os.path.join(root, fn), "r", errors="ignore").read()
                    if sec_re.search(t):
                        bad16.append(fn)
                except Exception:
                    pass
    add("R16", not bad16, f"no credential-like tokens in outputs; hits={bad16}")

    n_fail = sum(1 for r in rules if not r["pass"])
    report = {"generated_at": vk.now_iso(), "n_rules": len(rules), "n_fail": n_fail, "rules": rules,
              "overall": "PASS" if n_fail == 0 else "FAIL"}
    vk.write_json(os.path.join(out, "verify_report.json"), report)
    if os.path.exists(rp):
        try:
            res = vk.read_json(rp)
            res["verification"] = report
            res["verification_summary"] = {
                "rules_passed": len(rules) - n_fail, "rules_total": len(rules),
                "all_passed": n_fail == 0, "report": "verify_report.json",
            }
            vk.write_json(rp, res)
        except Exception:
            pass
    if not args.quiet:
        for r in rules:
            if not r["pass"]:
                print(f"[FAIL] {r['id']}: {r['message']}")
        print(f"== {report['overall']} ({len(rules) - n_fail}/{len(rules)} rules) -> {os.path.join(out, 'verify_report.json')}")
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())