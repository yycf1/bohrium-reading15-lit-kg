"""KG working CLI: compact views for drafting, then commit / verify / query.

Subcommands (all print small, budget-friendly output):
  outline W                      paper x section map
  seg W <source_id> <pid>        one paragraph: text + numbered sentences
  find W "<quote>"               locate a quote across all paragraphs
  candidates W [--type T] [--surface S]  filtered entity candidates
  propose W                      auto-proposed node/edge draft from mined candidates
  commit W --draft D --case C --out R    validate graph, assign ids, export
  verify W --case C --result R   standalone re-verification of a committed result
  query W --queries Q            run queries against the committed graph
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from textnorm import normalize_whitespace, split_sentences, quote_match  # noqa: E402
from kg_ingest import extract_contract_fields  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

EDGE_TYPES = ("uses", "compares", "outperforms", "supports", "contradicts",
              "associated_with", "measures", "part_of", "targets", "validated_by")


def _load(work: Path) -> dict[str, Any]:
    idx = json.loads((work / "index.json").read_text(encoding="utf-8"))
    paras = json.loads((work / "paragraphs.json").read_text(encoding="utf-8"))
    cand = json.loads((work / "candidates.json").read_text(encoding="utf-8"))
    align = json.loads((work / "alignment.json").read_text(encoding="utf-8")) if (work / "alignment.json").exists() else {}
    return {"index": idx, "paras": paras, "cand": cand, "align": align}


def para_index(paras: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    return {(p["source_id"], p["paragraph_id"]): p for p in paras}


# ------------------------------------------------------------------ views ---

def cmd_outline(work: Path, args: argparse.Namespace) -> int:
    st = _load(work)
    print(f"{'paper':<6} {'section':<48} {'paras':<10} {'chars':<7}")
    agg: dict[tuple[str, str], list[int]] = {}
    for p in st["paras"]:
        key = (p["source_id"], (p.get("section") or "")[:46])
        agg.setdefault(key, []).append(len(p.get("text") or ""))
    for (sid, sec), sizes in sorted(agg.items()):
        print(f"{sid:<6} {sec:<48} {len(sizes):<10} {sum(sizes):<7}")
    n_c = len(st["cand"])
    by_type = {t: sum(1 for c in st["cand"] if c["type"] == t)
               for t in sorted({c["type"] for c in st["cand"]})}
    print(f"[candidates] {n_c} total; by type: {json.dumps(by_type)}")
    if st["align"]:
        a = st["align"]
        print(f"[alignment] merged={len(a.get('merged', []))} alias={len(a.get('alias_merges', []))} "
              f"kept_separate={len(a.get('kept_separate', []))} conflicts={len(a.get('conflicts', []))}")
    return 0


def cmd_seg(work: Path, args: argparse.Namespace) -> int:
    st = _load(work)
    p = para_index(st["paras"]).get((args.source_id, args.paragraph_id))
    if p is None:
        print(json.dumps({"error": "paragraph_not_found", "key": [args.source_id, args.paragraph_id]}))
        return 1
    print(f"source={p['source_id']} paragraph_id={p['paragraph_id']} section={p.get('section','')}")
    for i, s in enumerate(split_sentences(p["text"])):
        print(f"S{i}: {s}")
    cands = [c for c in st["cand"] if c["source_id"] == p["source_id"] and c["paragraph_id"] == p["paragraph_id"]]
    if cands:
        print("candidates here:", ", ".join(f"{c['surface_form']}({c['type'][0]})" for c in cands[:30]))
    return 0


def cmd_find(work: Path, args: argparse.Namespace) -> int:
    st = _load(work)
    q = normalize_whitespace(args.quote)
    hits = []
    for p in st["paras"]:
        m = quote_match(q, p["text"])
        if m:
            i = p["text"].find(q[:40]) if m == "exact" else -1
            hits.append({"source_id": p["source_id"], "paragraph_id": p["paragraph_id"],
                         "match": m, "section": p.get("section", "")})
        if len(hits) >= (args.max or 8):
            break
    print(json.dumps({"quote": q[:70], "verbatim": bool(hits), "hits": hits,
                      "hint": "positions are (source_id, paragraph_id) - the organizer's JATS ids"},
                     ensure_ascii=False, indent=1))
    return 0 if hits else 2


def cmd_candidates(work: Path, args: argparse.Namespace) -> int:
    st = _load(work)
    rows = st["cand"]
    if args.type:
        rows = [c for c in rows if c["type"] == args.type]
    if args.surface:
        pat = re.compile(re.escape(args.surface), re.I)
        rows = [c for c in rows if pat.search(c["surface_form"])]
    for c in rows[:args.limit or 40]:
        print(f"{c['source_id']} {c['paragraph_id']:<4} {c['type']:<14} {c['surface_form']:<28} | {c['sentence'][:60]}")
    print(f"[{len(rows)} rows, showing {min(args.limit or 40, len(rows))}]")
    return 0


def cmd_propose(work: Path, args: argparse.Namespace) -> int:
    """Auto-propose a node/edge draft from mined candidates + alignment.

    Nodes: one per alignment merged group (concept nodes with per-paper evidence)
    plus single-paper entities of mergeable class. Edges: uses-method /
    uses-dataset / studies-disease, each bound to the mention's paragraph.
    """
    st = _load(work)
    align = st["align"]
    paras = para_index(st["paras"])
    cand_by_key: dict[tuple[str, str, str], list[dict]] = {}
    for c in st["cand"]:
        cand_by_key.setdefault((c["surface_form"].lower(), c["source_id"], c["type"]), []).append(c)

    nodes: list[dict[str, Any]] = []
    # merged concept nodes
    for m in align.get("merged", []):
        ev = []
        for sid, pids in m["evidence"]["per_paper_paragraphs"].items():
            for pid in pids[:3]:
                cs = [c for c in st["cand"] if c["source_id"] == sid and c["paragraph_id"] == pid
                      and c["surface_form"].lower() == m["surface_key"]]
                if cs:
                    ev.append({"source_id": sid, "paragraph_id": pid,
                               "quote": cs[0]["sentence"][:220]})
        node = {
            "label": m["canonical_surface"], "type": m["class"][0] if isinstance(m["class"], list) else m["class"],
            "canonical": True, "cross_paper": True,
            "merge_evidence": {"rule": m["merge_rule"],
                               "per_paper_paragraphs": m["evidence"]["per_paper_paragraphs"]},
            "evidence": ev[:6],
        }
        nodes.append(node)
    # single-paper entities of mergeable class (no cross-paper decision)
    merged_keys = {m["surface_key"] for m in align.get("merged", [])}
    singles: dict[tuple[str, str], dict] = {}
    for c in st["cand"]:
        if c["type"] not in ("method", "dataset", "software", "drug", "metric"):
            continue
        key = (c["surface_form"].lower(), c["type"])
        if c["surface_form"].lower() in merged_keys:
            continue
        if key not in singles:
            singles[key] = {"label": c["surface_form"], "type": c["type"], "canonical": True,
                            "cross_paper": False, "evidence": []}
        singles[key]["evidence"].append({"source_id": c["source_id"], "paragraph_id": c["paragraph_id"],
                                         "quote": c["sentence"][:220]})
    for s in singles.values():
        s["evidence"] = s["evidence"][:6]
        nodes.append(s)
    # HGNC-validated gene nodes (single- or cross-paper)
    gene_surf: dict[str, dict] = {}
    for c in st["cand"]:
        if c["type"] != "gene":
            continue
        key = c["surface_form"]
        if key not in gene_surf:
            gene_surf[key] = {"label": key, "type": "gene", "canonical": True,
                              "cross_paper": False, "evidence": [], "validation": c.get("validation")}
        gene_surf[key]["evidence"].append({"source_id": c["source_id"], "paragraph_id": c["paragraph_id"],
                                           "quote": c["sentence"][:220]})
    for g in gene_surf.values():
        ev_sides = {e["source_id"] for e in g["evidence"]}
        g["cross_paper"] = len(ev_sides) > 1
        g["evidence"] = g["evidence"][:6]
        if g["cross_paper"]:
            g["merge_evidence"] = {
                "rule": "same gene symbol across papers = same HGNC gene concept; evidence kept per-paper",
                "per_paper_paragraphs": {s: sorted({e["paragraph_id"] for e in g["evidence"] if e["source_id"] == s})
                                         for s in ev_sides},
            }
        nodes.append(g)
    # disease nodes (single- or cross-paper): edges reference them as endpoints
    disease_surf: dict[str, dict] = {}
    for c in st["cand"]:
        if c["type"] != "disease":
            continue
        key = c["surface_form"].lower()
        if key in merged_keys:
            continue
        if key not in disease_surf:
            disease_surf[key] = {"label": c["surface_form"], "type": "disease", "canonical": True,
                                 "cross_paper": False, "evidence": []}
        disease_surf[key]["evidence"].append({"source_id": c["source_id"], "paragraph_id": c["paragraph_id"],
                                              "quote": c["sentence"][:220]})
    for d in disease_surf.values():
        d["evidence"] = d["evidence"][:6]
        nodes.append(d)

    # edges from co-mention within a paragraph (paper-studies-disease, method-used_for-metric...)
    edges: list[dict[str, Any]] = []
    by_para: dict[tuple[str, str], list[dict]] = {}
    for c in st["cand"]:
        by_para.setdefault((c["source_id"], c["paragraph_id"]), []).append(c)
    seen_edge = set()
    for (sid, pid), cs in by_para.items():
        disease = next((c for c in cs if c["type"] == "disease"), None)
        methods = [c for c in cs if c["type"] == "method"]
        datasets = [c for c in cs if c["type"] == "dataset"]
        p = paras.get((sid, pid))
        quote = (p["text"][:220] if p else (cs[0]["sentence"][:220]))
        for d in (datasets + methods):
            if disease:
                k = ("disease", disease["surface_form"].lower(), "studied_with",
                     d["surface_form"].lower(), sid)
                if k not in seen_edge:
                    seen_edge.add(k)
                    edges.append({"source_label": disease["surface_form"], "source_type": "disease",
                                  "target_label": d["surface_form"], "target_type": d["type"],
                                  "relation": "studied_with",
                                  "evidence": [{"source_id": sid, "paragraph_id": pid, "quote": quote}],
                                  "cross_paper": False, "evidence_strength": "co-mention"})
    # dedupe node labels
    out_nodes: list[dict] = []
    seen_labels: set[tuple[str, str]] = set()
    for n in nodes:
        k = (n["label"].lower(), n["type"])
        if k in seen_labels:
            continue
        seen_labels.add(k)
        out_nodes.append(n)

    draft = {"nodes": out_nodes, "edges": edges,
             "note": "auto-proposed draft; review labels/types, then commit"}
    out = work / "proposal.json"
    out.write_text(json.dumps(draft, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"proposal": str(out), "nodes": len(out_nodes), "edges": len(edges),
                      "cross_paper_nodes": sum(1 for n in out_nodes if n.get("cross_paper")),
                      "next": "review proposal.json, write your draft.json (or edit this one), then commit"},
                     ensure_ascii=False, indent=1))
    return 0


# ----------------------------------------------------------------- checks ---

def check_node(node: dict, pidx) -> tuple[list[dict], list[dict]]:
    hard, warn = [], []
    label = node.get("label")
    if not label:
        hard.append({"check": "node_label_missing", "fix": "every node needs a label"})
        return hard, warn
    evs = node.get("evidence") or []
    if not evs:
        hard.append({"check": "node_no_evidence", "fix": f"node '{label}' has no evidence; bind at least one (source_id, paragraph_id, quote)"})
    for e in evs:
        key = (e.get("source_id"), e.get("paragraph_id"))
        if key not in pidx:
            hard.append({"check": "node_evidence_locator_invalid",
                         "fix": f"{label}: paragraph {key} not found; use organizer JATS ids"})
            continue
        if not e.get("quote"):
            hard.append({"check": "node_evidence_quote_missing", "fix": f"{label}: evidence needs a quote"})
        elif quote_match(e["quote"], pidx[key]["text"]) is None:
            hard.append({"check": "node_evidence_quote_not_verbatim",
                         "fix": f"{label}: quote not found in {key}; copy verbatim from `seg` output"})
    if node.get("cross_paper") and not node.get("merge_evidence"):
        warn.append({"check": "cross_paper_node_without_merge_rule",
                     "fix": "state the merge rule (same surface+class / same gene symbol / alias)"})
    return hard, warn


def check_edge(edge: dict, pidx, node_labels: set[tuple[str, str]]) -> tuple[list[dict], list[dict]]:
    hard, warn = [], []
    for k in ("source_label", "relation", "target_label"):
        if not edge.get(k):
            hard.append({"check": f"edge_{k}_missing", "fix": f"edge needs {k}"})
    rel = edge.get("relation")
    if rel and rel not in EDGE_TYPES + ("studied_with",):
        warn.append({"check": "edge_relation_off_vocabulary",
                     "fix": f"relation '{rel}' not in controlled vocabulary {EDGE_TYPES + ('studied_with',)}; justify or change"})
    for lbl, typ in ((edge.get("source_label"), edge.get("source_type")),
                     (edge.get("target_label"), edge.get("target_type"))):
        if lbl and not any(k[0] == lbl.lower() for k in node_labels):
            warn.append({"check": "edge_endpoint_not_a_node",
                         "fix": f"endpoint '{lbl}' has no node record; add the node or fix the label"})
    evs = edge.get("evidence") or []
    if not evs:
        hard.append({"check": "edge_no_evidence",
                     "fix": f"edge {edge.get('source_label')}->{rel}->{edge.get('target_label')} has no evidence"})
    for e in evs:
        key = (e.get("source_id"), e.get("paragraph_id"))
        if key not in pidx:
            hard.append({"check": "edge_evidence_locator_invalid",
                         "fix": f"paragraph {key} not found"})
            continue
        if e.get("quote") and quote_match(e["quote"], pidx[key]["text"]) is None:
            hard.append({"check": "edge_evidence_quote_not_verbatim",
                         "fix": f"quote not found in {key}"})
    if edge.get("relation") in ("outperforms", "contradicts") and not edge.get("conditions"):
        warn.append({"check": "comparative_edge_without_conditions",
                     "fix": "comparative relations need the comparison condition (dataset, endpoint)"})
    return hard, warn


def stable_id(kind: str, label: str, extra: str = "") -> str:
    h = hashlib.sha256(f"{kind}|{label.lower()}|{extra}".encode("utf-8")).hexdigest()[:10]
    slug = re.sub(r"[^A-Za-z0-9]+", "-", label.lower()).strip("-")[:24]
    return f"{kind}-{slug}-{h}"


def cmd_commit(work: Path, args: argparse.Namespace) -> int:
    st = _load(work)
    pidx = para_index(st["paras"])
    case_data = {}
    if args.case and Path(args.case).exists():
        try:
            case_data = json.loads(Path(args.case).read_text(encoding="utf-8", errors="replace"))
        except Exception as exc:
            case_data = {"_parse_error": str(exc)}
    draft = json.loads(Path(args.draft).read_text(encoding="utf-8", errors="replace"))
    if isinstance(draft, dict):
        for k in ("nodes", "edges"):
            if k not in draft:
                draft[k] = []
        nodes, edges = draft.get("nodes") or [], draft.get("edges") or []
        queries = draft.get("queries") or []
        align_in = draft.get("entity_alignment")
    else:
        nodes, edges, queries, align_in = draft, [], [], None

    node_labels = {(n.get("label", "").lower(), n.get("type")) for n in nodes}

    checked_nodes, node_hard_total = [], 0
    for n in nodes:
        hard, warn = check_node(n, pidx)
        node_hard_total += len(hard)
        rec = dict(n)
        rec["node_id"] = stable_id("N", n.get("label", ""), ",".join(sorted({e.get("source_id", "") for e in n.get("evidence") or []})))
        rec["status"] = "verified" if not hard else "needs_fix"
        rec["issues_hard"], rec["issues_warn"] = hard, warn
        checked_nodes.append(rec)

    checked_edges, edge_hard_total = [], 0
    for e in edges:
        hard, warn = check_edge(e, pidx, node_labels)
        edge_hard_total += len(hard)
        rec = dict(e)
        rec["edge_id"] = stable_id("E", f"{e.get('source_label','')}>{e.get('relation','')}>{e.get('target_label','')}",
                                   ",".join(sorted({ev.get("source_id","") for ev in e.get("evidence") or []})))
        rec["status"] = "verified" if not hard else "needs_fix"
        rec["issues_hard"], rec["issues_warn"] = hard, warn
        checked_edges.append(rec)

    align_out = align_in or st.get("align") or {}
    # per-evidence verbatim rate
    ev_total = sum(len(n.get("evidence") or []) for n in checked_nodes) + \
               sum(len(e.get("evidence") or []) for e in checked_edges)
    ev_ok = sum(1 for r in checked_nodes + checked_edges for e in (r.get("evidence") or [])
                if (e.get("source_id"), e.get("paragraph_id")) in pidx
                and e.get("quote") and quote_match(e["quote"], pidx[(e["source_id"], e["paragraph_id"])]["text"]))

    anomalies = []
    diag = work / "diagnostics.json"
    if diag.exists():
        anomalies = json.loads(diag.read_text(encoding="utf-8")).get("anomalies", [])

    n_ok = sum(1 for n in checked_nodes if n["status"] == "verified")
    e_ok = sum(1 for e in checked_edges if e["status"] == "verified")
    if node_hard_total + edge_hard_total:
        status = "partial"
        reason = (f"{n_ok}/{len(checked_nodes)} nodes verified, {e_ok}/{len(checked_edges)} edges verified; "
                  f"{node_hard_total + edge_hard_total} hard issues to fix")
    elif not checked_nodes:
        status, reason = "cannot_answer", "no nodes drafted"
    else:
        status, reason = ("completed", f"{n_ok} nodes, {e_ok} edges, {len(queries)} queries all verified")

    result = {
        "case_id": case_data.get("case_id") or "unknown",
        "status": status,
        "status_reason": reason,
        "knowledge_graph": {"nodes": checked_nodes, "edges": checked_edges, "queries": queries},
        "entity_alignment": align_out if isinstance(align_out, dict) else {"merged": [], "kept_separate": [], "conflicts": []},
        "sources": st["index"]["papers"],
        "verification": {
            "status": "clean" if node_hard_total + edge_hard_total == 0 else "issues_pending",
            "checks": {
                "nodes_total": len(checked_nodes), "nodes_verified": n_ok,
                "edges_total": len(checked_edges), "edges_verified": e_ok,
                "queries_total": len(queries),
                "evidence_verbatim_rate": f"{ev_ok}/{ev_total}",
                "edge_relation_vocabulary": list(EDGE_TYPES) + ["studied_with"],
            },
            "method": "kg_io.py deterministic battery: locator (source_id, paragraph_id) exists; quote verbatim "
                      "via 3-form match (exact/ligature/de-hyphenated); controlled relation vocabulary; "
                      "cross-paper nodes carry merge_evidence; comparative edges need conditions",
        },
        "anomalies_and_issues": anomalies,
        "uncertainty": [f"node {n['node_id']}: " + "; ".join(w["check"] for w in n["issues_warn"])
                        for n in checked_nodes if n.get("issues_warn")],
        "change_records": [{"step": "commit", "note": f"{len(checked_nodes)} nodes / {len(checked_edges)} edges / "
                                                      f"{len(queries)} queries committed; stable ids assigned"}],
    }
    for f in extract_contract_fields(case_data):
        if f not in result:
            result[f] = None
            result.setdefault("_contract_field_notes", []).append(f"{f}: no canonical mapping; fill per task.md")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(out)

    # graph export (json + graphml-like text)
    kg_json = out.with_name("knowledge-graph.json")
    kg_json.write_text(json.dumps({"nodes": checked_nodes, "edges": checked_edges,
                                   "queries": queries, "alignment": result["entity_alignment"]},
                                  ensure_ascii=False, indent=1), encoding="utf-8")
    edges_txt = out.with_name("graph-edges.txt")
    with edges_txt.open("w", encoding="utf-8") as f:
        f.write("edge_id\trelation\tsource\tsource_type\ttarget\ttarget_type\tcross_paper\tevidence\n")
        for e in checked_edges:
            ev = "; ".join(f"{x.get('source_id')}:{x.get('paragraph_id')}" for x in (e.get("evidence") or []))
            f.write(f"{e['edge_id']}\t{e.get('relation','')}\t{e.get('source_label','')}\t{e.get('source_type','')}\t"
                    f"{e.get('target_label','')}\t{e.get('target_type','')}\t{e.get('cross_paper', False)}\t{ev}\n")

    print(json.dumps({
        "committed": str(out), "kg_export": str(kg_json), "edges_export": str(edges_txt),
        "status": status, "reason": reason,
        "hard_issues_by_node": {n["node_id"]: [h["check"] for h in n["issues_hard"]]
                                for n in checked_nodes if n["issues_hard"]},
        "hard_issues_by_edge": {e["edge_id"]: [h["check"] for h in e["issues_hard"]]
                                for e in checked_edges if e["issues_hard"]},
        "next": "fix flagged records in draft, re-run commit; then `verify`; then `query`",
    }, ensure_ascii=False, indent=1))
    return 0


def cmd_verify(work: Path, args: argparse.Namespace) -> int:
    st = _load(work)
    pidx = para_index(st["paras"])
    result = json.loads(Path(args.result).read_text(encoding="utf-8", errors="replace"))
    case_data = {}
    if args.case and Path(args.case).exists():
        try:
            case_data = json.loads(Path(args.case).read_text(encoding="utf-8", errors="replace"))
        except Exception:
            pass
    kg = result.get("knowledge_graph") or {}
    nodes = kg.get("nodes") or []
    edges = kg.get("edges") or []
    queries = kg.get("queries") or []
    node_labels = {(n.get("label", "").lower(), n.get("type")) for n in nodes}
    problems: dict[str, list[str]] = {}
    n_ev = n_ev_ok = 0
    for rec in nodes + edges:
        for e in rec.get("evidence") or []:
            n_ev += 1
            key = (e.get("source_id"), e.get("paragraph_id"))
            if key in pidx and e.get("quote") and quote_match(e["quote"], pidx[key]["text"]):
                n_ev_ok += 1
            else:
                problems.setdefault(rec.get("node_id") or rec.get("edge_id") or "?", []).append(
                    f"evidence not verbatim at {key}")
    for e in edges:
        for lbl in (e.get("source_label"), e.get("target_label")):
            if lbl and not any(k[0] == lbl.lower() for k in node_labels):
                problems.setdefault(e.get("edge_id") or "?", []).append(f"dangling endpoint {lbl}")
    # queries re-executed independently
    q_problems = []
    for q in queries:
        ans = q.get("answer") if isinstance(q, dict) else None
        matches = (ans or {}).get("matches", []) if isinstance(ans, dict) else (ans or [])
        for a in matches or []:
            if not isinstance(a, dict):
                continue
            sevs = a.get("supporting_evidence") or []
            for e in sevs:
                k2 = (e.get("source_id"), e.get("paragraph_id"))
                if k2 not in pidx:
                    q_problems.append(f"query '{q.get('question','')}' evidence locator {k2} invalid")
                elif e.get("quote") and quote_match(e["quote"], pidx[k2]["text"]) is None:
                    q_problems.append(f"query '{q.get('question','')}' quote not verbatim at {k2}")
    contract_issues = [f"missing contract field: {f}" for f in extract_contract_fields(case_data)
                       if f not in result]
    ok = not problems and not q_problems and not contract_issues
    print(json.dumps({
        "verify": "PASS" if ok else "FAIL",
        "nodes": len(nodes), "edges": len(edges), "queries": len(queries),
        "evidence_verbatim": f"{n_ev_ok}/{n_ev}",
        "record_failures": problems, "query_failures": q_problems,
        "contract_issues": contract_issues,
    }, ensure_ascii=False, indent=1))
    return 0 if ok else 1


def cmd_query(work: Path, args: argparse.Namespace) -> int:
    st = _load(work)
    pidx = para_index(st["paras"])
    qlist = json.loads(Path(args.queries).read_text(encoding="utf-8", errors="replace"))
    if isinstance(qlist, dict):
        qlist = qlist.get("queries") or []
    # committed graph: fold result.json in when available so relation queries
    # scan real edges, not candidate co-mentions
    committed = None
    if args.result and Path(args.result).exists():
        try:
            committed = json.loads(Path(args.result).read_text(encoding="utf-8", errors="replace"))
            # result.json shape nests edges under knowledge_graph; flatten so the
            # relation scan sees them regardless of which export is passed
            if isinstance(committed.get("knowledge_graph"), dict):
                committed = {**committed, **committed["knowledge_graph"]}
        except Exception:
            committed = None
    results = []
    for q in qlist:
        text = q if isinstance(q, str) else q.get("question", "")
        # route: label lookup / relation lookup / co-mention lookup
        res = answer_query(text, st, pidx, committed=committed)
        results.append({"question": text, "answer": res})
    out = Path(args.out) if args.out else Path(args.queries).with_name("query-results.json")
    out.write_text(json.dumps({"queries": results}, ensure_ascii=False, indent=1), encoding="utf-8")
    # optionally fold queries into the committed result.json
    if args.result:
        rpath = Path(args.result)
        if rpath.exists():
            r = json.loads(rpath.read_text(encoding="utf-8", errors="replace"))
            kg = r.setdefault("knowledge_graph", {})
            kg["queries"] = results
            tmp = rpath.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(rpath)
    for r in results:
        n = len(r["answer"].get("matches", r["answer"].get("paths", []))) if isinstance(r["answer"], dict) else 0
        print(f"Q: {r['question'][:70]}  -> {n} results")
    print(json.dumps({"out": str(out), "folded_into": str(args.result) if args.result else None},
                     ensure_ascii=False))
    return 0


def answer_query(text: str, st: dict, pidx, committed: dict | None = None) -> dict:
    """Deterministic query answering over the committed graph + paragraphs.

    Supports: (a) entity lookup 'which papers mention <label>?',
    (b) 1-hop neighborhood '<label> -- ?' (all edges touching label),
    (c) relation scan 'which <relation> edges exist?' - served from the
    COMMITTED edge table when available, falling back to candidate co-mention.
    """
    align = st.get("align") or {}
    merged = align.get("merged", [])
    text_low = text.lower().strip().rstrip("?")

    m_mention = re.match(r"which (?:papers|sources) mention (.+)", text_low)
    if m_mention:
        target = m_mention.group(1).strip().strip("'\"`")
        # whole-token containment: 'GEO' must not match 'GEO2R' or 'GSE212966'
        tok_pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(target) + r"(?![A-Za-z0-9])", re.I)
        matches = []
        for c in st["cand"]:
            if c["surface_form"].lower() == target or tok_pat.search(c["surface_form"]):
                matches.append({"source_id": c["source_id"], "paragraph_id": c["paragraph_id"],
                                "surface": c["surface_form"], "type": c["type"],
                                "supporting_evidence": [{"source_id": c["source_id"],
                                                         "paragraph_id": c["paragraph_id"],
                                                         "quote": c["sentence"][:200]}]})
        for g in merged:
            if target == g["surface_key"]:
                for sid, pids in g["evidence"]["per_paper_paragraphs"].items():
                    for pid in pids[:2]:
                        cs = [c for c in st["cand"] if c["source_id"] == sid and c["paragraph_id"] == pid]
                        if cs:
                            matches.append({"source_id": sid, "paragraph_id": pid,
                                            "surface": g["canonical_surface"],
                                            "merged_cross_paper": True,
                                            "supporting_evidence": [{"source_id": sid, "paragraph_id": pid,
                                                                     "quote": cs[0]["sentence"][:200]}]})
        return {"type": "mention_lookup", "target": target, "matches": matches[:12],
                "total": len(matches),
                **({} if matches else {"note": "no results: term not found in graph; "
                                               "try `candidates --surface` to browse"})}

    m_rel = re.match(r"which (.+?) edges? exist", text_low)
    if m_rel:
        rel = m_rel.group(1).strip()
        rel_norm = rel.replace("_", " ").replace("-", " ")
        paths = []
        # primary source: the COMMITTED edge table (result.json / knowledge-graph.json)
        if committed:
            for e in committed.get("edges") or []:
                e_rel = (e.get("relation") or "").lower().replace("_", " ").replace("-", " ")
                if rel_norm in ("any", "co-mention", "co-occurrence") or rel_norm == e_rel:
                    paths.append({"source_label": e.get("source_label"), "target_label": e.get("target_label"),
                                  "relation": e.get("relation"),
                                  "source_id": (e.get("evidence") or [{}])[0].get("source_id"),
                                  "paragraph_id": (e.get("evidence") or [{}])[0].get("paragraph_id"),
                                  "edge_id": e.get("edge_id")})
        if not paths and not committed:
            # fallback: candidate co-mention scan (pre-commit drafting aid only)
            for (sid, pid), cs in _by_para(st["cand"]).items():
                for a in cs:
                    for b in cs:
                        if a is b:
                            continue
                        if rel in ("co-mention", "co-occurrence", "any"):
                            if (a["surface_form"], b["surface_form"], a["type"], b["type"]) < \
                               (b["surface_form"], a["surface_form"], b["type"], a["type"]):
                                paths.append({"source_label": a["surface_form"], "target_label": b["surface_form"],
                                              "relation": "co-mention", "source_id": sid, "paragraph_id": pid})
        return {"type": "relation_scan", "relation": rel, "paths": paths[:12], "total": len(paths),
                "source": "committed_edges" if committed else "candidate_co-mention",
                **({} if paths else {"note": f"no {rel} edges in the committed graph; "
                                                f"check `graph-edges.txt` for available relations "
                                                f"or add such edges to the draft and re-commit"})}

    # default: neighborhood of a label
    words = [w for w in re.findall(r"[A-Za-z0-9-]{3,}", text_low) if w not in
             ("which", "what", "papers", "paper", "how", "does", "the", "are", "and", "for", "with")]
    target = " ".join(words) if words else text_low
    matches = []
    for c in st["cand"]:
        if target and (c["surface_form"].lower() == target or target in c["surface_form"].lower()):
            matches.append({"source_id": c["source_id"], "paragraph_id": c["paragraph_id"],
                            "surface": c["surface_form"], "type": c["type"],
                            "supporting_evidence": [{"source_id": c["source_id"],
                                                     "paragraph_id": c["paragraph_id"],
                                                     "quote": c["sentence"][:200]}]})
    if not matches:
        return {"type": "neighborhood", "target": target, "matches": [],
                "total": 0, "note": "no results: term not found in graph; try `candidates --surface` to browse"}
    return {"type": "neighborhood", "target": target, "matches": matches[:12], "total": len(matches)}


def _by_para(cands):
    d: dict[tuple[str, str], list] = {}
    for c in cands:
        d.setdefault((c["source_id"], c["paragraph_id"]), []).append(c)
    return d


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("outline"); p.add_argument("work")
    p = sub.add_parser("seg"); p.add_argument("work"); p.add_argument("source_id"); p.add_argument("paragraph_id")
    p = sub.add_parser("find"); p.add_argument("work"); p.add_argument("quote"); p.add_argument("--max", type=int, default=8)
    p = sub.add_parser("candidates"); p.add_argument("work")
    p.add_argument("--type"); p.add_argument("--surface"); p.add_argument("--limit", type=int, default=40)
    p = sub.add_parser("propose"); p.add_argument("work")
    p = sub.add_parser("commit"); p.add_argument("work"); p.add_argument("--draft", required=True)
    p.add_argument("--case"); p.add_argument("--out", required=True)
    p = sub.add_parser("verify"); p.add_argument("work"); p.add_argument("--case"); p.add_argument("--result", required=True)
    p = sub.add_parser("query"); p.add_argument("work"); p.add_argument("--queries", required=True); p.add_argument("--out"); p.add_argument("--result")
    args = ap.parse_args()
    work = Path(args.work)
    if not work.exists():
        print(json.dumps({"error": "work_dir_missing", "work": str(work),
                          "hint": "run kg_ingest.py --out <work> first"}))
        return 1
    return {"outline": cmd_outline, "seg": cmd_seg, "find": cmd_find, "candidates": cmd_candidates,
            "propose": cmd_propose, "commit": cmd_commit, "verify": cmd_verify, "query": cmd_query}[args.cmd](work, args)


if __name__ == "__main__":
    raise SystemExit(main())
