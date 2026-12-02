# lit-kg-align：文献知识图谱构建（实体对齐 + 证据绑定 + 查询）

**阅读15 参赛作品**（产品赛，Skill 制作题）。一句话定位：把"两篇论文的段落文本"变成**每个节点和每条边都能逐字回查原文**的知识图谱，跨篇同名概念用确定性规则合并/保持独立并留依据，≥3 个查询带证据返回。

- 突破方向：**实体对齐（跨篇）**，全流程覆盖抽取、证据绑定与图谱查询
- 交付物：SKILL.md + 4 个标准库脚本 + 字段字典 + 基因白名单 + 示例图谱（标注 example）

## 核心方法（脚本做重活，模型做判断）

| 环节 | 脚本 | 做什么 |
|---|---|---|
| 建索引 | `kg_ingest.py` | 7 类实体挖掘（数据集含 GSE/E-MTAB 登记号模式、方法、基因、疾病、指标、软件、药物）；**基因必须过 HGNC 白名单**才升格（197 候选 → 72 高置信 + 歧义标记）；骨架 result.json 立即落盘 |
| 对齐 | `kg_align.py` | 跨篇决策：同面+同类集合→合并（概念级）；基因同符号→同一 HGNC 概念但**数值证据各侧独立**；缩写同形不同义→kept_separate+冲突；每条决策带双方段落号 |
| 提案/提交 | `kg_io.py propose/commit` | 自动提案→确定性硬校验（定位存在、引文三形逐字、关系词表、跨篇节点必须有 merge_evidence、比较边必须带条件）→稳定 ID（重复运行字节级一致） |
| 查询/核验 | `kg_io.py query/verify` | ≥3 个真实查询，答案带支撑证据；verify 独立重放全部校验 |

## 测量结果（真实材料 + 独立金标）

材料：两篇 CC-BY 4.0 论文（S1 PLOS One 10.1371/journal.pone.0359523 星形胶质细胞瘤 45 段；S2 Front Pharmacol 10.3389/fphar.2026.1873756 PDAC/CAF 62 段；共 107 段）。金标：11 实体节点（含 3 个刁钻用例：**TCGA 陷阱**——S1 全文根本不提 TCGA，合并即幻觉；缩写 PCA 同形不同义；跨篇数值禁合成）+ 2 条禁边 + 5 个查询，每条引文先人工从源文抄录、再脚本逐字复核（金标 v1.0 被复核出 6 处引文错误并修正）。

| 指标 | 结果 |
|---|---|
| 实体召回（金标 11 项） | **11/11** |
| 实体类别正确 | **11/11** |
| 跨篇合并/不合并判定正确 | **11/11** |
| 禁止边（两篇结论合成）不出现 | **2/2** |
| 查询正确且证据可定位 | **5/5** |
| 全部证据引文逐字命中 | **529/529**（verify PASS） |
| 异常处置测试（5 类点名异常 + 稳定性 + 资源限制） | **20/20 PASS** |
| 重复运行确定性 | 字节级一致（ID 稳定） |
| 产出规模 | 164 节点 / 71 边 / 39 个跨篇合并节点 |

### A/B 对照（同一提示、独立目录、隔离子代理，各 2 轮）

两臂均为隔离子代理、同输入同任务书；评分脚本对自定义格式公平化（宽松 label 匹配、查询答案形状自适应、papers 从证据聚合）。本地代理不是官方 DeepSeek Harness，数字只用于上线前自查。

| 金标指标（2 轮均值） | 基础 Agent | 本 Skill | 说明 |
|---|---|---|---|
| 实体召回（11 项） | **1.00** | 0.95 | 强基线自写抽取脚本，召回略胜；skill 偶漏 1 项（词表边界） |
| 实体类别正确 | 0.86 | **1.00** | 基线把 GSE212966 标成 cell_cluster、PDAC 标成 model |
| 跨篇合并/不合并判定 | 0.91 | **0.95** | 基线 GEO/Cox 侧证据绑错段；skill 合并依据按规则生成 |
| 禁止边（结论合成）不出现 | 1.00 | 1.00 | 打平：两臂都未合成两篇结论 |
| 查询正确且证据可定位 | 0.20 | **0.30** | 都弱：自由问句改写导致金标查询未覆盖 |
| 平均节点数 | 156.5 | 151.5 | 规模相当 |
| 证据逐字率 | 自校验 100%（run2 声称 700 条） | **commit/verify 脚本强制**（run1 509/509、run2 537/537） | 基线的校验是自己现写的（每次重写）；skill 的校验是随包交付、可复用的 |
| 典型命令数 | run1 ≈20 / run2 ≈12 | run1 ≈25 / run2 ≈50 | skill 版逐段审读引文更花命令 |

诚实结论：**本基线很强**（自写引文校验、冲突记录详尽），skill 的净增益在类别/合并正确率、查询证据率与"校验能力随包可复用"，实体召回与效率不占优——按题目要求如实写明打平与落后项。A/B 轮间 skill 从 run1 发现 3 个 Skill 缺陷（关系查询读错边表位置、关系名书写格式、提示引用不存在子命令），已修复并回归（金标 11/11 保持、测试 20/20）。

对比图（GitHub raw 链接，随仓库 tag 发布）：`ab_comparison.png`（本 README 同目录仓库路径下；本地路径 verification/results/ab_comparison.png）。

## 复现命令

```sh
python -I submission/scripts/kg_ingest.py --input <corpus-jats-dir> --out work/kg
python -I submission/scripts/kg_align.py   --work work/kg
python -I submission/scripts/kg_io.py      propose work/kg
python -I submission/scripts/kg_io.py      commit work/kg --draft work/kg/proposal.json --out result.json
python -I submission/scripts/kg_io.py      query work/kg --queries queries.json --result result.json
python -I submission/scripts/kg_io.py      verify work/kg --result result.json
python -I reading15-audit/score_graph.py   result.json gold/gold-standard.json corpus-jats
python -I verification/test_anomalies.py   # 20/20
```

## 没做好的地方 / 局限

- 关系边以 `studied_with`（疾病-方法/数据集共现）为主，语义更细的关系（uses/compares 方向）依赖模型在 draft 上补——本题聚焦对齐与证据，不追求全关系类型。
- gene_candidate 中白名单外的符号（语料相关白名单的盲区）不自动成节点，靠模型复核。
- 查询路由是三类固定模板（mention/relation/neighborhood），自由自然语言问答需模型改写为模板查询。
- HGNC 白名单是癌症转录组学语料验证的；换领域建议在线重验（命令见 references/gene-symbols.md）。

## 文件清单

```
submission/
  SKILL.md                     调用手册（含 5 类异常处置表 + 预算）
  USAGE.md                     独立使用说明
  scripts/kg_ingest.py         建索引 + 实体挖掘 + 骨架落盘
  scripts/kg_align.py          跨篇对齐引擎（本作深做点）
  scripts/kg_io.py             propose/commit/verify/query 中枢
  scripts/textnorm.py          文本规范化/句切分/引文三形匹配
  scripts/atoms.py             数值原子工具（复用自 reading14）
  references/fields.md         字段字典 + 自查清单
  references/gene-symbols.md   HGNC 白名单（离线可用 + 重验方法）
  examples/example-graph.json  最小示例（标注 example: true）
```
