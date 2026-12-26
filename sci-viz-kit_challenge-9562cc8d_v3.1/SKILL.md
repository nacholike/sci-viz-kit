---
name: sci-viz-kit
description: Turn tabular or SQLite research data into publication-ready figures with a mechanically verified, contract-compliant result.json. Use when a case asks you to analyse a dataset and deliver charts, captions, plotting code, statistics and a self-check report (chart type selection including count/percent composition bars, data-dictionary parsing, cleaned datasets, statistical tests with post-hoc/non-parametric checks, axis units, error-bar definition, colour-blind/greyscale safety, journal export sizes, reproducible code, traceable numbers, honest handling of unfilled contract fields).
---

# sci-viz-kit — 科研数据可视化 Skill（v3.1）

把一份数据 + 一份 `output_contract`（可能还有数据字典/task.md）变成：可复现的图（PNG/SVG/PDF）、图注、清洗后数据集与清洗代码、独立绘图代码、统计量（含事后两两比较与非参数检验）、以及与源数据逐项对齐的自检报告。**支持多图**（同一输出目录内 `fig1`、`fig2`… 状态互不覆盖）。

## 运行契约（Harbor）

- 本 Skill 会被安装到某个目录（评测环境为 `/skills/weekly-skill`）。**先定位本文件所在目录，记为 `SKILL_DIR`**（例如 `ls /skills/weekly-skill/SKILL.md`，或 `SKILL_DIR=$(dirname "$(find / -path '*/weekly-skill/SKILL.md' 2>/dev/null | head -1)")`），脚本在其下的 `scripts/`。
- 输入：`/input/case.json`（可能另有 `/input/task.md`、数据文件、以及数据字典/字段约束文档）。
- 工作目录 `/app/work`，交付目录 `/app/output`。**只往 `/app/output` 写结果。**
- 预算：64 次请求 / 900 秒 / 16384 tokens。本流程全部是本地计算，不发起网络请求。
- 最终必须有 `/app/output/result.json`：含 `case_id`、`output_contract` 全部字段、以及 `status` / `sources` / `uncertainty` / `change_log`。

## 第 0 步 先读事实依据（不要凭列名猜语义）

```bash
ls -la /input
cat /input/case.json; echo; cat /input/task.md 2>/dev/null
```

**如果 `/input` 或 `case.json` 指向的数据字典、字段说明、约束文件、README 存在，先逐份读完**（字段含义、单位、允许取值、分组定义、统计口径以它们为准，不要凭列名猜）。`profile` 会自动发现文件名含 `dict / dictionary / schema / fields / columns / 字段 / 数据字典 / 说明` 的 `.json / .yaml / .yml / .csv / .tsv / .md / .txt` 文件，把解析出的 `unit / description / allowed_values` 写入 `profile.json` 的 `data_dictionary` 与 `data_dictionary_sources`，并在 `input_documents` 列出其余非数据文档。

## 六步流程（命令，不要跳步，不要凭感觉写数字）

```bash
SKILL_DIR=<本 SKILL.md 所在目录>        # 评测环境通常是 /skills/weekly-skill
K="$SKILL_DIR/scripts"
mkdir -p /app/work /app/output
```

**第 1 步 Profile：看数据长什么样 + 解析数据字典**

```bash
python3 "$K/vizkit.py" profile --input "/input/<数据文件或目录>" --out /app/work/profile.json
cat /app/work/profile.json   # tables[].columns: role / missing / unit / n_unique；重复行；warnings；input_documents；data_dictionary
```

支持 csv / tsv / xls / xlsx / json / parquet / sqlite（sqlite 会列出所有表；`case.json` 等非表格 JSON 会被自动跳过，字典文件不会被当成数据表）。`case.json` 写了数据文件名或表名就按它来，没写就传 `/input` 目录让它扫。命中缺列时 `render` 会打印可用列名并退出，不会把坏状态写进输出。

**第 2 步 Plan：让规则选图，而不是惯性选图**

```bash
python3 "$K/vizkit.py" plan --profile /app/work/profile.json \
  --task "$(cat /input/task.md 2>/dev/null || echo '<把 case.json 里的 task 文本贴在这里>')" \
  --intent auto --out /app/work/plan.json
cat /app/work/plan.json     # intent / intent_reason / recommended / rejected / required_elements
```

`--task` 既接受**任务文本字符串**，也接受**文件路径**（`/input/task.md`）；两者都没给时尝试读 `/input/task.md`。意图关键词：correlation / trend / distribution / composition / comparison；没命中才按列结构兜底。**composition（构成/占比）且没有数值列时推荐 `bar_count`（计数/百分比条形图）**；比较类任务只有在只有分类列时也回退 `bar_count`；分类列按“名字关键词（分类/类别/category/class/species/type…）+ 基数”排序选择，不再盲取第一列。`rejected` 是不该用的图型及理由（饼图、3D、截断轴柱图、双 y 轴）。偏离推荐时在 `change_log` 写一句数据层面的理由。

**第 3 步 写 spec（每图一个独立 JSON）**

```json
{
  "figure_id": "fig1",
  "chart_type": "box",
  "data": {"path": "/input/tiny_demo.csv"},
  "x": "treatment", "y": "plant_height_cm", "hue": null,
  "x_label": "Treatment", "y_label": "Plant height (cm)",
  "units": {"y": "cm"},
  "title": "Plant height by treatment",
  "width_mm": 85,
  "caption": "图 1. 合成示例数据（n = 15，每组 5 个重复）中三种处理下株高的箱线图；箱体为四分位距（IQR），须线延伸至 1.5×IQR 内最远的数据点，灰散点为单个样本。",
  "allowed_numbers": [1.5],
  "caption_claims": [{"group": "Control", "metric": "mean", "value": 11.94}]
}
```

占比/计数图（没有数值列、只有分类列时）：

```json
{
  "figure_id": "fig2",
  "chart_type": "bar_count",
  "data": {"path": "/input/your.csv"},
  "x": "category_col", "value_mode": "percent",
  "x_label": "Category", "y_label": "Percent (%)",
  "title": "Sample composition",
  "caption": "图 2. 各类别样本占比（n = 60）……柱顶标注百分比与计数。"
}
```

字段全集见 `resources/spec_reference.md`。要点：
- 多图就写多个文件（`spec_fig1.json`、`spec_fig2.json`…），`figure_id` 互不相同。
- `units.x` / `units.y` 与轴一一对应；**直方图的单位属于横轴变量，写 `units.x`**（直方图被统计的列写在 `y`）；占比条形图 `value_mode="percent"` 未写 `units.y` 时自动补 `%` 并在 `units_source` 记为 `default:percent`。
- spec 里没写的轴单位，`render --profile` / `--dictionary` 会从数据字典的 `unit` 自动补全，并在 manifest 的 `units_source` 注明 `data_dictionary:<文件名>`；字典里该列的 `allowed_values` 若在数据中出现越界值，会记入 `cleaning_<id>.json` 的 `allowed_values_violations`。
- `caption` ≥ 20 字，含 n；有误差线（`bar_mean_sd`、`line` 或设了 `error_bar`）时**必须写明 SD / SEM / 95% CI**。
- 图注里的每个数字必须能在**该图自己的** `stats_<figure_id>.json` 里找到；不属于统计量的常数（如 `1.5×IQR`、色标端点 `-1..1`）写进 `allowed_numbers`。注意不要在图注里写 `±1 SD` 里的数字 `1`——写成「误差线表示标准差（SD）」即可。
- 可选 `caption_claims`（`{"group","metric","value"}` 列表）：把「某组的某指标 = 某值」显式绑定到该组统计，`verify` 会逐条与 `stats` 比对。
- 折线图 `x` 可为数值、ISO 日期字符串（如 `2026-01-01`）或分类列；`date_format` 可改日期刻度格式。

**第 4 步 Render：出图 + 统计 + 清洗表 + 代码（按图独立落盘）**

```bash
python3 "$K/vizkit.py" render --spec /app/work/spec_fig1.json --out /app/output \
  --case /input/case.json --profile /app/work/profile.json --dictionary /input/<字典文件>
```

每张图产出（`fig1` 示例）：
`figures/fig1.png`（300 dpi）、`figures/fig1.svg`（根节点宽高改写为 mm）、`figures/fig1.pdf`、
`stats_fig1.json`、`spec_fig1.json`、`cleaning_fig1.json`、
`cleaned/cleaned_fig1.csv`（**该图真正使用的清洗后数据表**，完整案例剔除后的行）、`code/clean_fig1.py`（从数据快照重算并再生成该清洗表的自包含脚本）、
`code/fig1_plot.py`（**自包含复现代码**：内嵌本图 spec 与同一绘图实现，读同目录下 `code/data_fig1.csv` 重跑，产物与主图像素一致）、`code/data_fig1.csv`（该图数据快照）；
并把所有图汇总到 `figures_manifest.json`、`stats.json`、`cleaning_report.json`。
`cleaning_fig1.json` 明确记录：`rows_in / rows_used / rows_dropped / cleaned_rows / removed_row_numbers_1based / missing_by_column_used_here / nonnumeric_in_numeric_columns / duplicate_rows_in_source / allowed_values_violations / cleaned_csv / clean_code_path / decisions`。清洗规则是「按图完整案例（complete-case）：仅剔除本图用到列中缺失或非数值的行，不做插补；重复行保留并在报告中计数」。
**渲染中途报错时**：`render` 会写 `render_error.log`，并在尚无 `result.json` 时写出一份 `status="failed"` 的诚实 `result.json`（不会静默留空目录）。

**第 5 步 Assemble：按 output_contract 组装 result.json**

```bash
python3 "$K/vizkit.py" assemble --case /input/case.json --out /app/output \
  --status complete --message "all requested figures rendered and verified"
```

`assemble` 读取每张图自己的 `stats_<id>.json` 与 `cleaning_<id>.json`，聚合写入 `result.json`：
`figures`、`captions`、`captions_by_figure`、`plotting_code`、`stats{by_figure}`、`cleaned_datasets`、
`statistical_tests{performed, by_figure, alpha, multiple_comparisons, not_computed, note, findings}`、
`findings`、`conclusion`、`cleaning_report`、`methods`、`environment`、`verification`、`anomalies`、`uncertainty`、`sources`、`change_log`。
检验不是只报一个 p 值，而是从该图快照的原始数据实算：
- 两组数值比较：Welch t 检验 + Mann-Whitney U（非参数）；
- 多组数值比较：One-way ANOVA + Kruskal-Wallis（非参数）+ Levene 方差齐性 + **Tukey HSD 事后两两比较（Tukey-Kramer 校正 p 值）** + **Dunn 事后两两比较（Holm 校正，tie-corrected normal approximation）** + 各组 Shapiro-Wilk 正态性；
- 散点：Pearson r/p + 线性拟合斜率/截距 + **Spearman 秩相关**；
- 直方图：Shapiro-Wilk 正态性；相关热图：成对 Pearson r 与 p；
- `bar_count`：**卡方拟合优度检验**（对均匀分布）；当 spec 同时给了 `hue`（第二个分类变量）时，另算 **Pearson 卡方独立性检验（correction=False）+ Cramér's V + 最小期望频数假设检查**，并绘分组柱状图；
- 无法计算的检验（如某组 n 过小）写入 `not_computed` 并说明原因，不用假值填充。
`findings` 是由实算结果生成的逐条文字结论（含统计量、自由度、p 值、样本量），`conclusion` 为其汇总；两者在契约有对应字段时会自动映射。
字段名映射按关键词（caption/图注、code/代码、figure/图、cleaning/清洗、test/hypothesis/检验、method/方法、summary/摘要、verification/校验、source/来源、anomaly/异常、uncertainty/不确定、change/变更、conclusion/finding/解读、stats/统计…），**检验类字段先于通用 stats 判断**。
**无法从数据生成的契约字段**会写成 `{"status":"not_generated","reason":…}`，同时进 `contract_gaps`、`output_contract_coverage[field]="gap_reported"`，并把 `status` 降为 `partial`（不会用 `null` 占位后宣称完整）。

**第 6 步 Verify：机械校验，修到 0 FAIL 再交**

```bash
python3 "$K/verify_output.py" --case /input/case.json --out /app/output
# 全过：exit 0 且 stdout 以 "== PASS (16/16 rules)" 结尾；否则逐条按 [FAIL] 修
cat /app/output/verify_report.json
```

16 条规则（R1–R16）逐条针对**每一张图**独立检查（详见 `resources/consistency_rules.md`）。常见 FAIL 修法见 `resources/failure_handling.md`。
R8 从该图快照重算并比对**全部汇总字段**（n / mean / sd / sem / median / q1 / q3 / min / max / ci95；散点含 r、p、斜率、截距；直方图含 counts/edges/bins；热图含 corr 与 p_values；bar_count 含 categories/counts/percent），改任何一项都会被抓到；R15 比对 manifest `plotted_values` 的全部字段；R13 额外校验 `cleaned/cleaned_<id>.csv` 存在、行数与快照按 spec 过滤结果一致。

## 自测（提交前可复跑）

```bash
bash "$SKILL_DIR/scripts/self_check.sh"          # 合成数据端到端 + 清洗代码复跑 + 17 项故障注入
python3 "$SKILL_DIR/scripts/fault_injection_test.py"   # 仅跑故障注入（17 场景）
```

两个脚本只用包内 `examples/tiny_demo.csv` 或脚本内生成的合成数据，不依赖外部固定案例。

## 红线

1. **图注/坐标轴/manifest 里的每个数字必须来自该图自己的 `stats_<id>.json`（或 `allowed_numbers`；结构化声明走 `caption_claims`）**，查不到即 R9 FAIL。
2. **轴标签必须带单位**；直方图单位写 `units.x`，占比条形图 y 轴带 `%`。
3. **有误差线就写明 SD / SEM / 95% CI**（R10）。
4. **配色默认 Okabe-Ito + 二级编码**（hatch / marker）；改色且关二级编码须实测过色盲与灰度审计（R12）。
5. **不编造**：没做的对照、没跑过的基准、没测过的分数一律不写。补不出的契约字段如实标 gap 并 `status="partial"`；检验只写真正算出来的。
6. **提交包内只放文本文件**；产物全部写 `/app/output`，不要把图片或二进制写进 Skill 目录。

## 资源索引

- `resources/spec_reference.md` — 图型与 spec 字段全集（含 bar_count + hue 独立性检验、多图、caption_claims、数据字典、日期轴）
- `BENCHMARK.md` — 本地可复现运行成本记录（无伪造对照）
- `resources/chart_selection.md` — 选图规则与拒绝清单
- `resources/encoding_readability.md` — 色板、色觉障碍与灰度审计口径
- `resources/export_specs.md` — 尺寸、分辨率、格式、每图文件清单（含 cleaned 数据集）
- `resources/annotation_and_caption.md` — 图注与标注规范
- `resources/consistency_rules.md` — R1–R16 规则原文（每图独立）
- `resources/failure_handling.md` — 常见失败与修法
- `examples/example_invocation.md` — 合成数据端到端示例（非官方固定数据集）
- `examples/tiny_demo.csv` — 合成演示数据（15 行，随机生成）
- `examples/example_spec_box.json` / `examples/example_result_excerpt.json` — 示例 spec 与脱敏结果节选