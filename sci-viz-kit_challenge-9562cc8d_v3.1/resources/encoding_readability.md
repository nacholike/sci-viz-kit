# 编码与可读性

## 默认配色：Okabe-Ito（色觉障碍安全）

```
#0072B2 蓝   #E69F00 橙   #009E73 绿   #D55E00 朱红
#CC79A7 紫红 #56B4E9 天蓝 #F0E442 黄   #333333 深灰
```

顺序固定，不随图型改变，保证同一 Skill 产出的系列图风格一致。

## 二级编码（默认开启，`secondary_encoding=true`）

颜色之外同时用非颜色通道区分系列：柱/箱用斜线、点、网格、交叉线 hatch 轮换；散点/折线用圆、方、三角、菱形 marker 轮换。灰度打印或色觉障碍读者只看灰度也能区分。

## 配色审计口径（`vizkit.py palette_audit`）

对 spec 实际用到的颜色列表逐一计算：

- **色觉障碍模拟**：Machado (2009) 严重度 1.0 的 deutan / protan 矩阵在线性 RGB 上模拟，转 CIE Lab 求两两 ΔE76 的最小值。
- **灰度**：相对亮度转 L*，求两两 L* 差的最小值。
- **判定**：色觉障碍最小 ΔE ≥ 12 且灰度最小 L* 差 ≥ 10 → 不依赖二级编码也安全；否则必须 `secondary_encoding=true`。
- 结果写进 `figures_manifest.json` 的 `palette_audit`，`verify` 重算比对（R12）。热图使用 `RdBu_r` 发散色图（固定 -1..1），`palette_used` 记两端点 `#0072B2` / `#D55E00`。

本 Skill 统一 Okabe-Ito，不为个别图改色；若确需改色必须保留二级编码并确认 R12 通过。

## 字体与渲染

- 无衬线字体栈：DejaVu Sans → Noto Sans CJK SC → WenQuanYi → sans-serif；中文标题/图注不乱码，缺字时回退。
- SVG 文字转路径（`svg.fonttype=path`），换机器打开不丢字；PDF 内嵌 TrueType（`pdf.fonttype=42`）。
- 字号：标题 9.5 pt，轴标签 9 pt，刻度 8 pt，图内标注 6–7 pt，随画布宽度缩放。