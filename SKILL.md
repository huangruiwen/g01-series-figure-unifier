---
name: g01-series-figure-unifier
description: Unify visual style and reuse scientific figure assets across a multi-figure series. Use when given several related SVG figures plus a style.json, optional assets_map.json, asset SVGs or terms.csv, and asked to make their object rendering, icons, colors and fonts consistent while preserving original scientific content, node counts and layout orientation, and to export reusable asset-to-stage mappings, style configuration and result.json.
---

# G01｜系列图的素材与风格统一

本 Skill 把「一套系列科研插图的风格统一 + 素材复用 + 规则可延续」变成确定性的 SVG 规范化流程。目标是让同一系列的所有图稿共享**同一套语义色板、字体阶梯、线宽和图标画法**，同时严格保留原有科学内容、节点数量、布局方向与文本内容，并产出可供新增/替换图稿继续沿用的配置。

## 核心判断（先读这一条）

**优先确定性 SVG 编辑，不要用生图模型重绘整张图。**
生图模型无法保证数值、标签、节点数和可编辑性；只有在案例明确要求新增一个**没有提供素材**的新视觉元素时，才调用生图模型生成该元素，并按本 Skill 的 StyleSpec 重映射其颜色/线宽后注册为新 `<symbol>`。给定素材 SVG 时一律直接复用。

## 适用与边界

- **适用**：由若干 `series_*.svg` 组成的系列图；输入含 `style.json`（或明确视觉规则），可选 `assets_map.json`、素材 SVG、`terms.csv`；要求输出统一 SVG、PNG 预览、可复用配置与 `result.json`。
- **不处理**：自行编造科学数据或结论、推断未知实验结果、把「顶刊风格/去 AI 味」当唯一目标、改变图稿朝向或节点拓扑、替换原始数值与术语。

## 输入与输出路径（Harbor 运行约定）

- 输入：`/input/case.json`、`/input/task.md` 及清单中列出的 `inputs/series/*` 文件；脚本会在 `/input`、`/app/work`、`/app` 及 case.json 所在目录下递归定位，不依赖硬编码路径。
- 输出目录：`/app/output`（结果元数据 `/app/output/result.json` 必须含 `case_id` 与 `output_contract` 全部字段）。

## 执行步骤

### 步骤 1｜读取输入、建立清单

阅读 `/input/case.json` 与 `/input/task.md`，确认 `case_id`、`files`/`input_manifest` 列出的 SVG/JSON/CSV、以及 `output_contract`（若存在）。特别留意任务书中声明为 **retained / 必须保留** 的数值、术语或用户估计值。

### 步骤 2｜一键执行统一与导出

```bash
python <SKILL_DIR>/scripts/unify_series.py \
  --case /input/case.json --task /input/task.md \
  --work /app/work --out /app/output
```

`<SKILL_DIR>` 为 `SKILL.md` 所在目录（通常为 `/skills/weekly-skill` 或 `/app/submission`）。脚本自动完成：

1. 解析 `style.json` → 归一化 `StyleSpec`（语义色板、字体族、字号阶梯、线宽、圆角、图标样式），兼容 camelCase/snake_case/嵌套/中文键名及颜色列表。
2. 解析 `assets_map.json` 与素材 SVG → 建立统一素材对应关系；若缺映射表则按素材名匹配同名对象 `id`/`class`。
3. 在**整套系列上一次性校准** `color_map`/`size_map`/`width_map`/`font_map`，保证同一原色在全系列映射到同一规范色，避免逐图漂移。
4. 逐图按角色（background/surface/border/grid/text/title/icon/accent/data）仅修改表现属性；不增删元素、不改坐标/`viewBox`/`transform`/文本。
5. 将每个素材 SVG 规范化为 `<defs><symbol>`，在目标对象处设置原图形 `display="none"`（保留节点）并插入 `<use>` 完成图标复用。
6. 导出统一 SVG、PNG 预览（优先 cairosvg/rsvg-convert/inkscape/ImageMagick，缺失时用脚本内置的真实几何栅格化器）、`style_config.json`、`assets_map.json` 与 `result.json`。

### 步骤 3｜自检并修复

```bash
python <SKILL_DIR>/scripts/verify_outputs.py \
  --case /input/case.json --out /app/output --work /app/work
```

检查 `verification_report.json` 的 `ok` 字段。若 False，按失败项逐条处理：文本变动或节点减少属于严重违规，必须回退该处修改；素材 `<use>` 未命中时核对 `assets_map.json` 的 targets；契约字段缺失时补写 `result.json` 对应键。绝不伪造通过结论。

### 步骤 4｜人工复核（仅在需要时）

- 若 `style.json` 采用脚本未覆盖的自定义键名，按 `references/STYLE_RULES.md` 第 2 节补充别名，或在 `style_config.json` 中直接写明规范 `style_spec` 后重跑脚本。
- 若案例要求**新增/替换一张图稿**，先读已有的 `style_config.json` 与 `assets_map.json`，把 `color_map` 等四张映射表注入 `StyleEngine`，再对新图执行相同规则；不要重新校准整套系列，以免老图颜色漂移。
- 若任务要求特定输出文件名或 `result.json` 额外字段，以 `/input/case.json` 的 `output_contract` 为准，脚本已自动补齐契约键；必要时人工补充语义化值。

## 规则速查（详见 `references/STYLE_RULES.md`）

| 维度 | 规则 |
|---|---|
| 配色 | 语义槽位来自 `style.json`；同原色全系列同映射；不同数据系列保留色相区分度 |
| 字体 | 全系列统一 `font-family`；原字号按分位映射到 small/body/title 三档，保持层级顺序 |
| 线宽 | stroke 元素统一为 width / thin_width 两档；cap/join 统一 |
| 图标 | 每个素材仅定义一个 `<symbol>`，所有图稿用 `<use>` 引用，颜色/线宽与 StyleSpec 一致 |
| 保真 | 文本、数值、节点数、`viewBox`、坐标、`transform`、布局方向零修改 |
| 复用 | `style_config.json` + `assets_map.json` 随案例导出，供下一张图直接加载 |

## 依赖与限制

- 仅依赖 Python 3 标准库；不联网、不需要模型 API 凭证、不读取任何 secrets。
- 输出 PNG 由运行时生成，不写入 Skill 包；提交包内只放文本类文件。
- 纯标准库栅格化器对复杂 `path` 曲线（如 S/Q/A 命令）为近似预览；可编辑矢量以 SVG 为准，若环境有 cairosvg/rsvg-convert 会自动优先使用。
- 输入若不是 SVG 而是位图或缺少 `style.json`，本 Skill 不适用于该案例，应如实说明限制，不得凭空编造样式或科学内容。
