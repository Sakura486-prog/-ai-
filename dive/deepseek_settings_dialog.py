"""DeepSeek settings, with an explicit, non-blocking model-list test."""
import asyncio
from queue import Empty, SimpleQueue
from threading import Thread
import tkinter as tk
from tkinter import messagebox

from deepseek_settings import SettingsError
from deepseek_vision import probe_models


def open_settings(parent, config, on_change=lambda: None, *, probe=probe_models):
    current = getattr(parent, "_deepseek_dialog", None)
    if current is not None and current.winfo_exists():
        current.lift()
        return current
    dlg = tk.Toplevel(parent)
    parent._deepseek_dialog = dlg
    dlg.title("DeepSeek 设置")
    dlg.transient(parent)
    dlg.resizable(False, False)
    dlg.configure(bg="#182331")
    bg, fg, muted = "#182331", "#f0f4fb", "#a8b9ce"
    body = tk.Frame(dlg, bg=bg, padx=20, pady=17)
    body.pack(fill="both", expand=True)

    def label(text, row, **kw):
        w = tk.Label(body, text=text, bg=bg, fg=fg, font=("Microsoft YaHei UI", 10), justify="left", **kw)
        w.grid(row=row, column=0, columnspan=2, sticky="w", pady=(2, 5))
        return w

    label("DeepSeek Flash · 使用自己的 API 余额", 0)
    source = label("", 1)
    label("DeepSeek API Key（从 DeepSeek 开放平台复制，不是 Windows 登录密码）", 2, wraplength=480)
    entry = tk.Entry(body, show="*", width=58, font=("Microsoft YaHei UI", 10), exportselection=False)
    entry.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(0, 4))
    label("点「测试连接」只查官方模型列表，不发送游戏画面，也不调用模型。", 5, wraplength=480).configure(fg=muted)
    test_status = label("", 6, wraplength=480)
    status = label("", 10, wraplength=480)
    status.configure(fg=muted)

    def refresh():
        source.configure(text="目前使用：" + config.label())
        consent.set(config.consent)
        on_change()

    def apply(action, message, *, consume_entry=False):
        try:
            action()
            status.configure(text=message, fg="#87e0ac")
        except SettingsError as exc:
            status.configure(text=str(exc), fg="#ffc87b")
        else:
            if consume_entry:
                entry.delete(0, "end")
        finally:
            refresh()

    def btn(text, row, col, command):
        b = tk.Button(body, text=text, width=25, command=command, font=("Microsoft YaHei UI", 9), relief="flat")
        b.grid(row=row, column=col, sticky="ew", padx=(0 if not col else 6, 6 if not col else 0), pady=3)
        return b

    scheduled = None

    def test_connection():
        nonlocal scheduled
        try:
            entered = entry.get()
            key = config.key_for_test(entered)
            tested = "输入框里的 API Key" if entered.strip() else config.label()
        except SettingsError as exc:
            test_status.configure(text=str(exc), fg="#ffc87b")
            return
        test_button.configure(state="disabled")
        test_status.configure(text=f"正在测试：{tested}…", fg=muted)
        result = SimpleQueue()

        async def run_probe(current_key):
            try:
                result.put(await probe(current_key))
            except Exception:
                result.put((False, "无法完成测试。请稍后重试。"))

        def run(current_key):
            try:
                asyncio.run(run_probe(current_key))
            except Exception:
                result.put((False, "无法启动网络测试。请稍后重试。"))

        def poll():
            nonlocal scheduled
            scheduled = None
            try:
                ok, message = result.get_nowait()
            except Empty:
                scheduled = dlg.after(60, poll)
                return
            test_button.configure(state="normal")
            test_status.configure(text=f"{tested}：{message}", fg="#87e0ac" if ok else "#ffc87b")

        Thread(target=run, args=(key,), daemon=True, name="deepseek-test").start()
        scheduled = dlg.after(60, poll)

    def cancel_poll(event):
        if event.widget is dlg and scheduled is not None:
            dlg.after_cancel(scheduled)

    dlg.bind("<Destroy>", cancel_poll)

    test_button = btn("测试连接", 4, 0, test_connection)
    btn("保存 DeepSeek API Key 到此电脑", 4, 1,
        lambda: apply(lambda: config.set_windows(entry.get()), "已保存到此电脑；未发出请求。", consume_entry=True))
    btn("仅本次使用（关闭后失效）", 7, 0,
        lambda: apply(lambda: config.replace_session(entry.get()), "这次打开有效，不会保存 API Key；未发出请求。", consume_entry=True))
    btn("使用此电脑已保存的 Key", 7, 1,
        lambda: apply(config.use_windows, "已选择此电脑上的 DeepSeek API Key。"))
    btn("改用 DEEPSEEK_API_KEY", 8, 0,
        lambda: apply(config.use_environment, "已明确选择环境变量；没有改动 Windows 环境。"))

    def clear():
        if messagebox.askyesno("清除 DeepSeek 配置",
                               "清除本工具保存的 API Key 和来源？不会删除环境变量或吊销 API Key。",
                               parent=dlg, default=messagebox.NO):
            apply(config.clear, "已清除并停用所有来源，不会自动改用环境变量。", consume_entry=True)

    btn("清除本工具的 API Key", 8, 1, clear)
    consent = tk.BooleanVar(value=config.consent)
    check = tk.Checkbutton(
        body, variable=consent, bg=bg, fg=fg, selectcolor="#263748",
        activebackground=bg, activeforeground=fg, wraplength=470, justify="left",
        text="我选择 DeepSeek 并点开始时，允许发送裁剪后的游戏画面、目标、我发送的中途指令和允许外发的前置提示，使用独立 API 额度。",
        command=lambda: apply(lambda: config.set_consent(consent.get()), "授权已更新；未发出请求。"),
    )
    check.grid(row=9, column=0, columnspan=2, sticky="w", pady=(8, 4))
    btn("关闭", 11, 1, dlg.destroy)
    refresh()
    dlg.bind("<Escape>", lambda _e: dlg.destroy())
    entry.focus_set()
    return dlg

