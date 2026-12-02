"""Corpus ingestion for literature knowledge-graph construction.

Reads the reading15-style input pack (corpus-manifest.json + material.json +
primary-material.json + secondary-material.json, or plain paragraphs JSON),
indexes every paragraph with (source_id, paragraph_id), mines entity
candidates (datasets, methods, genes, diseases, metrics, software, drugs)
with per-mention evidence, and writes a skeleton result.json matching the
case output_contract. All detection is deterministic script work; the model
only makes judgment calls on ambiguous candidates.

Usage:
  python kg_ingest.py --input <input-dir-or-case.json> --out <work-dir> \
                      [--result-out /app/output/result.json]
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

# offline gene-symbol whitelist (HGNC-validated, see references/gene-symbols.md)
_WHITELIST_DOC = (SCRIPT_DIR.parent / "references" / "gene-symbols.md")
AMBIGUOUS_SYMBOLS = {"MS", "PC", "IV", "CA", "CD8", "II", "III", "SD", "RNA", "DNA"}


def load_gene_whitelist() -> set[str]:
    """Parse the whitelist section of references/gene-symbols.md."""
    try:
        text = _WHITELIST_DOC.read_text(encoding="utf-8")
        section = re.search(r"## 白名单（\d+ 个高置信符号）\n(.*?)\n##", text, re.S)
        if section:
            return {tok for tok in section.group(1).split() if re.fullmatch(r"[A-Z0-9-]+", tok)}
    except Exception:
        pass
    return set()


GENE_WHITELIST = load_gene_whitelist()

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

KNOWN_INPUT_FILES = [
    "corpus-manifest.json", "material.json", "primary-material.json",
    "secondary-material.json", "publisher-primary.xml", "publisher-secondary.xml",
]

# ---------------------------------------------------------------- contract ---

def extract_contract_fields(case: dict[str, Any]) -> list[str]:
    """Pull required output fields from case.json, tolerating several shapes."""
    oc = case.get("output_contract") or case.get("contract") or {}
    if isinstance(oc, str):
        try:
            oc = json.loads(oc)
        except Exception:
            return []
    if isinstance(oc, list):
        return [str(x) for x in oc]
    if isinstance(oc, dict):
        req = oc.get("required") or oc.get("required_fields") or oc.get("fields")
        if isinstance(req, list):
            return [str(x) for x in req]
        if isinstance(oc.get("properties"), dict):
            return list(oc["properties"].keys())
        if isinstance(req, dict):
            return list(req.keys())
    return []


def skeleton_result(case_id: str, fields: list[str], status: str, reason: str,
                    sources: list[dict[str, Any]]) -> dict[str, Any]:
    res: dict[str, Any] = {
        "case_id": case_id,
        "status": status,
        "status_reason": reason,
        "knowledge_graph": {"nodes": [], "edges": [], "queries": []},
        "entity_alignment": {"merged": [], "kept_separate": [], "conflicts": []},
        "sources": sources,
        "anomalies_and_issues": [],
        "uncertainty": [],
        "change_records": [{"step": "ingest", "note": reason}],
    }
    for f in fields:
        if f not in res:
            res[f] = None
            res.setdefault("_contract_field_notes", []).append(
                f"{f}: present but pending; fill per task.md semantics")
    return res

# ------------------------------------------------------------------ mining ---

GENE_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]{1,11}(?:[-][A-Za-z0-9]+)?)(?![a-z])")
# uppercase tokens 2-12 chars; gene plausibility filtered by stopwords

NOT_GENE = {
    "THE", "AND", "FOR", "WITH", "FROM", "THIS", "THAT", "WHEN", "WHERE", "WHICH",
    "RNA", "DNA", "PBS", "DMSO", "DAPI", "DEPC", "FBS", "SDS", "TBS", "TCEP",
    "USA", "UK", "EU", "WHO", "TCGA", "GTEx", "GEO", "CGGA", "PDB", "HPA",
    "LGG", "GBM", "IDH", "WHO", "OS", "PFS", "HR", "CI", "AUC", "ROC",
    "KM", "RFS", "DSS", "WGCNA", "GO", "KEGG", "GSEA", "GSVA", "DEG", "DEGs",
    "TME", "CAF", "CAFs", "ICB", "PDAC", "LGA", "TERT", "TSS", "TAT",
}

DATASET_HINTS = {
    "TCGA": "TCGA", "CGGA": "CGGA", "GEO": "GEO", "GTEx": "GTEx",
    "TCIA": "TCIA", "ICGC": "ICGC", "ArrayExpress": "ArrayExpress",
    "Human Protein Atlas": "HPA", "HPA": "HPA", "scRNA-seq atlas": "other",
    "DepMap": "DepMap", "SRA": "SRA", "EGAS": "EGA",
    "REMBRANDT": "REMBRANDT", "PACA-AU": "PACA-AU", "GDC": "GDC",
}

# accession-style dataset ids: GSE12345 (>=4 digits), E-MTAB-1234, TCGA-XX, phs000123
ACCESSION_RE = re.compile(
    r"(?<![A-Za-z0-9])((?:GSE\d{4,}|EGAS\d{6,}|E-MTAB-\d{3,6}|TCGA-[A-Z]{2,4}|PACA-AU|phs\d{6}))(?![A-Za-z0-9])")

METHOD_HINTS = [
    "Kaplan-Meier", "Cox regression", "Cox proportional hazard", "LASSO",
    "univariate Cox", "multivariate Cox", "WGCNA", "ssGSEA", "GSVA", "GSEA",
    "differential expression", "DESeq", "edgeR", "limma", "Seurat",
    "Wilcoxon", "Mann-Whitney", "t-test", "chi-square", "log-rank",
    "weighted gene co-expression", "timeROC", "survival ROC", "PCA",
    "time-dependent ROC", "time-dependent receiver operating characteristic",
    "harmony integration", "CellChat", "NicheNet", "GEO2R", "Mime",
    "random survival forest", "gradient boosting machine", "stepwise Cox",
    "CoxBoost", "Lasso + CoxBoost", "LASSO", "quantile normalization",
    "principal component", "single-cell RNA-seq", "scRNA-seq", "bulk RNA-seq",
    "quantile normalization", "Pearson", "Spearman", "false discovery rate",
    "Benjamini", "FDR", "BH correction", "UMAP", "t-SNE", "harmony integration",
    "CellChat", "NicheNet", "transwell", "wound healing", "CCK-8", "EDU",
    "RT-qPCR", "immunofluorescence", "immunohistochemistry", "western blot",
    "conditioned medium", "flow cytometry", "ESTIMATE", "CIBERSORT",
    "TIMER", "xCell", "MCP-counter", "oncoPredict", "pRRophetic",
]

SOFTWARE_HINTS = {
    "R": "R", "Python": "Python", "Seurat": "Seurat", "CellChat": "CellChat",
    "edgeR": "edgeR", "limma": "limma", "SPSS": "SPSS", "GraphPad": "GraphPad",
    "ImageJ": "ImageJ", "Cytoscape": "Cytoscape", "glmnet": "glmnet",
    "survival": "R survival", "timeROC": "timeROC", "clusterProfiler": "clusterProfiler",
}

DRUG_HINTS = ["temozolomide", "TMZ", "doxorubicin", "gemcitabine", "5-fluorouracil",
              "oxaliplatin", "paclitaxel", "cisplatin", "imatinib", "erlotinib",
              "nivolumab", "pembrolizumab", "atezolizumab", "durvalumab",
              "ipilimumab", "bevacizumab", "cetuximab", "trametinib", "selumetinib"]

DISEASE_RE = re.compile(
    r"(?<![A-Za-z])(astrocytoma|glioma|glioblastoma|oligodendroglioma|pancrea[s]?tic ductal adenocarcinoma|"
    r"PDAC|adenocarcinoma|melanoma|breast cancer|lung cancer|colorectal cancer|low-grade astrocytoma|"
    r"high-grade astrocytoma|IDH-wildtype|IDH-mutant)(?![A-Za-z])", re.I)

METRIC_RE = re.compile(
    r"(?<![A-Za-z])(hazard ratio|overall survival|progression-free survival|disease-free survival|"
    r"overall response rate|progression-free survival rate|median survival|median overall survival|"
    r"5-year survival|AUC|area under the curve|concordance index|C-index|p-value|P value|p < |P < |"
    r"confidence interval|95% confidence interval|risk score|IC50|half maximal inhibitory concentration|"
    r"immune score|stromal score|ESTIMATE score|肿瘤纯度|风险评分)(?![A-Za-z])", re.I)


def _norm_form(s: str) -> str:
    return normalize_whitespace(s)


METHOD_LOWER = {m.lower() for m in METHOD_HINTS}
SOFTWARE_LOWER = {s.lower() for s in SOFTWARE_HINTS}


def mine_candidates(paragraphs: list[dict[str, Any]], source_id: str) -> list[dict[str, Any]]:
    """Mine entity candidates per paragraph. Deterministic, script-only."""
    out: list[dict[str, Any]] = []

    def add(kind: str, surface: str, pid: str, sentence: str, extra: dict | None = None):
        text = _norm_form(surface)
        if not text or len(text) < 2:
            return
        rec = {
            "type": kind, "surface_form": text, "source_id": source_id,
            "paragraph_id": pid, "sentence": sentence[:400],
        }
        if extra:
            rec.update(extra)
        out.append(rec)

    for p in paragraphs:
        pid = p["paragraph_id"]
        paragraph_text = p["text"]
        sents = split_sentences(paragraph_text)
        for sent in sents:
            low = sent.lower()
            # datasets: named databases + accession-style ids (GSE…/E-MTAB…)
            for hint, canon in DATASET_HINTS.items():
                if re.search(r"(?<![A-Za-z])" + re.escape(hint) + r"(?![a-z])", sent):
                    add("dataset", hint, pid, sent, {"canonical_hint": canon})
            for m in ACCESSION_RE.finditer(sent):
                acc = m.group(1)
                # GSEA/ssGSEA are methods, not accessions
                if acc.upper() in ("GSEA", "SSGSEA", "GSE"):
                    continue
                add("dataset", acc, pid, sent, {"canonical_hint": "accession"})
            # methods
            for hint in METHOD_HINTS:
                if re.search(r"(?<![A-Za-z])" + re.escape(hint) + r"(?![A-Za-z])", sent, re.I):
                    add("method", hint, pid, sent)
            # software
            for hint, canon in SOFTWARE_HINTS.items():
                if re.search(r"(?<![A-Za-z])" + re.escape(hint) + r"(?![a-z0-9])", sent) and len(hint) > 1:
                    add("software", hint, pid, sent, {"canonical_hint": canon})
            # drugs
            for d in DRUG_HINTS:
                if re.search(r"(?<![A-Za-z])" + re.escape(d) + r"(?![A-Za-z])", sent, re.I):
                    add("drug", d, pid, sent)
            # diseases
            for m in DISEASE_RE.finditer(sent):
                add("disease", m.group(), pid, sent)
            # metrics
            for m in METRIC_RE.finditer(sent):
                add("metric", m.group(), pid, sent)
            # gene-like uppercase tokens
            for m in GENE_RE.finditer(sent):
                tok = m.group(1)
                if tok in NOT_GENE or len(tok) < 2:
                    continue
                if tok.isdigit():
                    continue
                # skip tokens already captured as method/software/dataset/drug this sentence
                if any(c["type"] != "gene_candidate" and c["surface_form"].lower() == tok.lower()
                       and c["paragraph_id"] == pid for c in out[-24:]):
                    continue
                # skip tokens that match any known method/software name (case-insensitive)
                if tok.lower() in METHOD_LOWER or tok.lower() in SOFTWARE_LOWER:
                    continue
                # plausibility: letters dominate, not all vowels, appears in gene-ish context
                letters = sum(c.isalpha() for c in tok)
                if letters < 2:
                    continue
                if tok in GENE_WHITELIST:
                    add("gene", tok, pid, sent,
                        {"validation": "hgnc_offline_whitelist"})
                elif tok in AMBIGUOUS_SYMBOLS:
                    add("gene_candidate", tok, pid, sent,
                        {"ambiguous": True,
                         "note": "symbol exists in HGNC but is also a common abbreviation; judge by sentence context"})
                else:
                    add("gene_candidate", tok, pid, sent)
    return out


# ----------------------------------------------------------------- loading ---

def _safe_load_json(path: Path, anomalies: list[dict[str, Any]]) -> Any | None:
    """json.loads with honest anomaly reporting on failure."""
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception as exc:
        anomalies.append({"category": "unparseable_file", "detail": f"{path.name}: {exc}"})
        return None


def _normalize_paragraphs(raw: Any, title: str, anomalies: list[dict[str, Any]],
                          start_pid: int = 1) -> list[dict[str, Any]]:
    """Coerce any paragraphs shape into the canonical list-of-dicts form.

    Accepts: list of dicts, list of strings, dict keyed by paragraph_id,
    dict with numeric keys. Records honest anomalies for anything unusable.
    """
    out: list[dict[str, Any]] = []
    if isinstance(raw, dict):
        # dict keyed by paragraph_id (organizer variant): sort keys naturally.
        # values may be plain strings OR {text: ...} objects.
        def key_sort(k):
            m = re.match(r"P?(\d+)", str(k))
            return (0, int(m.group(1))) if m else (1, str(k))
        items = sorted(raw.items(), key=lambda kv: key_sort(kv[0]))
        raw = [{"paragraph_id": str(k),
                "text": (v.get("text") if isinstance(v, dict) else v),
                "section": (v.get("section") if isinstance(v, dict) else "")}
               for k, v in items]
    if not isinstance(raw, list):
        anomalies.append({"category": "input_malformed",
                          "detail": f"{title}: paragraphs is {type(raw).__name__}, expected list/dict"})
        return out
    n = start_pid
    for i, item in enumerate(raw):
        if isinstance(item, dict):
            text = item.get("text") or item.get("content") or ""
            pid = item.get("paragraph_id") or item.get("id") or f"P{n}"
            if not isinstance(text, str) or not text.strip():
                anomalies.append({"category": "input_malformed",
                                  "detail": f"{title}: paragraph {pid} has no usable text"})
                continue
            out.append({"paragraph_id": str(pid), "section": item.get("section") or "",
                        "text": normalize_whitespace(text)})
        elif isinstance(item, str) and item.strip():
            out.append({"paragraph_id": f"P{n}", "section": "", "text": normalize_whitespace(item)})
        else:
            anomalies.append({"category": "input_malformed",
                              "detail": f"{title}: paragraph #{i} is {type(item).__name__}, skipped"})
        n += 1
    return out


def load_input(input_spec: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (manifest, papers, all_paragraphs, anomalies).

    Tolerates: reading15 pack dir, a dir of arbitrary text/JSON files,
    a case.json with inline material, or a single paragraphs JSON file.
    """
    spec = Path(input_spec)
    anomalies: list[dict[str, Any]] = []
    papers: list[dict[str, Any]] = []
    manifest: dict[str, Any] = {"papers": []}

    if spec.is_file() and spec.suffix == ".json":
        data = _safe_load_json(spec, anomalies)
        if data is None:
            return manifest, papers, [], anomalies
        if isinstance(data, list) and data and all(isinstance(x, str) for x in data):
            paras = _normalize_paragraphs(data, spec.name, anomalies)
            if paras:
                papers.append({"source_id": "S1", "doi": None, "title": spec.name, "paragraphs": paras})
                manifest["papers"].append({"source_id": "S1", "origin": str(spec)})
            return manifest, papers, [dict(p, source_id="S1") for p in paras], anomalies
        if isinstance(data, dict) and "paragraphs" in data:
            paras = _normalize_paragraphs(data.get("paragraphs"), spec.name, anomalies)
            if paras:
                papers.append({**data, "paragraphs": paras, "source_id": data.get("source_id", "S1")})
                manifest["papers"].append({"source_id": "S1", "origin": str(spec)})
            return manifest, papers, [dict(p, source_id="S1") for p in paras], anomalies
        if isinstance(data, dict) and ("output_contract" in data or "case_id" in data):
            # case.json: material may be inline or referenced
            mat_dir = spec.parent
            return load_input(str(mat_dir)) if mat_dir != spec else (manifest, papers, [], anomalies)
        anomalies.append({"category": "unrecognized_input", "detail": f"{spec} is JSON but no paragraphs; treated as opaque"})
        return manifest, papers, [], anomalies

    if not spec.exists():
        return (manifest, papers, [],
                [{"category": "source_unavailable", "detail": f"input path does not exist: {spec}"}])

    # directory: look for the reading15 pack first
    files = {f.name: f for f in spec.iterdir() if f.is_file()}
    if "corpus-manifest.json" in files and "material.json" in files:
        m = _safe_load_json(files["corpus-manifest.json"], anomalies)
        if isinstance(m, dict):
            manifest = m
        for name, sid in (("primary-material.json", "S1"), ("secondary-material.json", "S2")):
            if name in files:
                data = _safe_load_json(files[name], anomalies)
                if isinstance(data, dict):
                    paras = _normalize_paragraphs(data.get("paragraphs"), name, anomalies)
                    if paras:
                        data.setdefault("source_id", sid)
                        data["paragraphs"] = paras
                        papers.append(data)
                elif data is not None:
                    anomalies.append({"category": "input_malformed",
                                      "detail": f"{name}: expected object, got {type(data).__name__}"})
        # B3: pack with only material.json (paragraphs live there, no primary/secondary split)
        if not papers and isinstance((m2 := _safe_load_json(files["material.json"], anomalies)), dict):
            for i, p in enumerate(m2.get("papers") or []):
                paras = _normalize_paragraphs(p.get("paragraphs"), f"material.json[{i}]", anomalies)
                if paras:
                    papers.append({"source_id": p.get("source_id") or f"S{i+1}",
                                   "doi": p.get("doi"), "title": p.get("title") or "material.json",
                                   "paragraphs": paras})
    else:
        # generic: each .json with paragraphs, or .txt/.md files as paper body
        idx = 0
        for f in sorted(files.values()):
            if f.name == "case.json":
                continue  # never treat the case file as a paper
            if f.suffix == ".json":
                data = _safe_load_json(f, anomalies)
                if data is None:
                    continue
                if isinstance(data, dict) and "paragraphs" in data:
                    paras = _normalize_paragraphs(data.get("paragraphs"), f.name, anomalies)
                    if paras:
                        idx += 1
                        data.setdefault("source_id", f"S{idx}")
                        data["paragraphs"] = paras
                        papers.append(data)
                    continue
                # a list of strings -> one paper, paragraphs by order
                if isinstance(data, list) and data and all(isinstance(x, str) for x in data):
                    paras = _normalize_paragraphs(data, f.name, anomalies)
                    if paras:
                        idx += 1
                        papers.append({"source_id": f"S{idx}", "doi": None, "title": f.name,
                                       "paragraphs": paras})
                        continue
                anomalies.append({"category": "unrecognized_file",
                                  "detail": f"{f.name}: JSON without usable paragraphs, skipped"})
            elif f.suffix in (".txt", ".md"):
                raw = f.read_text(encoding="utf-8-sig", errors="replace")
                paras = [normalize_whitespace(x) for x in re.split(r"\n\s*\n", raw) if len(normalize_whitespace(x)) > 30]
                if not paras:
                    anomalies.append({"category": "empty_or_binary_file", "detail": f"{f.name}: no usable text"})
                    continue
                idx += 1
                papers.append({
                    "source_id": f"S{idx}", "doi": None, "title": f.name,
                    "paragraphs": [{"paragraph_id": f"P{i+1}", "section": "", "text": t}
                                   for i, t in enumerate(paras)],
                })
            else:
                anomalies.append({"category": "unsupported_format", "detail": f"{f.name}: skipped (not text/JSON)"})

    all_paras: list[dict[str, Any]] = []
    for pp in papers:
        for para in pp.get("paragraphs", []):
            all_paras.append({**para, "source_id": pp["source_id"]})
    if not papers:
        anomalies.append({"category": "source_unavailable",
                          "detail": "no readable papers found in input; nothing to build a graph from"})
    return manifest, papers, all_paras, anomalies


def _hgnc_online_validate(candidates: list[dict[str, Any]], timeout: int = 15) -> tuple[set[str], list[str]]:
    """Exact-match validate unique gene_candidate symbols via HGNC REST; returns (valid, errors)."""
    import urllib.request
    symbols = sorted({c["surface_form"] for c in candidates if c["type"] == "gene_candidate"})
    valid: set[str] = set()
    errors: list[str] = []
    for g in symbols:
        try:
            req = urllib.request.Request(
                "https://rest.genenames.org/search/" + urllib.parse.quote(g),
                headers={"Accept": "application/json", "User-Agent": "lit-kg-align/1.0"})
            d = json.loads(urllib.request.urlopen(req, timeout=timeout).read())
            if any(doc.get("symbol") == g for doc in d.get("response", {}).get("docs", [])):
                valid.add(g)
        except Exception as exc:
            errors.append(f"{g}: {exc}")
    return valid, errors


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", required=True, help="input dir (reading15 pack / generic corpus) or case.json")
    ap.add_argument("--out", required=True, help="work directory, e.g. /app/work/kg")
    ap.add_argument("--result-out", help="optional path to also write skeleton result.json now")
    ap.add_argument("--case", help="optional case.json to read output_contract from")
    ap.add_argument("--hgnc-online", action="store_true",
                    help="re-validate gene candidates against the HGNC REST API (needs network); "
                         "offline whitelist is used otherwise")
    args = ap.parse_args()

    work = Path(args.out)
    work.mkdir(parents=True, exist_ok=True)

    manifest, papers, all_paras, anomalies = load_input(args.input)

    case_data: dict[str, Any] = {}
    case_path = Path(args.case) if args.case else None
    if case_path and case_path.exists():
        try:
            loaded = json.loads(case_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(loaded, dict):
                case_data = loaded
            else:
                anomalies.append({"category": "case_unexpected_shape",
                                  "detail": f"{case_path.name}: expected object, got {type(loaded).__name__}"})
        except Exception as exc:
            anomalies.append({"category": "case_unparseable", "detail": str(exc)})
    elif Path(args.input).is_file() and Path(args.input).suffix == ".json":
        # maybe the input WAS the case.json
        try:
            loaded = json.loads(Path(args.input).read_text(encoding="utf-8", errors="replace"))
            if isinstance(loaded, dict):
                case_data = loaded
        except Exception:
            case_data = {}

    contract = extract_contract_fields(case_data) if case_data else []
    case_id = case_data.get("case_id") or "unknown"

    # candidate mining per paper
    candidates: list[dict[str, Any]] = []
    for pp in papers:
        candidates.extend(mine_candidates(pp.get("paragraphs", []), pp["source_id"]))

    # dedup candidates by (type, surface, source, paragraph, sentence-ish)
    seen: set[tuple] = set()
    deduped: list[dict[str, Any]] = []
    for c in candidates:
        key = (c["type"], c["surface_form"].lower(), c["source_id"], c["paragraph_id"],
               c["sentence"][:60])
        if key not in seen:
            seen.add(key)
            deduped.append(c)

    # optional online HGNC re-validation (replaces offline whitelist verdicts)
    online_note = None
    if args.hgnc_online:
        online_valid, online_errors = _hgnc_online_validate(deduped)
        if online_errors and not online_valid:
            online_note = f"hgnc_online failed ({len(online_errors)} errors, first: {online_errors[0]}); offline whitelist kept"
        else:
            promoted, demoted = 0, 0
            fresh: list[dict[str, Any]] = []
            for c in deduped:
                if c["type"] == "gene_candidate":
                    if c["surface_form"] in online_valid:
                        c = {**c, "type": "gene", "validation": "hgnc_online_exact"}
                        promoted += 1
                    elif c["surface_form"] in GENE_WHITELIST:
                        # whitelist said yes, HGNC says no -> trust HGNC
                        c = {**c, "validation": "offline_whitelist_overridden_by_online_reject"}
                        demoted += 1
                elif c["type"] == "gene":
                    if c["surface_form"] not in online_valid:
                        c = {**c, "type": "gene_candidate",
                             "validation": "offline_whitelist_overridden_by_online_reject"}
                        demoted += 1
                fresh.append(c)
            deduped = fresh
            online_note = (f"hgnc_online: {len(online_valid)} symbols exact-validated; "
                           f"{promoted} promoted, {demoted} demoted")

    # per-paper paragraph stats + integrity hashes for repeatability
    para_stats = {}
    for pp in papers:
        sid = pp["source_id"]
        texts = [p["text"] for p in pp.get("paragraphs", [])]
        para_stats[sid] = {
            "paragraphs": len(texts),
            "chars": sum(len(t) for t in texts),
            "corpus_sha256": hashlib.sha256("\n".join(texts).encode("utf-8")).hexdigest()[:16],
            "doi": pp.get("doi"),
        }

    sources_meta = []
    for pp in papers:
        sources_meta.append({
            "source_id": pp["source_id"], "doi": pp.get("doi"), "title": pp.get("title"),
            "authors": pp.get("authors"), "journal": pp.get("journal"), "year": pp.get("year"),
            "license": pp.get("license") or next((m.get("license") for m in manifest.get("papers", [])
                                                  if m.get("source_id") == pp.get("source_id")), None),
            "paragraph_count": len(pp.get("paragraphs", [])),
        })

    status = "pending"
    reason = f"ingested {len(papers)} papers, {len(all_paras)} paragraphs, {len(deduped)} entity candidates; graph not yet committed"
    if not papers:
        status = "cannot_answer"
        reason = "source unavailable: " + "; ".join(a["detail"] for a in anomalies) if anomalies else "no papers"
    elif anomalies:
        status = "partial"

    result = skeleton_result(case_id, contract, status, reason, sources_meta)
    result["anomalies_and_issues"] = anomalies

    (work / "index.json").write_text(json.dumps({
        "papers": sources_meta, "paragraph_stats": para_stats,
        "paragraph_count": len(all_paras),
        "contract_fields": contract,
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    (work / "candidates.json").write_text(
        json.dumps(deduped, ensure_ascii=False, indent=1), encoding="utf-8")
    (work / "paragraphs.json").write_text(
        json.dumps(all_paras, ensure_ascii=False, indent=1), encoding="utf-8")
    (work / "diagnostics.json").write_text(
        json.dumps({"anomalies": anomalies, "para_stats": para_stats}, ensure_ascii=False, indent=1),
        encoding="utf-8")

    if args.result_out:
        out = Path(args.result_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(out)

    n_by_type: dict[str, int] = {}
    for c in deduped:
        n_by_type[c["type"]] = n_by_type.get(c["type"], 0) + 1
    print(json.dumps({
        "status": status, "reason": reason,
        "papers": {pp["source_id"]: (pp.get("doi") or pp.get("title", "?")) for pp in papers},
        "paragraphs": len(all_paras), "paragraph_stats": para_stats,
        "candidates": len(deduped), "candidates_by_type": n_by_type,
        "hgnc_online": online_note,
        "gene_whitelist_size": len(GENE_WHITELIST),
        "anomalies": anomalies[:5],
        "next": "run `kg_io.py outline` for the paper map, then `kg_align.py` (already done if chained), then `kg_io.py propose` to draft nodes/edges",
    }, ensure_ascii=False, indent=1))
    return 0 if papers else 1


if __name__ == "__main__":
    raise SystemExit(main())
