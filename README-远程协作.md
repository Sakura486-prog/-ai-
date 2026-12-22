# 夜行视觉 · 本机 AI 远程协作接口

适用于 AGY / Codex / Dot 等 AI 与本机助手协作，所有命令原地执行于同一个 Windows 账户。无需操作 F9，也不依赖另建的游戏助手。接口无网络监听、无通用执行命令，不会自动授予管理员权限。用户不在电脑前时，游戏必须已解锁、桌面可用。

## 一次启动与查询

在本目录运行：

```powershell
.\GameSession.cmd launch
.\GameSession.cmd capabilities
.\GameSession.cmd config
.\GameSession.cmd status
```

`launch` 只启动原夜行视觉窗口，不启动游戏或自动接管；重复调用优先使用已运行窗口。若现有助手权限不同、面板繁忙或无法核实是否已有助手，将提示本机处理而不启动第二份。游戏未启动且用户要求时可调用固定的普通权限游戏启动命令 `GameSession.cmd launch-game`，或双击已有「普通权限启动游戏.cmd」，如官方客户端必须通过管理员启动器登录，则正常完成 Windows 授权。

`capabilities`（别名 `models`）列出此版本实际支持的模型 ID、画面来源、任务方式与配置要求。来源：`pc`（Windows 游戏窗口）、`replay`、`replay-home`（离线回放）。操作方式：`model`、`turbo`。不支持的模型或模式应改用支持的组合。

当前接管模型 ID：`Qwen3-VL-4B`、`gpt-6-luna`、`deepseek-flash`、`gemini-helium-high`、`gemini-helium-medium`、`gemini-helium-low`、`gemini-helium-xhigh`、`workbuddy-code-deepseek`。Terra 不支持原版 AI 接管启动流程，ADB 暂无同样的双向接管接口。通过程序调用时，请将参数作为数组传递，不把任意用户文字拼成 shell 命令。

## 先配置，再按本轮授权启动

以下以本机离线模型的模拟回放为例，不操作真实游戏：

```powershell
.\GameSession.cmd configure --model Qwen3-VL-4B --source replay-home --mode model --goal "进入主页" --multiframe off --resources off
.\GameSession.cmd config
```

`configure` 只修改待启动任务，不开始任务。可以仅修改一个选项；`--revision` 可指定当前配置版本，防止覆盖其他更新。查询返回 `required_grants` 供用户核实并针对这一轮授权。真实任务必须明确提供全部六项配置：

- `--model`：使用能力列表给出的准确 ID。
- `--source`：选择 pc 或离线回放来源。
- `--mode`：model 或 turbo。
- `--goal`：明确的游戏任务目标。
- `--multiframe on|off`：是否使用多帧；回放须 off。
- `--resources on|off`：是否允许普通游戏资源；回放须 off，真实 Turbo 需要 on。

示例（本机离线回放，实际启动前以配置返回的 required_grants 为准）：

```powershell
.\GameSession.cmd start --id example-replay-001 --revision "<配置返回的revision>" --model Qwen3-VL-4B --source replay-home --mode model --goal "进入主页" --multiframe off --resources off
```

若 required_grants 有值，则每个已获用户本轮授权的项目使用一次 `--grant` 原样传入。例如：

- `control:pc`：接管 Windows 游戏窗口。
- `mode:turbo`：允许 Turbo 模式。
- `resources:ordinary`：允许本轮普通游戏资源。
- `provider:<模型ID>`、`screens:<模型ID>`：允许选定外部提供商并发送游戏裁剪画面。
- `multiframe:<模型ID>`：允许外部模型多帧输入。
- `context:<模型ID>`、`summary:<模型ID>`：允许适用的上下文与总结功能。

不要用示例授权替代用户实际授权，避免重复使用不同任务的授权。每轮 start 须唯一 `--id`；同一请求重试时复用同一编号并保持全部参数不变。必须传入 `--revision`，使用刚查询返回的完整版本标识（替换示例的占位文字）。

## 运行中的会话

先用 `status` 读取当前任务的 run ID，再使用：

```powershell
.\GameSession.cmd send --run <当前run> --id cue-example-001 "请汇报进度，继续原任务"
.\GameSession.cmd status
.\GameSession.cmd preview --run <当前run> --out "preview.jpg"
.\GameSession.cmd stop --run <当前run>
```

将尖括号中的占位文字替换为实际 run ID。`send` 成功表示指令已进入本轮队列；继续用 status 查看模型是否回复。相同 send 请求重试复用同一编号。preview 只取得当前游戏窗口的已处理画面，并明确保存到新 JPG，不覆盖已有文件；若画面不可共享、过期或游戏窗口已离开则返回原因。stop 仅停止指定的当前任务，不关闭进程或游戏；实际状态请再次查询。F8 仍可在本机停止。

## 权限与故障

遇到接口不可访问、跨管理员权限、旧窗口没有新版接口时，请先确认现有助手是否在运行。本入口不会尝试绕过 Windows 权限、关闭现有实例、自动输入凭证或启动第二份游戏。手机监看网页已暂停开发；当前只使用本机接口。

## 管理模型记忆与前置提示词（运行时可查询，空闲时可修改）

查询全局提示词和指定模型独立操作笔记：

```powershell
.\GameSession.cmd prompt-get
.\GameSession.cmd notes-get --model Qwen3-VL-4B
```

修改时保留查询返回的完整 revision，且只修改明确获得用户授权的内容：

```powershell
.\GameSession.cmd prompt-set --mode custom --revision "<prompt revision>" --text "新的前置提示词"
.\GameSession.cmd notes-edit --model Qwen3-VL-4B --revision "<notes revision>" --action append --text "新增的一条操作知识"
.\GameSession.cmd notes-edit --model Qwen3-VL-4B --revision "<notes revision>" --action replace --note-id "<条目ID>" --text "修正后的知识"
.\GameSession.cmd notes-edit --model Qwen3-VL-4B --revision "<notes revision>" --action remove --note-id "<条目ID>"
```

全局提示词的 mode 可以为 default（默认）、custom（自定义）或 disabled（关闭）；知识条目 action 只能为 append（追加）、replace（替换）或 remove（删除）。每次修改后重新查询版本。CLI 不改变外发分享、学习及上下文注入的开关；这些仍由助手本机设置控制。

## 后台监听回复并自动唤醒（方案一：事件等待）

本地命名管道采用请求-响应模式，没有主动事件推送。协作 AI 在执行 `start` 或 `send` 后，可以启动一个**一次性只读后台监听任务**，低频轮询 `status`；一旦检测到模型回复或状态变化就立刻退出并输出最新 JSON，借助宿主平台的“后台任务完成通知”自动唤醒协作 AI 查看并汇报给用户。

### 触发退出的判断条件

启动监听前先读取一次 `status` 作为基线（记录 `run`、`phase`、`status`、`active` 和 `dialogue` 列表），随后每 1–2 秒只读轮询一次，命中以下任一条件即输出当前 JSON 并退出：

1. **出现新的「模型」或「助手」发言**：`dialogue` 最多只保留最近 12 条，不能只靠长度增加判断，应对比整个 `dialogue` 列表或末尾条目内容变化，且确认新增条目角色为 `模型` 或 `助手`（忽略自己刚发出的 `远程` 条目）。
2. **进入暂停或结束状态**：`phase` 变为 `editing`（`暂停 · 需要指令`）或 `closed`，或 `active` 从 `true` 变为 `false`。
3. **运行切换或接口异常**：`run` 编号变化、`ok` 为 `false`，或连续读取失败（例如面板被关闭）。
4. **超时保护**：建议设置单次最长等待（如 180–300 秒），超时后正常退出并由协作 AI 汇报当前进度，再按需续挂下一轮监听。

若唤醒后任务仍在运行（`active == true`），协作 AI 在向用户汇报进展后可继续挂下一段监听，形成“持续盯盘 → 有回复即唤醒汇报”的闭环。

### 参考监听命令（只读、无副作用）

轮询只读 `status`，**不截屏、不抢焦点、不消耗模型额度**。通过程序或自动化工具调用时，建议直接以参数数组调用 `python.exe -I -B dive\session_ctl.py`，避免经 `cmd.exe` 传递中文或引号时被批处理拆断参数：

```powershell
$py = "$env:LocalAppData\Programs\Python\Python311\python.exe"
if (!(Test-Path $py)) { $py = 'python.exe' }
if (Test-Path '.venv\Scripts\python.exe') { $py = '.venv\Scripts\python.exe' }
& $py -I -B -c "
import json, subprocess, sys, time
cmd = [sys.executable, '-I', '-B', 'dive/session_ctl.py', 'status']
def poll():
    p = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8')
    return json.loads(p.stdout) if p.stdout.strip() else {'ok': False, 'error': p.stderr.strip()}
base = poll()
base_dlg = base.get('dialogue', [])
base_run = base.get('run')
base_phase = base.get('phase')
base_active = base.get('active')
deadline = time.monotonic() + 300
while time.monotonic() < deadline:
    time.sleep(1.5)
    cur = poll()
    if not cur.get('ok'):
        print(json.dumps({'event': 'error', 'data': cur}, ensure_ascii=False)); break
    phase = cur.get('phase')
    if base_phase == 'editing' and phase == 'running':
        base_phase = 'running'
    if not base_active and cur.get('active'):
        base_active = True
    dlg = cur.get('dialogue', [])
    new_reply = dlg != base_dlg and bool(dlg) and dlg[-1][0] in ('模型', '助手')
    state_changed = (
        cur.get('run') != base_run
        or (base_active and not cur.get('active'))
        or (phase in ('editing', 'closed') and phase != base_phase)
    )
    if new_reply or state_changed:
        print(json.dumps({'event': 'reply' if new_reply else 'state', 'data': cur}, ensure_ascii=False)); break
else:
    print(json.dumps({'event': 'timeout', 'data': poll()}, ensure_ascii=False))
"
```

### 协作接手注意点

- **面板进程保活**：若由 AI 宿主直接拉起助手，请以常驻/后台守护方式运行 `dive\panel.py`，避免普通命令结束时子进程被宿主环境一并回收。
- **中途指令传参**：发 `send` 时尽量使用「」代替英文/弯双引号，并通过参数数组调用 `session_ctl.py` 防止 shell 转义截断。

