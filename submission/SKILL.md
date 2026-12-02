---
name: lit-kg-align
description: Literature knowledge-graph construction with cross-paper entity alignment and script-verified evidence binding. Ingests the input pack (corpus-manifest.json / material.json / primary-material.json / secondary-material.json or generic paragraph JSON/text), mines entity candidates (datasets, methods, genes with HGNC whitelist validation, diseases, metrics, software, drugs), aligns the same concept across the two papers with explicit merge / kept-separate decisions and machine-checkable evidence, builds an evidence-bound graph (every node and edge carries source_id + JATS paragraph_id + verbatim short quote), runs at least 3 real queries, and exports result.json + knowledge-graph.json + graph-edges.txt. Use when a task asks to build a knowledge graph from papers / extract entities and relations / cross-paper entity alignment / alias merging / bind evidence to paragraphs / answer queries over the literature graph / perform incremental updates / construct a literature knowledge graph / cross-document entity alignment.
---

# Literature knowledge graph construction: entity alignment + evidence binding + queries (reading15)

Breakthrough direction: **cross-paper entity alignment**——determining whether the same surface form in two independent papers refers to the same concept (merge) or different objects (must not merge), with machine-checkable merge evidence for every decision. All alignment, locating, and validation are done by scripts; the model only makes judgment calls on ambiguous records.

## 1. First read the contract, immediately persist the skeleton to disk

Read `/input/case.json` (fields such as `case_id`, `output_contract`) and `/input/task.md` (task verbs, named entity/relation types, required queries). This Skill is installed at `/skills/weekly-skill` (replace `S` with the actual directory when running locally); intermediate files go to `/app/work/kg`, and final outputs go to `/app/output/`.

```sh
S=/skills/weekly-skill
PY=""; for p in python python3; do command -v "$p" >/dev/null 2>&1 && PY="$p" && break; done
PY=${PY:-python}
W=/app/work/kg
"$PY" -B "$S/scripts/kg_ingest.py" --input /input --out "$W" --result-out /app/output/result.json
"$PY" -B "$S/scripts/kg_align.py" --work "$W"
```

One command completes: input discovery (standard pack / generic JSON / TXT paragraphs; nonexistent or unparseable files are logged truthfully to anomalies) → per-paragraph indexing (source_id + JATS paragraph_id) → entity candidate mining (7 categories; genes are promoted only after HGNC whitelist validation) → cross-paper alignment (merged / kept_separate / conflicts) → writing out a skeleton `result.json` that conforms to the contract (containing all required fields + case_id, status=pending).

- The output is `status: cannot_answer` (`source_unavailable`: input missing / unparseable), and the anomalies are already written into result.json, which counts as an honest result—do not fabricate nodes.
- Positioning uses the **organizer's JATS paragraph_id, not the PDF page number**. Never call a self-created page a "PDF page".
- Run `outline` again after `align` (when `--result-out` is omitted, write result.json at commit time).

## 2. Review the alignment decisions, draft nodes/edges

```sh
"$PY" -B "$S/scripts/kg_io.py" outline "$W"                 # paper×section map
"$PY" -B "$S/scripts/kg_io.py" candidates "$W" --type gene --limit 30
"$PY" -B "$S/scripts/kg_io.py" seg "$W" S1 P8                # a single paragraph + numbered sentences
"$PY" -B "$S/scripts/kg_io.py" find "$W" "half of the quote" # self-check quote locating
"$PY" -B "$S/scripts/kg_io.py" propose "$W"                  # auto-draft nodes/edges (proposal.json)
```

`propose` generates an editable first-draft graph based on mined candidates and alignment results (cross-paper nodes come with merge_evidence; edges are tied to the paragraph where the co-occurrence is located). The model's job is to **review** the draft: correct wrong labels/classes, remove false positives, and add relations the task specifically requires (uses/compares/outperforms/supports/contradicts, etc.; comparative relations must include the conditions). **Quotes must be copied verbatim from the S lines of `seg` output.**

**Do not manually verify quotes paragraph by paragraph — that's exactly what commit does.** `commit` hard-validates every quote against the source paragraph (3-form verbatim matching); mismatches are reported in `hard_issues_by_node/edge` with the actual location of the quote. The correct loop is: modify draft → commit → read the hard_issues list → fix only the flagged records → repeat. Empirical data (A/B real run): the model checking quotes itself took 30-40 extra calls with zero benefit — commit catches every single error, and usually faster than you. `seg` is for **finding** candidate quotes when writing new edges, not for **re-verification**.

The four most common false-positive patterns during review (empirically summarized from real corpus runs, prioritize cleanup):
1. Roman numerals / chemical formulas / reagent names mixed in as gene candidates (II, III, IV, CO2, DMEM, SD) — delete or reclassify directly.
2. "CD8" / "MS" and other HGNC symbols that are also common abbreviations — judge based on whether the sentence's context is "gene expression" or "cell marker/disease abbreviation"; write any doubts into kept_separate.
3. Same generic method name (CCK-8, wound healing) appearing in both papers — method-level merging is allowed, but experimental conditions must not be merged (which paper, which cell line); write a warning on the edges.
4. "p <" / number fragments entering metrics — delete.

Key constraints (enforced by hard validation at `commit`, with details in `references/fields.md`):

1. **Extraction must be accurate**: entities must actually appear in the original text (quote verbatim match), distinguishing the author's own statements from others' paraphrases (the sentence's source is marked in evidence).
2. **Connections must be correct**: relation type, direction, and applicable conditions are consistent with the original text; co-occurrence alone is not enough to establish an "outperforms" relation; the two papers' conditions/samples/numerical results must not be synthesized into one conclusion (cross_paper nodes automatically carry this warning).
3. **Alignment must be consistent**: each cross-paper node carries merge_evidence (rule + paragraph numbers on each side); same-name entities of different classes are kept_separate; gene symbols with the same name are merged as the same HGNC concept, but the numerical results on each side are not merged.
4. **Able to trace back**: every node/edge carries its own independent source_id, paragraph_id, and original-text quote; conflicting evidence is preserved and marked.

## 3. Commit, fix loop, final verification, queries

```sh
"$PY" -B "$S/scripts/kg_io.py" commit "$W" --draft "$W/proposal.json" --case /input/case.json --out /app/output/result.json
```

`commit` performs deterministic validation node by node, edge by edge: **locators exist** (source_id, paragraph_id are in the index), **quotes match the original text in 3 forms** (exact/ligature/de-hyphenated; if it fails, it will tell you the quote is actually in which paragraph), **controlled relation vocabulary**, **cross-paper nodes must have merge_evidence**, **comparative edges must have conditions**; then assign deterministic node_id/edge_id (repeat runs with the same input yield the same ids), and export `result.json`, `knowledge-graph.json`, and `graph-edges.txt` (human-readable edge table).

Run at least 3 real queries (the "execute actually" requirement of the graph-query direction) — **queries must be folded into result.json before the final verify**:

```sh
cat > "$W/queries.json" <<'EOF'
["which papers mention <term1>", "which papers mention <term2>", "which <relation> edges exist"]
EOF
"$PY" -B "$S/scripts/kg_io.py" query "$W" --queries "$W/queries.json" --result /app/output/result.json
```

Finally, run `verify` (verify the final result.json that includes the queries; only exit 0 means complete):

```sh
"$PY" -B "$S/scripts/kg_io.py" verify "$W" --case /input/case.json --result /app/output/result.json
```

Query results carry supporting_evidence (source_id + paragraph_id + quote) for each item; a query with no results outputs "no results" plus an explanation, and never fabricates. The `--result` flag folds query results directly into result.json, and relation queries (`which uses edges exist`) **scan the committed edge table** (data exists only after commit; before commit only candidate co-mentions are scanned). Note: the auto-proposal only yields `studied_with` (co-mention) edges — if the task requires semantic relations like uses/compares, add those edges to the draft first (each with evidence and conditions), then commit, then run queries.

## 4. Handling the 5 named anomaly categories (each has a demonstration test)

| Anomaly | Detection | Handling and output |
|---|---|---|
| Literature missing | ingest input path/required files do not exist | result.json `status: cannot_answer`, anomalies record the missing items and their impact scope; no nodes are produced |
| PDF unparseable / input unparseable | file is not text/JSON, JSON parse fails, no usable paragraphs | Unparseable files are logged truthfully to anomalies (`unparseable_file`/`empty_or_binary_file`); the remaining materials are processed; if everything is unusable, output cannot_answer |
| Same-named entities | Alignment layer: classes differ across papers / the same abbreviation is expanded differently | kept_separate + conflicts records, preserving each side's class and paragraphs, with needs_human_review attached |
| Conflicting relation evidence | When commit/verify validates the same edge's evidence one by one | Both parties are retained, status is needs_fix, and the conflicting locators are written into issues |
| Query returns no results | Zero matches after query routing | Output "no results: term not found in graph" + a browsing command; do not fabricate results |

## 5. Budget and self-check

Budget: 64 requests / 900 seconds / 16,384 tokens per response. Standard flow: ingest(1) + align(1) + outline(1) + propose(1) + seg/find for new edges only (1-3) + commit(1) + fix-commit loop (1-2) + query(1) + verify(1) = 8-12 tool calls. **Don't self-verify quotes** (commit already handles it; see Section 2). Every subcommand outputs within a few KB; do not read paragraphs.json/candidates.json directly (hundreds of KB). When short on time, prioritize: result.json skeleton → node/edge coverage of the types named in the task → 3 queries. The self-check checklist before submission is in `references/fields.md`, and the minimal invocation example is in `examples/example-graph.json` (marked as an example).
