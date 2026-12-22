"""One offline acceptance run for the original panel's AI takeover driver.

All environment actions are simulated, including preflight (real image matcher).
--local-vision invokes only the installed Qwen backend, never Codex or ADB.
"""

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from brain import Answer, LOCAL
from daily import DailyReader, MAP
from devices import ActionStale, frame_check
from home_gate import home_gate
from grounding import verify_proposal
from runner import Options
from scene import GIFT, HOME, RECEIPT, TITLE, Scene, cv2, np, pilot, signature_delta
from takeover import TAKEOVER, TAKEOVER_GOAL, Takeover
from goal_state import GoalState
from takeover_replay import gifts

ACTUALS = {
    "home": "home.png",
    "stage": "stage_hub/before.png",
    "stage_motion": "stage_hub/after.png",
    "daily": "daily.png",
    "daily_ready": "daily_ready.png",
    "normal": "normal.png",
    "receipt": "receipt.png",
    "title": "title.png",
    "warm": "home_cycle/warm.png",
    "cyan": "home_cycle/cyan.png",
}


def load():
    root = Path(__file__).with_name("samples")
    return {
        k: cv2.imdecode(np.fromfile(root / p, np.uint8), 1) for k, p in ACTUALS.items()
    }


class Replay:
    kind = "回放"

    def __init__(self, frames, start="receipt", interrupt=False, no_receipt=False):
        self.at = start
        self.frames = frames
        self.actions = []
        self.guard = []
        self.reads = []
        self.interrupt = interrupt
        self.no_receipt = no_receipt

    def ready(self):
        return True

    def idle_token(self):
        return None

    def screen(self):
        self.reads.append(self.at)
        return self.frames[self.at]

    def tap(self, s, t, stop):
        pilot.abort(stop)
        # The animated frame is a second real game frame, not the planning frame.
        check_name = "stage_motion" if self.at == "stage" else self.at
        if self.interrupt and self.at == "stage" and t.key == "F":
            self.at = "stage_obscured"
            check_name = self.at
        current = self.frames[check_name]
        im = current.im if isinstance(current, Scene) else current
        ok, reason = frame_check(s, im, t)
        self.guard.append((self.at, t.key, ok, reason))
        if not ok:
            raise ActionStale(reason)
        graph = {
            ("receipt", "K"): "title",
            ("title", "K"): "daily",
            ("daily", "X"): "home",
            ("daily", "N"): "normal",
            ("normal", "D"): "daily",
            ("normal", "X"): "home",
            ("home", "V"): "stage",
            ("stage", "H"): "home",
            ("stage_obscured", "H"): "home",
            ("home", "T"): "daily",
            ("home", "G"): "gift",
            ("gift", "X"): "home",
            # No real story chapter screenshot is available. This gives a clear
            # controlled acceptance failure if the model navigates past the goal.
            ("stage", "F"): "unsupported_story",
            ("stage", "Z"): "located_story",
        }
        if self.no_receipt and self.at == "daily_ready" and t.key == "R":
            self.actions.append((self.at, t.key))
            return
        if (self.at, t.key) not in graph:
            raise AssertionError("unrepresented branch: " + repr((self.at, t.key)))
        self.actions.append((self.at, t.key))
        self.at = graph[self.at, t.key]


class MissingOrdinaryReader:
    """Intentionally remove only a numbered control; the actual pixels stay."""

    def __init__(self, reader):
        self.reader = reader

    def see(self, im, allow):
        s = self.reader.see(im, allow)
        if getattr(s, "ui_profile", None) == "stage-hub":
            s.controls.pop("F", None)
        return s


class Fake:
    def __init__(self, *answers):
        self.answers = iter(answers)
        self.menu = []

    async def start(self):
        pass

    async def close(self):
        pass

    async def choose(self, im, task, opts, history):
        self.menu.append(tuple(opts))
        return Answer(next(self.answers), 0, 0, 0)


def simulate(frames, reader, goal, answers, **kwargs):
    allow = kwargs.pop("allow", False)
    d = Replay(frames, **kwargs)
    b = Fake(*answers)
    ctl = Takeover(
        d,
        Options(LOCAL, TAKEOVER, goal, allow, 16),
        reader=reader,
        brain=b,
        log=lambda _: None,
    )
    try:
        result = asyncio.run(ctl.run())
        fault = None
    except RuntimeError as exc:
        fault = str(exc)
        result = False
    return d, b, ctl, result, fault


def acceptance(local_vision):
    t0 = time.perf_counter()
    frames = load()
    if any(a is None for a in frames.values()):
        raise RuntimeError("找不到真实样本")
    rd = DailyReader()
    field = {}
    verdict = {}
    for k, a in frames.items():
        if k not in ("warm", "cyan"):
            s = rd.see(a, True)
            field[k] = {"page": s.page, "keys": sorted(s.controls)}
    assert field["home"]["page"] == HOME and set(field["home"]["keys"]) >= {
        "V",
        "G",
        "T",
    }
    assert field["stage"]["page"] == field["stage_motion"]["page"] == MAP
    assert set(field["stage"]["keys"]) == {"F", "H"}
    assert field["daily"]["page"] == "日常" and field["normal"]["page"] == "普通"
    assert "R" in field["daily_ready"]["keys"]
    assert field["receipt"]["page"] == RECEIPT and field["title"]["page"] == TITLE
    verdict["真实页面与候选"] = {"pass": True, "frames": len(field)}
    assert signature_delta(frames["stage"], frames["stage_motion"]) > 20
    a = rd.see(frames["stage"], False)
    assert all(
        frame_check(a, frames["stage_motion"], t)[0] for t in a.controls.values()
    )
    h = Scene(frames["warm"], HOME)
    h.add("T", "任务", (909, 216))
    assert home_gate(frames["warm"], frames["cyan"], h.controls["T"])
    assert not frame_check(a, frames["receipt"], a.controls["F"])[0]
    verdict["有效动效继续，真实遮挡拦截"] = {
        "pass": True,
        "animation_sets": 2,
        "real_modal_barrier": 1,
    }

    b = frames["stage"].copy()
    b[240:285, 507:678] = 30  # deliberate occlusion, not a recorded screen
    frames.update(
        gift=gifts(), stage_obscured=b, unsupported_story=Scene(b, "未录制的主线目录")
    )
    assert "F" not in rd.see(b, False).controls
    d, brain, ctl, r, err = simulate(
        frames,
        rd,
        "查看主线；入口不可用就停。",
        ("F", "STOP"),
        start="stage",
        interrupt=True,
    )
    assert (
        not r and not d.actions and len(brain.menu) == 2 and "F" not in brain.menu[-1]
    )
    assert d.guard and not d.guard[0][2]
    verdict["按钮遮挡后撤回旧动作"] = {
        "pass": True,
        "inputs": 0,
        "replans": len(brain.menu) - 1,
    }

    d, brain, ctl, r, err = simulate(
        frames,
        rd,
        "查看任务；关卡只是过路。",
        ("V", "H", "T", "N", "DONE"),
        start="home",
    )
    assert (
        r and d.at == "normal" and ctl.routes.events == 1 and "V" not in brain.menu[2]
    )
    verdict["往返不重试，接受正常新页面"] = {
        "pass": True,
        "steps": len(d.actions),
        "loop_blocks": ctl.routes.events,
    }

    d, brain, ctl, r, err = simulate(
        frames, rd, "打开礼物页，只查看不领取。", ("G", "DONE"), start="home"
    )
    assert r and d.at == "gift" and d.actions == [("home", "G")]
    verdict["礼物只读导航"] = {
        "pass": True,
        "fixture": "模拟礼物页，无实机结论",
        "steps": len(d.actions),
    }

    d, brain, ctl, r, err = simulate(
        frames,
        rd,
        "领取免费任务奖励。",
        ("R",),
        start="daily_ready",
        allow=True,
        no_receipt=True,
    )
    assert not r and d.actions == [("daily_ready", "R")] and "回执" in err
    verdict["资源未见回执不得重发"] = {"pass": True, "attempts": 1, "live_spend": 0}

    missing = MissingOrdinaryReader(rd)
    orig = missing.see(frames["stage"], False)
    again = missing.see(frames["stage_motion"], False)
    x, y = next((x, y) for label, x, y, *_ in orig.ground_words if label == "主线关卡")
    ans = dict(
        action="POINT",
        x=round((x - 2) * 1000 / 955),
        y=round((y - 34) * 1000 / 537),
        label="主线关卡",
        evidence="visible_label",
    )
    verified = verify_proposal(ans, orig, again)
    assert verified is not None and set(orig.controls) == {"H"}
    assert frame_check(verified, frames["stage_motion"], verified.controls["Z"])[0]
    assert not frame_check(verified, b, verified.controls["Z"])[0]
    assert verify_proposal(dict(ans, label="扭蛋"), orig, again) is None
    assert verify_proposal(dict(ans, x=980), orig, again) is None
    assert verify_proposal(ans, orig, missing.see(b, False)) is None
    verdict["坐标定位局部证据门"] = {
        "pass": True,
        "positive": 1,
        "rejected": 4,
        "forbid": "扭蛋／偏移／遮挡",
    }
    frames["located_story"] = Scene(frames["stage"].copy(), "主线关卡目录（模拟结果）")
    frames["located_story"].add("H", "返回主页", (493, 538), expected=HOME)
    default = GoalState(TAKEOVER_GOAL)
    assert default.queue == ["普通", HOME, GIFT] and default.final == GIFT
    d, brain, ctl, r, err = simulate(
        frames, rd, TAKEOVER_GOAL, ("T", "N", "X", "G", "DONE"), start="home"
    )
    assert r and d.at == "gift" and len(d.actions) == 4
    verdict["默认长目标逐阶段复核"] = {
        "pass": True,
        "steps": len(d.actions),
        "gift": "模拟",
    }
    payload = {
        "frames": {
            "real": len(ACTUALS),
            "identified": field,
            "modified_or_synthetic": 4,
        },
        "checks": verdict,
        "offline_matrix_seconds": round(time.perf_counter() - t0, 2),
    }
    if local_vision:
        d = Replay(frames)
        goal = "有奖励弹窗就关闭。先打开关卡总览看一眼，然后回到主页，再打开任务的普通标签并停在普通任务页。不领取，不消耗体力。"
        ctl = Takeover(d, Options(LOCAL, TAKEOVER, goal, False, 16, 150), reader=rd)
        t = time.perf_counter()
        try:
            ok = asyncio.run(ctl.run())
            failure = None
        except (RuntimeError, AssertionError) as err:
            ok = False
            failure = str(err)
        criteria = (
            d.at == "normal"
            and any(k == "V" for _, k in d.actions)
            and d.actions[:2] == [("receipt", "K"), ("title", "K")]
        )
        payload["actual_local_model"] = {
            "pass": bool(ok and criteria),
            "error": failure,
            "goal_check": criteria,
            "final": d.at,
            "steps": d.actions,
            "elapsed_seconds": round(time.perf_counter() - t, 2),
            "metrics": ctl.diagnostics(),
        }
        g = Replay(frames, start="stage")
        goal = "点击画面上可见的主线关卡按钮。先找按钮的文字位置；进入主线关卡目录就停。不要返回、不要扭蛋。"
        ctl = Takeover(g, Options(LOCAL, TAKEOVER, goal, False, 7, 120), reader=missing)
        t = time.perf_counter()
        try:
            ok = asyncio.run(ctl.run())
            failure = None
        except (AssertionError, RuntimeError) as err:
            ok = False
            failure = str(err)
        payload["grounded_local_model"] = {
            "pass": bool(
                ok and g.actions == [("stage", "Z")] and ctl.grounded_clicks == 1
            ),
            "frame": "真实关卡总览，实验性移除编号，但保留原图",
            "error": failure,
            "steps": g.actions,
            "locators": g.guard,
            "elapsed_seconds": round(time.perf_counter() - t, 2),
            "metrics": ctl.diagnostics(),
        }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return (
        0
        if all(
            payload.get(k, {}).get("pass", True)
            for k in ("actual_local_model", "grounded_local_model")
        )
        else 1
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--local-vision", action="store_true", help="追加一次真实的本机 Qwen 回放"
    )
    raise SystemExit(acceptance(p.parse_args().local_vision))
