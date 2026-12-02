# USAGE：lit-kg-align 使用说明

## 这是什么

从"两篇（或多篇）论文段落文本"构建带证据的知识图谱的 Skill：
实体挖掘（含 HGNC 白名单基因验证）→ 跨篇实体对齐（合并/不合并，带依据）
→ 证据绑定（每节点/边 = source_id + JATS paragraph_id + 逐字短引）
→ 受控词表关系校验 → 图查询（≥3 个真实查询）→ 导出 result.json。

适用：输入是段落级论文文本（题面包 / 通用 JSON / TXT），需要可查询、可回查的图谱。
不适用：需要 PDF 版面解析的任务（那是另一类题的 Skill 职责）。

## 环境与依赖

- Python 3.10+（只用标准库：re/json/hashlib/xml/pathlib；`--hgnc-online` 可选功能额外用 urllib）。`python` 或 `python3` 均可。
- 无网络也能跑：基因白名单 `references/gene-symbols.md` 离线生效。
- 测试版本：Windows 10 / Python 3.13.2（2026-12-02）。

## 最小调用示例（示例，非正式案例结果）

```sh
S=/skills/weekly-skill                     # 本地等价：E:.../reading15/submission
PY=python                                   # 不存在时用 python3
W=/app/work/kg                              # 中间文件

"$PY" -B "$S/scripts/kg_ingest.py"  --input /input --out "$W" --result-out /app/output/result.json
"$PY" -B "$S/scripts/kg_align.py"    --work "$W"
"$PY" -B "$S/scripts/kg_io.py"       outline "$W"
"$PY" -B "$S/scripts/kg_io.py"       propose "$W"
"$PY" -B "$S/scripts/kg_io.py"       commit "$W" --draft "$W/proposal.json" \
                                        --case /input/case.json --out /app/output/result.json
cat > "$W/queries.json" <<'EOF'
["which papers mention <term1>", "which papers mention <term2>", "which papers mention <term3>"]
EOF
"$PY" -B "$S/scripts/kg_io.py"       query "$W" --queries "$W/queries.json" \
                                        --result /app/output/result.json
"$PY" -B "$S/scripts/kg_io.py"       verify "$W" --case /input/case.json --result /app/output/result.json
```

示意输出见 `examples/example-graph.json`（标注 `example: true`）。
真实语料（两篇 CC-BY 论文，107 段）上的实测：164 节点 / 71 边 / 5 查询，
529/529 证据逐字命中，金标 11/11（见仓库 README 的测量节）。

## 输入格式

1. 标准题面包（推荐）：目录含 corpus-manifest.json / material.json /
   primary-material.json / secondary-material.json（+ publisher XML 可选）。
2. 通用：每篇一个 JSON（`{"paragraphs":[{"paragraph_id","text"}]}` 或字符串数组）
   或 TXT/MD（空行分段）。自动编号 P1..Pn。
3. case.json：`--case` 传入后读取 case_id 与 output_contract（三种形状都能读）。

## 输出解释

- `result.json`：全部字段见 `references/fields.md`。status ∈ completed / partial /
  cannot_answer；verification.checks 有分子分母。
- `knowledge-graph.json`：节点/边/查询/对齐（下游直接解析）。
- `graph-edges.txt`：人读边表（tab 分隔）。
- `query-results.json`：每个查询的答案 + 支撑证据。

## 失败处理

| 症状 | 处置 |
|---|---|
| ingest 报 `source_unavailable` | 输入路径错/全空：核对路径，result.json 已如实写 cannot_answer |
| commit 报 `quote_not_verbatim` | 引文必须从 `seg` 的 S 行原样复制；用 `find` 自查 |
| commit 报 `locator_invalid` | paragraph_id 写错：用 `outline`/`candidates` 查可用 ID |
| query 无结果 | 如实输出 no-results；换词或用 `candidates --surface` 浏览 |
| 基因误报 | 白名单外的 token 不自动当基因；歧义符号见 references/gene-symbols.md |

## 自查方法

1. `verify` 必须 exit 0（证据 100% 逐字 + 无悬挂端点 + 合同字段齐）。
2. 重复运行 result.json 应字节级一致（确定性 ID）。
3. 交付前对照 SKILL.md 第 5 节预算自查清单。

## 维护

- 词表/白名单更新：`scripts/kg_ingest.py` 顶部 METHOD_HINTS 等；
  基因白名单见 `references/gene-symbols.md` 的重验命令。
- 问题定位：每个子命令输出都在几 KB 内，可直接贴进对话。
