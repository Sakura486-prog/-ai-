"""Original panel's small, local preference editor."""
import tkinter as tk
from gameplay_prompt import MAX_HINT_BYTES


def open_gameplay_prompt(parent,settings):
    existing=getattr(parent,"_gameplay_prompt_dialog",None)
    if existing is not None and existing.winfo_exists():
        existing.lift()
        return existing
    top=tk.Toplevel(parent)
    parent._gameplay_prompt_dialog=top
    top.title("AI 接管 · 游戏前置提示词")
    top.transient(parent)
    top.resizable(False,False)
    bg,fg,soft="#182331","#f0f4fb","#a8b9ce"
    top.configure(bg=bg)
    box=tk.Frame(top,bg=bg,padx=14,pady=14)
    box.pack(fill="both",expand=True)
    body=tk.Text(box,width=57,height=7,font=("Microsoft YaHei UI",10),bg="#263748",
                 fg=fg,insertbackground=fg,wrap="char",relief="flat",padx=7,pady=5)
    badge=tk.Label(box,bg=bg,fg=soft,anchor="w",justify="left")
    badge.pack(fill="x")
    body.pack(fill="both",expand=True,pady=(6,8))
    external=tk.BooleanVar(value=False)
    tk.Checkbutton(box,variable=external,bg=bg,fg=fg,
                   text="使用 DeepSeek 或 Luna 时，也允许把此提示随截图发给所选模型",
                   activebackground=bg,activeforeground=fg,selectcolor="#263748",
                   anchor="w",wraplength=470,justify="left").pack(fill="x")
    tk.Label(box,bg=bg,fg=soft,anchor="w",justify="left",
             text="下次开始生效。F9 中途指令优先。只写玩法，请勿填写账号或凭据。").pack(fill="x",pady=(4,4))
    notice=tk.Label(box,bg=bg,fg="#ffc87b",anchor="w",wraplength=495,justify="left")
    row=tk.Frame(box,bg=bg)
    row.pack(fill="x",pady=(5,0))
    notice.pack(fill="x")

    def show():
        mode,text,cloud=settings.load()
        v={"default":"默认玩法","custom":"自定义","disabled":"已关闭"}[mode]
        badge.configure(text=f"当前：{v} · 最多 {MAX_HINT_BYTES} 字节（约 200 个汉字）")
        body.delete("1.0","end")
        body.insert("1.0",settings.display(mode,text))
        external.set(cloud)

    def save(mode):
        try:
            settings.save(mode,body.get("1.0","end-1c"),external.get())
        except ValueError as exc:
            notice.configure(text=str(exc),fg="#ffc87b")
            return
        except OSError:
            notice.configure(text="保存失败；原设置未被替换。",fg="#ffc87b")
            return
        show()
        notice.configure(text="本机已保存；下次启动接管时应用。",fg="#87e0ac")

    for text,action in (("保存自定义",lambda:save("custom")),
                        ("恢复默认",lambda:save("default")),
                        ("清空并关闭",lambda:save("disabled")),
                        ("返回",top.destroy)):
        tk.Button(row,text=text,command=action).pack(side="left",padx=(0,6))
    show()
    top.bind("<Escape>",lambda _event:top.destroy())
    return top

