---
name: drawio-skill
description: 用于 draw.io/diagrams.net 用例图的标准化、解析与校验。适用于：分析 drawio XML、提取节点/连线/样式细节、制定或执行用例图规范、基于模板生成新用例图、检查样式一致性、自动修复常见违规、检测交叉线并添加 Line Jumps。也适用于处理从 Visio (.vsdx) 导入的 drawio 文件 — 自动检测 Visio 来源并安全修复 NaN 字号等导入问题，同时保留语义颜色和连线布局不变。
---

# draw.io 用例图标准化 Skill

## 概览

本技能提供一套基于模板的 draw.io 用例图标准与工具，确保所有工程师输出统一风格的用例图，并能从 XML 中完整提取细节进行复核。支持从模板新建和从 Visio 导入两种工作流。

## 工作流程（必遵循）

### 1) 新建用例图
- 复制 `assets/usecase-template.drawio.xml` 作为起点。
- 使用模板中的现有节点/容器做格式刷，不手动改样式参数。
- 仅替换文本、增删节点、调整布局。
- 角色名称放在 Actor 图标下方并与图标分组；容器标题用独立文本框置于顶部。
- 连线可使用正交折线或直连线（两种均合法），设置 entry/exit，并分车道避免重叠。
- 第三方平台/外部系统统一使用 `MJ_EX_` 前缀与浅灰分区底色。

### 2) 修正/校验已有用例图（核心流程）

当用户说"帮我修正/校验这个 drawio 文件"时，严格按以下顺序执行：

**Step 1：诊断（只看不动）**
```bash
python3 scripts/extract_drawio_inventory.py <file> --output <report.md>
python3 scripts/validate_drawio_standard.py <file>
```
分析校验报告，把问题分成两类：
- **A类 — 图的问题**（font-size、node-size、NaN、page-settings）→ 用 `--fix` 自动修
- **B类 — 模板的问题**（node-style、edge-style 大面积违规）→ 说明模板白名单可能需要扩展

**Step 2：判断是改图还是改模板**
- 如果 node-style/edge-style 违规超过 20 个，大概率是模板白名单太窄，不是图画错了
- 此时应该分析图中使用的样式是否有合理的语义（如颜色区分版本、连线区分路径类型）
- 如果样式合理 → 扩展模板白名单（往 `assets/usecase-template.drawio.xml` 加样式变体）
- 如果样式确实不规范 → 才考虑修正图

**Step 3：安全修复**
```bash
python3 scripts/validate_drawio_standard.py <file> --fix
```
只用内置的 `--fix`。禁止自己写脚本批量改 fillColor、edgeStyle、strokeColor 或布局坐标。

**Step 4：检测交叉线**
```bash
python3 scripts/auto_line_jumps.py <file>
```

**Step 5：输出报告**
告诉用户：修了什么、还剩什么、哪些需要作者在 draw.io 里手动补。

> **绝对禁止**：写自定义脚本批量替换节点颜色、连线样式或布局。这会破坏图的语义信息和视觉布局。所有自动修复必须通过内置的 `--fix` 进行。

### 3) 更新标准（迭代）
- 若模板调整，先更新 `assets/usecase-template.drawio.xml`。
- 重新生成 inventory 并替换 `references/usecase-drawio-inventory.md`。
- 同步修订标准文档与样式字符串。

## `--fix` 安全原则

`--fix` 只修确定性错误，**永远不动以下内容**：
- **fillColor** — 颜色可能携带业务语义（通用/主版/国际化/缺失/会员）
- **edgeStyle** — 直连线和折线都是合法样式，不强制转换
- **布局坐标** — 不移动节点位置

可自动修复的项：
- `font-size`：非标准字号 → 最近的合法值（Actor 节点 12px 跳过不动）
- `font-size-nan`：Visio 导入产生的 NaN 字号 → 15px
- `node-size`：用例/Actor 尺寸 → 标准值（100x70 / 26x33）
- `page-settings`：页面设置 → 标准值

## 校验规则说明

### ERROR 级别（必须修复）
- `node-style`：节点样式不在模板白名单中
- `node-size`：用例/Actor 节点尺寸不符（可自动修复）
- `font-size`：字号不在白名单中（可自动修复，Actor 节点除外）
- `font-size-nan`：Visio 导入导致的 NaN 字号（可自动修复）
- `edge-style`：连线样式不合规
- `edge-label-style`：连线标签样式不合规
- `prefix-color`：MJ_/EX_ 前缀节点不在对应背景色分区中
- `page-settings`：页面设置不符合标准（可自动修复）
- `actor-no-edge`：Actor 节点无连线
- `isolated-node`：用例节点无连线

### WARNING 级别（建议修复）
- `actor-not-grouped`：Actor 图标未与标签分组
- `naming-convention`：用例命名不符合中文动宾短语规范（仅 --strict 模式启用）

## 资源说明

### scripts/
- `drawio_utils.py`：共享工具模块（解析、规范化、签名函数）。
- `extract_drawio_inventory.py`：解析 draw.io XML，输出节点/连线/样式清单。
- `validate_drawio_standard.py`：校验 draw.io XML 是否符合模板标准。
- `auto_line_jumps.py`：检测交叉连线并自动添加 Line Jumps。

### references/
- `usecase-drawio-standard.md`：规范说明（颜色/尺寸/连线/字体层级/图例/使用场景决策表）。
- `usecase-style-strings.md`：精确样式字符串（可直接粘贴到 Style），含适用场景说明。
- `usecase-drawio-inventory.md`：模板基线清单（逐节点、逐样式）。

### assets/
- `usecase-template.drawio.xml`：统一模板（所有新图必须从此复制）。
