# 基因符号白名单（HGNC 在线验证）

本文件是 Skill 自带的基因符号可信度白名单，来源与口径如下：

- **验证方法**：从两篇论文语料挖掘全部大写 token 候选（197 个），逐个调用 HGNC REST
  API（`https://rest.genenames.org/search/<symbol>`，Accept: application/json），
  精确匹配 `doc["symbol"] == 候选` 才算通过；76 个通过，121 个拒绝。
  76 中有 4 个（MS/PC/IV/CD8）属常见缩写歧义，划入下方"歧义"节，白名单收 72 个。
- **验证日期**：2026-12-02；HGNC 是 HGNC/NCBI 官方基因命名库。
- **用途**：运行时若断网，`kg_ingest.py` 用本白名单判定 gene_candidate 是否
  升格为 gene 节点（`validation: "hgnc_offline_whitelist"`）；
  有网时用 `--hgnc-online` 在线复核（`validation: "hgnc_online_exact"`，
  在线结果会覆盖白名单判定并写入 hgnc_online 摘要）。
- **维护**：白名单是语料相关的（本题验证的是癌症转录组学论文的符号）。
  新领域语料建议重新在线验证一次，命令：
  `python scripts/kg_ingest.py --input <dir> --out <work> --hgnc-online`

## 白名单（72 个高置信符号）

ACTA2 ADAMTS12 AHNAK2 AQP4 CCL11 CCL2 CD3D CD3E CD4 CD79A CDKN2A CLPS
COL10A1 COL11A1 COL12A1 COL1A1 COL1A2 COL3A1 COL8A1 CTHRC1 CX3CR1 CXCL1
CXCL12 CXCL2 CXCL8 DCTN6 ELOF1 FAP FGA FOSB GAPDH GFAP GJB2 HAS2 IFRD1
IL11 IL6 ITM2C KRAS LIF LMO3 MBP MIA MIF MMP11 MOG MS4A1 MYH11 NOTCH3
NT5E P2RY12 PDGFRA PDGFRB PDPN PLAT PLCB1 POSTN PTN RAB2A RAB3C RBFOX3
SCAMP5 SDC1 SGTA SMAD4 SPP1 SULF1 SYT1 TAGLN TNF TNR TP53 ZMIZ1

## 已知歧义符号（不自动采信，需上下文确认）

以下 token 虽在 HGNC 中真实存在，但在一般论文里更常作为普通缩写出现，
运行时一律标 `ambiguous: true`，由 Agent 结合句子语境判断：

- `MS`（HGNC: MS gene；也是 multiple sclerosis / mass spec 缩写）
- `PC`（HGNC: PC gene；也是 principal component / pancreatic cancer）
- `IV`（罗马数字，绝大多数情况下不是基因）
- `CA`（HGNC 无独立符号；calcium / California / cancer 缩写）
- `CD8`（HGNC 家族符号是 CD8A/CD8B；"CD8" 单写多为细胞标记）

## 拒绝样例（说明挖掘噪声的形态）

ACID, AI, AP, ATCC, AU, BD, BETA, BX53, CBTRUS, CELLS, CM, CNA, CNV,
CO2, CR, CVCL, DDR, DE, DMEM, DOPA, E2F, ECM, FFPE, FPKM …
（121 个被 HGNC 拒绝的候选形态，多为普通缩写、化学式、罗马数字、
试剂名。完整拒绝清单在 `verification` 评测记录中。）
