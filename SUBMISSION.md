# SUBMISSION.md｜G01 系列图的素材与风格统一

## 好任务

**面向的任务**：论文或研究汇报中「一组相关科研矢量插图」的视觉风格统一与素材复用。典型输入是 2–3 张或更多的 `series_*.svg` 图稿，附带一份 `style.json`（视觉规范），以及可选的 `assets_map.json`、若干素材 SVG（如 `sample_tube.svg`、`incubator.svg`、`plate_reader.svg`）和 `terms.csv`（术语/保留词表）。期望产出是：统一画法、图标、配色和字体的可编辑 SVG 系列图及 PNG 预览，一份可继续沿用的 `style_config.json` 与 `assets_map.json`，以及满足案例 `output_contract` 的 `result.json`。本 Skill 也覆盖「新增或替换其中一张图稿」的增量场景：加载已导出的样式与素材映射后直接对新图执行同一套规则。

**明确不处理**：不自行编造科学数据、实验结论或未知数值；不重绘位图或凭空推断 `style.json` 未给出的科学语义；不改变图稿朝向、节点拓扑、`viewBox` 与原始文本；不以「顶刊风格 / 去 AI 味」作为唯一目标。

**为什么值得做**：系列图的不一致往往不是单点错误，而是配色、字体、线宽、图标在多张图之间各自漂移；人工逐图调整既费时又难以在替换图稿后保持延续性。把统一规则沉淀为可读、可执行、可复用的配置与脚本，能让新增图稿自动继承已确认的视觉约定，同时把科学内容的保真变成可机器核验的硬约束。

## 好作品

**入口与分工**（提交包全部为 UTF-8 文本，无二进制文件）：

| 文件 | 作用 |
|---|---|
| `SKILL.md` | 入口，含合法 `name`/`description` frontmatter；给出核心判断（优先确定性 SVG 编辑而非整图重绘）、执行步骤、规则速查与适用边界 |
| `scripts/unify_series.py` | 主流程：输入清单发现与案例隔离 → 解析 style/assets_map/terms → 全系列校准 → 逐图统一与素材注入 → 导出 SVG/PNG/配置/result.json |
| `scripts/svg_lib.py` | StyleSpec 解析（别名兼容、嵌套色板、颜色列表）、角色分类、跨图稳定颜色/字号/线宽映射、内联 CSS 属性读写、`<symbol>`/`<use>` 素材注入 |
| `scripts/render_preview.py` | PNG 预览渲染：cairosvg / rsvg-convert / inkscape / ImageMagick / svglib 多后端探测，全部缺失时用纯标准库按真实 SVG 几何与配色栅格化 |
| `scripts/verify_outputs.py` | 自检：valid XML、viewBox/文本/节点数保真、字体与色板跨图一致、use→symbol 解析、result.json 契约键齐全 |
| `references/STYLE_RULES.md` | 语义槽位与键名别名表、角色判定顺序、素材注入与新增图稿复用细则 |
| `references/OUTPUT_CONTRACT.md` | Harbor 运行路径约定、交付文件清单、result.json 契约适配与降级说明 |
| `assets/style_template.json`、`assets/assets_map_template.json` | 可复用的样式与素材映射模板 |
| `SUBMISSION.md`、`GITHUB_URL.txt` | 提交说明与公开作品链接 |

**主要步骤与判断规则**：
1. 以 `case.json` 所在目录为主索引解析 `files`/`input_manifest`，避免同工作区其他案例串扰。
2. 递归解析 `style.json` 为归一化 `StyleSpec`：显式语义键优先于颜色列表，颜色列表优先于内置回退色板；只给一个字号时推导 small/body/title 阶梯。
3. 在**整套系列上一次性校准** `color_map`/`size_map`/`width_map`/`font_map`，保证同一原色跨图映射到同一规范色；角色判定先查 `id`/`class`/`data-role` 关键词，再按画布占比、父子继承与描边/填充特征推断。
4. 只修改表现属性（XML attribute 与内联 `style` 均可），保留全部科学文本、数值、坐标、`viewBox`、`transform` 与节点数量。
5. 素材按 `assets_map.json` 或同名匹配定位：每个素材规范化为一个 `<defs><symbol>`，目标处原图形仅设 `display="none"`（不删除节点）并插入 `<use>`，从而视觉统一且节点数不减。
6. `result.json` 从 `case.json` 动态读取 `output_contract` 的字段名并补齐所有必需键；`verify_outputs.py` 输出逐项自检报告。

**调用与复用**：运行时执行 `python <SKILL_DIR>/scripts/unify_series.py --case /input/case.json --task /input/task.md --work /app/work --out /app/output`，再运行 `verify_outputs.py` 自检。新增/替换图稿时，加载已导出的 `style_config.json` 中四张映射表注入 `StyleEngine`，对新图执行相同规则，不重新校准老图。仅当案例明确要求新增无素材的新视觉元素时才调用生图模型，并按 `StyleSpec` 重映射后注册为新 `<symbol>`。

## 好效果

**实际做过的验证**（均为本地自建合成样例，非官方评测分数）：按本题公开数据集 `input_manifest.json` 的文件清单结构，构造了 4 组合成案例并在本机运行 `unify_series.py` 与 `verify_outputs.py`：

- `01-01`（2 张图 + `style.json`）：自检 15/15 通过；两图文本各 9 条完全一致，节点数 17→17，色板与字体一致。
- `01-02`（3 张图 + `style.json`）：自检 19/19 通过；三图文本各 9 条一致，节点数 17→17。
- `01-03`（2 张图 + `style.json` + `assets_map.json` + 3 个素材 SVG）：自检 15/15 通过；`sample_tube`/`incubator`/`plate_reader` 在两张图中各成功注入 3 处 `<use>`，文本各 12 条一致，节点数 29→42（新增部分仅为 `<defs>/<symbol>/<use>`，未删原节点）。
- `01-04`（2 张图 + `style.json` + `terms.csv`）：自检 15/15 通过；术语表写入可复用配置与 `result.json`，原文未改。

四组案例均成功产出 SVG + PNG 预览（本机无 cairosvg/rsvg-convert，使用了内置标准库栅格化器）、`style_config.json`、`assets_map.json`、`result.json` 与 `verification_report.json`。另外单独验证了内联 `style="fill:...;font-family:..."` 属性和嵌套 `colors.stage_colors` 色板解析，均按预期生效；首次回归发现的跨案例文件串扰问题已通过 case 目录隔离修复并回归通过。

**已知限制**：公开数据集仅提供 `input_manifest.json` 文件名清单，未包含真实案例的 SVG/`style.json` 内容，因此尚未在真实题面输入上核验；纯标准库 PNG 预览对复杂 `path` 曲线（S/Q/A 等命令）为近似，可编辑矢量以 SVG 为准；若真实 `style.json` 使用本包别名表未覆盖的自定义键名，需按 `references/STYLE_RULES.md` 补充映射。平台社区讨论显示该题近期曾出现评测侧 `JudgeUnavailable`，最终成绩以平台评测结果为准。
