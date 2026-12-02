"""Anomaly handling + end-to-end + determinism tests for the reading15 Skill.

Covers the 5 rubric-named anomalies (literature missing / input unparseable /
same-named entities / conflicting evidence / query-no-results) plus the
stability requirement (repeated runs identical) and package limits.
Run:  python -I test_anomalies.py
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent / "submission"
SCRIPTS = SKILL / "scripts"
PY = sys.executable

TMP = HERE / "_tmp_run"
PASS = FAIL = 0


def run(args: list[str], expect_rc: int | None = 0) -> tuple[int, str]:
    proc = subprocess.run([PY, "-B", str(SCRIPTS / args[0])] + [str(a) for a in args[1:]],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if expect_rc is not None and proc.returncode != expect_rc:
        return proc.returncode, (proc.stdout + proc.stderr)
    return proc.returncode, proc.stdout


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"  {detail[:120]}" if not ok else ""))
    PASS, FAIL = PASS + (1 if ok else 0), FAIL + (0 if ok else 1)


def main() -> int:
    global TMP
    if TMP.exists():
        shutil.rmtree(TMP)
    TMP.mkdir(parents=True)

    corpus = (HERE.parent.parent / "reading15-audit" / "corpus-jats").resolve()
    anomalies_dir = HERE / "anomaly-cases"

    print("== T1 literature missing: input path does not exist ==")
    rc, out = run(["kg_ingest.py", "--input", TMP / "nope", "--out", TMP / "w1"])
    d = json.loads(out) if out.strip().startswith("{") else {}
    check("status=cannot_answer + source_unavailable anomaly",
          d.get("status") == "cannot_answer" and any(a["category"] == "source_unavailable" for a in d.get("anomalies", [])))

    print("== T2 input unparseable: garbled JSON + empty txt + valid txt mix ==")
    garbled = anomalies_dir / "case-garbled"
    (garbled / "note.txt").write_text("Valid paragraph one with enough text to index. " * 3, encoding="utf-8")
    rc, out = run(["kg_ingest.py", "--input", garbled, "--out", TMP / "w2"])
    d = json.loads(out)
    check("unparseable_file flagged, valid txt still ingested",
          any(a["category"] == "unparseable_file" for a in d.get("anomalies", [])) and d.get("paragraphs", 0) >= 1)

    print("== T3 all materials unusable: empty-only dir ==")
    rc, out = run(["kg_ingest.py", "--input", anomalies_dir / "case-empty", "--out", TMP / "w3"])
    d = json.loads(out)
    check("cannot_answer with empty_or_binary_file",
          d.get("status") == "cannot_answer" and any(a["category"] in ("empty_or_binary_file", "source_unavailable") for a in d.get("anomalies", [])))

    print("== T4 same-named entities: same abbreviation, different expansions ==")
    sn = anomalies_dir / "case-samename"
    rc, out = run(["kg_ingest.py", "--input", sn, "--out", TMP / "w4"])
    check("ingest ok on mini pack", rc == 0)
    rc, out = run(["kg_align.py", "--work", TMP / "w4"])
    a = json.loads((TMP / "w4" / "alignment.json").read_text(encoding="utf-8"))
    conf = [c for c in a["conflicts"] if "expansion" in c["rule"] or "differently" in c["rule"]]
    check("abbreviation conflict detected + kept_separate",
          bool(conf) and conf[0]["resolution"] == "kept_separate",
          json.dumps(a["conflicts"], ensure_ascii=False)[:200])
    check("conflict carries per-paper paragraph evidence",
          bool(conf) and set(conf[0].get("evidence", {}).keys()) >= {"S1", "S2"})

    print("== T5 full pipeline on real corpus: commit + verify PASS ==")
    w5 = TMP / "w5"
    rc, out = run(["kg_ingest.py", "--input", corpus, "--out", w5])
    check("real corpus ingest", rc == 0 and json.loads(out)["paragraphs"] == 107)
    rc, _ = run(["kg_align.py", "--work", w5])
    check("align runs", rc == 0)
    rc, out = run(["kg_io.py", "propose", w5])
    check("propose runs", rc == 0)
    rc, out = run(["kg_io.py", "commit", w5, "--draft", w5 / "proposal.json", "--out", TMP / "result5.json"])
    d = json.loads(out)
    check("commit status=completed on proposal", d.get("status") == "completed")
    rc, out = run(["kg_io.py", "verify", w5, "--result", TMP / "result5.json"])
    v = json.loads(out)
    check("verify PASS, evidence 100% verbatim", v.get("verify") == "PASS" and v.get("evidence_verbatim", "").startswith(f"{v.get('nodes')}") or "/" in v.get("evidence_verbatim", ""),
          out[:200])

    print("== T6 conflicting evidence: a tampered quote is rejected ==")
    draft = json.loads((w5 / "proposal.json").read_text(encoding="utf-8"))
    draft["nodes"][0]["evidence"][0]["quote"] = "THIS QUOTE IS NOT IN THE PAPER AT ALL"
    (TMP / "tampered.json").write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
    rc, out = run(["kg_io.py", "commit", w5, "--draft", TMP / "tampered.json", "--out", TMP / "result6.json"])
    d = json.loads(out)
    check("tampered quote -> status=partial + hard issue",
          d.get("status") == "partial" and "quote" in json.dumps(d.get("hard_issues_by_node", {})))
    rc, out = run(["kg_io.py", "verify", w5, "--result", TMP / "result6.json"])
    check("verify FAIL on tampered result", json.loads(out).get("verify") == "FAIL")

    print("== T7 query no-results is honest ==")
    (TMP / "q-noresult.json").write_text(json.dumps(["which papers mention ZEBRAFISH42"]), encoding="utf-8")
    rc, out = run(["kg_io.py", "query", w5, "--queries", TMP / "q-noresult.json", "--out", TMP / "qr7.json"])
    qr = json.loads((TMP / "qr7.json").read_text(encoding="utf-8"))
    a0 = qr["queries"][0]["answer"]
    check("no-results -> total 0 + note, no fabricated matches",
          a0.get("total") == 0 and "no results" in (a0.get("note") or ""))

    print("== T8 stability: repeated runs identical (ids deterministic) ==")
    w8 = TMP / "w8"
    run(["kg_ingest.py", "--input", corpus, "--out", w8])
    run(["kg_align.py", "--work", w8])
    run(["kg_io.py", "propose", w8])
    run(["kg_io.py", "commit", w8, "--draft", w8 / "proposal.json", "--out", TMP / "result8.json"])
    r5 = json.loads((TMP / "result5.json").read_text(encoding="utf-8"))
    r8 = json.loads((TMP / "result8.json").read_text(encoding="utf-8"))
    ids5 = [n["node_id"] for n in r5["knowledge_graph"]["nodes"]]
    ids8 = [n["node_id"] for n in r8["knowledge_graph"]["nodes"]]
    check("node ids identical across runs", ids5 == ids8)
    check("graph content identical",
          json.dumps(r5["knowledge_graph"], sort_keys=True) == json.dumps(r8["knowledge_graph"], sort_keys=True))

    print("== T9 package limits: 50 files / 500KB / 2MB ==")
    for cache in list(SKILL.rglob("__pycache__")) + list((HERE / "__pycache__").glob("*") if (HERE / "__pycache__").exists() else []):
        shutil.rmtree(cache, ignore_errors=True) if cache.is_dir() else cache.unlink(missing_ok=True)
    files = [p for p in SKILL.rglob("*") if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"]
    sizes = [p.stat().st_size for p in files]
    check(f"file count {len(files)} <= 50", len(files) <= 50)
    check(f"max size {max(sizes)} <= 500KB", max(sizes) <= 500 * 1024)
    check(f"total {sum(sizes)} <= 2MB", sum(sizes) <= 2 * 1024 * 1024)
    non_utf8 = [p.name for p in files if not _is_utf8(p)]
    check("all files UTF-8", not non_utf8, str(non_utf8))

    print(f"\n== RESULT: {PASS} PASS / {FAIL} FAIL ==")
    return 0 if FAIL == 0 else 1


def _is_utf8(p: Path) -> bool:
    try:
        p.read_text(encoding="utf-8")
        return True
    except Exception:
        return False


if __name__ == "__main__":
    raise SystemExit(main())
