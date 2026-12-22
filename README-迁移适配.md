# 夜行视觉 / PhantomPilot 跨电脑迁移包
适合 Windows 10/11 x64。解压到任意有写权限的目录（建议 E 盘独立目录），直接在 AGY 打开整个 PhantomPilot 文件夹，让其阅读 AGENTS.md 和本文。保留原版面板、Turbo/普通 AI 接管、三帧开关、实时预览、F8/F9、中途对话、独立模型知识和自动总结、GameSession 命令接口。无需 ComputerUse 插件。

## 第一轮接手
- 在接收者自己的 Windows 账户打开终端，确保 CPython 3.11 x64（原机 3.11.9，带 Tcl/Tk）、可访问 Python 官方软件源。运行 Setup-Portable.cmd 建立项目 .venv、安装 requirements.txt、pip check 和只读环境检查。如果某个精确版本在接收者的镜像不可用，由 AGY 核对 PyPI 官方发布和兼容版本后在本项目调整；不要修改全局环境。所有 cmd 优先使用 .venv。
- 运行 .venv\Scripts\python.exe -I -B portable_check.py。检测基础依赖、CLI 存在性、本地权重；不发送请求、不读凭据实际值。可用 .venv\Scripts\python.exe -I -B dive\panel.py --smoke 验证启动（需交互桌面、没有另一个助手正在运行）。
- 双击「启动视觉助手.cmd」或运行 GameSession.cmd launch。随后 capabilities、config、status。不要选择缺少权重的本地模型；迁移包默认显示 Windows 游戏窗口及 Gemini Helium Low（不自动开始任务），也可选择已登录的其他模型。首次使用建议 Gemini Helium Low/Medium（前提是自己的 AGY 已登录、官方 CLI 支持 ACP）。
- 游戏由接收者正常安装并登录，窗口化 16:9（例如 1280×720），前台、可见、不最小化。当前识别游戏是《咒术回战：幻影夜行》。输入和捕获需在同一 Windows 用户、同一桌面、兼容权限下运行。不要锁屏。只安装和适配时不启动真实接管。
- 命令和授权格式以 README-远程协作.md 及 GameSession.cmd --help 为准。CLI 可启动面板、设目标、选模型/来源/模式、开关多帧、启动/停止、查询/指令/预览、编辑前置提示词和每模型知识。

## 主机相关的适配清单
| 项目 | 具体位置或要求 | 接收者的适配动作 |
|---|---|---|
| Python | 各 .cmd 优先 .venv\Scripts\python.exe，其次 %LocalAppData%\Programs\Python\Python311\python.exe 或 PATH | 用 Setup-Portable.cmd；若 py -3.11 无效先安装 Python 3.11 x64 |
| 游戏启动路径 | dive/normal_game.py 的 GAME 原为 E:\jujutsuphanpara\jujutsuphanpara Game\jujutsuphanpara.exe | 按接收者安装目录修改 GAME 为确认过的游戏实际可执行文件；或手动从官方启动器启动，跳过 launch-game。禁止修改 UAC 或绕过权限；游戏和助手权限需匹配 |
| 游戏窗口 | pilot.py 的 find() 匹配 UnityWndClass、Jujutsukaisen Phantomparade + 版本号；16:9、系统 DPI | 如果地区/客户端名称不同，先在本机确认实际窗口标题和类名，再修订匹配；避免扩大到任意窗口 |
| Windows 捕获/OCR | pilot.py、dive/devices.py、rewards.py；依赖 windows-capture、pywin32、OpenCV、RapidOCR | requirements 中安装；原机 lib 是额外安装目录，本包不复制二进制和 OCR 权重，RapidOCR 官方依赖安装会带自有 OCR 小模型 |
| AGY / Antigravity | dive/antigravity_acp.py 查找 PATH 或 %LocalAppData%\agy\bin\agy.exe，调用 agy acp | 接收者使用自己官方登录和额度；确认 agy.exe --version、官方 ACP 能力及 Helium 模型目录。若安装不同改 executable() 的路径探测；不复制他人登录状态 |
| Codex CLI | dive/brain.py codex_executable() 通过官方桌面 MSIX、用户目录/npm/PATH 搜索 | 安装自己的 Codex CLI 并登录自己的账号；核实 catalog 是否支持 gpt-6-luna，实际额度归该账号 |
| DeepSeek API | dive/deepseek_settings.py，设置面板、Windows 凭据管理器 PhantomPilot/DeepSeek-Flash/API-Key 或 DEEPSEEK_API_KEY | 只配置自己的合法 API Key，使用面板测试连接；通过系统环境变量时需明确选该来源并重启宿主。密钥不进本目录、日志或聊天 |
| WorkBuddy | dive/workbuddy_cli.py 使用 Node.js 和 %LocalAppData%\PhantomPilot\workbuddy-cli\node_modules\@tencent-ai\codebuddy-code\bin\codebuddy，版本最低 2.189.0；原机验证 2.191.3 | 有需要才在本机装 Node.js，使用官方 npm 包 @tencent-ai/codebuddy-code 安装到上述 prefix；运行「登录 WorkBuddy 官方 CLI.cmd」登录自己的账号，核实订阅权益和图像支持 |
| Android ADB（可选） | dive/devices.py 查 E:/AndroidSdk/platform-tools/adb.exe、E:/Android/sdk/platform-tools/adb.exe 或 PATH | 接收者可在 PATH 配置官方 adb；建议先 Windows 游戏窗口 |
| 本地 Qwen（可选） | dive/model/runtime/llama-server.exe、dive/model/Qwen3-VL-4B-Instruct-Q4_K_M.gguf、dive/model/mmproj-F16.gguf | 本包没有权重与推理运行时；需要时依 dive/vendor/SOURCES.md 下载官方/指定版本，核验哈希、显卡和系统兼容性 |
| 模型记忆/配置 | %LocalAppData%\PhantomPilot：model-knowledge、gameplay-prompt.json、deepseek-settings.json、三帧设置等 | 新用户从自己的设置开始；默认提示词已在源代码。使用面板/CLI 管理，不搬运旧账号的上下文、密钥或运行历史 |
| 本机会话接口 | dive/session_bridge.py；命名管道按 Windows SID 和项目绝对路径派生 | 每台电脑、每个解压目录自动生成自己的地址；同一目录的 GameSession.cmd 和面板须同一 Windows 用户。没有额外服务器或端口 |
| 回放测试 | dive/samples/ 中原机游戏截图和临时日志 | 原机私人截图没有打包。replay / replay-home 及依赖截图的测试须在接收者授权下重新采集对应文件；实际 PC 捕获不依赖这些历史截图 |
| 手机监看（暂停/可选） | dive/mobile_monitor.py 与 mobile_cloudflare.py / mobile_static | 源码保留，未带 Cloudflare 可执行文件。默认不启动；如未来启用，需本机安装已核验版本、独立配对及接收者同意画面传输。不是 GameSession 的依赖 |

## 验收
先确认依赖自检、CLI --help、助手空闲 status；再用 capabilities 确认模型可选。接收者同意后短程测试：自己的游戏窗口，选择已登录云模型，目标如“查看任务列表并汇报”，用 configure/start，检查 status 和预览；运行完 stop（如仍处于运行中）。回放图片未附、原机账号/密钥或调用历史未转移，无法预先保证接收者第三方模型的订阅、网络或不同版本客户端。保留待适配项目范围，遇到错误优先检查实际路径、依赖、权限及提供商状态。

## 包内结构
- 原始 Python 源码、项目依赖列表、Windows 启动与 GameSession 命令、内置 OpenSkydive provider 源码及许可证、必要的小型图标/识别模板、手机监看静态源码。
- 未包含任何原机模型权重/推理运行时、venv 或 lib 二进制、游戏安装文件、个人截图/日志/备份/运行状态/账号凭证。原机操作知识如需迁移，另行筛选不含个人信息的游戏经验；不复制用户配置目录。
