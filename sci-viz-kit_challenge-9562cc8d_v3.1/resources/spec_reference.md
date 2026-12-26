# spec 字段与图型参考（v3.1）

一个 spec 描述**一张图**。多图请写多个文件（`spec_fig1.json`、`spec_fig2.json`…），`figure_id` 互不相同；同一输出目录连续 render 不会互相覆盖。

## 通用字段

| 字段 | 必填 | 说明 |
|---|---|---|
| `figure_id` | 是 | 文件名前缀，小写字母数字下划线，如 `fig1`、`fig2` |
| `chart_type` | 是 | `box` / `bar_mean_sd` / `bar_count` / `scatter` / `hist` / `corr_heatmap` / `line` |
| `data` | 是 | `{"path": "/input/xxx.csv"}`；SQLite 用 `{"path": "/input/xxx.sqlite", "table": "表名"}` 或 `"sql": "SELECT ..."`；xlsx 可用 `"sheet"` |
| `x` / `y` | 视图型 | 列名；`hist` 只用 `y`（被统计的变量，画在横轴）；`bar_count` 只用 `x`（分类列） |
| `hue` | 否 | 分组列（`box`、`bar_mean_sd`、`scatter` 支持） |
| `x_label` / `y_label` | 是 | 轴标签。**必须含单位**（若有单位） |
| `units` | 有单位时必填 | `{"x": "...", "y": "..."}`，键与轴一一对应。直方图单位属于变量轴 → `units.x` |
| `title` | 建议 | 图标题（句首大写，不写结论） |
| `caption` | 是 | 图注，≥ 20 字，含 n；有误差线须含其定义；每个数字须能在**本图** `stats_<id>.json` 或 `allowed_numbers` 中找到 |
| `allowed_numbers` | 否 | 图注中出现但不属于统计量的常数白名单（如 `1.5`（IQR 系数）、`-1`、`1`（色标端点/标准差倍数）） |
| `caption_claims` | 否 | 结构化声明列表 `[{"group": "<组名>", "metric": "mean", "value": 11.94}]`，`verify` 逐条比对 `stats.groups[key=[group]][metric]`（容差为最后一位小数的半个单位） |
| `width_mm` / `height_mm` | 建议 | 物理尺寸 mm，默认 85 × 61.2（热图默认高 0.95×宽） |
| `error_bar` | 有误差线时 | `sd`（默认）/ `sem` / `ci95` |
| `value_mode` | 否 | 仅 `bar_count`：`count`（计数，默认）或 `percent`（百分比，自动给 y 轴补 `%` 单位） |
| `palette` | 否 | 默认 Okabe-Ito；改色须过 R12 |
| `secondary_encoding` | 否 | 默认 `true`（用 hatch/marker 作二级编码）；设 `false` 须仅凭配色通过审计 |
| `date_format` | 否 | `line` 图日期轴刻度格式，默认 `%Y-%m-%d` |
| `bins` | 否 | `hist` 分箱数；默认 `round(sqrt(n))` 截到 [5, 30] |
| `columns` | 否 | `corr_heatmap` 参与计算的数值列；默认前 8 个数值列 |
| `cmap` | 否 | `corr_heatmap` 色图，默认 `RdBu_r`，色标固定 -1..1 |
| `regression_line` | 否 | `scatter` 是否画 OLS 拟合虚线，默认 `true` |

## 各图型要点

### `box`（分组分布比较）
- `x` 分类列；`y` 数值列；`hue` 可省（或用于二阶分组，此时图例为 hue）。
- 箱线 + 抖动原始散点；`stats.groups[]` 含 `key` / n / mean / sd / sem / median / q1 / q3 / min / max / ci95；R8/R15 比对全部这些字段。

### `bar_count`（分类计数 / 占比 / 双分类分组）
- `x`：分类列；不需要数值列；`value_mode`: `count`（默认，纵轴为计数）或 `percent`（纵轴为百分比，`units.y` 未写时自动补 `%` 并记 `units_source.y="default:percent"`）。
- `hue`（可选）：第二个分类列；给了 hue 后画分组柱状图（color+hatch），percent 模式为「在每个 x 类别内按 hue 归一化」，stat 增加 `hue_categories` / `contingency_table` / `counts_by_hue` / `percent_within_x` / `hue_n`。
- 统计：无 hue 时卡方拟合优度（对均匀分布）；有 hue 时另算 Pearson 卡方独立性检验（`correction=False`）+ `cramers_v` + `min_expected` + `assumption_min_expected_ge_5` 标记（期望频数 <5 时提示谨慎解释；2×2 可考虑 Fisher 精确检验）。
- 柱顶标注计数（percent 模式标百分比）；`stats` 含 `categories` / `counts` / `percent` / `n_total`。不要用饼图。

### `bar_mean_sd`（均值比较）
- `x` 分类列；`y` 数值列；`error_bar` 选 `sd`/`sem`/`ci95`；柱顶标 `n=…`。
- caption 必须写明误差线定义。柱子从 0 起。

### `scatter`（相关/关联）
- `x`、`y` 两个数值列；`hue` 分组着色 + marker 形状（二级编码）；`regression_line` 默认 true。
- 图内标注 `r = …，n = …，P < …`（来自 `stats`，`scipy.stats.pearsonr`）。

### `hist`（单变量分布）
- `y`：被统计的数值列；`bins` 可省；`units.x` 写该变量单位；`y_label` 默认 `Count`。

### `corr_heatmap`（多变量相关矩阵）
- `columns` 可省（默认全部数值列，最多 8 列）；格内标 2 位小数 Pearson r，colorbar 标 `Pearson r`。
- `stats` 含 `corr`、`p_values`、`columns`、`n_columns`、`n_total`。

### `line`（趋势/随有序变量变化）
- `x`：**数值、ISO 日期字符串、或分类列**；`y`：数值列；按 x 分组求均值 ± 误差线（`error_bar` 默认 `sd`）。
- 数值 x 自动按数值排序；日期 x 解析为日期轴（`date_format` 控制刻度）；分类 x 按组名字典序画为等距类别轴。

## 数据字典与单位自动补全

- `profile` 自动发现文件名含 `dict / dictionary / schema / fields / columns / 字段 / 数据字典 / 说明` 的 `.json / .yaml / .yml / .csv / .tsv / .md / .txt`，解析为 `data_dictionary: {列名: {unit, description, allowed_values, source}}`，字典文件不会被当成数据表；其余非数据文档列在 `input_documents`。
- `render --profile profile.json` 或 `--dictionary <文件>` 会：① 用字典 `unit` 补全 spec 未写的 `units.x/y`，并在 `units_source` 记 `data_dictionary:<文件名>`；② 把用到的列语义写入 `stats`/manifest 的 `field_semantics`；③ 若字典给了 `allowed_values` 而数据中出现越界值，写入 `cleaning_<id>.json` 的 `allowed_values_violations`。
- 支持的字典 JSON 形状：`{列名: {unit, description, allowed_values}}`、`{"columns": ...}`、`{"fields": [...]}`（列表元素含 `name/column/field/字段` 与 `unit/单位`、`description/desc/说明`、`allowed_values/allowed/允许取值`），以及 CSV/TSV、YAML、Markdown/文本条目。

## 洗净后的数据集（每图一份）

`render` 按「完整案例（complete-case）」写出该图真正使用的数据表：`cleaned/cleaned_<figure_id>.csv` 与重生成脚本 `code/clean_<figure_id>.py`（从 `code/data_<figure_id>.csv` 重算并写到 `../cleaned/`，可独立运行逐行复现）。`cleaning_<figure_id>.json` 记录 `rows_in / rows_used / rows_dropped / cleaned_rows / removed_row_numbers_1based / missing_by_column_used_here / nonnumeric_in_numeric_columns / duplicate_rows_in_source / allowed_values_violations / cleaned_csv / clean_code_path / decisions`。

## 逐图输出文件（`fig1` 为例）

`figures/fig1.{png,svg,pdf}`、`stats_fig1.json`、`spec_fig1.json`、`cleaning_fig1.json`、`cleaned/cleaned_fig1.csv`、`code/clean_fig1.py`、`code/fig1_plot.py`、`code/data_fig1.csv`；汇总文件 `figures_manifest.json`、`stats.json`（`{"figure_count", "by_figure"}`）、`cleaning_report.json`。

## SQLite 数据

`"data": {"path": "/input/db.sqlite", "table": "measurements"}` 或 `"sql": "SELECT ..."`。`profile --input /input/db.sqlite` 会自动列出库中所有表及其列画像；选表写进 spec 的 `data.table` 即可。无论输入是 csv 还是 sqlite/xlsx，快照统一写成 `code/data_<id>.csv`（加载后的表），复现代码只读这份 CSV。