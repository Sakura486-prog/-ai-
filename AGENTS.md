# PhantomPilot 接手说明（给 Antigravity / AGY / Codex 等 AI）
先读 README-迁移适配.md，再读 README-远程协作.md。此目录是可独立迁移的夜行视觉助手源码包；不需要 ComputerUse 插件。
1. 先检查 Windows x64、Python 3.11、依赖、游戏安装目录和 AGY CLI 实际位置；需要时在此目录运行 Setup-Portable.cmd（安装到项目 .venv，不改系统 Python）。不替换用户已登录的客户端，不读取/复制密钥。
2. 用 .venv\Scripts\python.exe -I -B portable_check.py 查看环境缺项。云模型可独立使用；默认本地 Qwen 权重没有附带，不能选本地模型直到重新安装。
3. 按迁移文档修复本机路径；采用同一普通 Windows 用户、交互桌面及普通权限，不自动提权。先执行 GameSession.cmd --help、launch、capabilities、config、status。若 GUI 已运行，使用当前实例。安装或适配工作完成后可直接通过 CLI 操作，无需点击 GUI。
4. 向用户确认本轮目标、模型、普通游戏资源及外部截图发送授权；使用 configure 和 start，参数以 capabilities 和 required_grants 实际返回为准。用 status、send、preview、stop 控制当前 run；等待模型回复前不要重复发送。允许普通游戏范围，付款、账号变更仍交给用户。
5. 保持本项目现有模型主导的 Turbo 接管、多帧、记忆与对话功能；优先本地改动和只读/模拟验证。不要默认启动手机公网监看、改防火墙或共享账号。若遇到依赖错误，定位实际文件/版本并适配，不复用原作者的电脑路径或账号。
