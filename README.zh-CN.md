# agy-token-stats

[English](README.md) | 简体中文

Antigravity Token 用量与性能统计插件（MCP App + Skill + CLI）。

读取本地对话日志（`~/.gemini/antigravity/brain/<conversation-id>/.system_generated/logs/transcript_full.jsonl`），统计未缓存输入、缓存命中、输出 token、缓存命中率、估算 API 费用、延迟与 TPS，并提供可随时点开的内置交互式看板。

## 功能亮点

- **交互式看板（MCP App）**：支持从 Antigravity 左侧边栏整页打开，或从右侧辅助面板「+」随时打开；自动适配明暗主题，支持 60 秒自动刷新。
- **每日用量与单日下钻**：按天堆叠展示缓存命中 / 未缓存输入 / 输出；点击任意一天柱子可展开当天的精确 token 数、估算费用及**当日已用模型明细**（自动过滤未用模型）。
- **API 费用换算**：内置常用 Gemini / Claude 模型公开参考单价，支持 `$ / ¥` 一键切换，点击顶部「单价」可自定义各模型单价与汇率并持久化。
- **多维度查看**：按时间范围（全部 / 24h / 7 天 / 30 天）与对话筛选，底部按「模型」「对话」「调用明细」三个标签页查看。
- **零第三方 Python 依赖**：后台 MCP 服务与统计脚本仅使用 Python 3 标准库；仓库已内置构建好的 `ui/dist/app.html`，克隆即用。

## 安装方式

将本仓库克隆到 Antigravity 的全局插件目录：

```bash
git clone https://github.com/MengYaNanGit/agy-token-stats.git ~/.gemini/config/plugins/agy-token-stats
```

Windows PowerShell：

```powershell
git clone https://github.com/MengYaNanGit/agy-token-stats.git "$env:USERPROFILE\.gemini\config\plugins\agy-token-stats"
```

> **提示**：`mcp_config.json` 默认调用 `python`。如果你的系统使用 `python3`（如部分 macOS / Linux 环境）或 Windows 上 `python` 指向应用商店占位程序，请将 `mcp_config.json` 中的 `"command"` 改为你本机的 Python 可执行文件路径（如 `"python3"` 或完整路径）。

放置后 Antigravity 会自动发现该插件，无需重启（如未生效可在 **Customizations → MCP Servers** 中刷新 `agy-token-stats_stats`）。

## 使用方式

- **左侧边栏**：点击 `Plugins → Token 用量统计` 整页打开。
- **右侧面板**：点开右上角分栏图标 → 点 `+` → 选择 `Token 用量统计`。
- **对话内**：直接问「看看最近 7 天的 token 用量和费用」或「对比一下各模型速度」。
- **同步重命名后的对话名称**：由于 MCP 后台受环境隔离限制无法直接访问 `ConversationService`，改名后可在右侧面板的「对话」标签页点击「同步名称」，或在任意对话中发送「同步对话名称」。

### 命令行使用

```bash
python skills/token-stats/scripts/token_stats.py                 # 全部对话汇总
python skills/token-stats/scripts/token_stats.py --days 7        # 最近 7 天
python skills/token-stats/scripts/token_stats.py -c <conv-id>    # 指定对话前缀
python skills/token-stats/scripts/token_stats.py --html out.html # 导出静态 HTML
python skills/token-stats/scripts/token_stats.py --json          # 输出 JSON
```

## 指标口径说明

- **未缓存输入 / 缓存命中 / 输出**：直接读取日志中的 `input_tokens`、`cache_read_tokens`、`output_tokens`。
- **缓存命中率**：`cache_read / (input + cache_read)`。
- **API 费用**：按标准公开单价（`$/1M tokens`）估算，不含缓存写入溢价及超长上下文阶梯加价；可在看板顶部「单价」中自定义。
- **TTFT / 延迟 / TPS**：日志未记录首 token 延迟（TTFT）；延迟按模型调用到其发出的最后一个工具调用开始时间估算（1 秒精度），不含工具调用的最终回复不计入延迟与 TPS；`TPS = output_tokens / latency`（包含首字等待与思考时间，低于纯解码速度）。

## 前端二次开发

```bash
cd ui
npm install
npm run build   # 打包生成单文件 ui/dist/app.html
```

重新打开看板即可加载新的 `ui/dist/app.html`。
