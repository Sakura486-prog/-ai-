"""Entry shared by the one-click launcher, read-only probe and deterministic replay."""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from daily import Daily, DailyReader
from input_permissions import require_input
from devices import PC, Android


def main(argv=None):
    parser = argparse.ArgumentParser(description="PhantomPilot 一键日常 0.4")
    g = parser.add_mutually_exclusive_group()
    g.add_argument(
        "--status",
        action="store_true",
        help="显示上一次 Windows 一键日常结果，不连接游戏",
    )
    g.add_argument("--inspect", action="store_true", help="只读当前游戏页面")
    g.add_argument(
        "--replay", action="store_true", help="使用合成 OCR 轨迹验证流程，不连接游戏"
    )
    g.add_argument("--android", action="store_true", help="已授权的安卓设备")
    args = parser.parse_args(argv)
    dev = None
    try:
        if args.status:
            from daily_state import Ledger

            st = Ledger(
                Path(__file__).resolve().parent.parent / "run-state", "PC"
            ).last_report()
            if not st:
                print("还没有 Windows 日常实机运行记录。")
                return 0
            print(
                time.strftime("%Y-%m-%d %H:%M", time.localtime(st["updated"])),
                "· 上轮执行",
                st["steps"],
                "步",
            )
            for p, outcome in st["phases"].items():
                print(p + "：" + outcome)
            if st["page"]:
                print("停留页面：" + st["page"])
            return 0
        if args.replay:
            from daily_replay import run_fixtures

            return run_fixtures()
        if not args.inspect and not args.android:
            require_input()
        dev = Android() if args.android else PC()
        rd = DailyReader()
        if args.inspect:
            time.sleep(0.6)
            s = rd.see(dev.screen(), True)
            print("实机只读 ·", s.page)
            print("可识别控件：" + "、".join(t.label for t in s.controls.values()))
            return 0
        print(
            "一键日常 · 任务 → 礼物 → 派遣 → 现有 AP 扫荡（至多 6 次）；按住 F8 停止。"
        )
        from daily_state import for_device

        with for_device(dev).acquire() as journal:
            Daily(dev, rd, ledger=journal).run()
        return 0
    except Exception as e:
        print("停止 ·", e)
        return 2
    finally:
        if dev:
            dev.close()


if __name__ == "__main__":
    raise SystemExit(main())
