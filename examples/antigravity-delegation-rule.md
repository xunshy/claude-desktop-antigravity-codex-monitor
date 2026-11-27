# 把机械编码活交给 Codex（Antigravity 全局规则模板）

> 可选：复制到 `~/.gemini/config/rules/codex-delegation.md`。需要先安装 Agent Monitor 插件（`python install.py install --antigravity`）。

Antigravity 负责规划、验收和对用户的说明；写脚本、重构、补单测、批量机械修改这类任务，通过 `codex-worker` Skill 交给本地官方 Codex CLI（`codex exec`）执行。

## 派单

1. 写一份自包含的指令：目标、允许改动的文件范围、要运行的验证命令、只回复「改了哪些文件 + 跑了什么 + 是否通过」。
2. 调用 Agent Monitor 的 `dispatch_codex`（`target_path` 填项目根目录；未打开工作区时省略，会自动建临时目录）。右侧栏 Agent Monitor 会自动锁定这次派单并实时刷新。
3. 循环调用 `wait_for_dispatch(dispatch_id)` 直到结束，期间可以继续做别的事。
4. 自己检查 diff、自己跑一遍验证命令，再向用户汇报。

## 边界

- 只读评审用 `mode=read-only`；写任务默认 `workspace-write`，Git 仓库内默认在独立 worktree 里改，不碰用户的工作区。
- `sandbox=full-access` 只在用户明确要求时使用。
- 合并 worktree、在用户分支上提交、`git push` 前必须征得用户同意。
- 最多返工 1 轮：`dispatch_codex(resume_session_id=<第一轮的 SESSION_ID>, ...)`。
- 思考档位：默认 `medium`；纯机械修改 `low`；多文件特性或疑难排错 `high`；仅安全/并发核心逻辑 `xhigh`。
