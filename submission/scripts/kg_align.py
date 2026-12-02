"""Cross-paper entity alignment engine (the deep focus of this Skill).

Deterministic rules decide, for each pair of same-name / near-name surface
forms across papers, whether they refer to one concept (merge) or must stay
separate. Every decision carries machine-checkable evidence: exact surface
match, alias/abbreviation patterns (full form + short form co-occurrence
within a paper), context-similarity within the two evidence sentences, and
class guards (same entity class only; gene-vs-method names never merge).

Output: alignment.json with merged groups (merge evidence), kept-separate
pairs (non-merge evidence), and same-name conflicts flagged for human review.

Usage:
  python kg_align.py --work <work-dir>            # run alignment on candidates.json
  python kg_align.py --work <work-dir> --explain <surface>   # why was X merged/split
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from textnorm import normalize_whitespace  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# entities of these classes may merge across papers (concept-level identity)
MERGEABLE = {"method", "dataset", "software", "drug", "metric"}
# instance-level classes: same surface in two papers usually means DIFFERENT objects
INSTANCE_CLASSES = {"gene", "disease", "cell_line", "sample", "cohort"}
# gene candidates need validation before becoming nodes; treated instance-level

CLASS_EQUIV = {
    "gene_candidate": "gene",
    "disease": "disease",
}

ABBREV_DEF_RE = re.compile(r"([A-Za-z][A-Za-z0-9 +&/-]{2,60}?)\s*\((.{2,15})\)")


def tokens(text: str) -> set[str]:
    return set(w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9-]{2,}", text))


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def mine_abbrev_definitions(paragraphs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Find 'full form (ABBR)' patterns -> alias pairs, with paragraph evidence."""
    aliases: list[dict[str, Any]] = []
    for p in paragraphs:
        for m in ABBREV_DEF_RE.finditer(p["text"]):
            full, short = m.group(1).strip(), m.group(2).strip()
            if not re.fullmatch(r"[A-Z][A-Za-z0-9-]*", short) and not re.fullmatch(r"[a-z][a-z0-9-]*", short):
                continue
            # trim leading stop-words from the captured full form (regex is greedy-left)
            words = full.split()
            while words and words[0].lower() in ("we", "the", "a", "an", "of", "using", "with",
                                                 "applied", "performed", "by", "and", "to"):
                words = words[1:]
                if len(words) <= 1:
                    break
            full_clean = " ".join(words)
            # abbreviation plausibility: initials of the full form's words
            initials = "".join(w[0] for w in re.findall(r"[A-Za-z][A-Za-z0-9'-]*", full_clean))
            if short.upper() == initials.upper() or short in full_clean.replace(" ", "").upper():
                aliases.append({"full_form": full_clean, "short_form": short,
                                "source_id": p["source_id"], "paragraph_id": p["paragraph_id"],
                                "quote": m.group(0)})
    return aliases


DASHES_TO_HYPHEN = str.maketrans({"‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-"})


def surface_key(surface: str) -> str:
    """Normalized grouping key: whitespace + case + dash-variant agnostic."""
    return normalize_whitespace(surface).translate(DASHES_TO_HYPHEN).lower()


def build_surface_groups(candidates: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Group candidate mentions by normalized surface form."""
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in candidates:
        key = surface_key(c["surface_form"])
        groups[key].append(c)
    return dict(groups)


def align_cross_paper(groups: dict[str, list[dict[str, Any]]],
                      aliases: list[dict[str, Any]]) -> dict[str, Any]:
    """The core decision procedure. Returns merged / kept_separate / conflicts."""
    merged: list[dict[str, Any]] = []
    kept_separate: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []

    # alias map: normalized short form -> full form (per paper)
    alias_by_paper: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for a in aliases:
        alias_by_paper[a["source_id"]][a["short_form"].lower()] = a

    for surface, mentions in sorted(groups.items()):
        by_paper: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for m in mentions:
            by_paper[m["source_id"]].append(m)
        papers_here = sorted(by_paper.keys())
        if len(papers_here) < 2:
            continue  # single-paper surface: no cross-paper decision to make

        classes = {m["type"] for m in mentions}
        classes_by_paper = {p: {m["type"] for m in ms} for p, ms in by_paper.items()}
        # class labels must be IDENTICAL SETS across papers for a merge
        class_consistent = len(set(frozenset(s) for s in classes_by_paper.values())) == 1
        primary_class = sorted(classes)[0]

        if class_consistent and primary_class in MERGEABLE and classes <= MERGEABLE:
            # concept-level: same canonical surface + same class set -> merge
            evidence = {
                "surface_exact_match": True,
                "class_match": True,
                "classes": sorted(classes),
                "per_paper_paragraphs": {p: sorted({m["paragraph_id"] for m in ms})
                                         for p, ms in by_paper.items()},
                "context_similarity": round(jaccard(tokens(by_paper[papers_here[0]][0]["sentence"]),
                                                    tokens(by_paper[papers_here[1]][0]["sentence"])), 3),
            }
            merged.append({"canonical_surface": mentions[0]["surface_form"],
                           "class": sorted(classes), "surface_key": surface,
                           "merge_rule": "same normalized surface + same class set (concept-level entity)",
                           "evidence": evidence,
                           "n_mentions": len(mentions)})
        elif class_consistent and primary_class in ("gene_candidate", "gene", "disease"):
            # instance-level: same surface is ambiguous WITHOUT context match.
            sents = [by_paper[p][0]["sentence"] for p in papers_here]
            sim = jaccard(tokens(sents[0]), tokens(sents[1]))
            gene_case = "gene_candidate" in classes or "gene" in classes
            # for genes: same symbol = same official gene (HGNC symbols are unique),
            # but numeric/context claims must NOT be pooled -> merge node, keep evidence separate
            if gene_case:
                merged.append({
                    "canonical_surface": mentions[0]["surface_form"],
                    "class": ["gene"], "surface_key": surface,
                    "merge_rule": "same gene symbol across papers = same HGNC gene concept; evidence kept per-paper",
                    "evidence": {
                        "surface_exact_match": True, "class_match": True,
                        "per_paper_paragraphs": {p: sorted({m["paragraph_id"] for m in ms})
                                                 for p, ms in by_paper.items()},
                        "context_similarity": round(sim, 3),
                        "warning": "same gene symbol does NOT license merging the two papers' "
                                   "expression values, samples or conclusions",
                    },
                    "n_mentions": len(mentions),
                })
            else:
                # disease: same disease name -> same disease concept
                merged.append({
                    "canonical_surface": mentions[0]["surface_form"],
                    "class": ["disease"], "surface_key": surface,
                    "merge_rule": "same disease name across papers = same disease concept",
                    "evidence": {"surface_exact_match": True, "class_match": True,
                                 "per_paper_paragraphs": {p: sorted({m["paragraph_id"] for m in ms})
                                                          for p, ms in by_paper.items()},
                                 "context_similarity": round(sim, 3)},
                    "n_mentions": len(mentions),
                })
        else:
            # inconsistent classes across papers (e.g. 'R' software vs gene-like token)
            conflicts.append({
                "surface": mentions[0]["surface_form"], "surface_key": surface,
                "classes_by_paper": {p: sorted({m["type"] for m in ms}) for p, ms in by_paper.items()},
                "rule": "class mismatch across papers: kept as separate nodes, one per class",
                "per_paper_paragraphs": {p: sorted({m["paragraph_id"] for m in ms})
                                         for p, ms in by_paper.items()},
                "resolution": "kept_separate", "needs_human_review": True,
            })
            kept_separate.append({
                "surface": mentions[0]["surface_form"],
                "classes": sorted(classes),
                "rule": "same surface, different inferred classes in different papers",
                "detail": {p: sorted({m["type"] for m in ms}) for p, ms in by_paper.items()},
            })

    # alias-level cross-paper merges: full form in one paper, short in another
    alias_merges: list[dict[str, Any]] = []
    s1_alias, s2_alias = alias_by_paper.get("S1", {}), alias_by_paper.get("S2", {})
    for short_norm, a1 in s1_alias.items():
        if short_norm in s2_alias:
            a2 = s2_alias[short_norm]
            if normalize_whitespace(a1["full_form"]).lower() == normalize_whitespace(a2["full_form"]).lower():
                alias_merges.append({
                    "canonical_surface": a1["full_form"], "class": "term",
                    "merge_rule": "abbreviation defined identically in both papers",
                    "evidence": {
                        "S1": {"paragraph_id": a1["paragraph_id"], "quote": a1["quote"]},
                        "S2": {"paragraph_id": a2["paragraph_id"], "quote": a2["quote"]},
                    },
                })
            else:
                conflicts.append({
                    "surface": short_norm, "surface_key": short_norm,
                    "rule": "same abbreviation expanded differently in the two papers",
                    "classes_by_paper": {"S1": [a1["full_form"]], "S2": [a2["full_form"]]},
                    "evidence": {"S1": {"paragraph_id": a1["paragraph_id"], "quote": a1["quote"]},
                                 "S2": {"paragraph_id": a2["paragraph_id"], "quote": a2["quote"]}},
                    "resolution": "kept_separate", "needs_human_review": True,
                })
                kept_separate.append({
                    "surface": short_norm,
                    "rule": "abbreviation collision: same short form, different expansions",
                    "detail": {"S1": a1["full_form"], "S2": a2["full_form"]},
                })

    return {"merged": merged, "kept_separate": kept_separate, "conflicts": conflicts,
            "alias_merges": alias_merges}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--work", required=True)
    ap.add_argument("--explain", help="surface form to explain decisions for")
    args = ap.parse_args()
    work = Path(args.work)

    candidates = json.loads((work / "candidates.json").read_text(encoding="utf-8"))
    paragraphs = json.loads((work / "paragraphs.json").read_text(encoding="utf-8"))

    aliases = mine_abbrev_definitions(paragraphs)
    groups = build_surface_groups(candidates)
    result = align_cross_paper(groups, aliases)

    (work / "alignment.json").write_text(json.dumps(result, ensure_ascii=False, indent=1),
                                         encoding="utf-8")

    if args.explain:
        key = normalize_whitespace(args.explain).lower()
        for m in result["merged"]:
            if m["surface_key"] == key:
                print(json.dumps(m, ensure_ascii=False, indent=1))
        for c in result["conflicts"]:
            if c.get("surface_key") == key:
                print(json.dumps(c, ensure_ascii=False, indent=1))
        return 0

    print(json.dumps({
        "merged_groups": len(result["merged"]),
        "alias_merges": len(result["alias_merges"]),
        "kept_separate": len(result["kept_separate"]),
        "conflicts": len(result["conflicts"]),
        "top_merged": [m["canonical_surface"] for m in result["merged"][:15]],
        "conflict_surfaces": [c["surface"] for c in result["conflicts"][:10]],
        "out": str(work / "alignment.json"),
    }, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
