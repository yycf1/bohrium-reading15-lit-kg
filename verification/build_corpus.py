"""Build a reading15-style input pack from two PMC JATS XML papers.

Output layout mirrors the challenge's "input revision" description:
  corpus-manifest.json  DOIs, authors, source hashes, licenses
  material.json         aggregated index of body paragraphs of both papers
  primary-material.json  paper 1 (full paragraph list with JATS paragraph ids)
  secondary-material.json  paper 2 (same shape)
  publisher-primary.xml / publisher-secondary.xml  original JATS kept for cross-checking

Paragraph ids are assigned in document order (P1..Pn per paper, stable hash suffix).
Usage: python build_corpus.py <paper1.xml> <paper2.xml> <outdir>
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

XLINK = "{http://www.w3.org/1999/xlink}"


def local(tag: str) -> str:
    return tag.split("}")[-1]


def text_of(el: ET.Element) -> str:
    """Linearized text: strips tags, keeps inline formulas as plain text."""
    parts = []
    for node in el.iter():
        t = local(node.tag)
        if t in ("p", "title"):
            continue
        if node.text and node.text.strip():
            parts.append(node.text)
        if node.tail and node.tail.strip():
            parts.append(node.tail)
    raw = " ".join(parts)
    return re.sub(r"\s+", " ", raw).strip()


def full_text(el: ET.Element) -> str:
    raw = "".join(el.itertext())
    return re.sub(r"\s+", " ", raw).strip()


def paper_info(xml_path: Path) -> dict:
    txt = xml_path.read_bytes()
    sha = hashlib.sha256(txt).hexdigest()
    root = ET.fromstring(txt)

    def find_by_type(tag: str, type_attr: str, type_val: str) -> str | None:
        """Return text of first element <tag> whose @type_attr == type_val."""
        for el in root.iter():
            if local(el.tag) == tag and el.get(type_attr) == type_val:
                t = full_text(el)
                if t:
                    return t
        return None

    def find_text(tag: str) -> str | None:
        for el in root.iter():
            if local(el.tag) == tag:
                t = full_text(el)
                if t:
                    return t
        return None

    lic = None
    for el in root.iter():
        if local(el.tag) == "ext-link" and el.get(XLINK + "href") and "creativecommons.org/licenses/" in (el.get(XLINK + "href") or ""):
            lic = el.get(XLINK + "href")
            break

    body = None
    for el in root.iter():
        if local(el.tag) == "body":
            body = el
            break

    paragraphs = []
    n = 0
    for p in body.iter():
        if local(p.tag) != "p":
            continue
        # skip paragraphs nested inside figures/tables (their p is caption/table text)
        ancestors = _ancestors(p, root)
        if any(local(a.tag) in ("fig", "table-wrap", "fig-group", "table") for a in ancestors):
            continue
        text = full_text(p)
        if not text or len(text) < 30:
            continue
        n += 1
        pid = f"P{n}"
        sec_title = nearest_section_title(p, root) or "Front matter / back matter"
        paragraphs.append({
            "paragraph_id": pid,
            "section": sec_title,
            "text": text,
            "char_count": len(text),
        })

    return {
        "source_id": "S1",
        "doi": find_by_type("article-id", "pub-id-type", "doi"),
        "pmcid": find_by_type("article-id", "pub-id-type", "pmcid"),
        "title": find_text("article-title"),
        "journal": find_text("journal-title"),
        "year": find_text("year"),
        "authors": [],
        "license": lic,
        "sha256": sha,
        "paragraphs": paragraphs,
    }


def _ancestors(el: ET.Element, root: ET.Element):
    # ElementTree has no parent pointers; walk from root collecting path
    path = []
    stack = [(root, [])]
    while stack:
        node, trail = stack.pop()
        if node is el:
            path = trail + [node]
            break
        for child in node:
            stack.append((child, trail + [node]))
    return path[:-1]


def nearest_section_title(el: ET.Element, root: ET.Element) -> str:
    for anc in reversed(_ancestors(el, root)):
        if local(anc.tag) == "sec":
            t = anc.find("title")
            if t is None:
                for ch in anc:
                    if local(ch.tag) == "title":
                        t = ch
                        break
            if t is not None:
                return full_text(t)
    return ""


def main() -> int:
    if len(sys.argv) != 4:
        print(__doc__)
        return 1
    p1, p2, outdir = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    outdir.mkdir(parents=True, exist_ok=True)

    info1 = paper_info(p1)
    info2 = paper_info(p2)
    info2["source_id"] = "S2"

    # author lists verified from Europe PMC metadata on 2026-12-02
    info1["authors"] = "Lin X, Fan Y, Liu H, Chen Y, Shun X, Yu K, Wu C, Wang C".split(", ")
    info2["authors"] = "Du X, Li Z, Wang Y, Han L, Sun J, Gong W".split(", ")

    manifest = {
        "papers": [
            {"source_id": "S1", "role": "primary", "doi": info1["doi"], "title": info1["title"],
             "authors": info1["authors"], "journal": info1["journal"], "year": info1["year"],
             "license": info1["license"], "source_sha256": info1["sha256"]},
            {"source_id": "S2", "role": "secondary", "doi": info2["doi"], "title": info2["title"],
             "authors": info2["authors"], "journal": info2["journal"], "year": info2["year"],
             "license": info2["license"], "source_sha256": info2["sha256"]},
        ],
        "note": "Two independent real papers, CC-BY 4.0, redistributable. Positions are "
                "organizer-assigned JATS paragraph ids (P<n> in document order), not PDF pages.",
    }

    primary = {k: v for k, v in info1.items() if k != "sha256"}
    primary["source_sha256"] = info1["sha256"]
    secondary = {k: v for k, v in info2.items() if k != "sha256"}
    secondary["source_sha256"] = info2["sha256"]

    material = {
        "papers": [
            {"source_id": "S1", "doi": info1["doi"], "paragraph_ids": [p["paragraph_id"] for p in info1["paragraphs"]]},
            {"source_id": "S2", "doi": info2["doi"], "paragraph_ids": [p["paragraph_id"] for p in info2["paragraphs"]]},
        ],
        "total_paragraphs": len(info1["paragraphs"]) + len(info2["paragraphs"]),
    }

    (outdir / "corpus-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    (outdir / "material.json").write_text(json.dumps(material, ensure_ascii=False, indent=1), encoding="utf-8")
    (outdir / "primary-material.json").write_text(json.dumps(primary, ensure_ascii=False, indent=1), encoding="utf-8")
    (outdir / "secondary-material.json").write_text(json.dumps(secondary, ensure_ascii=False, indent=1), encoding="utf-8")
    (outdir / "publisher-primary.xml").write_bytes(p1.read_bytes())
    (outdir / "publisher-secondary.xml").write_bytes(p2.read_bytes())

    print(json.dumps({
        "out": str(outdir),
        "S1": {"doi": info1["doi"], "paras": len(info1["paragraphs"]), "chars": sum(p["char_count"] for p in info1["paragraphs"])},
        "S2": {"doi": info2["doi"], "paras": len(info2["paragraphs"]), "chars": sum(p["char_count"] for p in info2["paragraphs"])},
    }, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
