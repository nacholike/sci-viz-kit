# sci-viz-kit — 科研数据可视化 Skill 包（v3.1）

面向「表格/SQLite 数据 → 出版级图表 + 符合 output_contract 的 result.json」的纯文本 Skill。入口为 `SKILL.md`。支持多图（同一输出目录 `fig1`、`fig2`… 互不覆盖）。

## 目录（21 个文本文件，含 GITHUB_URL.txt 与 BENCHMARK.md）

```
SKILL.md                        入口：运行契约 + 第 0 步读事实依据 + 六步流程 + 红线
SUBMISSION.md                   好任务 / 好作品 / 好效果（只写实测，不写未做的对照或分数）
README.md                       本文件
SUBMISSION.md                   好任务 / 好作品 / 好效果
BENCHMARK.md                    本地可复现运行成本记录（无伪造对照）
GITHUB_URL.txt                  公开仓库链接（第一行，直达作品目录）
environment/resources.yaml      资源清单、依赖版本与安装命令
scripts/vizkit.py               profile / plan / render / assemble
scripts/verify_output.py        R1–R16 机械校验（逐图独立，含像素级复现比对、全字段比对）
scripts/self_check.sh           一键自测：合成数据端到端 + 清洗代码复跑 + 故障注入
scripts/fault_injection_test.py 17 项可复现故障注入（纯合成数据，无外部依赖）
resources/                      规则参考（spec 字段、选图、可读性、导出、图注、R1–R16、失败处理）
examples/                       合成演示数据 tiny_demo.csv、端到端示例、示例 spec、脱敏示例结果节选
```

> 关于 GitHub 附加分：包根目录 `GITHUB_URL.txt` 第一行为公开仓库链接 `https://github.com/nacholike/sci-viz-kit`。

## 快速开始

```bash
SKILL_DIR=/skills/weekly-skill           # 以 SKILL.md 实际所在目录为准
K="$SKILL_DIR/scripts"
python3 "$K/vizkit.py" profile --input /input --out /app/work/profile.json
python3 "$K/vizkit.py" plan --profile /app/work/profile.json --task "$(cat /input/task.md 2>/dev/null)" --intent auto --out /app/work/plan.json
python3 "$K/vizkit.py" render --spec /app/work/spec_fig1.json --out /app/output --case /input/case.json --profile /app/work/profile.json
python3 "$K/vizkit.py" assemble --case /input/case.json --out /app/output
python3 "$K/verify_output.py" --case /input/case.json --out /app/output
```

## 支持

- 输入：csv / tsv / xls / xlsx / json / parquet / sqlite（自动扫目录，跳过 case.json 等非表格 JSON，并列出其它输入文档；自动解析数据字典中的 unit / description / allowed_values）
- 图型：box、bar_mean_sd、bar_count（计数/百分比；可用 hue 画分组柱并做卡方独立性检验）、scatter、hist、corr_heatmap、line（line 支持数值、ISO 日期、分类 x 轴）
- 输出（每图）：PNG 300 dpi + SVG(mm) + PDF、`stats_<id>.json`、`spec_<id>.json`、`cleaning_<id>.json`、清洗后数据表 `cleaned/cleaned_<id>.csv` 与重生成脚本 `code/clean_<id>.py`、自包含复现代码 `code/<id>_plot.py`、数据快照 `code/data_<id>.csv`、`figures_manifest.json`、`stats.json`、`cleaning_report.json`、`result.json`、`verify_report.json`
- 契约：按 `output_contract` 逐字段映射；检验类字段只在真的算了检验时才填（两组 Welch t + Mann-Whitney U、多组 ANOVA + Kruskal-Wallis + Levene + Tukey HSD + Dunn-Holm + Shapiro-Wilk、散点 Pearson + Spearman、直方图 Shapiro-Wilk、bar_count 卡方拟合优度 + 带 hue 时卡方独立性检验与 Cramér's V）；补不出的字段标 `not_generated` + `status=partial`，不放假值
- 自检：16 条规则逐图独立验证，全过 exit 0；图注数字、全部组统计字段（含 sem/ci95/q1/q3/min/max）、配色、字段、PDF、清洗表行数、快照哈希、复现代码像素一致性均有对应规则拦截