# SUBMISSION — sci-viz-kit v3（challenge-9562cc8d 科研数据可视化）

版本：3.1（2026-12-17，依据三轮外部评审意见修订；v1 估 47–58，v2 复审估 61–70，v3 复审估核心 68–75 + GitHub 5）。包内全部为文本文件（21 个文件，无二进制、无符号链接），根目录含 `GITHUB_URL.txt`（直达作品目录 https://github.com/nacholike/sci-viz-kit/tree/main/sci-viz-kit_challenge-9562cc8d_v3_github ）；运行方式见 `SKILL.md`。

## 好任务

科研数据分析题最后总要落到「出一张能放进论文的图」：图上数值要和源数据一致，轴要有单位，误差线要说清是 SD 还是 SEM，配色要在色盲与灰度下可读，导出尺寸要符合期刊栏宽，还得附可复现代码、清洗后数据和图注；分类占比题还要在没有数值列时正确统计计数/占比，并且不只报一个 p 值而是给出事后两两比较与非参数检验。基础 Agent 做这件事时常见失败不是画不出图，而是图注数字来自记忆、坐标轴漏单位、误差线含义不明、只有颜色一个编码通道、多图互相覆盖、复现代码画不出原图、统计检验只做一个 t 检验、清洗只写报告不给数据表、结果 JSON 漏字段或拿占位值冒充完成。把「读数据与数据字典 → 选图 → 出图 → 按 contract 组装 → 机械自检」固化成可复用 Skill，就是把一次性画图变成可重复、可审计的流程。

## 好作品

`sci-viz-kit` 纯文本 Skill 包（21 个文件）：

- `SKILL.md`：第 0 步先读 `/input/case.json`、`task.md` 与数据字典文档；六步流程 profile → plan → render(spec) → assemble → verify → 修到 0 FAIL；红线、自测入口与资源索引。
- `scripts/vizkit.py`
  - `profile`：扫 csv/tsv/xls/xlsx/json/parquet/sqlite（跳过 `case.json` 等非表格 JSON；列出 `input_documents`；自动发现并解析数据字典 `unit/description/allowed_values`，字典文件不再被误当数据表），输出列 role、缺失、单位、n_unique、重复行、告警。
  - `plan`：`--task` 接受任务字符串或文件路径；关键词判意图 correlation/trend/distribution/composition/comparison；**无 y 数值列的构成/占比任务推荐新增的 `bar_count`（计数/百分比）**，分类列按名字关键词 + 基数排序选择；输出推荐图型、所需列、拒绝清单与强制元素。
  - `render`：7 种图型 `box / bar_mean_sd / bar_count / scatter / hist / corr_heatmap / line`；折线 x 支持数值、ISO 日期、分类；**按图独立落盘**（`stats_<id>.json`、`spec_<id>.json`、`cleaning_<id>.json`、`cleaned/cleaned_<id>.csv`、`code/clean_<id>.py`、`code/<id>_plot.py`、`code/data_<id>.csv`），并重建汇总 `figures_manifest.json`、`stats.json`、`cleaning_report.json`；支持 `--profile` / `--dictionary` 从数据字典补全轴单位（`units_source` 注明来源）并在清洗报告记录 `allowed_values_violations`；渲染异常时写 `render_error.log` 与 `status="failed"` 的诚实 `result.json`。
  - **清洗产物**：`cleaned/cleaned_<id>.csv` 是该图真正使用的完整案例数据表，`code/clean_<id>.py` 可从数据快照重算并逐行复现；`cleaning_<id>.json` 记录 `rows_in/rows_used/rows_dropped/cleaned_rows/removed_row_numbers_1based/nonnumeric_in_numeric_columns/duplicate_rows_in_source/allowed_values_violations`。
  - `code/<id>_plot.py` 是**自包含复现代码**：内嵌该图 spec 与同一绘图实现，读同目录数据快照，产物与主图像素一致（非简化示意图）。
  - `assemble`：按 `output_contract` 逐字段映射；从快照原始数据实算并输出 `statistical_tests`：两组 Welch t + Mann-Whitney U；多组 One-way ANOVA + Kruskal-Wallis + Levene + **Tukey HSD 事后两两比较（Tukey-Kramer 校正 p）** + 各组 Shapiro-Wilk；散点 Pearson r/p + 线性拟合 + Spearman；直方图 Shapiro-Wilk；热图成对 Pearson r/p；bar_count 卡方拟合优度；无法计算的检验写入 `not_computed` 并说明原因。输出 `findings` / `conclusion` 文字结论、`cleaned_datasets`、`cleaning_report`、`methods`、`environment`、`sources`、`uncertainty`、`change_log`；**无法生成的字段标 `status:not_generated` 并进 `contract_gaps`、把 `status` 降为 `partial`**；检验类字段先于通用 stats 判断。
- `scripts/verify_output.py`：R1–R16，除 R1–R3/R16 外**逐图独立**检查：PDF 也在 R4 内；R8 从快照重算并比对**全部字段**（n/mean/sd/sem/median/q1/q3/min/max/ci95、散点 r/p/斜率/截距、直方图 counts/edges/bins、热图 corr/p_values、bar_count categories/counts/percent），改 SEM/Q1/CI 也会被拦；R15 比对 manifest `plotted_values` 全部字段；R13 额外校验清洗表存在且行数与快照按 spec 过滤结果一致、清洗脚本存在；R14 把每图代码拷到临时目录真跑并把产出与主 PNG 做**像素比对**（平均绝对差 ≤ 0.05/255）；R9 以该图自己的 stats 为池，并核对可选 `caption_claims`。
- `scripts/self_check.sh` + `scripts/fault_injection_test.py`：可复跑自测；故障注入脚本只用自身生成的合成数据，不依赖外部固定案例。
- `resources/*.md` 7 份规则文档；`examples/` 使用**随机生成的合成数据** `tiny_demo.csv`（15 行）与脱敏示例结果节选，不含任何官方固定数据集（UCI Concrete / Iris / Wine）的统计结果；`environment/resources.yaml` 写明依赖版本与安装命令。

适用条件：输入为表格或 SQLite 数据，输出要求包含图（PNG/SVG/PDF）、图注、绘图代码、统计量与结构化结果 JSON。不适用于交互图、地图、网络图、流程图。

## 好效果

以下全部为本机实测（2026-12-17，Python 3.12.11 + numpy 1.26.4 + pandas 2.2.3 + matplotlib 3.11.0 + scipy 1.17.1 + Pillow 10.4.0）；在公开数据（Iris 150 / Wine 178 / Concrete 1030）或合成数据上运行，**未在平台隐藏用例上运行**：

- **13 个端到端场景全部 16/16 PASS**：
  - 7 种图型：Iris → box、scatter；Wine → bar_mean_sd；Concrete → corr_heatmap、hist、line；中文列名分类数据 → bar_count（percent，计数 26/26/8，占比 43.33%/43.33%/13.33%，n=60）；计数数据 → bar_count（count）；双分类数据 → bar_count + `hue`（分组柱状图 + 卡方独立性检验：χ²=0.3429，df=2，p=0.842，Cramér's V=0.0756，最小期望 3.33 并标记假设检查）。
  - SQLite 输入：Iris SQLite（表 `iris`）→ box。
  - 日期 x 轴折线：合成 3 日期 × 3 重复数据。
  - 多图同目录：`fig1`(box) + `fig2`(hist) 连续 render、assemble、verify。
  - 脏数据 + 数据字典：含 `NA`、`bad_value`、重复行与 `data_dictionary.json` 的中文列名数据 → bar_mean_sd；字典单位 `cm` 自动补全（`units_source.y=data_dictionary:data_dictionary.json`），清洗表 60 行进、58 行出，`removed_row_numbers_1based=[5,9]`、`nonnumeric_in_numeric_columns={"测量值":1}`、`duplicate_rows_in_source=1`；`code/clean_fig1.py` 重跑逐行相等。
  - 全部场景 R14 像素比对平均绝对差 0.000。
- **统计检验实算举例**：
  - Iris 三组（setosa/versicolor/virginica，n=150）：One-way ANOVA F=119.2645，df=(2,147)，p=1.6697e-31；Kruskal-Wallis H=96.9374，p=8.92e-22；Levene p=0.00226；Tukey HSD 三对两两比较校正 p 均 < 1e-8；Dunn-Holm 三对校正 p 分别为 2.04e-09、6e-22、0.000277。
  - 合成 tiny_demo（3 组 × 5）：ANOVA F(2,12)=266.9，p=1.13e-10；Kruskal-Wallis H=12.5，p=0.00193；Levene p=0.533；Tukey HSD 三对校正 p 分别为 7.35e-11、8.63e-08、5.42e-07；Dunn-Holm 中 Control vs HighDose 校正 p=0.00122。
  - 脏数据两组（处理A n=25 vs 对照 n=33）：Welch t=-0.8689，p=0.39；Mann-Whitney U p=0.535。
  - bar_count（26/26/8，n=60）：卡方拟合优度 χ²=10.8，df=2，p=0.00452（仅均匀性检验，声明不做独立性检验）。
- **一键自测 `bash scripts/self_check.sh`**：profile → plan → render → assemble → verify `PASS (16/16)`；`clean_fig1.py` 重跑 `equal_after_rerun=True`；故障注入 `caught 17/17`。
- **故障注入回归：17 种篡改全部被拦截（verify exit 1）**：
  1. 图注追加不可溯源数字 999.9 → `R9`
  2. 改 `stats` 组均值 +0.5 → `R8,R15`
  3. 改 `stats` SEM +0.25 → `R8,R15`
  4. 改 `stats` Q1 +0.3 → `R8,R15`
  5. 改 manifest `plotted_values` 均值 +0.7 → `R15`
  6. 改 manifest `plotted_values` ci95 下界 −0.2 → `R15`
  7. 非安全调色板（灰度差 3.5）+ 关闭二级编码 → `R12`
  8. 从 `result.json` 删除一个契约字段 → `R2`
  9. 契约字段写成 `{"status":"not_generated"}` → `R2`（gap 拦截，不占位通过）
  10. 柱图/箱线图图注缺失误差线定义 → `R10`（连带 R9）
  11. 破坏 `code/fig1_plot.py` 语法 → `R14`
  12. 删除 `figures/fig1.png` → `R4`（连带 R5/R6/R14）
  13. 删除 `figures/fig1.pdf` → `R4`
  14. 向数据快照追加一行 → `R8,R13,R14`
  15. 截断 `cleaned/cleaned_fig1.csv` → `R13`
  16. 删除 `code/clean_fig1.py` → `R13`
  17. 删除 `uncertainty` 诚实字段 → `R3`（连带 R2）
- **说明与限制（如实声明）**：
  - `GITHUB_URL.txt` 已放入包根目录，第一行为作品子目录链接 https://github.com/nacholike/sci-viz-kit/tree/main/sci-viz-kit_challenge-9562cc8d_v3_github ；仓库内容与提交包一致（纯文本）。
  - 本包**没有**运行基础 Agent 与 Skill Agent 的同题对照实验，也没有平台评分或隐藏用例结果；`SUBMISSION.md` 不含任何对照增益或分数声明。
  - 支持 7 种图型；`.parquet` 读取路径因作者机器未装 pyarrow 未实测；未用官方 Harbor 安装器验证，仅以「把整个目录复制到任意路径并从任意 cwd 调用」模拟安装。
  - 设计取舍：R14 用像素级比对换取可核验的复现性；R9 是数值池+白名单+显式 `caption_claims` 的机械检查，不是自然语言语义理解；统计检验按图型自动选择并如实声明 assumptions 与 not_computed；卡方独立性检验仅在 bar_count 提供 hue 时计算，期望频数 <5 会在结果中标记提醒。
  - 本地可复现运行记录见根目录 `BENCHMARK.md`（仅自身成本实测，无基础 Agent 对照）。