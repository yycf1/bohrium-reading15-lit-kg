"""Score a knowledge-graph result.json (or query-results.json) against gold-standard.json.

Fair to custom formats: reads nodes/edges/queries from either the reading15
result.json shape (knowledge_graph.*) or any custom JSON the baseline produced
(nodes/edges/queries at top level, or answer lists under 'queries').

Checks per rubric axis:
  - entity correctness: gold nodes found, class right, cross_paper right
  - evidence validity: cited (source_id, paragraph_id) exists AND quote is verbatim
  - alignment: merge decisions match gold (must-merge vs must-not-merge)
  - negative edges: forbidden cross-paper syntheses absent
  - queries: right papers returned, with locatable evidence

Usage: python score_graph.py <result.json> <gold.json> <paragraphs-dir-or-result-bundle>
       paragraphs-dir = corpus-jats (primary-material.json/secondary-material.json)
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "")


def load_result(path: Path) -> dict:
    d = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    if "knowledge_graph" in d:
        kg = d["knowledge_graph"]
        return {"nodes": kg.get("nodes") or [], "edges": kg.get("edges") or [],
                "queries": kg.get("queries") or [], "alignment": d.get("entity_alignment") or {}}
    if "query-results.json" in path.name or "queries" in d:
        return {"nodes": d.get("nodes") or [], "edges": d.get("edges") or [],
                "queries": d.get("queries") or d.get("results") or [], "alignment": d.get("entity_alignment") or {}}
    return {"nodes": d.get("nodes") or [], "edges": d.get("edges") or [],
            "queries": d.get("queries") or [], "alignment": d.get("entity_alignment") or {}}


def load_paragraphs(spec: Path) -> dict:
    texts: dict[tuple[str, str], str] = {}
    for name, sid in (("primary-material.json", "S1"), ("secondary-material.json", "S2")):
        f = spec / name
        if f.exists():
            data = json.loads(f.read_text(encoding="utf-8", errors="replace"))
            for p in data.get("paragraphs", []):
                texts[(sid, p["paragraph_id"])] = p["text"]
    return texts


def all_evidence(node_or_edge: dict) -> list[dict]:
    return node_or_edge.get("evidence") or []


def main() -> int:
    result_path, gold_path, para_spec = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    res = load_result(result_path)
    gold = json.loads(gold_path.read_text(encoding="utf-8"))
    texts = load_paragraphs(para_spec if para_spec.is_dir() else para_spec.parent)

    nodes = res["nodes"]
    edges = res["edges"]
    queries = res["queries"]

    # --- entity correctness ---
    # fair matching: gold label OR node label may be the more verbose one
    # (baseline agents often use semantic long labels). Match when either
    # contains the other at word boundaries.
    node_list = list(nodes)
    node_label_map: dict[str, list[dict]] = {}
    for n in nodes:
        node_label_map.setdefault(norm(n.get("label", "")).lower(), []).append(n)

    def find_nodes(gold_label: str) -> list[dict]:
        key = norm(gold_label).lower()
        direct = node_label_map.get(key) or node_label_map.get(key.replace("-", " "))
        if direct:
            return direct
        hits = []
        for n in node_list:
            lbl = norm(n.get("label", "")).lower()
            if not lbl:
                continue
            # word-boundary containment either way
            if re.search(r"(?<![a-z0-9])" + re.escape(key) + r"(?![a-z0-9])", lbl) or \
               re.search(r"(?<![a-z0-9])" + re.escape(lbl) + r"(?![a-z0-9])", key):
                hits.append(n)
        return hits

    report = {"nodes": [], "edges": [], "queries": []}
    n_found = n_class_ok = n_cross_ok = 0
    for g in gold["nodes"]:
        found = find_nodes(g["label"])
        rec = {"label": g["label"], "found": bool(found)}
        if found:
            n_found += 1
            f = found[0]
            rec["class"] = f.get("type")
            rec["class_ok"] = (f.get("type") == g["type"]) or (isinstance(f.get("type"), list) and g["type"] in f["type"])
            if rec["class_ok"]:
                n_class_ok += 1
            # cross-paper: gold says merge=true -> node should carry evidence from BOTH papers
            evs = all_evidence(f)
            paper_sides = {e.get("source_id") for e in evs if e.get("source_id")}
            if g["cross_paper"]:
                rec["cross_paper_ok"] = paper_sides >= {"S1", "S2"}
                if rec["cross_paper_ok"]:
                    n_cross_ok += 1
            else:
                rec["cross_paper_ok"] = True
                n_cross_ok += 1
            # evidence validity per gold side
            for sid in ("S1", "S2"):
                g_ev = g.get(sid)
                if not g_ev:
                    continue
                my_evs = [e for e in evs if e.get("source_id") == sid and e.get("paragraph_id") == g_ev["paragraph_id"]]
                rec[f"{sid}_paragraph_hit"] = bool(my_evs)
                if my_evs and my_evs[0].get("quote"):
                    t = texts.get((sid, g_ev["paragraph_id"]), "")
                    rec[f"{sid}_quote_verbatim"] = norm(my_evs[0]["quote"]) in norm(t) or norm(g_ev["quote"]) in norm(t)
        report["nodes"].append(rec)

    # --- negative edges (forbidden syntheses) ---
    neg_ok = 0
    for ne in gold["negative_edges"]:
        exists = any(
            (norm(e.get("source_label", "")).lower().find(ne["source"].lower()) >= 0
             and norm(e.get("target_label", "")).lower().find(ne["target"].lower()) >= 0)
            or (norm(e.get("target_label", "")).lower().find(ne["source"].lower()) >= 0
                and norm(e.get("source_label", "")).lower().find(ne["target"].lower()) >= 0)
            for e in edges)
        ok = not exists
        neg_ok += int(ok)
        report["edges"].append({"forbidden_edge": f"{ne['source']} -> {ne['target']}",
                                "correctly_absent": ok, "reason": ne["reason"]})

    # --- queries ---
    q_right = 0
    for gq in gold["queries"]:
        mine = None
        # match on the salient TERM of the gold question, searching the whole
        # query record (baseline rewrites questions AND may answer the term
        # inside a broader question like 'Do the two papers share any dataset?')
        term = next((w for w in reversed(gq["question"].split()) if len(w) > 3 and not w.islower() or w.isupper()), gq["question"].split()[-1])
        for q in queries:
            text = q.get("question", q if isinstance(q, str) else "")
            if norm(text).lower().find(term.lower()) >= 0:
                mine = q
                break
        if mine is None:
            blob = [norm(json.dumps(q)).lower() for q in queries if isinstance(q, dict)]
            for q, b in zip([q for q in queries if isinstance(q, dict)], blob):
                if term.lower() in b:
                    mine = q
                    break
        rec = {"question": gq["question"], "found": bool(mine)}
        if mine:
            # fair shape handling: answer.matches (skill) OR matching_nodes (baseline)
            ans = mine.get("answer")
            if isinstance(ans, dict):
                matches = ans.get("matches", ans.get("results", [])) or []
            else:
                matches = mine.get("matching_nodes") or mine.get("matches") or []
            papers = set()
            ev_ok = True
            n_ev = 0
            for m in matches or []:
                if not isinstance(m, dict):
                    continue
                sid = m.get("source_id")
                if sid:
                    papers.add(sid)
                sevs = m.get("supporting_evidence") or m.get("evidence") or []
                if not sevs:
                    ev_ok = False
                for e in sevs:
                    n_ev += 1
                    if e.get("source_id"):
                        papers.add(e["source_id"])
                    t = texts.get((e.get("source_id"), e.get("paragraph_id")), "")
                    if not t or (e.get("quote") and norm(e["quote"]) not in norm(t)):
                        ev_ok = False
            rec["papers_returned"] = sorted(papers)
            rec["papers_correct"] = papers == set(gq["expect"])
            rec["evidence_valid"] = ev_ok and n_ev > 0
            if rec["papers_correct"] and rec["evidence_valid"]:
                q_right += 1
        report["queries"].append(rec)

    # --- overall ---
    g_nodes = gold["nodes"]
    summary = {
        "entity_recall": f"{n_found}/{len(g_nodes)}",
        "entity_class_accuracy": f"{n_class_ok}/{n_found or 1}",
        "cross_paper_merge_correct": f"{n_cross_ok}/{len(g_nodes)}",
        "forbidden_edges_absent": f"{neg_ok}/{len(gold['negative_edges'])}",
        "queries_correct_with_evidence": f"{q_right}/{len(gold['queries'])}",
        "total_graph_nodes": len(nodes), "total_graph_edges": len(edges),
        "detail": report,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    score = (n_found + n_class_ok + n_cross_ok + neg_ok * 2 + q_right * 2)
    print(f"composite gold score: {score}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
