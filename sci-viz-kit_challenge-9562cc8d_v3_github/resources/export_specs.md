# 导出规格与逐图输出文件（v3）

## 每张图固定产出

| 文件 | 说明 |
|---|---|
| `figures/<id>.png` | 300 dpi（实测 299.9994，阈值 ≥ 299.5）；白底 |
| `figures/<id>.svg` | XML 合法；根节点 `width`/`height` 由 pt 改写为 mm |
| `figures/<id>.pdf` | 矢量，TrueType 嵌入（type 42）；R4 与 png/svg 一并检查存在且非空 |
| `stats_<id>.json` | 该图独立统计量 + `data_source` / `data_source_sha256` / `data_sha256`（快照哈希） |
| `spec_<id>.json` | 该图 spec 副本 |
| `cleaning_<id>.json` | 该图清洗记录（行数、使用列缺失/非数值计数、重复行、`removed_row_numbers_1based`、`allowed_values_violations`、处理决策） |
| `cleaned/cleaned_<id>.csv` | 该图真正使用的完整案例数据表（清洗后数据，供下载/复核） |
| `code/clean_<id>.py` | 清洗重生成脚本：读同目录 `data_<id>.csv`，重算并写出 `../cleaned/cleaned_<id>.csv` |
| `code/<id>_plot.py` | 自包含复现代码：内嵌本图 spec 与同一绘图实现，读同目录 `data_<id>.csv`，写出 `reproduced_<id>.png`；与主图像素一致 |
| `code/data_<id>.csv` | 该图数据快照（加载后的表；csv 输入按字节复制，其他格式重新序列化为 CSV） |

汇总文件（每次 render 重建）：
- `figures_manifest.json`：全部图的条目（`figure_id`、`chart_type`、`title`、`files`、`png_px`、`dpi`、`width_mm`、`height_mm`、`x_label`、`y_label`、`units`、`units_source`、`field_semantics`、`caption`、`error_bar_definition`、`palette_used`、`palette_audit`、`secondary_encoding`、`data_source`、`data_source_sha256`、`data_snapshot`、`data_sha256`、`stats_path`、`spec_path`、`cleaning_path`、`code_path`、`cleaned_csv`、`clean_code_path`、`reproduce_cmd`、`plotted_values`）
- `stats.json`：`{"generated_at", "figure_count", "by_figure": {fid: stats}}`
- `cleaning_report.json`：`{"generated_at", "by_figure": {fid: cleaning}}`

## 物理尺寸（`width_mm` / `height_mm`）

- 单栏 85 mm；双栏 170 mm；默认高 = 宽 × 0.72（热图 0.95）。
- PNG 像素宽 = `width_mm / 25.4 × 300`（四舍五入）；`verify` R6 用实际像素反推宽度并与声明值比对，允许 ±1 mm。

## 复现

```bash
cd /app/output/code && python3 fig1_plot.py   # 生成 code/reproduced_fig1.png
cd /app/output/code && python3 clean_fig1.py  # 重新生成 ../cleaned/cleaned_fig1.csv
```

`verify` R14 会把 `code/` 复制到临时目录对**每一张图**都真跑一遍，并把 `reproduced_<id>.png` 与主 PNG 做像素比对（平均绝对差 ≤ 0.05/255 才通过）。