# 端到端示例（合成演示数据，非任何官方固定案例）

> 本目录的 `tiny_demo.csv` 是**随机生成的合成数据**（3 个处理组 × 5 个重复 = 15 行，列：`treatment, replicate, plant_height_cm, chlorophyll_spad`），与官方固定数据集（UCI Concrete / Iris / Wine 及任何 SQLite 库）无任何重合。下面的数字全部来自这份合成数据的实际运行；评测时请对 `/input` 下的真实输入重新执行 profile → plan → render → assemble → verify，不要照抄这里的列名、数值或结论。

```bash
SKILL_DIR=/skills/weekly-skill          # 本包被安装到的目录（以 SKILL.md 实际所在位置为准）
K="$SKILL_DIR/scripts"
mkdir -p /app/work /app/output
cp "$SKILL_DIR/examples/tiny_demo.csv" /app/work/tiny_demo.csv   # 仅用于本地试跑示例

# 0. 先读输入约定与数据字典（如有）
ls /input; cat /input/case.json; cat /input/task.md 2>/dev/null

# 1. 数据画像
python3 $K/vizkit.py profile --input /app/work/tiny_demo.csv --out /app/work/profile.json
# → treatment: categorical(3 levels); plant_height_cm: numeric(unit cm); chlorophyll_spad: numeric

# 2. 选图建议（--task 可以是任务字符串，也可以是 task.md 的文件路径）
python3 $K/vizkit.py plan --profile /app/work/profile.json \
  --task "Compare plant height across three fertilizer treatments and summarise the result." \
  --intent auto --out /app/work/plan.json
# → intent=comparison (matched keyword 'compare'); recommended=['box', 'bar_mean_sd']

# 3. 写 spec（见 example_spec_box.json；注意 data.path 指向 /app/work/tiny_demo.csv）

# 4. 出图（每图一次 render；同一输出目录可继续渲染 fig2、fig3…，互不覆盖）
#    --profile 会自动把数据字典里的单位补到 spec 未写的轴，并记录 field_semantics
python3 $K/vizkit.py render --spec /app/work/spec_fig1.json --out /app/output \
  --case /input/case.json --profile /app/work/profile.json
# → [render] fig1 (box) -> /app/output/figures/fig1.png [1003x722px @ 299.9994dpi], palette_pass=True, secondary=True

# 5. 组装 result.json（按 output_contract 逐字段映射；无法生成的字段标为 gap 并置 status=partial）
python3 $K/vizkit.py assemble --case /input/case.json --out /app/output \
  --status complete --message "box plot of plant height by treatment (synthetic demo)"

# 6. 机械校验（会把最新报告回写进 result.json 的 verification / verification_summary）
python3 $K/verify_output.py --case /input/case.json --out /app/output
# == PASS (16/16 rules) -> /app/output/verify_report.json
```

## 该示例产出的目录结构（单图；多图时每个 `figN` 各有一份）

```
/app/output/
  result.json                 契约字段 + status/sources/uncertainty/change_log + verification
  verify_report.json          R1–R16 结果
  figures_manifest.json       全部图的清单（每图含 stats_path/spec_path/code_path/data_snapshot）
  figures/fig1.png|svg|pdf    300 dpi PNG、mm 单位 SVG、矢量 PDF
  stats_fig1.json             该图自己的统计量（分组 n/mean/sd/sem/median/q1/q3/min/max/ci95 等）
  spec_fig1.json              该图的输入 spec 副本（含 field_semantics / units_source）
  cleaning_fig1.json          该图的缺失/非数值/重复行/越界取值/处理决策记录
  cleaned/cleaned_fig1.csv    该图真正使用的清洗后数据表（完整案例）
  code/clean_fig1.py          从数据快照重算并再生成 cleaned/cleaned_fig1.csv
  stats.json                  聚合视图 {"figure_count": 1, "by_figure": {"fig1": …}}
  cleaning_report.json        聚合清洗记录
  code/fig1_plot.py           自包含复现代码（内嵌 spec 与同一绘图实现）
  code/data_fig1.csv          该图的数据快照（SHA-256 记录在 manifest/stats）
```

## 合成示例的关键数字（来自 `stats_fig1.json`，可对照 `example_result_excerpt.json`）

- 总样本 n = 15，三组各 n = 5。
- Control 株高均值 11.942 cm；LowDose 15.598 cm；HighDose 18.694 cm（图注中写成 11.94 / 15.6 / 18.69，并通过 `caption_claims` 与组统计逐项绑定）。
- 图注里的 `15`、`5` 来自 `n_total` 与组 `n`；`1.5`（IQR 系数）不来自统计量，显式写进 `allowed_numbers`。
- `assemble` 从快照的原始数据实算统计检验（3 组 × 5）：One-way ANOVA F(2, 12) = 266.9，p = 1.13e-10；Kruskal-Wallis H = 12.5，p = 0.00193；Levene p = 0.533；Tukey HSD 三对两两比较校正 p = 7.35e-11 / 8.63e-08 / 5.42e-07（见 `result.json` 的 `statistical_tests.by_figure.fig1` 与 `findings`）。
- 占比/计数图（无 y 数值列）用 `bar_count`：`{"chart_type":"bar_count","x":"category_col","value_mode":"percent"}`；中文列名同样可用，`cleaning_fig1.json` 会给出清洗行号，`cleaned/cleaned_fig1.csv` 是可下载的清洗后数据表。
- 数据字典（如 `data_dictionary.json`：`{"fields":[{"name":"col","unit":"cm","description":"…","allowed_values":[…]}]}`）放在输入同目录即可被 `profile` 自动发现并解析。

## 其他图型的 spec 骨架

散点（相关，支持 `hue` 分组着色 + 形状）：

```json
{"figure_id":"fig2","chart_type":"scatter","data":{"path":"/app/work/your.csv"},
 "x":"col_a","y":"col_b","hue":"group_col",
 "x_label":"Col A (cm)","y_label":"Col B (cm)","units":{"x":"cm","y":"cm"},
 "title":"Col B vs Col A","width_mm":85,
 "caption":"图 2. …（n = …），点形与颜色区分各组，虚线为全部样本的线性拟合。"}
```

柱状均值 + SD（`bar_mean_sd`，`error_bar: "sd"`，caption 必须写「误差线表示 ±1 标准差（SD）」）；直方图（`hist`，被统计列写在 `y`，单位写 `units.x`）；相关热图（`corr_heatmap`，`columns` 可选，色标固定 -1..1）；折线（`line`，x 可为数值、ISO 日期字符串或分类，按 x 分组求均值 ± 误差线）。字段细节见 `resources/spec_reference.md`。
