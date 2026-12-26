#!/usr/bin/env python3
"""Reproducible fault-injection self-test for sci-viz-kit (pure synthetic data, no external fixtures).

What it does
  1. Writes a tiny synthetic dataset + spec into a temp workspace and runs the full pipeline:
     vizkit.py render -> vizkit.py assemble -> verify_output.py  (must PASS all 16 rules).
  2. For each sabotage scenario, copies the clean output, applies ONE targeted mutation, re-runs
     verify_output.py and asserts that verification FAILS and names the expected rule.
  3. Prints a table and exits 0 only if the baseline passes and every sabotage is caught.

Usage:  python3 fault_injection_test.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
VIZKIT = os.path.join(HERE, "vizkit.py")
VERIFY = os.path.join(HERE, "verify_output.py")


def run(cmd):
    return subprocess.run([sys.executable] + cmd, capture_output=True, text=True, timeout=180)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read_json(p):
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def write_json(p, obj):
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def make_dataset(path):
    rows = ["group,value"]
    # deterministic synthetic values (no real-world dataset)
    base = {"A": 10.0, "B": 13.0, "C": 16.0}
    for gi, g in enumerate("ABC"):
        for i in range(12):
            v = base[g] + ((i * 7 + gi * 3) % 5 - 2) * 0.6 + i * 0.05
            rows.append(f"{g},{v:.3f}")
    write(path, "\n".join(rows) + "\n")


def verify(out):
    r = run([VERIFY, "--case", CASE, "--out", out, "--quiet"])
    rep_path = os.path.join(out, "verify_report.json")
    rep = read_json(rep_path) if os.path.exists(rep_path) else {"rules": []}
    failed = [x["id"] for x in rep.get("rules", []) if not x.get("pass")]
    return r.returncode, failed, rep


def copy_out(src, dst):
    if os.path.exists(dst):
        shutil.rmtree(dst)
    shutil.copytree(src, dst)


def main():
    global CASE
    tmp = tempfile.mkdtemp(prefix="viz_fault_")
    data = os.path.join(tmp, "syn.csv")
    make_dataset(data)
    CASE = os.path.join(tmp, "case.json")
    write_json(CASE, {"case_id": "fault-injection-synthetic", "output_contract": {"fields": [
        {"name": k} for k in ("case_id", "status", "figures", "captions", "plotting_code", "stats",
                              "verification", "anomalies", "uncertainty", "sources", "change_log")]}})
    spec = {
        "figure_id": "fig1", "chart_type": "box", "data": {"path": data}, "x": "group", "y": "value",
        "x_label": "Group", "y_label": "Value (a.u.)", "units": {"y": "a.u."},
        "title": "Synthetic groups", "width_mm": 90,
        "caption": "图 1. 三组合成数据的数值分布（n = 36）。箱体为四分位距，箱内横线为中位数，须线延伸至 1.5×IQR 内最远数据点，误差线含义为四分位距。",
        "allowed_numbers": [1.5],
    }
    spec_path = os.path.join(tmp, "spec.json")
    write_json(spec_path, spec)
    base = os.path.join(tmp, "out_base")
    for cmd in ([VIZKIT, "render", "--spec", spec_path, "--out", base],
                [VIZKIT, "assemble", "--case", CASE, "--out", base]):
        r = run(cmd)
        if r.returncode != 0:
            print("BASELINE STEP FAILED:", " ".join(cmd)); print(r.stdout[-800:]); print(r.stderr[-800:])
            return 1
    rc, failed, rep = verify(base)
    if rc != 0 or failed:
        print("BASELINE VERIFY FAILED:", failed)
        return 1
    n_rules = len(rep.get("rules", []))
    print(f"[baseline] PASS {n_rules}/{n_rules} rules on synthetic data -> {base}")

    scenarios = []

    def scenario(name, expect_rule, mutate):
        scenarios.append((name, expect_rule, mutate))

    def m_caption(work):
        rp = os.path.join(work, "result.json"); r = read_json(rp)
        r["figures"][0]["caption"] += " 该组数值额外高出 999.9。"
        write_json(rp, r)
    scenario("caption_numeric_untraceable", "R9", m_caption)

    def m_mean(work):
        p = os.path.join(work, "stats_fig1.json"); s = read_json(p)
        s["groups"][0]["mean"] += 0.5
        write_json(p, s)
    scenario("stats_mean_tampered", "R8", m_mean)

    def m_sem(work):
        p = os.path.join(work, "stats_fig1.json"); s = read_json(p)
        s["groups"][0]["sem"] += 0.25
        write_json(p, s)
    scenario("stats_sem_tampered", "R8", m_sem)

    def m_q1(work):
        p = os.path.join(work, "stats_fig1.json"); s = read_json(p)
        s["groups"][0]["q1"] += 0.3
        write_json(p, s)
    scenario("stats_q1_tampered", "R8", m_q1)

    def m_pv_mean(work):
        rp = os.path.join(work, "result.json"); r = read_json(rp)
        r["figures"][0]["plotted_values"][0]["mean"] += 0.7
        write_json(rp, r)
    scenario("plotted_values_mean_tampered", "R15", m_pv_mean)

    def m_pv_ci(work):
        rp = os.path.join(work, "result.json"); r = read_json(rp)
        ci = r["figures"][0]["plotted_values"][0].get("ci95")
        if ci is None:
            r["figures"][0]["plotted_values"][0]["ci95"] = [0.0, 0.0]
        else:
            r["figures"][0]["plotted_values"][0]["ci95"] = [ci[0] - 0.2, ci[1]]
        write_json(rp, r)
    scenario("plotted_values_ci95_tampered", "R15", m_pv_ci)

    def m_palette(work):
        rp = os.path.join(work, "result.json"); r = read_json(rp)
        r["figures"][0]["palette_used"] = ["#D55E00", "#009E73"]
        r["figures"][0]["secondary_encoding"] = False
        write_json(rp, r)
    scenario("palette_low_greyscale_gap_no_secondary", "R12", m_palette)

    def m_missing_field(work):
        rp = os.path.join(work, "result.json"); r = read_json(rp)
        r.pop("anomalies", None)
        write_json(rp, r)
    scenario("contract_field_missing", "R2", m_missing_field)

    def m_gap(work):
        rp = os.path.join(work, "result.json"); r = read_json(rp)
        r["anomalies"] = {"status": "not_generated"}
        write_json(rp, r)
    scenario("contract_field_not_generated", "R2", m_gap)

    def m_caption_no_er(work):
        rp = os.path.join(work, "result.json"); r = read_json(rp)
        r["figures"][0]["caption"] = "图 1. 三组合成数据的数值分布箱线图，展示各组的位置与离散情况。"
        r["figures"][0]["error_bar_definition"] = "whiskers denote 1.5 IQR"
        write_json(rp, r)
    scenario("error_bar_definition_missing_from_caption", "R10", m_caption_no_er)

    def m_code_broken(work):
        rp = os.path.join(work, "result.json"); r = read_json(rp)
        cp = r["figures"][0]["code_path"]
        cp = os.path.join(work, "code", os.path.basename(cp))
        with open(cp, "a", encoding="utf-8") as f:
            f.write("\nthis is not valid python !!!\n")
    scenario("plot_code_syntax_error", "R14", m_code_broken)

    def m_del_png(work):
        p = os.path.join(work, "figures", "fig1.png")
        if os.path.exists(p):
            os.remove(p)
    scenario("main_png_deleted", "R4", m_del_png)

    def m_del_pdf(work):
        p = os.path.join(work, "figures", "fig1.pdf")
        if os.path.exists(p):
            os.remove(p)
    scenario("main_pdf_deleted", "R4", m_del_pdf)

    def m_snapshot(work):
        p = os.path.join(work, "code", "data_fig1.csv")
        with open(p, "a", encoding="utf-8") as f:
            f.write("A,999.0\n")
    scenario("snapshot_row_appended", "R8", m_snapshot)

    def m_cleaned_rows(work):
        p = os.path.join(work, "cleaned", "cleaned_fig1.csv")
        lines = open(p, encoding="utf-8").read().splitlines()
        write(p, "\n".join(lines[:2]) + "\n")
    scenario("cleaned_csv_truncated", "R13", m_cleaned_rows)

    def m_del_clean_code(work):
        p = os.path.join(work, "code", "clean_fig1.py")
        if os.path.exists(p):
            os.remove(p)
    scenario("clean_code_deleted", "R13", m_del_clean_code)

    def m_honesty(work):
        rp = os.path.join(work, "result.json"); r = read_json(rp)
        r.pop("uncertainty", None)
        write_json(rp, r)
    scenario("honesty_field_missing", "R3", m_honesty)

    caught = 0
    print(f"\n{'scenario':48s} {'expect':5s} {'failed_rules':28s} result")
    print("-" * 100)
    for i, (name, expect_rule, mutate) in enumerate(scenarios):
        work = os.path.join(tmp, f"out_sab_{i:02d}")
        copy_out(base, work)
        mutate(work)
        rc, failed, _rep = verify(work)
        ok = (rc != 0) and (expect_rule in failed)
        caught += int(ok)
        print(f"{name:48s} {expect_rule:5s} {','.join(failed)[:28]:28s} {'CAUGHT' if ok else 'MISSED!'}")
    print("-" * 100)
    print(f"[fault-injection] caught {caught}/{len(scenarios)} sabotages")
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if caught == len(scenarios) else 1


if __name__ == "__main__":
    sys.exit(main())