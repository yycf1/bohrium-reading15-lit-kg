"""Text normalization, de-hyphenation, language detection, and sentence splitting."""
from __future__ import annotations

import re
from typing import Any

LIGATURES = {
    "\ufb00": "ff",
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\ufb03": "ffi",
    "\ufb04": "ffl",
    "\ufb05": "st",
    "\ufb06": "st",
}
_LIGATURE_RE = re.compile("[" + "".join(LIGATURES) + "]")
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
CJK_PUNCT_RE = re.compile(r"[\u3000-\u303f\uff00-\uffef]")
LATIN_RE = re.compile(r"[A-Za-z]")
GREEK_RE = re.compile(r"[\u0370-\u03ff]")
KANA_RE = re.compile(r"[\u3040-\u30ff]")
HANGUL_RE = re.compile(r"[\uac00-\ud7af]")
CYRILLIC_RE = re.compile(r"[\u0400-\u04ff]")
GARBLED_RE = re.compile(r"(\ufffd|\(cid:\d+\)|[\ue000-\uf8ff]|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f])")
_LINE_HYPHEN_RE = re.compile(r"(?<=[A-Za-z])[-\u00ad][ \t]*\r?\n[ \t]*(?=[a-z])")

HYPHEN_PREFIXES = {
    "non", "self", "cross", "multi", "semi", "fine", "state", "well", "long", "short",
    "high", "low", "large", "small", "real", "mid", "post", "anti", "auto", "two",
    "three", "single", "double", "zero", "few", "one", "end", "token", "sentence",
    "open", "closed", "weak", "strong", "full", "half", "deep", "wide", "scale",
    "context", "word", "character", "document", "human", "machine", "user", "model",
    "based", "layer", "image", "video", "speech", "object", "relation", "shared",
    "mixed", "joint", "mean", "sum", "top", "bottom", "left", "right", "first",
    "second", "third", "last", "next", "same", "specific", "fixed", "learned",
    "supervised", "unified", "forward", "backward", "input", "output", "warm", "cold",
    "soft", "hard", "batch", "weight", "sample", "pair", "chain", "table", "column",
    "value", "query", "mask", "feature", "vector", "sequence", "span", "task",
    "domain", "source", "target", "reference", "ground", "pseudo", "pre", "sub",
    "dot", "feed", "scaled", "position", "attention", "encoder", "decoder", "step",
    "time", "case", "data", "label", "class", "level", "phase", "stage", "rate",
    "point", "size", "length", "width", "depth", "order", "rank", "bound", "free",
    "aware", "driven", "guided", "aligned", "style", "wise", "fold", "way", "shot",
}

ABBREV_ENDINGS = (
    "Fig.", "Figs.", "Eq.", "Eqs.", "Tab.", "Sec.", "Secs.", "Ref.", "Refs.",
    "App.", "Vol.", "No.", "Nos.", "Dr.", "Mr.", "Ms.", "Prof.", "St.", "vs.",
    "etc.", "e.g.", "i.e.", "al.", "cf.", "approx.", "ca.", "resp.", "Inc.",
    "Ltd.", "Jr.", "Sr.", "Dept.", "Univ.", "Proc.", "Conf.", "Trans.", "Rev.",
)


def expand_ligatures(text: str) -> str:
    if not text:
        return ""
    return _LIGATURE_RE.sub(lambda m: LIGATURES[m.group()], text) if _LIGATURE_RE.search(text) else text


def normalize_whitespace(text: str) -> str:
    text = expand_ligatures(text)
    text = text.replace("\u00a0", " ").replace("\u200b", "")
    return re.sub(r"[ \t]+", " ", text).strip()


HYPHEN_SUFFIXES = {
    "to", "of", "in", "and", "or", "by", "based", "level", "wise", "free",
    "specific", "trained", "tuned", "driven", "like", "side", "scale", "term",
    "time", "order", "rate", "dimensional", "step", "way", "shot", "fold", "stage",
}

def repair_line_breaks(text: str, corpus: str | None = None) -> tuple[str, list[dict[str, Any]]]:
    """Join lines in a paragraph, repairing line-end syllable hyphens with corpus evidence."""
    joins: list[dict[str, Any]] = []
    lines = [ln.strip() for ln in expand_ligatures(text).splitlines() if ln.strip()]
    if not lines:
        return "", joins
    out = lines[0]
    for line in lines[1:]:
        # Keep wrapped URLs intact without inserting a space after '/'
        if out.endswith("/") and re.search(r"https?://\S+$", out):
            out += line
            continue
        if (out.endswith("-") or out.endswith("\u00ad")) and line[:1].islower():
            left_token = out.rsplit(" ", 1)[-1][:-1]
            right_token = line.split(" ", 1)[0]
            right_clean = re.sub(r"[^A-Za-z0-9\-].*$", "", right_token)
            hyphenated = f"{left_token}-{right_clean}"
            joined = f"{left_token}{right_clean}"
            if "-" in left_token or "-" in right_clean or (right_clean.lower() in HYPHEN_SUFFIXES and left_token.lower() not in {"un", "re", "in", "im", "dis", "mis", "de", "con", "pro", "com", "ex"}):
                keep = True
            elif corpus is not None and left_token and right_clean:
                h_cnt = len(re.findall(r"(?<![\w-])" + re.escape(hyphenated) + r"(?![\w-])", corpus, re.I))
                j_cnt = len(re.findall(r"(?<![\w-])" + re.escape(joined) + r"(?![\w-])", corpus, re.I))
                keep = h_cnt > j_cnt if (h_cnt or j_cnt) else left_token.lower() in HYPHEN_PREFIXES
            else:
                keep = left_token.lower() in HYPHEN_PREFIXES
            joins.append({
                "before": f"{left_token}- {right_clean}",
                "after": hyphenated if keep else joined,
                "kept_hyphen": keep,
            })
            out = out[:-1] + ("-" if keep else "") + line
        elif out and line and (CJK_RE.match(out[-1]) or CJK_PUNCT_RE.match(out[-1])) and CJK_RE.match(line[0]):
            out += line
        else:
            out += " " + line
    return re.sub(r"[ \t]+", " ", out).strip(), joins


def split_sentences(text: str) -> list[str]:
    """Rule-based sentence splitter aware of scientific abbreviations and CJK punctuation."""
    s = normalize_whitespace(text)
    if not s:
        return []
    # CJK-dominant text
    cjk_count = len(CJK_RE.findall(s))
    latin_count = len(LATIN_RE.findall(s))
    if cjk_count > latin_count * 0.6:
        parts = re.split(r"(?<=[。！？；])\s*", s)
        return [p.strip() for p in parts if p.strip()]

    # Latin-dominant text: split on . ? ! followed by space + uppercase/quote/bracket/digit, avoiding abbreviations
    sentences: list[str] = []
    start = 0
    n = len(s)
    i = 0
    while i < n:
        ch = s[i]
        if ch in ".?!":
            # Consume trailing closing quotes/parens/brackets/citations like `.[1]` or `.")`
            j = i + 1
            while j < n and s[j] in "\"')]}”’":
                j += 1
            # Check if followed by space (or end of string)
            if j == n:
                seg = s[start:j].strip()
                if seg:
                    sentences.append(seg)
                start = j
                break
            if s[j].isspace():
                # Check decimal number like 3.14 (handled since space follows) or abbreviation
                token_before = s[start : i + 1].rsplit(" ", 1)[-1]
                is_abbrev = False
                if ch == ".":
                    if any(token_before.endswith(ab) for ab in ABBREV_ENDINGS):
                        is_abbrev = True
                    elif re.match(r"^[A-Z]\.$", token_before):
                        is_abbrev = True
                    elif re.match(r"^[A-Za-z]\.[A-Za-z]\.$", token_before):
                        is_abbrev = True
                # Look ahead to next non-space char
                k = j
                while k < n and s[k].isspace():
                    k += 1
                next_ch = s[k] if k < n else ""
                if not is_abbrev and (next_ch.isupper() or next_ch in "\"'“‘([" or CJK_RE.match(next_ch)):
                    seg = s[start:j].strip()
                    if seg:
                        sentences.append(seg)
                    start = k
                    i = k
                    continue
        i += 1
    tail = s[start:].strip()
    if tail:
        sentences.append(tail)
    return sentences


def detect_language_profile(text: str) -> dict[str, Any]:
    """Detect script/language composition and mixed-language spans."""
    s = expand_ligatures(text or "")
    cjk = len(CJK_RE.findall(s))
    latin = len(LATIN_RE.findall(s))
    greek = len(GREEK_RE.findall(s))
    kana = len(KANA_RE.findall(s))
    hangul = len(HANGUL_RE.findall(s))
    cyrillic = len(CYRILLIC_RE.findall(s))
    garbled = len(GARBLED_RE.findall(s))
    total_alpha = max(1, cjk + latin + greek + kana + hangul + cyrillic)

    scripts: dict[str, int] = {}
    for name, cnt in (
        ("latin", latin),
        ("cjk", cjk),
        ("greek", greek),
        ("kana", kana),
        ("hangul", hangul),
        ("cyrillic", cyrillic),
    ):
        if cnt > 0:
            scripts[name] = cnt

    if cjk >= 4 and latin >= 12 and (cjk / total_alpha >= 0.08) and (latin / total_alpha >= 0.15):
        primary = "mixed_en_zh"
        is_mixed = True
    elif (kana >= 3 or hangul >= 3 or cyrillic >= 3) and (latin >= 10 or cjk >= 4):
        primary = "mixed_multilingual"
        is_mixed = True
    elif cjk > latin * 0.5 and cjk >= 4:
        primary = "zh"
        is_mixed = False
    elif latin >= 3:
        primary = "en"
        is_mixed = False
    else:
        primary = "unknown"
        is_mixed = False

    # Detect embedded non-Latin / CJK / foreign tokens inside EN or Latin acronyms inside ZH
    garbled_ratio = round(garbled / max(1, len(s)), 4)
    return {
        "primary": primary,
        "is_mixed": is_mixed,
        "scripts": scripts,
        "garbled_count": garbled,
        "garbled_ratio": garbled_ratio,
    }


ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff]")


def quote_match(quote: str, text: str) -> str | None:
    """Verify whether `quote` matches inside `text` under exact/ligature/dehyphenated forms.

    Zero-width characters are stripped first (they are invisible in copies made
    from `seg` output). Quotes shorter than 10 characters use whole-word matching
    so that e.g. "R" does not match inside "RNA".
    """
    if not quote or not text:
        return None

    def clean(s: str) -> str:
        return " ".join(ZERO_WIDTH_RE.sub("", s).split())

    forms_q = {
        "exact": clean(quote),
        "ligature": clean(expand_ligatures(quote)),
        "dehyphenated": clean(_LINE_HYPHEN_RE.sub("", expand_ligatures(quote))),
    }
    forms_t = {
        "exact": clean(text),
        "ligature": clean(expand_ligatures(text)),
        "dehyphenated": clean(_LINE_HYPHEN_RE.sub("", expand_ligatures(text))),
    }
    short = len(forms_q["exact"]) < 10
    for name in ("exact", "ligature", "dehyphenated"):
        q, t = forms_q[name], forms_t[name]
        if not q:
            continue
        if short:
            if re.search(r"(?<![0-9A-Za-z])" + re.escape(q) + r"(?![0-9A-Za-z])", t):
                return name
        elif q in t:
            return name
    return None
