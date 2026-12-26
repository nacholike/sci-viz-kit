# 失败处理（v3）

原则：**先保一个合法、诚实、可验证的最小交付，再谈完美**。`render` 崩溃会自动写 `render_error.log` 与 `status="failed"` 的 `result.json`；缺字段会标 `not_generated` + `status="partial"`；任何失败都不会被静默掩盖。

## verify FAIL 的快速修法

| FAIL | 修法 |
|---|---|
| R1 / R3 | 重跑 `assemble --case /input/case.json --out /app/output` |
| R2 | 看 `result.json` 的 `contract_gaps` 与 `output_contract_coverage`：对每个 `gap_reported` 字段，自己根据数据/图真实补出内容并写入 result.json（例如从 `stats.json`/`cleaning_figure` 取数写清），在 `change_log` 注明来源；确实无法生成就保持 `not_generated` + `status="partial"`，**不要伪造** |
| R4 | 重跑 `render --spec ... --out /app/output`；不要删 png/svg/pdf 中任何一个；外部工具二次压缩或改尺寸会导致 R4/R5/R6 失败 |
| R5 / R6 | 重跑 render；不要在外部改尺寸/DPI |
| R7 | 重跑 render（会把 SVG 根节点改成 mm） |
| R8 | 不要手改 `stats_<id>.json`（含 sem/q1/ci95 等任一字段）或快照；要换列/过滤行就改 spec 后重新 render |
| R9 | 打开该图的 `stats_<id>.json` 把图注数字换成真实值（图注至少含一个可溯源数字，如 n）；常数（1.5、-1 等）写进 `spec.allowed_numbers`；把「组—指标—数值」写进 `spec.caption_claims` 后重新 render + assemble；不要写「±1 SD」中的数字 1 |
| R10 | caption 补误差线定义（例：「误差线表示标准差（SD）」）并补足 20 字；避免写入未列入 allowed_numbers 的数字 |
| R11 | 轴标签补单位，如 `y_label: "Sepal length (cm)"`、`units: {"y": "cm"}`；直方图单位写在 `units.x` |
| R12 | 删掉 `palette` 覆盖（回默认 Okabe-Ito）或保持 `secondary_encoding` 默认 true |
| R13 | 重新 render（生成代码、快照、`cleaned/cleaned_<id>.csv` 与 `code/clean_<id>.py`）；不要手改快照或清洗表；清洗表行数应与快照的完整案例行数一致 |
| R14 | 重新 render 生成代码；不要手改 `code/<id>_plot.py`（它内嵌该图 spec 与绘图实现） |
| R15 | 重新 render（plotted_values 由 render 写出） |
| R16 | 清理输出中任何疑似密钥文本 |

## 多图时的注意点

- 每图独立 spec JSON 与 `figure_id`（`fig1`、`fig2`…）；render 多次写到同一个 `--out` 即可，`stats_<id>.json`、`spec_<id>.json`、`cleaning_<id>.json`、`code/data_<id>.csv`、`code/<id>_plot.py` 各自独立，不会互相覆盖。
- 每次 render 后建议再跑一次 `assemble` 与 `verify`（它们读取 manifest 中全部图）。
- 改某一图的 spec 只需重 render 那一图，再 assemble + verify。

## 数据层面的异常（写进 `uncertainty` / `anomalies`，不要悄悄修）

- 缺失 > 30% 的列：在 `uncertainty` 说明哪些列缺失比例高、图中如何处理。`cleaning_<id>.json` 记录使用列的缺失计数与 `rows_dropped`（complete-case，不做插补）。
- 字面缺失 token（`?`、`NA`、`-`、空串、`缺失` 等）：加载时按 NA 处理，`cleaning_<id>.json` 的 `missing_tokens_treated_as_NA` 列出。
- 常量列（n_unique = 1）：不可用于绘图或相关计算，写明并排除。
- 重复行：`profile` 与 `cleaning_<id>.json` 给出重复行数；默认保留，若去重必须写进 `change_log`。
- 分组样本量过小（某组 n < 2）：该组不参与基于均值的检验（`statistical_tests` 会跳过），在 `uncertainty` 注明。

## 渲染崩溃

- `render` 的 wrapper 会写 `render_error.log`（完整 traceback）。若输出目录还没有 `result.json`，会写一份 `status="failed"`、`error=...`、`uncertainty=[...]` 的诚实 `result.json`；若已有（例如前面图成功过），保留已有文件并返回非零退出码，由你决定是否手动把 `status` 降为 `partial`/`failed` 并在 `change_log` 记录。
- 修复后重新 render 即可覆盖。

## 提交前无法运行 verify（例如缺 python 依赖）

- 仍要写出 `result.json`，`status` 写 `partial`，`uncertainty` 写明「verify 未运行，原因：…」。**不要**伪造 `verify_report.json` 或声称 16/16 通过。

## 超出能力范围

- 数据文件不存在或无法解析：列名错误会被 `render` 以明确 ERROR 打印并生成 failed partial result；不要伪造数据。
- 任务要求的图表类型不在七种之内：选语义最接近的图型（如分类占比用 `bar_count`、双分类关联用 `bar_count` + `hue`、有测量值的组间比较用 `bar_mean_sd`/`box`）并在 `change_log` 说明，不要硬造字段。
- 卡方独立性检验的 `assumption_min_expected_ge_5=false`：结果里已给出标记与 `note`，必须在 `uncertainty` 中说明期望频数偏小，不要宣称强结论；2×2 表可补充 Fisher 精确检验。
- 数据字典与数据冲突（如字典允许取值在数据中出现越界值）：不要悄悄改数据或忽略；`cleaning_<id>.json` 的 `allowed_values_violations` 已记录，把处理口径写入 `uncertainty` 与 `change_log`。