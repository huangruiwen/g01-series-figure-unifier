# 运行时输入输出与交付约定

## 目录约定（Harbor 官方 DeepSeek Harness）

| 项目 | 路径 |
|---|---|
| 提交 Skill 入口 | `/app/submission/SKILL.md`（运行时挂载到 `/skills/weekly-skill`） |
| 运行时输入 | `/input/case.json` 与 `/input/task.md` |
| 工作目录 | `/app/work` |
| 结果目录 | `/app/output` |
| 结果元数据 | `/app/output/result.json`（必须含 `case_id` 及 `output_contract` 全部字段） |

输入文件清单由 `case.json` 的 `files` / `input_manifest` 给出，典型形如 `inputs/series/series_a.svg`、`style.json`、`assets_map.json`、`terms.csv` 与素材 SVG。这些文件在运行时可能被解包到 `/input`、`/app/work` 或其它子目录，因此脚本按文件名与相对路径后缀递归搜索多个候选根目录，不硬编码绝对输入路径。

## 推荐执行序列

```bash
python /skills/weekly-skill/scripts/unify_series.py \
  --case /input/case.json --task /input/task.md \
  --work /app/work --out /app/output

python /skills/weekly-skill/scripts/verify_outputs.py \
  --case /input/case.json --out /app/output --work /app/work
```

若 Skill 未挂载到 `/skills/weekly-skill`，用 `--skill-root` 或把脚本所在目录替换成实际路径（提交包内 `scripts/` 与 `SKILL.md` 的相对位置固定）。

## 交付文件

- `/app/output/<原图名>.svg`：统一后的可编辑 SVG（根目录一份，`series_unified/` 一份）
- `/app/output/<原图名>.png`：基于真实 SVG 几何与配色生成的 PNG 预览；优先 cairosvg / rsvg-convert / inkscape / ImageMagick / svglib，全部不可用时自动使用纯标准库栅格化器（真实绘制形状与文本，不是空白占位）
- `/app/output/style_config.json`：可复用的样式配置（含 `style_spec`、`color_map`、`font_map`、`size_map`、`width_map`）
- `/app/output/assets_map.json`：可复用的素材对应关系（含 `symbol_id`、源文件名、目标列表）
- `/app/output/result.json`：含 `case_id` 与动态补全的 `output_contract` 全部必需字段
- `/app/output/verification_report.json`：自检明细（文本/节点/字体/色板/契约核对）

## result.json 契约适配

`unify_series.py` 会从 `case.json` 中读取 `output_contract`（也兼容 `result_contract` / `contract` / `deliverables` / `output_schema`），递归提取所有要求字段名；若该字段不在内置结果信封中，则按字段名语义（包含 `svg`/`figure`/`png`/`style`/`asset`/`file`/`count` 等）填入对应值。这样即使不同案例的契约键名不同，也不会漏字段。

执行后务必查看 `verification_report.json`。若 `ok=false`，按失败项逐条修复再重新运行脚本；如实记录无法自动修复的限制，不伪造通过状态。

## 环境限制与降级

- `scripts/` 下所有代码仅依赖 Python 3 标准库（`xml.etree.ElementTree`、`csv`、`json`、`zlib`、`struct` 等）。
- 不访问网络、不写入凭据、不依赖外部模型 API 密钥。
- 不生成或提交二进制文件到 Skill 包；运行产物中的 PNG 由平台测试时动态生成，不受提交包文本类型限制。
