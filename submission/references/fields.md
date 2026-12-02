# 字段字典与自查清单

## result.json 顶层字段

| 字段 | 形状 | 说明 |
|---|---|---|
| `case_id` | str | 取自 case.json；未知时 "unknown" |
| `status` | `completed` / `partial` / `cannot_answer` / `pending` | commit 时按硬校验结果定 |
| `status_reason` | str | 分数式摘要 "N/M nodes verified…" |
| `knowledge_graph.nodes` | list | 见下 |
| `knowledge_graph.edges` | list | 见下 |
| `knowledge_graph.queries` | list | 查询及其结果（含支撑证据） |
| `entity_alignment` | dict | `merged` / `kept_separate` / `conflicts` / `alias_merges` |
| `sources` | list | 每篇的 source_id/DOI/标题/作者/期刊/年份/许可证/段落数 |
| `verification` | dict | 校验状态、分子分母、方法说明 |
| `anomalies_and_issues` | list | ingest 发现的输入异常 + commit 硬失败 |
| `uncertainty` | list | 每节点/边的 warn 检查名 |
| `change_records` | list | 每步提交的变更记录 |

## 节点字段

```json
{
  "label": "Kaplan-Meier",            // 规范化表面形
  "type": "method",                    // method|dataset|gene|disease|metric|software|drug
  "canonical": true,                   // 规范节点（非别名提法）
  "cross_paper": true,                 // 出现在两篇
  "merge_evidence": {                  // cross_paper=true 时必有
    "rule": "same normalized surface + same class set",
    "per_paper_paragraphs": {"S1": ["P8"], "S2": ["P7"]}
  },
  "evidence": [                        // ≥1 条；每条独立定位
    {"source_id": "S1", "paragraph_id": "P8", "quote": "Kaplan-Meier survival curves were generated …"}
  ],
  "node_id": "N-kaplan-meier-<hash10>",  // 确定性分配
  "status": "verified",                // verified|needs_fix
  "issues_hard": [], "issues_warn": []
}
```

## 边字段

```json
{
  "source_label": "glioma", "source_type": "disease",
  "target_label": "WGCNA", "target_type": "method",
  "relation": "studied_with",          // 受控词表见下
  "evidence": [{"source_id": "S1", "paragraph_id": "P4", "quote": "…"}],
  "cross_paper": false,
  "evidence_strength": "co-mention",   // co-mention|direct_statement|composite
  "conditions": ["REMBRANDT training set"],  // 比较类关系必填
  "edge_id": "E-<slug>-<hash10>", "status": "verified"
}
```

### 关系词表（10+1）

`uses, compares, outperforms, supports, contradicts, associated_with,
measures, part_of, targets, validated_by, studied_with`

- 比较类（`compares/outperforms/contradicts`）必须带 `conditions`（在哪个数据集/终点上比较）。
- `evidence_strength: co-mention` 只说明两实体同段出现，不构成因果或比较结论；
  需要结论性关系时用 `direct_statement` 并让 quote 覆盖断言动词。

## 查询字段

```json
{"question": "which papers mention TCGA",
 "answer": {"type": "mention_lookup", "target": "tcga",
            "matches": [{"source_id": "S1", "paragraph_id": "P6",
                         "supporting_evidence": [{"source_id": "S1", "paragraph_id": "P6", "quote": "…"}]}],
            "total": 12}}
```

三种查询路由：`which papers mention <X>`（提及查找）、`which <rel> edges exist`（关系扫描）、
其余按邻域查找。无结果时 `"note": "no results: …"`。

## 定位约定（重要）

- 位置 = `(source_id, paragraph_id)`，paragraph_id 是**组织方 JATS 段落 ID**（P1..Pn 文档序）。
- 本题无 PDF 页码：不得把自建页面编号称为"原 PDF 页"。
- quote 必须逐字（3 形匹配：精确/连字/连字符修复）。跨篇节点的证据**各自独立**，
  不共享 quote。

## 提交前自查清单

- [ ] `verify` 输出 PASS（exit 0）：locators 全在索引、quotes 全逐字、无悬挂端点
- [ ] result.json 含 case_id 与全部 output_contract 字段（缺的按 task.md 语义手工补）
- [ ] ≥3 个查询在 result.json 的 queries 里，且各有支撑证据
- [ ] entity_alignment 的 merged/kept_separate/conflicts 都非空或如实为空
- [ ] 状态诚实：未报告/无法判断不被写成事实；部分完成写明局限
- [ ] 资源约束：≤50 个 UTF-8 文本文件、单文件 ≤500KB、总量 ≤2MB

## 依赖与回退

- 仅用 Python 标准库（re/json/hashlib/xml/urllib），无第三方依赖。
- `python`/`python3` 均可（启动时自动探测）。
- 基因白名单 `references/gene-symbols.md` 离线可用；有网时可重跑 HGNC 在线验证。
- 输入格式：标准题面包（推荐）/ 段落 JSON / TXT 段落（空行分隔）。
