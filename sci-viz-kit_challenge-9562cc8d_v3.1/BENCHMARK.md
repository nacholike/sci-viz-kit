# BENCHMARK — 本地可复现运行记录（v3.1）

## 先说清楚：这里没有伪造的对照

本包**没有**运行「基础 Agent vs Skill Agent」的同题、同模型、同预算对照实验，也没有平台隐藏案例分数。下面的数字只是本包自身在本机上的可复现测量，用于核对成本与可运行性，不冒充使用增益。

## 测量对象与命令

- 机器：本次作者执行环境（Linux 云主机，Python 3.12.11，无 GPU）。
- 命令：`bash scripts/self_check.sh`
- 内容：合成数据 `examples/tiny_demo.csv`（15 行）端到端 profile → plan → render → assemble → verify；清洗脚本独立重跑比对；17 项故障注入（每项重新运行 verify，其中含 17 次独立复现脚本子进程）。
- 实测日期：2026-12-17。

## 实测结果

| 指标 | 实测值 |
|---|---|
| `self_check.sh` 总墙钟时间 | 81.6 秒（含 17 项故障注入与复现代码像素校验） |
| 网络请求数 | 0（全流程本地计算，不访问网络） |
| 合成数据端到端校验 | `== PASS (16/16 rules)` |
| 清洗代码重跑 | `equal_after_rerun=True`（15 行） |
| 故障注入 | `caught 17/17 sabotages` |
| 单次 verify（合成示例，含像素复现） | 见本机实测约数秒；不同机器会有差异 |

## 仍缺的证据（如实列出）

- 没有同题基础 Agent 的耗时 / token / 请求数 / 正确率对照。
- 没有在官方 `/input/case.json` 的隐藏数据与完整 output_contract 上运行的结果。
- 没有官方 Harbor 安装器与资源限制下的实测记录。
