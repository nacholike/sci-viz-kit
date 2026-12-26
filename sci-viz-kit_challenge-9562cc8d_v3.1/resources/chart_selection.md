# 选图规则（与 `vizkit.py plan` 的判定一致）

`plan` 的输入是 `profile.json` 的列角色（numeric / categorical / binary / datetime / text）与任务文本。`--task` 接受任务字符串或文件路径；未给时尝试读 `/input/task.md`。它只给建议，最终 spec 由你写；偏离推荐时请在 `result.json` 的 `change_log` 写一句数据层面的理由。

## 意图 → 图型（关键词按顺序匹配：correlation → trend → distribution → composition → comparison）

| 意图（关键词示例） | 推荐图型 | 需要的列 |
|---|---|---|
| correlation / 相关 / 关系 / 关联 / correlation / relationship / association | `scatter`（两变量）或 `corr_heatmap`（≥3 个数值变量） | 数值 × 数值 |
| trend / 趋势 / 随时间 / 时间序列 / trend / over time / time series | `line` | 有序 x（数值/日期/分类）+ 数值 y |
| distribution / 分布 / 直方图 / 正态 / distribution / histogram | `hist`（单变量）或 `box`（分组） | 数值（分组用分类列） |
| composition / 占比 / 构成 / 比例 / share / proportion | `bar_count`（无 y 数值列时，计数/百分比条形图；有第二个分类变量时加 `hue` 做分组柱 + 卡方独立性检验）或 `bar_mean_sd`（有数值测量时）；不建议饼图 | 分类（+ 第二个分类 hue / 数值，可选） |
| comparison / 比较 / 对比 / 差异 / 组间 / comparison / compare / difference / group | `box`（分布）或 `bar_mean_sd`（均值）；只有分类列时回退 `bar_count` | 分类 + 数值（或仅分类） |

无关键词命中时按结构兜底：有分类且 ≥1 数值 → comparison；只有分类列且无数值 → composition（`bar_count`）；≥2 数值 → correlation；否则 distribution。分类列按名字关键词（分类/类别/category/class/species/type/种类/状态/stage 优先，比较类优先 处理/组/group/treatment/condition）与基数排序选取，不盲取第一列。

## 拒绝清单（`plan.json` 的 `rejected`）

- 饼图/环形图：角度不如长度可读，超过 4 类几乎不可读；改排序条形图。
- 3D 图、阴影、渐变：透视扭曲数值、印刷失真、不利灰度再现。
- 截断 y 轴柱图：柱高编码长度，必须从 0 起；需强调差异改用点图/箱线图并注明。
- 双 y 轴：两条轴刻度可被任意缩放，容易制造虚假相关；拆成两面板或归一化同轴。

## 强制元素（`required_elements`）

1. 每图有 `caption`（≥ 20 字，见 `annotation_and_caption.md`）
2. 轴标签带单位
3. 标注样本量 n（柱顶 / 图内标注或图注）
4. 有误差线时写明其定义（SD / SEM / 95% CI）
5. 颜色 + 二级编码（hatch / marker）同时区分系列
6. 300 dpi PNG + 矢量 SVG/PDF
7. 自包含复现代码 `code/<id>_plot.py`
8. 该图数据快照 `code/data_<id>.csv` 与 SHA-256，以及清洗后数据表 `cleaned/cleaned_<id>.csv` 与 `code/clean_<id>.py`
10. 双分类关联问题：用 `bar_count` + `hue`，读取 `statistical_tests.by_figure.<id>.chi_square_test_of_independence` 的卡方、df、p 与 Cramér's V，并留意最小期望频数提示
9. `result.json` 覆盖 `output_contract` 全部字段（补不出的如实标 gap）+ `status/sources/uncertainty/change_log`
