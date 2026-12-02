"""Aggregate A/B metrics + render comparison chart for reading15.

Usage: python ab_metrics.py <ab-root> <gold> <corpus-dir> <out-metrics.json> <out-png>
  ab-root contains baseline/runN/result.json and skill/runN/result.json
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

SCORER = Path(__file__).resolve().parent.parent / ".." / "reading15-audit" / "score_graph.py"


def parse_score(stdout: str) -> dict:
    lines = stdout.strip().splitlines()
    js = "\n".join(lines[:-1])
    d = json.loads(js)
    def frac(s):
        n, m = s.split("/")
        return int(n) / int(m) if int(m) else 0.0
    return {
        "entity_recall": frac(d["entity_recall"]),
        "entity_recall_str": d["entity_recall"],
        "class_acc": frac(d["entity_class_accuracy"]),
        "merge_correct": frac(d["cross_paper_merge_correct"]),
        "forbidden_absent": frac(d["forbidden_edges_absent"]),
        "queries_ok": frac(d["queries_correct_with_evidence"]),
        "n_nodes": d["total_graph_nodes"], "n_edges": d["total_graph_edges"],
    }


def main() -> int:
    ab_root, gold, corpus, out_json, out_png = (Path(x) for x in sys.argv[1:6])
    rows = []
    for cond in ("baseline", "skill"):
        for run_dir in sorted((ab_root / cond).glob("run*")):
            res = run_dir / "result.json"
            if not res.exists():
                continue
            proc = subprocess.run([sys.executable, "-I", str(SCORER), str(res), str(gold), str(corpus)],
                                  capture_output=True, text=True, encoding="utf-8", errors="replace")
            if proc.returncode != 0 and not proc.stdout.strip().startswith("{"):
                print(f"skip {run_dir}: scorer error {proc.stderr[:120]}")
                continue
            try:
                s = parse_score(proc.stdout)
            except Exception as exc:
                print(f"skip {run_dir}: parse error {exc}")
                continue
            rows.append({"condition": cond, "run": run_dir.name, **s})
    (out_json).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")

    # aggregate
    agg = {}
    for cond in ("baseline", "skill"):
        rs = [r for r in rows if r["condition"] == cond]
        if not rs:
            continue
        agg[cond] = {
            k: (sum(r[k] for r in rs) / len(rs))
            for k in ("entity_recall", "class_acc", "merge_correct", "forbidden_absent", "queries_ok")
        }
        agg[cond]["n_nodes"] = sum(r["n_nodes"] for r in rs) / len(rs)
        agg[cond]["runs"] = len(rs)

    # chart: 5 gold axes, grouped bars
    axes = ["entity_recall", "class_acc", "merge_correct", "forbidden_absent", "queries_ok"]
    labels = ["实体召回\n(gold)", "类别正确", "跨篇合并正确", "禁边不合成", "查询带证据"]
    fig, ax = plt.subplots(figsize=(9, 5))
    w = 0.35
    xs = range(len(axes))
    for i, cond in enumerate(("baseline", "skill")):
        if cond not in agg:
            continue
        vals = [agg[cond][a] for a in axes]
        ax.bar([x + (i - 0.5) * w for x in xs], vals, w, label=cond, color="#888" if cond == "baseline" else "#2563eb")
        for x, v in zip(xs, vals):
            ax.text(x + (i - 0.5) * w, v + 0.02, f"{v:.2f}", ha="center", fontsize=9)
    ax.set_xticks(list(xs), labels)
    ax.set_ylim(0, 1.15)
    ax.set_ylabel("gold 项正确率（各条件均值）")
    ax.set_title("reading15 A/B：基础 Agent vs lit-kg-align Skill（同一输入，独立目录）")
    ax.legend()
    fig.tight_layout()
    fig.savefig(out_png, dpi=150)
    print(json.dumps({"rows": len(rows), "agg": agg, "chart": str(out_png)}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
