# Claude · Antigravity · Codex Monitor

**简体中文** · [English](./README.en.md)

[![tests](https://github.com/xunshy/claude-desktop-antigravity-codex-monitor/actions/workflows/tests.yml/badge.svg)](https://github.com/xunshy/claude-desktop-antigravity-codex-monitor/actions/workflows/tests.yml)
![Version](https://img.shields.io/badge/version-2.1.0-34a853)
![Python](https://img.shields.io/badge/python-3.10%2B-3776AB)
![Deps](https://img.shields.io/badge/dependencies-0-2f9e5a)
![Hosts](https://img.shields.io/badge/hosts-Claude%20Code%20%7C%20Claude%20Desktop%20%7C%20Antigravity-4766f0)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

让一个 AI 智能体看见另一个 AI 智能体在做什么。

- **Claude 监控 Codex**：Claude（Claude Code / Claude Desktop）一句话把任务派给本地官方 Codex CLI，面板实时直播 Codex 跑的命令、Diff、Token，Claude 自己也能用 `wait_for_dispatch` 盯进度并在结束后验收。
- **Antigravity 监控 Codex**：在 Antigravity 右侧栏打开同一个面板，派单、盯盘、验收流程完全一致（兼容原 `antigravity-codex-monitor` 的派单记录）。
- **Claude 监控 Antigravity**：Claude 可以直接读取 Antigravity 的对话进度（只读）——它在改哪些文件、跑了哪些命令、卡在哪里、最终结论是什么，用 `watch_session` 一直跟到它做完。
- 反过来 Antigravity 也能看 Claude Code 的会话。三个智能体，一个面板。

本项目基于 [Lyl101010/antigravity-codex-monitor](https://github.com/Lyl101010/antigravity-codex-monitor) 重写和扩展。

![浅色界面（中文）](assets/preview-light.png)

<details><summary>深色界面 / English UI</summary>

![深色界面](assets/preview-dark.png)

![English UI](assets/preview-en.png)

</details>

## 面板一览

- **顶部概览**：运行中、今日活跃（附三个智能体的占比条）、失败 / 卡住、委派给 Codex 的任务，一眼看清全局。
- **会话列表**：按「运行中」和「最近」分组；绿色是 Codex，蓝色是 Antigravity，黄色是 Claude，红色只用来标失败。运行中的会话用呼吸圆点和滑动进度条表示。
- **时间线**：每条命令带退出码和耗时，失败的输出自动展开；文件改动显示 `+新增 −删除` 行数，点开看着色 Diff；还能看工具调用、思考摘要和最终结果。
- **筛选和跟随**：按 全部 / 命令 / 改动 / 工具 / 消息 筛选；「实时跟随」会平滑滚动到最新动作。
- **中文 / English**：右上角切换，浏览器会记住你的选择；默认依次跟随 `?lang=`、宿主语言、浏览器语言。浅色和深色主题会跟随宿主，也可以手动切换。
- **窄屏也好用**：放进 Antigravity 侧栏这种窄面板时，自动变成「列表 ⇄ 详情」两页滑动切换。
- **动效克制**：轮询时只局部更新页面，正在播放的动画不会每秒重来；系统开启「减少动态效果」时自动关闭动画。

不装任何东西也能先看效果：`python plugin/server.py serve --open`，然后访问 `http://127.0.0.1:18423/?demo=1`（加 `&theme=dark`、`&lang=en` 切换主题和语言）。

## 和原项目相比

| | antigravity-codex-monitor 1.x | 本项目 2.x |
| --- | --- | --- |
| 宿主 | 仅 Antigravity | Claude Code、Claude Desktop、Antigravity |
| 能看到的智能体 | Codex（仅 `exec`） | Codex（exec / App / IDE / 子代理）、Antigravity 对话与子代理、Claude Code 会话 |
| 依赖 | `pip install mcp` + 预编译 655 KB 前端 | **零依赖**：纯标准库 MCP 服务器 + 约 57 KB 单文件界面，无构建步骤、不请求任何外部资源 |
| 界面语言 | 中文 | 中文 / English 一键切换 |
| 派单 | PowerShell / Bash 两套脚本，前台阻塞 | 一个跨平台 Python 派单器；MCP 工具后台派单，立即返回 `dispatch_id` |
| 智能体自己盯盘 | 无（只能人看面板） | `wait_for_dispatch`、`watch_session`、`get_session` 把进度以文字摘要交给智能体 |
| 没有面板的宿主 | 不可用 | 自动附带本地网页面板 `http://127.0.0.1:18423`，Claude Code 里也能看 |
| 刷新开销 | 每次推送全部会话 | 列表只发摘要，只展开当前会话；按文件签名缓存解析，空闲时几乎零开销 |
| 取消任务 | 无 | `cancel_dispatch` 一键终止 Codex 进程树 |

## 安装

需要 **Python 3.10+**。只想看监控不需要 Codex；要派单则需安装官方 Codex CLI 并 `codex login`。

```bash
git clone https://github.com/xunshy/claude-desktop-antigravity-codex-monitor.git
cd claude-desktop-antigravity-codex-monitor
python install.py install     # 自动识别本机装了哪些宿主，全部装上
python install.py verify      # 真实 MCP 握手验收
```

只装某一个：`python install.py install --claude-code`、`--claude-desktop`、`--antigravity`，或 `--all`。
装完后重启 Claude Desktop / 重新加载 Antigravity；Claude Code 新开会话即可。然后说一句「打开 Agent Monitor」。

- **升级**：`git pull` 后再运行一次 `python install.py install`，会原地替换旧版本。
- **卸载**：`python install.py uninstall`，只删除本安装器创建的内容，不碰任何会话历史。

<details><summary>安装器做了什么</summary>

| 宿主 | 动作 |
| --- | --- |
| 公共 | 复制到 `~/.agent-monitor/app`，生成命令行入口 `~/.agent-monitor/bin/agent-monitor(.cmd)` |
| Claude Code | `claude mcp add-json agent-monitor … --scope user`，并安装 `codex-worker`、`agent-watch` 两个 Skill 到 `~/.claude/skills` |
| Claude Desktop | 在 `claude_desktop_config.json` 的 `mcpServers` 中加入 `agent-monitor`（先备份为 `.bak`，其它条目原样保留） |
| Antigravity | 安装插件到 `~/.gemini/config/plugins/agent-monitor`（可与旧版 `antigravity-codex-monitor` 并存） |

- Windows 上会自动跳过 Microsoft Store 的 `python.exe` 占位程序，使用真实解释器的绝对路径。
- Antigravity 运行时会占用插件目录，这时安装器会原地覆盖文件，而不是报错中断；上次中断留下的空目录会在下次安装时自动接管。
- 重复安装不会覆盖第一次留下的 `.bak` 备份。
</details>

<details><summary>也可以用 Claude Code 插件市场安装</summary>

```text
/plugin marketplace add xunshy/claude-desktop-antigravity-codex-monitor
/plugin install agent-monitor@agent-monitor
```

插件方式用 `python` 命令启动服务器；如果你的 `python` 指向 Windows 应用商店占位程序，请改用上面的 `install.py`。插件额外提供 `/agent-monitor:monitor` 和 `/agent-monitor:delegate` 两个命令。
</details>

## 怎么用

直接用自然语言说就行，例如：

- 「打开 Agent Monitor」
- 「把 `src/upload` 的重试逻辑交给 Codex 做，做完你来验收」
- 「Antigravity 那边的登录页做到哪了？盯着它，做完告诉我结果」
- 「我的 Codex 和 Claude 会话现在都在干什么？」

### MCP 工具

| 工具 | 作用 |
| --- | --- |
| `open_monitor` | 打开实时面板（Antigravity 侧栏 / Claude 内嵌 MCP App），同时返回文字概览和本地网页地址 |
| `monitor_overview` | 列出三个智能体最近的会话：状态、项目、模型、最新动作 |
| `get_session` | 单个会话摘要：提示词、命令及退出码、改动文件、工具调用、最终回复、Token |
| `watch_session` | 阻塞等待会话有新动作（`until=change`）或结束（`until=done`），返回期间发生了什么 |
| `dispatch_codex` | 后台派单给 `codex exec`，立即返回 `dispatch_id`；面板自动锁定 |
| `wait_for_dispatch` | 等待派单完成，返回命令、改动、最终回复；未完成可重复调用 |
| `cancel_dispatch` | 终止正在运行的派单 |

会话用 `智能体:ID` 表示，例如 `codex:019a…`、`antigravity:13e7…`、`claude:cb86…`；Codex 的 `dispatch_id` 也能直接用。

### 派单的安全默认值

- 只读评审 (`mode=read-only`) 固定使用 `read-only` 沙箱；写任务默认 `workspace-write`。
- 在 Git 仓库里写代码时，默认让 Codex 在**独立的 git worktree** 中修改，你的工作区不受影响；`in_place=true` 才直接改。
- `sandbox=full-access` 只在你明确要求时使用。
- Skill 明确要求：合并 worktree、在你的分支提交、`git push` 之前必须先问你。

### 命令行

```bash
agent-monitor status                      # 三个智能体的概览
agent-monitor show antigravity:<id>       # 某个会话的摘要
agent-monitor watch codex:<id> --until done
agent-monitor dispatch codex --target-path . --prompt-file task.md   # 前台派单，流式输出
agent-monitor dispatch codex --background --prompt "…" && agent-monitor wait <dispatch_id>
agent-monitor serve --open                # 浏览器里打开面板 http://127.0.0.1:18423
agent-monitor doctor
```

（`agent-monitor` 位于 `~/.agent-monitor/bin/`；在源码目录里也可以用 `python plugin/server.py <命令>`。）

## 工作原理

```mermaid
flowchart LR
  subgraph Hosts["宿主"]
    C["Claude Code / Desktop"]
    A["Antigravity"]
  end
  C -- "MCP stdio" --> S["agent-monitor 服务器（纯标准库）"]
  A -- "MCP stdio" --> S
  S -- "后台派单" --> W["派单进程"]
  W -- "codex exec --json" --> X["官方 Codex CLI"]
  S -. "只读" .-> D1["~/.codex: state_*.sqlite + rollout JSONL"]
  S -. "只读" .-> D2["~/.gemini/antigravity: conversation_summaries.db + transcript.jsonl"]
  S -. "只读" .-> D3["~/.claude: projects/*.jsonl + sessions/*.json"]
  S --> UI["面板：MCP App / 127.0.0.1:18423"]
```

- 面板按文件签名（mtime + 大小）做指纹，运行中每 1.2 秒、空闲时每 3 秒问一次「有没有变化」，没变化就只回一个指纹。
- 解析结果按文件签名缓存，大文件只读尾部 6 MB。
- 会话是否在运行：Codex 看回合是否结束（超过 15 分钟无写入标记为 stalled）；Antigravity 看对话库运行状态和最近写入；Claude Code 看官方进程登记的 busy/idle。

## 隐私与安全

- **全部本地、只读**：不联网、无遥测；HTTP 面板只监听 `127.0.0.1`，并校验 Host 头防 DNS 重绑定。
- **不碰凭据**：不读取 `~/.codex/auth.json`、OAuth Token 或 Cookie；Claude 进程登记目录中只读取 `<pid>.json`，旁边的 `*.key` 文件从不打开（有单元测试保证）。
- **不控制其他智能体**：对 Antigravity 和 Claude 只做观察；唯一会主动执行的是你要求的 Codex 派单，并且走官方 CLI 和它自己的沙箱。

## 配置

| 环境变量 | 默认值 | 作用 |
| --- | --- | --- |
| `AGENT_MONITOR_SOURCES` | `codex,antigravity,claude` | 只监控其中几个 |
| `AGENT_MONITOR_PORT` | `18423` | 本地网页面板端口（被占用时自动顺延） |
| `AGENT_MONITOR_HTTP` | `1` | 设为 `0` 关闭本地网页面板 |
| `AGENT_MONITOR_HOME` | `~/.agent-monitor` | 派单记录、日志、临时任务目录 |
| `AGENT_MONITOR_CODEX` | 自动查找 | 指定 codex 可执行文件 |
| `CODEX_HOME` / `ANTIGRAVITY_HOME` / `CLAUDE_CONFIG_DIR` | 各自默认 | 数据目录不在默认位置时使用 |

## 目录结构

```text
install.py                    安装 / 验收 / 卸载（Claude Code、Claude Desktop、Antigravity）
plugin/
  server.py                   MCP 入口（也可当命令行用）
  agent_monitor/
    sources/codex.py          Codex 会话解析
    sources/antigravity.py    Antigravity 对话解析
    sources/claude.py         Claude Code 会话解析
    dispatch.py, registry.py  派单器与派单登记
    state.py, api.py          汇总、指纹、给智能体看的文字摘要
    mcp_server.py             零依赖 MCP 服务器（含 MCP Apps 界面资源）
    http_server.py, cli.py    本地网页面板、命令行
  ui/app.html                 单文件界面（无构建步骤）
  skills/                     codex-worker、agent-watch
  commands/                   Claude Code 斜杠命令
  .claude-plugin/, .mcp.json  Claude Code 插件清单
  plugin.json                 Antigravity 插件清单
examples/                     可选的 Antigravity 规则 / CLAUDE.md 片段
tests/                        单元测试（含伪造的 codex 可执行文件做端到端派单测试）
```

## 开发

```bash
python -m unittest discover -s tests -v
python plugin/server.py serve --open        # 改 ui/app.html 后刷新浏览器即可
# 离线演示数据：http://127.0.0.1:18423/?demo=1&theme=dark&lang=en
```

版本变化见 [CHANGELOG.md](./CHANGELOG.md)。

## License

[MIT](./LICENSE)
