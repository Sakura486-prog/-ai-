"""User-facing controller. This panel does not attach to the game until Start is pressed."""

import asyncio
import ctypes
import os
import queue
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tkinter as tk
from datetime import datetime
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk

from brain import MODELS, MODEL_LABELS, ROOT, Brain, DEEPSEEK, HELIUM, CodexFailure
from workbuddy_cli import WORKBUDDY, WorkBuddyError
from antigravity_acp import AgyError
from deepseek_settings import DeepSeekSettings, SettingsError
from deepseek_settings_dialog import open_settings
from input_permissions import input_problem
from devices import PC, Android
from runner import (
    CHECK,
    COLLECT,
    DIRECT,
    HYBRID,
    SINGLE,
    TOUR,
    Driver,
    Options,
    Replay,
    pilot,
)

pilot.dpi()
BG = "#0e1520"
CARD = "#182331"
SUB = "#202f40"
LINE = "#304157"
INK = "#f1f6fc"
DIM = "#a8b9ce"
TEAL = "#63e2c0"
AMBER = "#fbc56a"
RED = "#ff968b"
FONT = "Microsoft YaHei UI"
REPLAY = "回放 · 奖励与任务"
REPLAY_HOME = "回放 · 从主页开始"
DESK = "Windows 游戏窗口"
TABLET = "安卓 · ADB"
from takeover import TAKEOVER, TAKEOVER_GOAL, TURBO, AI_MODES
from turbo import TurboPolicy
from model_led import ModelLed
from turbo_led import TurboLed
from live_preview import LivePreview
from vision_frames import FrameMemory, FramePreference
from gameplay_prompt import PromptSettings
from gameplay_prompt_dialog import open_gameplay_prompt
from model_knowledge import KnowledgeStore, Learning
from model_knowledge_dialog import open_knowledge
from steering import RunSteering
from run_trace import BUILD, RunTrace

DAILY_MODE = "一键日常 · OpenSkydive"
DAILY_GOAL = "按顺序领取任务和礼物，再派遣、用现有 AP 扫荡。自动续跑，按住 F8 可停止。"
SAMPLE = "查看普通任务的进度。先进入右侧的任务列表，再进入普通标签，看到普通任务后停在该标签，不要领东西。"


class Panel:
    def __init__(self, app):
        self.app = app
        self.deepseek_settings = DeepSeekSettings()
        self.gameplay_prompt=PromptSettings()
        self.knowledge_store=KnowledgeStore()
        self.frame_preference=FramePreference()
        self.frame_waiting=False
        app.title("夜行视觉 · OpenSkydive " + BUILD)
        self.scale = min(
            1.22,
            (app.winfo_screenwidth() - 40) / 1070,
            (app.winfo_screenheight() - 100) / 745,
        )
        app.geometry(f"{self.px(1070)}x{self.px(745)}")
        app.resizable(False, False)
        app.configure(bg=BG)
        self.running = False
        self.closing = False
        self.events = queue.Queue()
        self.stop = threading.Event()
        self.last = None
        self.done = False
        self.smoke = "--smoke" in sys.argv
        self.inputs = []
        self.steering=None
        self.steering_log=[]
        self.steering_dialog=None
        self.steering_read=None
        self.steering_target=None
        self._f9=False
        self.live_preview=None
        self.live_preview_state=None
        self.base_title=app.title()
        self.box(24, 82, 645, 637)
        self.box(685, 82, 361, 637)
        self.label("夜行视觉", 26, 18, 25, INK, BG, True)
        self.label("OpenSkydive   /   " + BUILD, 170, 29, 14, DIM, BG)
        self.status = self.label("●  待机", 834, 28, 15, TEAL, BG, True, 186, "e")
        self.label("画面预览", 44, 97, 16, INK, CARD, True)
        self.pagetitle = self.label("", 152, 98, 14, TEAL, CARD, False, 362, "e")
        self.sample = self.place(
            tk.Button(
                app,
                text="保存调试样本",
                font=self.font(13),
                bg=SUB,
                fg=INK,
                relief="flat",
                activebackground=TEAL,
                command=self.save_sample,
                state="disabled",
                cursor="hand2",
            ),
            525,
            93,
            124,
            31,
        )
        self.preview = tk.Label(app, bg="#101822", borderwidth=0)
        self.place(self.preview, 44, 134, 605, 340)
        self.outcome = self.label(
            "本地回放不会发送鼠标或键盘操作", 44, 486, 14, DIM, CARD, False, 602
        )
        self.box(44, 518, 605, 1, LINE)
        self.label("执行记录", 44, 532, 16, INK, CARD, True)
        self.stat = self.label("", 214, 532, 13, DIM, CARD, False, 432, "e")
        self.logs = tk.Text(
            app,
            wrap="char",
            borderwidth=0,
            highlightthickness=0,
            fg=INK,
            bg=CARD,
            spacing3=self.px(4),
            state="disabled",
            font=self.font(13),
            selectbackground=SUB,
        )
        self.place(self.logs, 44, 566, 601, 139)
        self.logs.tag_configure("stamp", foreground=DIM)
        self.logs.tag_configure("warn", foreground=AMBER)
        self.logs.tag_configure("ok", foreground=TEAL)
        style = ttk.Style(app)
        style.theme_use("clam")
        style.configure(
            "TCombobox",
            fieldbackground=SUB,
            background=SUB,
            foreground=INK,
            bordercolor=LINE,
            lightcolor=SUB,
            darkcolor=SUB,
            arrowcolor=TEAL,
            padding=self.px(5),
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", SUB)],
            foreground=[("readonly", INK)],
            selectbackground=[("readonly", SUB)],
            selectforeground=[("readonly", INK)],
        )
        app.option_add("*TCombobox*Listbox.font", self.font(14))
        self.src = self.combo("画面来源", 98, [REPLAY, REPLAY_HOME, DESK, TABLET])
        self.engine = self.combo(
            "视觉模型",
            175,
            [
                "本机 Qwen3-VL 4B · 离线",
                "Codex · GPT-6 Luna",
                "Codex · GPT-6.1 Terra",
                "DeepSeek Flash · API 单独计费",
                *["Antigravity · "+MODEL_LABELS[m] for m in HELIUM],
                "WorkBuddy · DeepSeek V4.1 Flash · 同账号积分",
            ],
        )
        settings_button = self.btn(
            "DeepSeek 设置", 892, 167, 133, 30, SUB,
            lambda: open_settings(self.app, self.deepseek_settings),
        )
        settings_button.configure(font=self.font(13), fg=INK)
        self.inputs.append(settings_button)
        # Fresh portable installs do not include private replay captures or model weights.
        self.replay_available = all((ROOT / "samples" / (name + ".png")).is_file()
                                    for name in ("home","receipt","daily","normal","daily_ready","title"))
        if not self.replay_available:
            self.src.current(2)
        if not all((ROOT / "model" / name).is_file() for name in
                   ("runtime/llama-server.exe","Qwen3-VL-4B-Instruct-Q4_K_M.gguf","mmproj-F16.gguf")):
            self.engine.current(MODELS.index("gemini-helium-low"))
        self.mode = self.combo(
            "操作方式", 252, [TAKEOVER, TURBO, DIRECT, HYBRID, SINGLE, DAILY_MODE]
        )
        self.prompt_button=self.btn(
            "前置提示词",892,244,133,30,SUB,
            lambda:open_gameplay_prompt(self.app,self.gameplay_prompt),
        )
        self.prompt_button.configure(font=self.font(13),fg=INK)
        self.inputs.append(self.prompt_button)
        self.knowledge_button=self.btn(
            "操作知识",892,324,133,30,SUB,
            lambda:open_knowledge(self.app,self.knowledge_store,MODELS[self.engine.current()],
                                  self.engine.get(),self.engine.current()!=0),
        )
        self.knowledge_button.configure(font=self.font(13),fg=INK)
        self.inputs.append(self.knowledge_button)
        self.label("目标", 706, 332, 14, DIM)
        self.goal = tk.Text(
            app,
            bg=SUB,
            fg=INK,
            insertbackground=INK,
            font=self.font(15),
            highlightthickness=0,
            borderwidth=0,
            wrap="char",
            padx=self.px(9),
            pady=self.px(7),
        )
        self.place(self.goal, 706, 358, 319, 83)
        self.inputs.append(self.goal)
        self.allow = tk.BooleanVar(value=False)
        self.fallback = tk.BooleanVar(value=False)
        self.check = tk.Checkbutton(
            app,
            variable=self.allow,
            text="允许领取免费任务和礼物",
            bg=CARD,
            fg=INK,
            activeforeground=TEAL,
            activebackground=CARD,
            selectcolor=SUB,
            font=self.font(14),
            command=self.setgoal,
            anchor="w",
        )
        self.place(self.check, 702, 449, 320, 32)
        self.inputs.append(self.check)
        self.limit_label = self.label("单轮模型调用上限", 706, 494, 14, DIM)
        self.continue_label = self.label("持续接管 · F8 随时停止", 706, 494, 14, DIM)
        self.continue_label.place_forget()
        self.multiframe=tk.BooleanVar(value=self.frame_preference.load())
        self.multiframe_button=tk.Checkbutton(app,variable=self.multiframe,text="多帧视觉（3帧）",
            bg=CARD,fg=INK,activeforeground=TEAL,activebackground=CARD,selectcolor=SUB,
            font=self.font(13),command=self.set_multiframe,anchor="w")
        self.inputs.append(self.multiframe_button)
        self.limit = ttk.Combobox(
            app,
            values=("1", "4", "8", "12", "16", "24"),
            state="readonly",
            font=self.font(14),
        )
        self.limit.current(2)
        self.place(self.limit, 921, 485, 104, 35)
        self.inputs.append(self.limit)
        self.hint = self.label("", 706, 530, 13, AMBER, CARD, False, 320)
        self.hint.configure(wraplength=self.px(316), justify="left")
        self.start = self.btn("开始回放", 706, 592, 196, 49, TEAL, self.begin)
        self.halt = self.btn("停止  F8", 911, 592, 114, 49, RED, self.cancel)
        self.footer_hint=self.label(
            "未知付费或账号提示会停止。按住 F8 可中止。",
            706,
            657,
            13,
            DIM,
            CARD,
            False,
            320,
        )
        self.footer_hint.configure(wraplength=self.px(310), justify="left")
        self.steer_button=self.btn("中途指令  F9", 706, 647, 319, 37, SUB, self.open_steering)
        self.steer_button.configure(fg=INK, font=self.font(14))
        self.steer_button.place_forget()
        from session_bridge import PanelBridge
        self.remote=PanelBridge(self)
        app.protocol("WM_DELETE_WINDOW", self.close)
        app.bind("<Escape>", lambda e: self.cancel())
        self.configure()
        self.log("就绪 · 默认回放不动鼠标，使用本地显卡。")
        self.tick()
        if self.smoke:
            app.after(1400, self.close)
        if "--demo" in sys.argv:
            app.after(800, self.begin)

    def px(self, x):
        return round(x * self.scale)

    def place(self, w, x, y, width=None, height=None):
        kw = {"x": self.px(x), "y": self.px(y)}
        if width:
            kw["width"] = self.px(width)
        if height:
            kw["height"] = self.px(height)
        w.place(**kw)
        return w

    def font(self, size, bold=False):
        return (FONT, -self.px(size), "bold" if bold else "normal")

    def box(self, x, y, w, h, bg=CARD):
        return self.place(tk.Frame(self.app, bg=bg), x, y, w, h)

    def label(
        self, text, x, y, size, fg=INK, bg=CARD, bold=False, width=None, anchor="w"
    ):
        return self.place(
            tk.Label(
                self.app,
                text=text,
                fg=fg,
                bg=bg,
                font=self.font(size, bold),
                padx=0,
                pady=1,
                anchor=anchor,
            ),
            x,
            y,
            width,
        )

    def btn(self, s, x, y, w, h, color, cmd):
        return self.place(
            tk.Button(
                self.app,
                text=s,
                command=cmd,
                font=self.font(16, True),
                bg=color,
                fg=BG,
                relief="flat",
                activebackground="white",
                activeforeground=BG,
                cursor="hand2",
            ),
            x,
            y,
            w,
            h,
        )

    def combo(self, name, y, values):
        self.label(name, 706, y, 14, DIM)
        c = ttk.Combobox(self.app, values=values, state="readonly", font=self.font(15))
        c.current(0)
        self.place(c, 706, y + 26, 319, 39)
        self.inputs.append(c)
        c.bind("<<ComboboxSelected>>", self.configure)
        return c

    def log(self, line):
        self._start_diagnostic=line
        self.logs.configure(state="normal")
        self.logs.insert("end", datetime.now().strftime("%H:%M:%S") + "   ", "stamp")
        tag = (
            "warn"
            if "停止" in line or "失败" in line
            else ("ok" if "已验证" in line else "")
        )
        self.logs.insert("end", line + "\n", tag)
        if int(self.logs.index("end-1c").split(".")[0]) > 230:
            self.logs.delete("1.0", "40.0")
        self.logs.see("end")
        self.logs.configure(state="disabled")

    def setgoal(self):
        routine = self.mode.get() == DAILY_MODE
        auto = self.mode.get() == HYBRID or routine
        current = self.goal.get("1.0", "end").strip()
        if auto or current in (
            "",
            CHECK,
            COLLECT,
            TOUR,
            SAMPLE,
            DAILY_GOAL,
            TAKEOVER_GOAL,
        ):
            self.goal.configure(state="normal")
            self.goal.delete("1.0", "end")
            self.goal.insert(
                "end",
                (DAILY_GOAL if routine else COLLECT if self.allow.get() else CHECK)
                if auto
                else (
                    TAKEOVER_GOAL
                    if self.mode.get() in AI_MODES
                    else SAMPLE
                    if self.src.get() == REPLAY_HOME
                    else TOUR
                ),
            )
        self.goal.configure(state="disabled" if auto else "normal")

    def configure(self, e=None):
        self.last = None
        self.sample.configure(state="disabled")
        demo = self.src.current() < 2
        if demo and self.mode.get() == HYBRID:
            self.mode.set(DIRECT)
            self.log("回放只含任务画面，请在真实设备上选择巡检。")
        if demo or self.mode.get() == SINGLE:
            self.allow.set(False)
        self.check.configure(
            state="disabled" if demo or self.mode.get() == SINGLE else "normal"
        )
        self.setgoal()
        self.start.configure(
            text="开始回放"
            if demo
            else ("识别一步" if self.mode.get() == SINGLE else "开始执行")
        )
        msg = (
            "本机推理，不发图到云端。"
            if self.engine.current() == 0
            else "将裁剪后的游戏画面和目标发给 Codex，使用订阅额度。"
        )
        msg += (
            "使用已脱敏的历史画面。"
            if demo
            else (
                "只分析，不点击。"
                if self.mode.get() == SINGLE
                else (
                    "会短暂借用系统鼠标。"
                    if self.src.get() == DESK
                    else "点击安卓设备，不动电脑鼠标。"
                )
            )
        )
        routine = self.mode.get() == DAILY_MODE
        self.daily_controls()
        if routine:
            self.start.configure(text="预演一键日常" if demo else "开始一键日常")
            msg = self.daily_hint(demo)
        if self.mode.get() in AI_MODES:
            self.start.configure(text="实跑 AI 回放" if demo else "开始 AI 接管")
            msg = "模型直接看画面选点击位置。脚本仅辅助已验证的日常。" + (
                "使用本机模型。"
                if self.engine.current() == 0
                else "Helium 走官方 Antigravity，使用 Google 额度。"
                if MODELS[self.engine.current()] in HELIUM
                else "DeepSeek Flash 使用独立 API 余额。"
                if MODELS[self.engine.current()] == DEEPSEEK
                else "WorkBuddy 走官方 CLI，使用同账号 WorkBuddy 积分。"
                if MODELS[self.engine.current()] == WORKBUDDY
                else "Luna 通过 Codex CLI，启动前确认额度。"
            )
            if self.mode.get() == TURBO:
                self.start.configure(text="预演 Turbo" if demo else "开始 Turbo")
                msg="普通游戏操作交给模型，不逐步审核。启动时一次授权本轮资源。"+msg.split("。",2)[-1]
            if self.src.get() != TABLET:
                msg += " F9 中途发指令。"
            if demo:
                msg += "游戏操作仅回放。"
            elif self.src.get()==DESK and self.multiframe.get():
                msg += "\n多帧开启：每步最多 3 图，同一次模型请求。"
        self.hint.configure(text=msg)
        if demo and not self.replay_available:
            self.start.configure(state="disabled")
            self.preview.configure(image="", text="回放样本未安装；请切换 Windows 游戏窗口", fg=DIM)
            self.pagetitle.configure(text="回放不可用")
            self.outcome.configure(text="迁移包不包含原机游戏截图。")
            return
        self.start.configure(state="normal")
        if demo:
            d = Replay()
            d.page = "receipt" if self.src.current() == 0 and not routine else "home"
            if self.mode.get() in AI_MODES and self.src.current() == 0:
                from takeover_replay import popup_image

                self.paint(popup_image().picture(False))
                d.page = "popup"
            else:
                self.paint(
                    Image.open(ROOT / "samples" / (d.page + ".png")).crop(
                        (2, 34, 958, 572)
                    )
                )
            self.pagetitle.configure(
                text="回放 · "
                + (
                    "领取道具"
                    if d.page == "receipt"
                    else "陌生说明"
                    if d.page == "popup"
                    else "主页"
                )
            )
            self.outcome.configure(
                text="日常预演含原游戏截图与合成的派遣、扫荡分支。"
                if routine
                else "可改写目标。回放仅覆盖主页、奖励、日常和普通任务。"
            )
        else:
            self.preview.configure(
                image="",
                text="点击开始后连接 " + self.src.get(),
                fg=DIM,
                font=self.font(16),
            )
            self.pagetitle.configure(text="未连接")
            self.outcome.configure(text="待机时不捕获画面。")

    def set_multiframe(self):
        try:
            self.frame_preference.save(self.multiframe.get())
        except OSError:
            self.multiframe.set(self.frame_preference.load())
            self.log("多帧设置保存失败，沿用上次设置。")
        self.configure()

    def daily_controls(self):
        routine = self.mode.get() == DAILY_MODE
        selected = self.fallback.get()
        self.engine.configure(
            state="disabled" if routine and not selected else "readonly"
        )
        if self.mode.get() in AI_MODES:
            self.limit_label.place_forget()
            self.limit.place_forget()
            self.place(self.continue_label, 706, 494)
            self.place(self.multiframe_button, 882, 482, 143, 37)
            self.multiframe_button.configure(state="normal" if self.src.get()==DESK else "disabled")
        else:
            self.continue_label.place_forget()
            self.multiframe_button.place_forget()
            self.place(self.limit_label, 706, 494)
            self.place(self.limit, 921, 485, 104, 35)
            self.limit.configure(
                state="disabled" if routine and not selected else "readonly"
            )
        self.check.configure(
            variable=self.fallback if routine else self.allow,
            command=self.update_fallback if routine else self.setgoal,
            text="陌生画面用 OpenSkydive 看图"
            if routine
            else (
                "普通游戏资源在本轮启动时统一授权"
                if self.mode.get()==TURBO
                else "允许免费领取、派遣和现有 AP"
                if self.mode.get() in AI_MODES
                else "允许领取免费任务和礼物"
            ),
            state="normal"
            if routine or (self.src.current() >= 2 and self.mode.get() not in (SINGLE,TURBO))
            else "disabled",
        )

    def daily_hint(self, demo):
        if demo:
            return "原画面与模拟分支预演，不点击、不消耗额度。"
        if not self.fallback.get():
            return "已知界面走快速识别，未开启视觉兜底。"
        if self.engine.current() == 0:
            return "已知界面走快速识别，陌生弹窗由本机视觉复核。"
        if self.engine.current() == 1:
            return "只在陌生场景用 Luna，上传裁剪图并使用订阅额度。"
        return "日常视觉支持本机 Qwen 或 GPT-6 Luna。"

    def update_fallback(self):
        self.daily_controls()
        self.hint.configure(text=self.daily_hint(self.src.current() < 2))

    def paint(self, img):
        pic = ImageTk.PhotoImage(
            img.resize((self.px(605), self.px(340)), Image.Resampling.LANCZOS)
        )
        self.preview.configure(image=pic, text="")
        self.preview.image = pic

    def save_sample(self):
        if self.last is None or self.running or self.last.page == "需要人工处理":
            return
        from tkinter import filedialog

        name = filedialog.asksaveasfilename(
            parent=self.app,
            defaultextension=".png",
            filetypes=[("PNG", "*.png")],
            initialfile=datetime.now().strftime("vision-%Y%m%d-%H%M%S.png"),
            title="保存裁剪画面和候选编号，请核对个人信息",
        )
        if name:
            self.last.picture().save(name)
            self.log("已保存画面样本 · " + Path(name).name)

    def approve_turbo(self, model, live, multiframe=False):
        if not live:
            return True
        from tkinter import messagebox
        cloud={
            DEEPSEEK:"\n裁剪画面、目标和本轮中途指令会发给 DeepSeek，使用独立 API 额度。",
            WORKBUDDY:"\n裁剪画面、目标和本轮中途指令会发给腾讯 WorkBuddy，使用同账号积分。",
            "gpt-6-luna":"\n裁剪画面、目标和本轮中途指令会发给 Codex，使用订阅额度。",
        }.get(model,"\n裁剪画面、目标和本轮中途指令会发给 Google，使用 Antigravity 额度。" if model in HELIUM else "")
        return messagebox.askyesno(
            "Turbo · 开始本轮",
            "允许模型直接操作游戏、编队和战斗，并使用当前自然 AP、已有普通材料及金币，不逐步询问。"
            "实际付款、抽卡和账号操作不在此授权内。随时按 F8 停止。"+cloud+(
                "\n每次决策最多三张裁剪图，可能增加模型用量。" if cloud and multiframe else ""),
            parent=self.app,default=messagebox.NO,
        )

    def begin(self, *, session_approval=None):
        if self.running or self.closing:
            return
        target = self.src.get()
        if target in (REPLAY, REPLAY_HOME) and not self.replay_available:
            self.log("本机尚无回放样本，请选择 Windows 游戏窗口。")
            return
        opt = Options(
            MODELS[self.engine.current()],
            self.mode.get(),
            self.goal.get("1.0", "end").strip(),
            self.allow.get(),
            None if self.mode.get() in AI_MODES else int(self.limit.get()),
        )
        opt.multiframe=bool(target==DESK and opt.mode in AI_MODES and self.multiframe.get())
        if not opt.goal or len(opt.goal) > 300:
            self.log("请输入 1 至 300 字的目标。")
            return
        if opt.mode==TURBO and target==TABLET:
            self.log("Turbo 当前只支持 Windows 游戏窗口或本地回放。")
            return
        if target == DESK and opt.mode != SINGLE:
            issue = input_problem()
            if issue:
                self.log(issue)
                return
        use_vision = (
            opt.mode == DAILY_MODE and self.fallback.get() and self.src.current() >= 2
        )
        full_turbo=opt.mode==TURBO
        # A local IPC run may acknowledge only the exact scope checked by LocalControl.
        # Normal UI runs still use their normal per-run dialogs.
        automated=False
        if session_approval is not None:
            requested,granted=session_approval
            if self.remote.control.current()!=requested or tuple(self.remote.control.grants(requested))!=granted:
                self.log("配置或授权已变更，未启动。")
                return
            automated=True
        if full_turbo and not automated and not self.approve_turbo(opt.model,target==DESK,opt.multiframe):
            return
        if full_turbo:
            opt.allow=target==DESK
        cloud_allowed = (automated or (full_turbo and target==DESK)) and opt.model!=MODELS[0]
        external_key = None
        extra="多帧已开启：每次最多发送三张裁剪图，可能增加模型用量。" if opt.multiframe else ""
        if opt.model in HELIUM:
            if opt.mode not in AI_MODES:
                self.log("Helium 用于 AI 接管或 Turbo；不会自动换模型。")
                return
            from tkinter import messagebox
            cloud_allowed=cloud_allowed or messagebox.askyesno(
                "Antigravity · "+MODEL_LABELS[opt.model],
                "会向 Google 发送裁剪后的游戏画面、目标及本轮指令，并使用 Antigravity 额度。"
                "仅在你的设置中开启后发送预设提示、操作知识或另作文字总结。"+extra+"启用这次吗？",
                parent=self.app,default=messagebox.NO,
            )
            if not cloud_allowed:
                return
        elif opt.model == WORKBUDDY:
            if opt.mode not in AI_MODES:
                self.log("WorkBuddy 用于 AI 接管或 Turbo；不会自动切换模型。")
                return
            from tkinter import messagebox
            cloud_allowed=cloud_allowed or messagebox.askyesno(
                "WorkBuddy · DeepSeek V4.1 Flash",
                "腾讯官方 CLI 会接收裁剪游戏画面、目标及本轮指令，并使用同一 WorkBuddy 账号的积分。"
                "仅在设置开启后发送预设提示、操作知识或额外文字总结。"+extra+"启用这次吗？",
                parent=self.app,default=messagebox.NO,
            )
            if not cloud_allowed:
                return
        elif opt.model == DEEPSEEK:
            if opt.mode not in AI_MODES:
                self.log("DeepSeek Flash 接入「AI 接管」模式；没有自动切换。")
                return
            try:
                external_key = self.deepseek_settings.key_for_start()
            except SettingsError as exc:
                self.log("未启动 · " + str(exc))
                return
            if opt.multiframe and not cloud_allowed:
                from tkinter import messagebox
                if not messagebox.askyesno("DeepSeek · 多帧视觉",extra+"启用这次吗？",
                                            parent=self.app,default=messagebox.NO):
                    return
            cloud_allowed = True
            self.log("DeepSeek 凭据来源 · " + self.deepseek_settings.label())
        elif (use_vision or opt.mode in AI_MODES) and opt.model != MODELS[0]:
            if opt.model != "gpt-6-luna":
                self.log("日常视觉兜底仅支持本机 Qwen 或 GPT-6 Luna。")
                return
            from tkinter import messagebox

            cloud_allowed = cloud_allowed or messagebox.askyesno(
                "使用 Luna 看图",
                (
                    "AI 接管会发送游戏裁剪图、中途指令以及你在设置中启用的提示和笔记，使用 Codex 订阅额度。可按 F8 停止。"+extra+"启用这次吗？"
                    if opt.mode in AI_MODES
                    else "仅在遇到陌生游戏画面时发送遮挡后的截图，本轮最多 4 次，使用你的 Codex 订阅额度。启用这次吗？"
                ),
                parent=self.app,
                default=messagebox.NO,
            )
            if not cloud_allowed:
                return
        playbook=self.gameplay_prompt.snapshot(external=opt.model!=MODELS[0]) if opt.mode in AI_MODES else ""
        knowledge=None
        if opt.mode in AI_MODES:
            try:
                profile=self.knowledge_store.load(opt.model)
                knowledge=Learning(self.knowledge_store,profile,live=target in (DESK,TABLET))
            except OSError:
                self.log("这轮不使用操作知识 · 读取失败，原笔记已保留。")
        turbo=TurboPolicy(materials=(target==DESK),ap=(target==DESK)) if full_turbo else None
        self.running = True
        self.stop.clear()
        self.live_preview=None
        self.live_preview_state=None
        self.frame_waiting=False
        self._close_steering_dialog()
        self.steering_log.clear()
        self.steering=RunSteering() if opt.mode in AI_MODES and target in (DESK,REPLAY,REPLAY_HOME) else None
        self.steering_target=target
        self.remote.start_run(opt,target)
        if self.steering is not None:
            self.footer_hint.place_forget()
            self.steer_button.configure(text="中途指令 / 对话   F9")
            self.place(self.steer_button,706,647,319,37)
        else:
            self.steer_button.place_forget()
            self.place(self.footer_hint,706,657,320)

        self.last = None
        self.sample.configure(state="disabled")
        for w in self.inputs + [self.start]:
            w.configure(state="disabled")
        self.status.configure(text="●  正在准备", fg=AMBER)
        self.stat.configure(text="")
        self.log("开始 · " + target + " · " + opt.mode)
        self.take_focus = target == DESK and opt.mode not in (SINGLE, *AI_MODES)
        threading.Thread(
            target=self.work,
            args=(target, opt, use_vision, cloud_allowed, external_key, self.steering, playbook, knowledge, turbo),
            daemon=False,
        ).start()

    def work(
        self, target, opt, use_vision=False, cloud_allowed=False, external_key=None, steering=None, playbook="", knowledge=None, turbo=None
    ):
        dev = None
        success = False
        error = None
        trace = None
        ctl = None
        preview = None
        if target in (DESK, TABLET):
            engine = opt.model if opt.mode != DAILY_MODE or use_vision else "OCR"
            trace = RunTrace(
                "PC" if target == DESK else "ADB", opt.mode, engine, opt.limit
            )

        def log(line):
            self.events.put(("log", line))

        def show(s, k):
            if trace:
                trace.observe(s, k)
            self.events.put(("screen", (s, k)))

        try:
            if opt.mode == DAILY_MODE and target in (REPLAY, REPLAY_HOME):
                from daily_replay import run_fixtures

                log("本地识别就绪 · 回放没有真实点击")

                def replay_log(line):
                    pilot.abort(self.stop)
                    log(line)

                success = run_fixtures(replay_log, show) == 0
                return
            if opt.mode in AI_MODES and target in (REPLAY, REPLAY_HOME):
                from takeover_replay import TakeoverReplay

                dev = TakeoverReplay(home=target == REPLAY_HOME)
            elif target in (REPLAY, REPLAY_HOME):
                dev = Replay()
                dev.page = "receipt" if target == REPLAY else "home"
            elif target == DESK:
                dev = PC()
            else:
                dev = Android()
            if trace:
                dev.trace = trace.event
            if target == DESK and opt.mode in AI_MODES:
                if opt.multiframe:
                    dev.vision_history=FrameMemory()
                    log("多帧视觉已开启 · 仅缓存遮蔽后的游戏帧，最多三图，不增加调用次数。")
                preview=LivePreview(dev.preview_frame,history=getattr(dev,"vision_history",None),
                    history_allowed=lambda:dev.ready() and (steering is None or steering.state()[0]=="running"))
                dev.preview_classified=preview.classify
                self.events.put(("preview-open",preview))
            if opt.mode in AI_MODES:
                external = (
                    Brain(
                        opt.model,
                        external_key=external_key,
                        external_approved=cloud_allowed,
                    )
                    if opt.model in (DEEPSEEK, WORKBUDDY, *HELIUM)
                    else None
                )
                external_key = None
                controller=TurboLed if opt.mode==TURBO else ModelLed
                ctl = controller(
                    dev,
                    opt,
                    self.stop,
                    log,
                    show,
                    brain=external,
                    cloud_allowed=cloud_allowed,
                    steering=steering,
                    playbook=playbook,
                    knowledge=knowledge,
                    turbo=turbo,
                    message=lambda kind, epoch, text: self.events.put(("steering",(steering,kind,epoch,text))),
                )
                success = asyncio.run(ctl.run())
            elif opt.mode == DAILY_MODE:
                from daily import Daily, DailyReader
                from daily_state import for_device

                rd = DailyReader()
                vision = None
                if use_vision:
                    from daily_vision import SecondaryVision

                    vision = SecondaryVision(
                        opt.model,
                        opt.limit,
                        self.stop,
                        log,
                        cloud_allowed=cloud_allowed,
                    )
                log(
                    "本地识别就绪 · "
                    + ("陌生画面启用视觉兜底" if vision else "未启用视觉兜底")
                )
                if target == DESK:
                    self.stop.wait(0.6)
                with for_device(dev).acquire() as journal:
                    success = Daily(
                        dev, rd, log, self.stop, journal, show, vision
                    ).run()
            else:
                reader = None
                if opt.mode == DIRECT:
                    from daily import DailyReader

                    reader = DailyReader()
                ctl = Driver(dev, opt, self.stop, log, show, reader=reader)
                success = asyncio.run(ctl.run())
        except Exception as e:  # noqa: BLE001 -- show an error instead of leaving the UI in running mode
            error = e
            log("停止 · " + (str(e) or type(e).__name__)[:160])
        finally:
            try:
                if steering is not None:
                    steering.close()
                if preview is not None:
                    preview.close()
                if dev:
                    dev.close()
            finally:
                if trace:
                    metrics = ctl.diagnostics() if ctl is not None else None
                    if isinstance(error,CodexFailure):
                        if metrics is None:
                            metrics={}
                        metrics["codex_failure"]=error.diagnostic()
                    elif isinstance(error,AgyError):
                        if metrics is None:
                            metrics={}
                        metrics["antigravity_failure"]=error.code
                    elif isinstance(error,WorkBuddyError):
                        if metrics is None:
                            metrics={}
                        metrics["workbuddy_failure"]=error.code
                    if metrics and "timings" in metrics:
                        parts = metrics["timings"]
                        clocks = " · ".join(
                            text + f" {parts[key]['total_s']:.1f}s"
                            for key, text in (
                                ("provider_start", "模型准备"),
                                ("model_roundtrip", "模型往返"),
                                ("model_roundtrip_failed", "模型失败前耗时"),
                                ("ocr", "本地识别"),
                                ("post_click_verify", "画面复核"),
                                ("frame_wait", "等新画面"),
                                ("knowledge_summary", "操作知识总结"),
                            )
                            if key in parts
                        )
                        if clocks:
                            log("本轮计时 · " + clocks)
                    trace.finish(success, error, metrics)
                unconfirmed=success and ctl is not None and ctl.outcome_code=="done-with-unconfirmed-receipt"
                self.events.put(("end","unconfirmed" if unconfirmed else success))

    def _close_steering_dialog(self):
        if self.steering_dialog is not None:
            self.steering_dialog.destroy()
            self.steering_dialog=None
            self.steering_read=None

    def _conversation_add(self, role, text):
        if not text or (role, text) in self.steering_log[-1:]:
            return
        self.steering_log.append((role,text))
        self.steering_log=self.steering_log[-18:]
        self._render_conversation()

    def _render_conversation(self):
        w=self.steering_read
        if w is None:
            return
        w.configure(state="normal")
        w.delete("1.0","end")
        for role,text in self.steering_log:
            w.insert("end",role+"：","role")
            w.insert("end",text+"\n\n")
        w.configure(state="disabled")
        w.see("end")

    def open_steering(self):
        active=self.running and self.steering is not None and not self.stop.is_set()
        if not active and not self.steering_log:
            return
        if self.steering_dialog is not None:
            self.steering_dialog.lift()
            return
        if active:
            if self.steering.pause() is None:
                return
            self.status.configure(text="●  暂停 · 等待指令",fg=AMBER)
        self.app.deiconify()
        dlg=tk.Toplevel(self.app)
        dlg.title("本轮对话 · 中途指令")
        dlg.resizable(False,False)
        dlg.configure(bg=CARD)
        dlg.transient(self.app)
        self.steering_dialog=dlg
        box=tk.Frame(dlg,bg=CARD,padx=14,pady=13)
        box.pack(fill="both",expand=True)
        tk.Label(
            box,text="已暂停。旧决定不会再发出；已发出的操作不会撤销。" if active else "仅在当前面板保留本轮对话。",
            bg=CARD,fg=INK,font=self.font(13),anchor="w",justify="left",
        ).pack(fill="x")
        view=tk.Text(box,width=57,height=9,wrap="char",font=self.font(13),
                     bg=SUB,fg=INK,relief="flat",padx=8,pady=7)
        view.tag_configure("role",foreground=TEAL)
        view.pack(fill="both",expand=True,pady=(8,8))
        self.steering_read=view
        self._render_conversation()
        if active:
            cue=("你发的文字会和新画面交给当前所选模型；勿输入密码或密钥。"
                 if self.engine.current()!=0 else "写一句给模型的指令；本轮有效，不写入日志。")
            tk.Label(box,text=cue,bg=CARD,fg=DIM,font=self.font(12),anchor="w",justify="left").pack(fill="x")
            entry=tk.Entry(box,bg=SUB,fg=INK,insertbackground=INK,font=self.font(15),relief="flat")
            entry.pack(fill="x",pady=(5,8),ipady=5)
            row=tk.Frame(box,bg=CARD)
            row.pack(fill="x")
            status=tk.Label(box,text="",bg=CARD,fg=AMBER,font=self.font(12),wraplength=465,justify="left")
            status.pack(fill="x")

            def send(with_text):
                text=entry.get().strip() if with_text else ""
                if with_text and not text:
                    status.configure(text="写一句话，或选「不发指令，继续」。")
                    return
                try:
                    epoch=self.steering.submit(text)
                except ValueError as exc:
                    status.configure(text=str(exc))
                    return
                if epoch is None:
                    return
                if text:
                    self._conversation_add("你",text)
                self._conversation_add("助手", "已加入本轮；切回游戏后会从新画面继续。"
                                       if self.steering_target==DESK else "已加入本轮；从新画面继续回放。")
                self.status.configure(text="●  等你切回游戏" if self.steering_target==DESK else "●  正在续跑",fg=AMBER)
                self._close_steering_dialog()

            tk.Button(row,text="发送并继续",command=lambda:send(True),font=self.font(13)).pack(side="left")
            tk.Button(row,text="不发指令，继续",command=lambda:send(False),font=self.font(13)).pack(side="left",padx=7)
            entry.bind("<Return>",lambda _event: send(True) or "break")
            entry.focus_set()
        else:
            tk.Button(box,text="关闭",command=self._close_steering_dialog,font=self.font(13)).pack(anchor="e")
        dlg.protocol("WM_DELETE_WINDOW",self._close_steering_dialog)
        dlg.bind("<Escape>",lambda _event:self._close_steering_dialog() or "break")

    def cancel(self):
        if self.running:
            self.stop.set()
            self.status.configure(text="●  正在停止", fg=RED)

    def close(self):
        self.closing = True
        self.cancel()
        if not self.running:
            self.app.destroy()

    def tick_live_preview(self):
        feed=self.live_preview
        if feed is None:
            return
        if self.stop.is_set():
            mode,page,image="closed","",None
        else:
            mode,page,image=feed.poll()
        paused=self.steering is not None and self.steering.state()[0]!="running"
        title={
            "live":"本机实时预览", "pending":"等待游戏首帧检查",
            "checking":"画面变化 · 等待复核", "blocked":"已屏蔽敏感画面",
            "stale":"等待游戏给出新画面" if self.frame_waiting else "暂时没有新帧",
            "missing":"等待游戏给出新画面" if self.frame_waiting else "游戏窗口暂不可预览",
            "closed":"预览已停止",
        }[mode]
        if paused and mode!="closed":
            title="接管暂停 · "+title
        if mode in ("live","stale") and page:
            title+=" · "+page
        state=(mode,title)
        if state!=self.live_preview_state:
            self.live_preview_state=state
            self.pagetitle.configure(text=title)
            if mode in ("pending","checking","blocked","stale","missing"):
                self.preview.configure(image="",text=title,fg=AMBER,font=self.font(16))
                self.preview.image=None
        if image is not None:
            self.paint(image)

    def tick(self):
        if self.running and pilot.win32api.GetAsyncKeyState(0x77) & 0x8000:
            self.cancel()
        key_down=bool(self.running and self.steering is not None and
                      pilot.win32api.GetAsyncKeyState(0x78)&0x8000)
        if key_down and not self._f9 and not self.stop.is_set():
            self.open_steering()
        self._f9=key_down
        for _ in range(48):
            try:
                kind, v = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                self.log(v)
                if v.startswith("本轮"):
                    self.stat.configure(text=v)
                if v.startswith(("模型就绪", "本地识别就绪", "模型主控")) and (
                     self.steering is None or self.steering.state()[0]=="running"
                ):
                    self.status.configure(text="●  运行中", fg=TEAL)
                    if getattr(self, "take_focus", False) and not self.stop.is_set():
                        self.take_focus = False
                        self.app.iconify()
                        try:
                            pilot.u.SetForegroundWindow(pilot.find())
                        except RuntimeError:
                            pass
            elif kind == "steering":
                session, source, epoch, msg=v
                if session is not self.steering or session is None:
                    continue
                phase, current=session.state()
                # Render only this round's current-generation events; an old
                # response may still be in Tk's queue after a new instruction.
                if current!=epoch:
                    continue
                if source=="hotkey" and self.running and phase=="editing":
                    self.open_steering()
                elif source=="model":
                    self._conversation_add("模型",msg)
                    self.steer_button.configure(text="查看模型回复 / 中途指令  F9")
                elif source=="stuck":
                    self._conversation_add("助手",msg)
                    self.frame_waiting=False
                    self.status.configure(text="●  暂停 · 需要指令",fg=AMBER)
                    self.steer_button.configure(text="查看卡点 / 中途指令  F9")
                    self.app.title(self.base_title+" · 等待指令")
                elif source=="knowledge-summary":
                    self.frame_waiting=False
                    self.status.configure(text="●  完成 · 整理知识",fg=TEAL)
                elif source.startswith("turbo-"):
                    suffix=source.removeprefix("turbo-")
                    self.frame_waiting=suffix in ("focus","frame","sensitive")
                    text={
                        "focus":"●  等游戏回到前台",
                        "frame":"●  等游戏画面",
                        "retry":"●  等模型重试",
                        "sensitive":"●  当前操作未发送",
                        "active":"●  Turbo 正在运行",
                    }.get(suffix,"●  Turbo 正在运行")
                    self.status.configure(text=text,fg=TEAL if suffix=="active" else AMBER)
                elif source=="frame-wait":
                    self.frame_waiting=True
                    self.status.configure(text="●  等游戏新画面",fg=AMBER)
                elif source=="frame-ready":
                    self.frame_waiting=False
                    self.status.configure(text="●  运行中",fg=TEAL)
                elif source=="resumed":
                    self.frame_waiting=False
                    self.status.configure(text="●  运行中",fg=TEAL)
                    self.app.title(self.base_title)
            elif kind == "preview-open":
                self.live_preview=v
                self.live_preview_state=None
            elif kind == "screen":
                s, k = v
                self.last = s
                if s.page == "需要人工处理":
                    self.preview.configure(
                        image="", text="已屏蔽敏感画面", fg=AMBER, font=self.font(16)
                    )
                    self.pagetitle.configure(text="需要人工处理")
                    continue
                if self.live_preview is None:
                    img = s.picture()
                    if k in s.controls:
                        x, y = s.controls[k].xy
                        ImageDraw.Draw(img).ellipse(
                            (x - 23, y - 55, x + 19, y - 13), outline=TEAL, width=4
                        )
                    self.paint(img)
                    self.pagetitle.configure(text=s.page + "   " + s.note[:32])
                self.outcome.configure(
                    text=(
                        "建议 · " + s.controls[k].label
                        if k in s.controls
                        else "候选 · "
                        + "  ".join(f"{t.key} {t.label}" for t in s.controls.values())
                    )[:50]
                )
            elif kind == "end":
                self.running = False
                if self.live_preview is not None:
                    self.live_preview=None
                    self.live_preview_state=None
                    blocked=self.last is not None and self.last.page=="需要人工处理"
                    self.pagetitle.configure(text="已屏蔽敏感画面" if blocked else "已停止 · 预览结束")
                self._close_steering_dialog()
                self.app.title(self.base_title)
                if self.steering_log:
                    self.steer_button.configure(text="查看本轮对话")
                else:
                    self.steer_button.place_forget()
                    self.place(self.footer_hint,706,657,320)
                if self.closing:
                    self.app.destroy()
                    return
                for w in self.inputs + [self.start]:
                    w.configure(
                        state="readonly" if isinstance(w, ttk.Combobox) else "normal"
                    )
                self.check.configure(
                    state="disabled"
                    if self.src.current() < 2 or self.mode.get() in (SINGLE,TURBO)
                    else "normal"
                )
                self.daily_controls()
                self.setgoal()
                if self.last is not None and self.last.page != "需要人工处理":
                    self.sample.configure(state="normal")
                self.status.configure(
                    text="●  结束 · 上一步待核验" if v=="unconfirmed" else "●  本轮完成" if v else "●  已停止",
                    fg=TEAL if v and v!="unconfirmed" else AMBER
                )
                self.app.deiconify()
                if "--demo-exit" in sys.argv:
                    self.app.after(500, self.close)
        self.tick_live_preview()
        self.remote.tick()
        self.app.after(38 if self.live_preview is not None else
                       45 if self.running and self.steering is not None else 85,self.tick)


if __name__ == "__main__":
    root = tk.Tk()
    if "--smoke" in sys.argv:
        root.withdraw()
    Panel(root)
    root.mainloop()
