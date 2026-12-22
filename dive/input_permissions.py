"""Read-only Windows input permission check. No change of tokens, UAC or game files."""
from pathlib import Path

import win32api as api
import win32con as con
import win32process
import win32security as sec


def _level_handle(handle):
    token = sec.OpenProcessToken(handle, con.TOKEN_QUERY)
    try:
        sid = sec.GetTokenInformation(token, sec.TokenIntegrityLevel)[0]
        return sid.GetSubAuthority(sid.GetSubAuthorityCount() - 1)
    finally:
        token.Close()


def self_level():
    return _level_handle(api.GetCurrentProcess())


def level_name(rid):
    return "系统" if rid >= 16384 else "管理员" if rid >= 12288 else "普通" if rid >= 8192 else "受限"


def levels(hwnd=None):
    if hwnd is None:
        from scene import pilot
        hwnd = pilot.find()
    pid = win32process.GetWindowThreadProcessId(hwnd)[1]
    if not pid:
        raise RuntimeError("未找到游戏进程，请检查游戏窗口。")
    h = api.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION only
    try:
        return self_level(), _level_handle(h)
    finally:
        h.Close()


def reason(current, target):
    if current >= target:
        return ""
    return (f"助手为{level_name(current)}权限，游戏为{level_name(target)}权限，未发送点击。"
            "下次可以普通权限启动游戏和助手；若游戏必须通过管理员启动器，请按 Windows 正常提示授权。")


def input_problem(hwnd=None):
    try:
        return reason(*levels(hwnd))
    except RuntimeError as exc:
        return str(exc)
    except Exception:
        return "无法核实游戏窗口权限，未发送点击。请确认游戏已经启动且窗口可见。"


def require_input(hwnd=None):
    issue = input_problem(hwnd)
    if issue:
        raise RuntimeError(issue)
