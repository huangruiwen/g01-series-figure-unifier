# G01 样式与素材统一规则

本文件是 `SKILL.md` 的规则细则，供执行 Agent 在需要人工判断时查表。`scripts/unify_series.py` 已把这些规则实现为确定性代码，优先直接运行脚本，只在脚本无法覆盖的特殊情形才做受控手工调整。

## 1. 三条不可违背的保真红线

1. **不增删科学内容节点**：文本字符串、数值、数据点、坐标轴刻度、节点数量、连接拓扑、`viewBox`、元素坐标与 `transform` 全部保持原样。允许的例外只有：新增 `<defs><symbol>` 与 `<use>`（素材复用）、给被素材替换的原图形加 `display="none"`（节点仍在 DOM 中）。
2. **不创造或改写科学结论**：`terms.csv`、图注、样本编号、统计数值、用户提供的估计值（例如任务说明中标注为 retained 的 `11-xx data.csv` 数值）一律原样保留。
3. **只改表现属性**：`fill`、`stroke`、`stroke-width`、`stroke-linecap/linejoin`、`font-family`、`font-size`、`font-weight`、`rx/ry`、`opacity`。不改 `d`、`points`、`x/y/width/height`（除 `<use>` 的定位属性）、`transform`、文本内容。

## 2. StyleSpec 语义槽位与键名兼容

`style.json` 的键名在不同案例中可能不同。`svg_lib.parse_style_spec` 递归遍历 JSON，用去下划线/连字符/空格后的小写键匹配别名，并同时收集所有颜色值。

| 语义槽位 | 常见键名 | 用途 |
|---|---|---|
| `background` | background, bg, canvas 等 | 画布背景 |
| `surface` | surface, card, panel 等 | 卡片/阶段容器填充 |
| `border` | border, stroke, outline, frame | 容器描边 |
| `text` | text, textcolor, foreground, fg | 正文与标签 |
| `muted` | muted, secondarytext, caption | 次要文字 |
| `grid` | grid, axis, tick, rule | 网格与坐标轴 |
| `primary` / `secondary` | primary, main, secondary | 主要/次要数据系列 |
| `accent` | accent, highlight, orange | 强调与警示 |
| `danger` / `success` | danger, error, success, green | 语义状态色 |
| `icon` | icon, iconcolor, iconstroke | 图标描边 |
| `family` | fontFamily, font, fontstack, 字体 | 全系列统一字体栈 |
| `title_size` / `body_size` / `small_size` | titleSize, fontSize, smallSize | 字号阶梯 |
| `width` / `thin_width` | strokeWidth, lineWidth, thinLineWidth | 线宽两档 |
| `radius` | radius, cornerRadius, borderRadius | 卡片圆角 |

冲突处理优先级：
1. 显式语义键（如 `palette.primary`）> 通用颜色列表 > 内置回退色板。
2. 若只给出一个字号，则按 `title=1.35×`、`body=1×`、`small=0.78×` 推导阶梯，并保持原图字号大小顺序。
3. 若只给出颜色列表，按出现顺序依次填入 `primary → secondary → accent → danger → success → icon → surface → border → grid → muted → text → background`。
4. 跨图颜色映射在**整套系列校准一次**（`StyleEngine.calibrate`），同一原始颜色在全系列映射到同一目标色，避免逐图独立映射导致同物异色。

## 3. 元素角色判定顺序

1. `id` / `class` / `data-role` / `aria-label` / `inkscape:label` 中的关键词（中英文），按 `background → surface → grid → title → text → icon → accent → data` 命中。
2. `text` / `tspan` / `textPath` → 文本角色；含 `title/heading` 线索者为 `title`。
3. 覆盖 ≥90% 画布的 `<rect>` → `background`；≥25%×15% 者 → `surface`。
4. 继承父容器角色（当父级是 `icon`、`surface`、`background`、`grid`）。
5. 缺省：`stroke` 主导者为 `data`，小尺寸填充图形为 `icon`。

角色 → 规范色：`background/surface/border/text/muted/grid/icon` 强制映射到对应语义槽；`data/title/accent` 沿用校准表中的同色相规范色，保持不同数据系列之间的区分度。

## 4. 素材对应关系（assets_map.json）

支持以下任意输入形态（脚本自动归一化）：
- `{"assets": {"sample_tube": {"source": "inputs/series/sample_tube.svg", "targets": ["tube_a"], "count": 2}}}`
- `{"mappings": [{"asset": "sample_tube", "file": "...", "target": "tube_a"}]}`
- `{"sample_tube": "tube_a"}`（简写，按同名素材文件解析）
- 无 `assets_map.json` 时，自动以素材文件主名（如 `sample_tube`）匹配 SVG 中同名的 `id`/`class`/文本。

注入规则：
1. 每个素材 SVG 转成 `<symbol id="unified-asset-<name>" viewBox="...">`，内部颜色与线宽按同一 `StyleSpec` 规范化，确保图标画法与配色在整套系列里完全一致。
2. 按 `targets` 定位目标元素（先精确匹配 `id`/文本，再模糊匹配 `class`/标签词），遵守 `count` 上限。
3. 对目标元素内的纯图形子元素设置 `display="none"`（**不删除节点**），随后插入一个 `<use href="#unified-asset-<name>">` 覆盖其外接框；含文本的子树保留。
4. 若目标不存在或 count 不匹配，在 `result.json` 的 `verification` 中如实记录，不强行猜测。

## 5. 新增/替换图稿的复用流程

1. 读取已导出的 `style_config.json`（含 `style_spec` 与跨图 `color_map`、`font_map`、`size_map`、`width_map`）和 `assets_map.json`。
2. 先对新图调用 `StyleEngine(style_config["style_spec"])`，再注入已保存的四张映射表（避免重新校准导致老图颜色漂移）。
3. 执行 `unify_figure` 同样的角色/字号/线宽/素材规则。
4. 导出 SVG + PNG，并把新图的文件名追加到 `result.json` 的 `outputs`/`figures` 字段，同时保留原 `case_id`。

## 6. 何时才调用生图模型

- **不要**用生图模型重绘整张系列图：像素级生成无法保证节点数、文本、坐标与科学内容保真，也无法产出可编辑 SVG。
- 给定素材 SVG 时，直接复用给定素材（按第 4 节注入），不重新生成图标。
- 只有当案例**明确要求新增一个没有提供素材的新视觉元素**时，才可由模型生成新图形；生成后必须按本 `StyleSpec` 重映射颜色/字体/线宽，并作为新 `<symbol>` 注册进 `assets_map.json`，供后续图稿继续复用。
