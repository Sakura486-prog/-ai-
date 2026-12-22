"""Non-elevated, fixed game entry. Never falls back to runas or appcompat overrides."""
import argparse
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import psutil
from input_permissions import self_level, level_name, levels, reason

GAME = Path(r"E:\jujutsuphanpara\jujutsuphanpara Game\jujutsuphanpara.exe")


def normal_game():
    if self_level() >= 12288:
        print("这个入口仅用于普通权限。请在普通桌面双击；没有启动游戏。")
        return 2
    if not GAME.is_file():
        print("未找到已安装的游戏。请使用现有官方启动器。")
        return 2
    if any(p.info["name"] and p.info["name"].lower() == GAME.name.lower()
           for p in psutil.process_iter(["name"])):
        print("游戏或官方启动器已在运行；保持原样，不重复启动。")
        return 0
    # Plain CreateProcess; never supplies login parameters or modifies compatibility settings.
    subprocess.Popen([str(GAME)], cwd=str(GAME.parent), shell=False, close_fds=True)
    print("已在普通权限下请求启动游戏。如果提示需要官方启动器，请按游戏要求启动。")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--launch-game", action="store_true")
    opt = ap.parse_args()
    try:
        if opt.launch_game:
            return normal_game()
        own, game = levels()
        print(f"助手：{level_name(own)}；当前游戏：{level_name(game)}。")
        print(reason(own, game) or "权限级别允许交互；本检查没有发送点击。")
        return 0
    except Exception as exc:
        print("没有启动新进程或发送点击。", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
