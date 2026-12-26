# 一致性规则 R1–R16（与 `scripts/verify_output.py` 一一对应，逐图独立检查）

`verify_output.py --case case.json --out OUT` 依次跑 16 条规则，写 `OUT/verify_report.json`；全过时 exit 0、stdout 以 `== PASS (16/16 rules)` 结尾。除 R1–R3、R16 外，R4–R15 对 `figures` 里的**每一张图**分别检查其自己的 stats / spec / 快照 / 代码。

| 编号 | 检查什么 | FAIL 的典型原因 |
|---|---|---|
| R1 | `result.json` 存在、可解析、`case_id` 与 `case.json` 一致 | 忘记 assemble / case_id 写错 |
| R2 | `output_contract` 要求的每个字段都**真实填充**；`status=not_generated` 的缺口或 `contract_gaps` 中列出的字段算未通过 | 有字段无法生成却仍交付；手改 result 删字段 |
| R3 | 诚实四字段齐全：`status`、`sources`、`uncertainty`、`change_log` | 手写 result 漏了 |
| R4 | 每张图的 **png / svg / pdf** 均存在且非空 | 缺 PDF；render 没跑；被删 |
| R5 | 每张 PNG 实际 DPI ≥ 299.5（300 dpi） | 外部工具重导出成 72/96 dpi |
| R6 | 由 PNG 像素与 DPI 反推的物理宽度与 manifest `width_mm` 相差 ≤ 1 mm | 改了 width_mm 没重渲染 |
| R7 | 每张 SVG 是合法 XML，根节点宽高单位为 mm | 直接使用原始 matplotlib SVG（pt） |
| R8 | 对每张图：从**它自己的** `code/data_<id>.csv` 重新计算统计量，逐项比对 `stats_<id>.json` 的**全部汇总字段**：分组 n/mean/sd/**sem**/median/**q1/q3/min/max/ci95**；散点 pearson_r/p、slope、intercept；直方图 counts/edges/bins；热图 corr/p_values；bar_count categories/counts/percent，带 hue 时含 hue_categories/counts_by_hue/percent_within_x/contingency_table/chi_square_independence；并核对快照 SHA-256 | 手改 stats（含 SEM/Q1/CI 等任一字段）/ 换错图的数据 / 篡改快照 |
| R9 | 对每张图：图注中每个数字（至少 1 个）都能在**该图自己的** stats 数值池 + `allowed_numbers` 中找到；`caption_claims` 各条与对应组统计一致（按声明值末位半个单位容差） | 图注数字写错；把 A 组的数字写成 B 组；claims 与 stats 不符；图注不含任何可溯源数字 |
| R10 | 每图 caption ≥ 20 字；存在误差线（`bar_mean_sd`、`line` 或设了 `error_bar`）时 caption 须写明 SD / SEM / 95% CI | 漏写误差线定义 |
| R11 | `x_label` / `y_label` 含对应 `units.x` / `units.y`；非直方图 `x_label` 不为空（`bar_count` percent 模式 y 轴含 `%`） | 轴标签漏单位 / 直方图单位误写 `units.y` |
| R12 | 按每图 `palette_used` 重算色觉障碍 + 灰度审计：通过，或 `secondary_encoding=true` | 换非安全配色且关掉二级编码 |
| R13 | 每图代码与快照存在，快照 SHA-256 与 manifest `data_sha256` 一致；且 `cleaned/cleaned_<id>.csv` 与 `code/clean_<id>.py` 存在，清洗表行数/列与从快照按 spec 重算的完整案例表一致 | 快照被改 / 哈希对不上 / 清洗表缺失或被截断 / 清洗脚本缺失 |
| R14 | 对每张图：把 `code/` 拷到临时目录真跑 `<id>_plot.py`，生成的 `reproduced_<id>.png` 必须与主 PNG 尺寸相同且**像素平均绝对差 ≤ 0.05/255** | 生成的代码报错 / 画的不是同一张图（少分组、少 hatch、分箱不同…） |
| R15 | 每图 manifest `plotted_values` 与该图 `stats_<id>.json` 一致，且比对**全部字段**（分组 key/n/mean/sd/sem/median/q1/q3/min/max/ci95；散点 n/r/p/slope/intercept；直方图 counts/edges/bins；热图 corr/p_values；bar_count categories/counts/percent/n，带 hue 时含 hue_categories/counts_by_hue/percent_within_x/chi_square_independence） | 手改其中一方 |
| R16 | 输出文本中无凭证样式串（`asp_` / `sk-` / `AKIA` 等） | 把密钥写进输出 |

## 设计原则

- 被断言「与源数据一致」的数字，`verify` 都从该图的快照重新算一遍，而不相信 manifest 的自述。
- 复现代码内嵌与主图相同的绘图实现和 spec，因此 R14 是像素级复现校验，而非仅「退出码为 0」。
- 路径解析：manifest 若是别的目录的绝对路径，`verify` 按文件名映射回 `--out` 目录内再检查，整个输出目录搬走仍可校验。
- `result.json` 中的 `verification` 字段由 `verify` 每次运行后回写为最新报告与 `verification_summary`。