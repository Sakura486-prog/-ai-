"""Restricted game-only input backends. Capture and click always use the same target."""

from contextlib import nullcontext
import re
import shutil
import subprocess
import time
from pathlib import Path

from scene import HOME, START, cv2, fresh, np, signature_delta, start_visible, wait
from home_gate import home_gate, navigation_gate
from scene import pilot as p

FrameGap=p.FrameGap


class ActionStale(RuntimeError):
    """Freshness failed before any click was delivered. The caller may observe anew."""


class InputUncertain(RuntimeError):
    """A down event may already have been delivered; it must not be resent."""


def frame_check(s, new, t):
    if t.key == "Y" and getattr(s, "model_pointer", False):
        from model_scope import recent

        return recent(s.im, new, t.xy), "model-pointer-window"
    if t.key == "X" and hasattr(s, "choice_context"):
        from grounding import menu_close_gate

        return menu_close_gate(s, new, t), "ordinary-menu-close"
    if t.key == "Z" and hasattr(s, "ground_lease"):
        from grounding import gate

        return gate(s, new), "grounded-visible-control"
    if s.page == START:
        return t.key == "P" and start_visible(new), "title-controls"
    if s.page == HOME:
        return home_gate(s.im, new, t), "home-fixed-controls"
    result = navigation_gate(s, new, t)
    if result is not None:
        return result
    if not fresh(s, new, t):
        return False, "dialog-control-or-title"
    return signature_delta(s.im, new) < 10, "unprofiled-page-motion"


def at_pixel(pt, width, height):
    x, y = pt
    if not (3 <= x <= 956 and 36 <= y <= 569):
        raise RuntimeError("目标超出游戏区")
    return round((x - 2) * (width - 1) / 955), round((y - 34) * (height - 1) / 537)


def safe_frame(s, new, t):
    return frame_check(s, new, t)[0]


class PC:
    kind = "PC"

    def __init__(self):
        self.cam = p.Camera()
        self.rect = None
        self.origin = None
        self.trace = lambda **_: None
        self.input_checkpoint = None
        self.input_commit = None
        self.vision_history = None
        self.observed_stamp = None
        self.after_release = None

    def awaiting_feedback(self):
        if self.after_release is None or self.cam.stream_closed:
            return False
        sample=self.cam.sample
        return sample is None or sample[0]<=self.after_release

    def screen(self):
        s = self.cam.read(identify_page=False)
        self.rect = p.gui.GetClientRect(self.cam.h)
        self.origin = p.gui.ClientToScreen(self.cam.h, (0, 0))
        self.observed_stamp=s[0]
        return s[4]

    def turbo_screen(self):
        # WGC can deliver no new callback on a stationary game. The last valid
        # game frame is still useful; current HWND/PID/client geometry is checked.
        s=self.cam.read(identify_page=False,max_age=None)
        if self.after_release is not None and s[0]<=self.after_release:
            raise FrameGap("等待点击后的第一张画面")
        self.after_release=None
        self.rect=p.gui.GetClientRect(self.cam.h)
        self.origin=p.gui.ClientToScreen(self.cam.h,(0,0))
        self.observed_stamp=s[0]
        return s[4]

    def turbo_alive(self):
        h=self.cam.h
        return bool(p.gui.IsWindow(h) and p.win32process.GetWindowThreadProcessId(h)[1]==self.cam.pid)

    def validate_capture_wait(self):
        # Revalidate only the originally selected game; never revive a new
        # window or stale geometry automatically when the callback is quiet.
        if not self.ready() or p.find()!=self.cam.h:
            raise RuntimeError("等待新画面时游戏窗口已离开前台或关闭")
        pose=p.gui.GetClientRect(self.cam.h)
        origin=p.gui.ClientToScreen(self.cam.h,(0,0))
        if self.rect is not None and pose!=self.rect or self.origin is not None and origin!=self.origin:
            raise RuntimeError("等待新画面时游戏窗口移动或缩放")
        if self.cam.stream_closed:
            raise RuntimeError("游戏捕获已经关闭")

    def preview_frame(self, after):
        # Share WGC's newest immutable sample, never create another camera or
        # update the click thread's last authorized rectangle/mouse origin.
        s=self.cam.sample
        if s is None:
            return None,None
        stamp=s[0]
        if stamp==after or time.monotonic()-stamp>.64:
            return stamp,None
        stamp,_,_,_,view=self.cam.read(identify_page=False)
        return stamp,view

    def close(self):
        self.cam.close()

    def ready(self):
        p.dpi()
        return p.gui.GetForegroundWindow() == self.cam.h and not p.gui.IsIconic(
            self.cam.h
        )

    def activate(self):
        p.u.SetForegroundWindow(self.cam.h)

    def tap(self, scene, target, stop):
        if self.input_checkpoint:
            self.input_checkpoint()
        p.dpi()
        h = self.cam.h
        if p.find() != h or not self.rect:
            raise RuntimeError("游戏窗口变化")
        _, _, w, b = self.rect
        direct=bool(getattr(scene,"turbo_direct",False))
        local = at_pixel(target.xy, w, b)
        pos = p.gui.ClientToScreen(h, local)

        def check():
            p.abort(stop)
            if self.input_checkpoint:
                self.input_checkpoint()
            if not self.ready() or p.gui.WindowFromPoint(pos) != h:
                raise RuntimeError("游戏失去焦点或被遮挡")
            if self.rect != p.gui.GetClientRect(
                h
            ) or self.origin != p.gui.ClientToScreen(h, (0, 0)):
                raise RuntimeError("窗口移动或缩放")
            if not direct:
                ok, reason = frame_check(scene,self.cam.read(identify_page=False)[4],target)
                if not ok:
                    getattr(self, "trace", lambda **_: None)(
                        event="stale-before-click",page=scene.page,key=target.key,reason=reason,
                    )
                    raise ActionStale(reason)
            if any(
                p.win32api.GetAsyncKeyState(x) & 0x8000 for x in (1, 2, 4, 16, 17, 18)
            ):
                raise RuntimeError("检测到手动输入")

        check()
        before = p.gui.GetCursorPos()
        if not direct:
            wait(stop,0.12)
        if before != p.gui.GetCursorPos():
            raise RuntimeError("鼠标已接管")
        check()
        p.win32api.SetCursorPos(pos)
        down_attempted=False
        try:
            wait(stop,.045 if direct else .12)
            check()
            if p.gui.GetCursorPos() != pos:
                raise RuntimeError("鼠标已接管")
            with self.input_commit() if self.input_commit else nullcontext():
                p.abort(stop)
                getattr(self, "trace", lambda **_: None)(
                    event="button-verified",
                    page=scene.page,
                    key=target.key,
                    reason="foreground-window",
                )
                down_attempted=True
                try:
                    history=getattr(self,"vision_history",None)
                    fired=time.monotonic() if history is not None else None
                    p.win32api.mouse_event(2, 0, 0)
                    if history is not None:
                        history.clicked(fired)
                except (RuntimeError,OSError):
                    if direct:
                        try:p.win32api.mouse_event(4,0,0)
                        except (RuntimeError,OSError):pass
                    raise
            try:
                time.sleep(0.14 if scene.page == START else 0.095)
            finally:
                p.win32api.mouse_event(4, 0, 0)
            # Unity may sample the pointer on the frame after button-up.
            if direct and getattr(self,"vision_history",None) is None and hasattr(self.cam,"sample"):
                # The async loop yields to ACP until a new WGC callback arrives.
                self.after_release=time.monotonic()
            else:
                wait(stop,.08 if direct else .28)
        except (RuntimeError,OSError) as exc:
            if direct and down_attempted:
                raise InputUncertain("鼠标按下后结果待核对；不能重发") from exc
            raise
        finally:
            # Do not hide, clip or lock the cursor. Never fight manual takeover.
            if p.gui.GetCursorPos() == pos:
                p.win32api.SetCursorPos(before)

    def idle_token(self):
        return p.gui.GetCursorPos()


class Android:
    kind = "ADB"
    package = "com.bilibilihk.jujutsuphanparagp"

    def __init__(self):
        choices = [
            Path("E:/AndroidSdk/platform-tools/adb.exe"),
            Path("E:/Android/sdk/platform-tools/adb.exe"),
        ]
        self.adb = next(
            (str(f) for f in choices if f.is_file()), shutil.which("adb.exe")
        )
        if not self.adb:
            raise RuntimeError("找不到 ADB")
        devices = self._cmd("devices").decode(errors="replace").splitlines()
        online = [s.split()[0] for s in devices if re.fullmatch(r"\S+\s+device\s*", s)]
        if len(online) != 1:
            raise RuntimeError("仅连接一台已授权的安卓设备或模拟器")
        self.serial = online[0]
        self.shape = None
        self.trace = lambda **_: None

    def _cmd(self, *args):
        a = (
            [self.adb]
            + (["-s", self.serial] if hasattr(self, "serial") else [])
            + list(args)
        )
        r = subprocess.run(
            a,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=8,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if r.returncode:
            raise RuntimeError("ADB 通信失败")
        return r.stdout

    def ready(self):
        data = self._cmd("shell", "dumpsys", "window", "windows").decode(
            "utf8", "ignore"
        )
        if "mCurrentFocus=" not in data:
            data = self._cmd("shell", "dumpsys", "window").decode("utf8", "ignore")
        return bool(
            re.search(
                r"mCurrentFocus=Window\{[^}\n]*\s" + re.escape(self.package) + r"/",
                data,
            )
        )

    def activate(self):
        pass

    def close(self):
        pass

    def idle_token(self):
        return None

    @staticmethod
    def normalize(im):
        if im is None:
            raise RuntimeError("ADB 画面为空")
        h, w = im.shape[:2]
        if w < 800 or not 1.48 < w / h < 2.45:
            raise RuntimeError("请将游戏横屏并打开 16:9 画面")
        x, y = 0, 0
        if abs(w / h - 16 / 9) > 0.025:
            if w / h < 16 / 9:
                y = round((h - w * 9 / 16) / 2)
            else:
                x = round((w - h * 16 / 9) / 2)
            if x > 0:
                edges = [im[:, : x - 2], im[:, w - x + 2 :]]
            else:
                edges = [im[: y - 2], im[h - y + 2 :]]
            if any(a.size == 0 or np.percentile(a, 95) > 32 for a in edges):
                raise RuntimeError("画面没有标准黑边，请把模拟器分辨率设为 1280×720")
        out = np.zeros((573, 960, 3), np.uint8)
        out[34:572, 2:958] = cv2.resize(
            im[y : h - y, x : w - x], (956, 538), interpolation=cv2.INTER_AREA
        )
        return out, (x, y, w - 2 * x, h - 2 * y)

    def screen(self):
        if not self.ready():
            raise RuntimeError("请将台港澳版游戏放到安卓前台")
        arr = np.frombuffer(self._cmd("exec-out", "screencap", "-p"), np.uint8)
        if not arr.size:
            raise RuntimeError("ADB 无画面")
        im, self.shape = self.normalize(cv2.imdecode(arr, cv2.IMREAD_COLOR))
        if not self.ready():
            raise RuntimeError("安卓前台应用变化")
        return im

    def tap(self, scene, target, stop):
        p.abort(stop)
        old = self.shape
        ok, reason = frame_check(scene, self.screen(), target)
        if not ok or old != self.shape:
            self.trace(
                event="stale-before-click",
                page=scene.page,
                key=target.key,
                reason=reason if old == self.shape else "viewport-size",
            )
            raise ActionStale(reason)
        x0, y0, w, h = self.shape
        x, y = at_pixel(target.xy, w, h)
        p.abort(stop)
        self.trace(
            event="button-verified",
            page=scene.page,
            key=target.key,
            reason="adb-foreground",
        )
        self._cmd("shell", "input", "tap", str(x + x0), str(y + y0))
