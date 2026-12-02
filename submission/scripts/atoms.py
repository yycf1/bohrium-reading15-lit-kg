"""Deterministic protected-atom extraction and bilingual preservation/relation verifier."""
from __future__ import annotations

import re
from typing import Any

from textnorm import expand_ligatures

# Citations: [1], [2, 3], [4-7], [4–7], (Devlin et al., 2019), Vaswani et al. (2017)
BRACKET_CIT_RE = re.compile(r"\[(\d+(?:\s*[,;\-–—]\s*\d+)*)\]")
AUTHOR_YEAR_PAREN_RE = re.compile(
    r"\(([A-Z][A-Za-z\-]+(?:\s+(?:et\s+al\.|and\s+[A-Z][A-Za-z\-]+|&\s+[A-Z][A-Za-z\-]+))?,?\s*(?:19|20)\d{2}[a-z]?(?:;\s*[A-Z][A-Za-z\-]+(?:\s+(?:et\s+al\.|and\s+[A-Z][A-Za-z\-]+|&\s+[A-Z][A-Za-z\-]+))?,?\s*(?:19|20)\d{2}[a-z]?)*)\)"
)
AUTHOR_YEAR_INLINE_RE = re.compile(
    r"\b([A-Z][A-Za-z\-]+(?:\s+et\s+al\.|\s+and\s+[A-Z][A-Za-z\-]+))\s*\(((?:19|20)\d{2}[a-z]?)\)"
)

# Cross-references: Figure 1, Fig. 2a, Table 3, Eq. (4), Section 3.2, Appendix A
# Strict case on single-letter IDs (must be uppercase + word boundary) to avoid matching prose like "algorithm constitute" or "section in"
CROSSREF_EN_RE = re.compile(
    r"\b(?i:Figures?|Figs?\.|Tables?|Tabs?\.|Equations?|Eqs?\.|Sections?|Secs?\.|Appendix|Appendices|Algorithm|Theorem|Lemma|Proposition)"
    r"\s*(?:\(([A-Z]?\d+(?:\.\d+)*[a-z]?)\)|([A-Z]?\d+(?:\.\d+)*[a-z]?)(?![A-Za-z0-9])|([A-Z])(?![A-Za-z0-9]))"
)
CROSSREF_LABEL_RE = re.compile(
    r"^(Figures?|Figs?\.|Tables?|Tabs?\.|Equations?|Eqs?\.|Sections?|Secs?\.|Appendix|Appendices|Algorithm|Theorem|Lemma|Proposition)",
    re.I,
)
CROSSREF_ZH_RE = re.compile(
    r"(图|表|公式|方程|式|第\s*[0-9A-Za-z.]+\s*[章节]|附录|算法|定理|引理)\s*\(?([A-Z]?\d+(?:\.\d+)*[a-z]?|[A-Z])?\)?"
)

# Equation number tags like (1), (2.3) at end of equation blocks
EQ_TAG_RE = re.compile(r"\((\d+(?:\.\d+)?)\)\s*$")

# Scientific notation and numbers with optional units
SCI_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9_])([+-]?\d+(?:\.\d+)?\s*(?:[×xX\*]\s*10\s*\^?\s*[\{\(\[]?[+-−-]?\d+[\}\)\]]?|[eE][+-]?\d+))"
)
UNIT_TOKENS = (
    r"%|％|°C|℃|°F|K|nm|μm|µm|um|mm|cm|km|mg|μg|µg|ug|kg|g|mL|μL|µL|uL|L|"
    r"ms|μs|µs|us|ns|ps|fs|Hz|kHz|MHz|GHz|THz|eV|keV|MeV|GeV|TeV|"
    r"Pa|kPa|MPa|GPa|mV|kV|V|mA|μA|µA|A|mW|kW|MW|GW|W|kJ|MJ|J|"
    r"mol|mmol|μmol|µmol|mM|μM|µM|nM|pM|M|bps|kbps|Mbps|Gbps|"
    r"KB|MB|GB|TB|PB|FLOPs|GFLOPs|TFLOPs|params|parameters|tokens|epochs|steps|layers|heads|bits|bytes|hrs?|hours?|mins?|minutes?|days?|weeks?|months?|years?"
)
NUM_WITH_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9_\[])([+-]?\d+(?:,\d{3})*(?:\.\d+)?)\s*(?:" + UNIT_TOKENS + r")(?![A-Za-z0-9_])"
)
BARE_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9_\[.])([+-]?\d+(?:,\d{3})*(?:\.\d+)?)(?![A-Za-z0-9_\]])"
)
UNIT_CAPTURE_RE = re.compile(
    r"(?<![A-Za-z0-9_\[])([+-]?\d+(?:,\d{3})*(?:\.\d+)?)\s*(" + UNIT_TOKENS + r")(?![A-Za-z0-9_])"
)
# P-values / inequalities like p < 0.001, r = 0.92, F1 = 88.5
STAT_RE = re.compile(r"\b([pPrRFtTzZ]|R2|R\^2|F1|AUC|BLEU|ROUGE)\s*([<>=≤≥≈])\s*([+-]?\d+(?:\.\d+)?)")
# Inline LaTeX math $...$
INLINE_TEX_RE = re.compile(r"\$([^$\n]{1,120})\$")

# Polarity / hedging / concession cues
EN_NEGATION_RE = re.compile(
    r"\b(not|no|never|neither|nor|without|cannot|can't|won't|don't|doesn't|didn't|"
    r"fails?\s+to|failed\s+to|unable\s+to|lack(?:s|ed|ing)?\s+of?|none|rarely|seldom|hardly|unlikely|absence\s+of)\b",
    re.I,
)
ZH_NEGATION_RE = re.compile(
    r"(不|无|未|没|没有|非|并非|不能|无法|未能|缺乏|缺少|缺失|从未|既不|很少|罕见|几乎不|不太可能|免于|无需|排除|否定|并不|不可|难以|尚未)"
)
EN_HEDGE_RE = re.compile(
    r"\b(may|might|could|suggests?|suggested|indicates?|indicated|appears?\s+to|seems?\s+to|"
    r"likely|potentially|possibly|approximately|roughly|tentatively|plausibly|presumed)\b",
    re.I,
)
EN_STRONG_CERTAINTY_RE = re.compile(
    r"\b(proves?|proved|proven|conclusively|definitely|certainly|undoubtedly|necessarily|guarantees?)\b",
    re.I,
)
ZH_OVERSTRONG_RE = re.compile(r"(证明|证实|确证|必然|一定|毫无疑问|绝对|确凿|必定|保证)")
EN_CONCESSION_RE = re.compile(
    r"\b(although|though|even\s+though|despite|in\s+spite\s+of|whereas|however|nevertheless|nonetheless|unless|except|only\s+if|provided\s+that|conversely)\b",
    re.I,
)
ZH_CONCESSION_RE = re.compile(
    r"(尽管|虽然|虽|即使|即便|然而|但是|但|不过|却|而|相反|相比之下|除非|除了|除|仅当|只有当|只要|前提是|无论|不管|依然|仍然)"
)

UNIT_ZH_EQUIV: dict[str, list[str]] = {
    "%": ["%", "％", "百分之"],
    "％": ["%", "％", "百分之"],
    "°C": ["°C", "℃", "摄氏度"],
    "℃": ["°C", "℃", "摄氏度"],
    "s": ["s", "秒"],
    "ms": ["ms", "毫秒"],
    "μs": ["μs", "µs", "us", "微秒"],
    "µs": ["μs", "µs", "us", "微秒"],
    "nm": ["nm", "纳米"],
    "μm": ["μm", "µm", "um", "微米"],
    "µm": ["μm", "µm", "um", "微米"],
    "mm": ["mm", "毫米"],
    "cm": ["cm", "厘米"],
    "km": ["km", "千米", "公里"],
    "m": ["m", "米"],
    "kg": ["kg", "千克", "公斤"],
    "g": ["g", "克"],
    "mg": ["mg", "毫克"],
    "μg": ["μg", "µg", "ug", "微克"],
    "mL": ["mL", "ml", "毫升"],
    "L": ["L", "升"],
    "hr": ["hr", "h", "小时"],
    "hrs": ["hrs", "h", "小时"],
    "hour": ["hour", "h", "小时"],
    "hours": ["hours", "h", "小时"],
    "min": ["min", "分钟"],
    "mins": ["mins", "分钟"],
    "minute": ["minute", "分钟"],
    "minutes": ["minutes", "分钟"],
    "day": ["day", "天", "日"],
    "days": ["days", "天", "日"],
    "week": ["week", "周", "星期"],
    "weeks": ["weeks", "周", "星期"],
    "month": ["month", "个月", "月"],
    "months": ["months", "个月", "月"],
    "year": ["year", "年"],
    "years": ["years", "年"],
    "layers": ["layers", "层"],
    "heads": ["heads", "头", "个头", "注意力头"],
    "epochs": ["epochs", "轮", "个epoch", "epoch"],
    "steps": ["steps", "步"],
    "tokens": ["tokens", "词元", "标记", "token"],
    "params": ["params", "参数"],
    "parameters": ["parameters", "参数"],
    "bits": ["bits", "比特", "位"],
    "bytes": ["bytes", "字节"],
}

CROSSREF_TYPE_MAP = {
    "fig": ("fig", ["图", "fig", "figure"]),
    "figure": ("fig", ["图", "fig", "figure"]),
    "figs": ("fig", ["图", "fig", "figure"]),
    "figures": ("fig", ["图", "fig", "figure"]),
    "table": ("table", ["表", "table", "tab"]),
    "tables": ("table", ["表", "table", "tab"]),
    "tab": ("table", ["表", "table", "tab"]),
    "tabs": ("table", ["表", "table", "tab"]),
    "eq": ("eq", ["式", "公式", "方程", "eq", "equation"]),
    "eqs": ("eq", ["式", "公式", "方程", "eq", "equation"]),
    "equation": ("eq", ["式", "公式", "方程", "eq", "equation"]),
    "equations": ("eq", ["式", "公式", "方程", "eq", "equation"]),
    "section": ("sec", ["节", "章", "部分", "sec", "section"]),
    "sections": ("sec", ["节", "章", "部分", "sec", "section"]),
    "sec": ("sec", ["节", "章", "部分", "sec", "section"]),
    "secs": ("sec", ["节", "章", "部分", "sec", "section"]),
    "appendix": ("app", ["附录", "appendix"]),
    "appendices": ("app", ["附录", "appendix"]),
    "algorithm": ("alg", ["算法", "algorithm"]),
    "theorem": ("thm", ["定理", "theorem"]),
    "lemma": ("lem", ["引理", "lemma"]),
    "proposition": ("prop", ["命题", "proposition"]),
}


def _strip_spans(text: str, spans: list[tuple[int, int]]) -> str:
    if not spans:
        return text
    chars = list(text)
    for a, b in spans:
        for i in range(max(0, a), min(len(chars), b)):
            chars[i] = " "
    return "".join(chars)


def extract_atoms(text: str, kind: str = "paragraph") -> dict[str, Any]:
    """Extract all protected atoms and relational cues from a source segment."""
    s = expand_ligatures(text or "")
    occupied: list[tuple[int, int]] = []

    citations: list[dict[str, Any]] = []
    for m in BRACKET_CIT_RE.finditer(s):
        citations.append({"kind": "bracket", "raw": m.group(0), "inner": m.group(1)})
        occupied.append(m.span())
    for m in AUTHOR_YEAR_PAREN_RE.finditer(s):
        citations.append({"kind": "author_year", "raw": m.group(0), "inner": m.group(1)})
        occupied.append(m.span())
    for m in AUTHOR_YEAR_INLINE_RE.finditer(s):
        citations.append({"kind": "author_year", "raw": m.group(0), "author": m.group(1), "year": m.group(2)})
        occupied.append(m.span())

    cross_refs: list[dict[str, Any]] = []
    for m in CROSSREF_EN_RE.finditer(s):
        lm = CROSSREF_LABEL_RE.match(m.group(0))
        kind_raw = (lm.group(1) if lm else "ref").rstrip(".").lower()
        ref_id = m.group(1) or m.group(2) or m.group(3) or ""
        # Single-letter ID only allowed for Appendix/Section/Table/Figure (e.g. Appendix A, Table S1), never "Algorithm A" noise
        if len(ref_id) == 1 and ref_id.isalpha() and kind_raw not in ("appendix", "appendices", "section", "sec", "table", "tab", "figure", "fig"):
            continue
        norm_type, _ = CROSSREF_TYPE_MAP.get(kind_raw, (kind_raw, [kind_raw]))
        cross_refs.append({"raw": m.group(0), "type": norm_type, "id": ref_id})
        occupied.append(m.span())

    formulas: list[str] = []
    for m in INLINE_TEX_RE.finditer(s):
        formulas.append(m.group(0))
        occupied.append(m.span())

    eq_tags: list[str] = []
    if kind == "equation":
        m = EQ_TAG_RE.search(s)
        if m:
            eq_tags.append(f"({m.group(1)})")
            occupied.append(m.span())

    masked = _strip_spans(s, occupied)

    sci_numbers: list[str] = []
    sci_spans: list[tuple[int, int]] = []
    for m in SCI_NUM_RE.finditer(masked):
        sci_numbers.append(m.group(1).strip())
        sci_spans.append(m.span())
    masked_no_sci = _strip_spans(masked, sci_spans)

    units: list[dict[str, str]] = []
    unit_spans: list[tuple[int, int]] = []
    for m in UNIT_CAPTURE_RE.finditer(masked_no_sci):
        units.append({"value": m.group(1), "unit": m.group(2), "raw": m.group(0).strip()})
        unit_spans.append(m.span())

    # Bare numbers (excluding citations, cross-refs, scientific notation, and leading section heading numbers)
    numbers: list[str] = []
    seen_num: set[str] = set()
    for m in BARE_NUM_RE.finditer(masked_no_sci):
        num = m.group(1)
        # Skip single-digit section prefixes at start of headings like "3.2 Attention"
        if kind == "heading" and m.start() < 6:
            continue
        # Skip 4-digit years already captured in citations
        if re.match(r"^(?:19|20)\d{2}$", num) and any(num in c["raw"] for c in citations):
            continue
        if num not in seen_num:
            seen_num.add(num)
            numbers.append(num)

    stats: list[str] = [m.group(0) for m in STAT_RE.finditer(s)]

    negations = sorted({m.group(0).lower() for m in EN_NEGATION_RE.finditer(s)})
    hedges = sorted({m.group(0).lower() for m in EN_HEDGE_RE.finditer(s)})
    strong_certs = sorted({m.group(0).lower() for m in EN_STRONG_CERTAINTY_RE.finditer(s)})
    concessions = sorted({m.group(0).lower() for m in EN_CONCESSION_RE.finditer(s)})

    return {
        "citations": citations,
        "cross_refs": cross_refs,
        "eq_tags": eq_tags,
        "formulas": formulas,
        "sci_numbers": sci_numbers,
        "units": units,
        "numbers": numbers,
        "stats": stats,
        "negations": negations,
        "hedges": hedges,
        "strong_certs": strong_certs,
        "concessions": concessions,
    }


def _norm_number_forms(num: str) -> list[str]:
    clean = num.replace(",", "").strip()
    forms = [num, clean]
    # Also handle Chinese wan/yi if exact integer multiple (e.g., 10,000 -> 1万)
    try:
        val = float(clean)
        if clean.isdigit() and int(clean) >= 10000 and int(clean) % 10000 == 0:
            forms.append(f"{int(clean) // 10000}万")
        if abs(val) < 1 and clean.startswith("0."):
            forms.append(clean[1:])  # .05
    except ValueError:
        pass
    return list(dict.fromkeys(forms))


def _number_present(num: str, target: str) -> bool:
    t_norm = target.replace("，", ",").replace("％", "%").replace("−", "-")
    t_nocomma = re.sub(r"(?<=\d),(?=\d{3}\b)", "", t_norm)
    for form in _norm_number_forms(num):
        pat = r"(?<![0-9.])" + re.escape(form) + r"(?![0-9])"
        if re.search(pat, t_norm) or re.search(pat, t_nocomma):
            return True
    return False


def _sci_present(sci: str, target: str) -> bool:
    t_norm = target.replace("×", "x").replace("∗", "*").replace("−", "-").replace(" ", "")
    m = re.match(r"([+-]?\d+(?:\.\d+)?)\s*(?:[×xX\*]\s*10\s*\^?\s*[\{\(\[]?([+-−-]?\d+)|[eE]([+-]?\d+))", sci)
    if not m:
        return sci.replace(" ", "") in t_norm
    mant = m.group(1)
    exp = (m.group(2) or m.group(3) or "").replace("−", "-")
    exp_clean = exp.lstrip("+")
    # Accept mant×10^exp, mant*10^exp, mant e exp, or expanded decimal if small exponent
    candidates = [
        f"{mant}x10^{exp_clean}",
        f"{mant}x10^{{{exp_clean}}}",
        f"{mant}*10^{exp_clean}",
        f"{mant}e{exp_clean}",
        f"{mant}E{exp_clean}",
        f"{mant}×10^{exp_clean}".replace("×", "x"),
    ]
    if any(c in t_norm for c in candidates):
        return True
    # Superscript exponent check (e.g., 10⁻⁴)
    sup_map = str.maketrans("-0123456789", "⁻⁰¹²³⁴⁵⁶⁷⁸⁹")
    sup_exp = exp_clean.translate(sup_map)
    if f"{mant}x10{sup_exp}" in t_norm or (mant in t_norm and exp_clean in t_norm and "10" in t_norm):
        return True
    return False


def _citation_present(cit: dict[str, Any], target: str) -> bool:
    if cit["kind"] == "bracket":
        inner = re.sub(r"\s+", "", cit["inner"]).replace("–", "-").replace("—", "-")
        t_clean = re.sub(r"\s+", "", target).replace("–", "-").replace("—", "-").replace("［", "[").replace("］", "]").replace("，", ",")
        if f"[{inner}]" in t_clean:
            return True
        # Check individual numbers inside bracket exist in bracketed form
        nums = re.findall(r"\d+", inner)
        return bool(nums) and all(re.search(r"\[[^\]]*\b" + n + r"\b[^\]]*\]", t_clean) for n in nums)
    # author_year
    raw = cit["raw"]
    years = re.findall(r"(?:19|20)\d{2}[a-z]?", raw)
    authors = re.findall(r"[A-Z][A-Za-z\-]{2,}", raw)
    authors = [a for a in authors if a.lower() not in {"and", "the"}]
    return all(y in target for y in years) and (not authors or any(a.lower() in target.lower() for a in authors))


def _crossref_present(xref: dict[str, Any], target: str) -> bool:
    tid = re.escape(xref["id"])
    _, cues = CROSSREF_TYPE_MAP.get(xref["type"], (xref["type"], [xref["type"]]))
    cue_pat = "|".join(re.escape(c) for c in cues)
    # Require cue and identifier to appear adjacent (e.g., "表 3", "Table 3", "第 3.2 节", "公式 (4)")
    adj_pat = (
        r"(?:(?:" + cue_pat + r")\.?\s*(?:第\s*)?[\(（]?" + tid + r"[\)）]?(?![A-Za-z0-9.]))|"
        r"(?:第\s*" + tid + r"\s*(?:" + cue_pat + r"))"
    )
    return bool(re.search(adj_pat, target, re.I))


def _unit_present(unit_item: dict[str, str], target: str) -> bool:
    val = unit_item["value"]
    u = unit_item["unit"]
    if not _number_present(val, target):
        return False
    equivs = UNIT_ZH_EQUIV.get(u, [u, u.replace("μ", "µ"), u.replace("µ", "μ")])
    t_low = target.lower()
    for eq in equivs:
        if eq.lower() in t_low:
            return True
    return False


def verify_segment_atoms(
    source_text: str,
    target_text: str,
    atoms: dict[str, Any] | None = None,
    kind: str = "paragraph",
    direction: str = "en2zh",
) -> dict[str, Any]:
    """Compare extracted source atoms and relational cues against target translation."""
    if atoms is None:
        atoms = extract_atoms(source_text, kind=kind)
    tgt = expand_ligatures(target_text or "")

    checks_total = 0
    checks_passed = 0
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    # 1. Citations
    for cit in atoms.get("citations", []):
        checks_total += 1
        if _citation_present(cit, tgt):
            checks_passed += 1
        else:
            errors.append({"type": "citation_missing", "expected": cit["raw"]})

    # 2. Cross-references
    for xref in atoms.get("cross_refs", []):
        checks_total += 1
        if _crossref_present(xref, tgt):
            checks_passed += 1
        else:
            errors.append({"type": "crossref_missing", "expected": xref["raw"]})

    # 3. Equation number tags
    for tag in atoms.get("eq_tags", []):
        checks_total += 1
        tag_alt = tag.replace("(", "（").replace(")", "）")
        if tag in tgt or tag_alt in tgt:
            checks_passed += 1
        else:
            errors.append({"type": "eq_tag_missing", "expected": tag})

    # 4. Scientific notation
    for sci in atoms.get("sci_numbers", []):
        checks_total += 1
        if _sci_present(sci, tgt):
            checks_passed += 1
        else:
            errors.append({"type": "sci_number_mismatch", "expected": sci})

    # 5. Units (value + unit)
    unit_values: set[str] = set()
    for u_item in atoms.get("units", []):
        checks_total += 1
        unit_values.add(u_item["value"])
        if _unit_present(u_item, tgt):
            checks_passed += 1
        else:
            errors.append({"type": "unit_or_value_mismatch", "expected": u_item["raw"]})

    # 6. Bare numbers (not already checked via units)
    for num in atoms.get("numbers", []):
        if num in unit_values:
            continue
        checks_total += 1
        if _number_present(num, tgt):
            checks_passed += 1
        else:
            errors.append({"type": "number_missing", "expected": num})

    # 7. Relation / polarity / hedging cues (EN->ZH)
    if direction == "en2zh" and kind not in ("reference", "equation", "image_formula", "image_table"):
        if atoms.get("negations") and not ZH_NEGATION_RE.search(tgt):
            warnings.append({
                "type": "negation_review",
                "source_cues": atoms["negations"],
                "message": "Source contains negation cue(s) but no standard Chinese negation marker was detected.",
            })
        if atoms.get("hedges") and not atoms.get("strong_certs") and ZH_OVERSTRONG_RE.search(tgt):
            matched_strong = sorted(set(ZH_OVERSTRONG_RE.findall(tgt)))
            warnings.append({
                "type": "hedge_strengthened",
                "source_cues": atoms["hedges"],
                "target_cues": matched_strong,
                "message": "Source uses hedged/tentative phrasing while target uses strong certainty marker(s).",
            })
        if atoms.get("concessions") and not ZH_CONCESSION_RE.search(tgt):
            warnings.append({
                "type": "concession_review",
                "source_cues": atoms["concessions"],
                "message": "Source contains concessive/contrastive/conditional cue(s); verify logical relation in target.",
            })

    return {
        "checks_total": checks_total,
        "checks_passed": checks_passed,
        "errors": errors,
        "warnings": warnings,
    }
