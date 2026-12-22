"""Edit the selected model's operation knowledge inside the original panel."""
import tkinter as tk
from tkinter import messagebox
from model_knowledge import limits


def open_knowledge(parent, store, model, label, external):
    previous = getattr(parent,"_knowledge_dialog",None)
    if previous is not None and previous.winfo_exists():
        previous.lift()
        return previous
    try:
        profile = store.load(model)
    except OSError:
        messagebox.showerror("操作知识","无法读取，原文件已保留。",parent=parent)
        return None
    top = tk.Toplevel(parent)
    parent._knowledge_dialog = top
    top.title("操作知识 · "+label)
    top.transient(parent)
    top.resizable(False,False)
    top.grab_set()
    bg, ink, dim = "#182331","#f1f6fc","#a8b9ce"
    box=tk.Frame(top,bg=bg,padx=15,pady=13)
    box.pack(fill="both",expand=True)
    n,line,total=limits(model)
    tk.Label(box,text=f"每行一条，最多 {n} 条 / 约 {total//3} 个汉字。新知识追加，旧错误原位修正。",
             bg=bg,fg=ink,anchor="w").pack(fill="x")
    body=tk.Text(box,width=57,height=8,font=("Microsoft YaHei UI",11),wrap="char",
                 relief="flat",bg="#263748",fg=ink,insertbackground=ink,padx=8,pady=6)
    body.pack(fill="x",pady=(7,6))
    learn=tk.BooleanVar(value=profile.learn)
    include=tk.BooleanVar(value=profile.include)
    for var,text in (
        (learn,"任务正常完成后，允许此模型总结操作知识"),
        (include,"下次使用此模型时，将这些笔记放进上下文"),
    ):
        tk.Checkbutton(box,variable=var,text=text,bg=bg,fg=ink,
                       selectcolor="#263748",activebackground=bg,activeforeground=ink,
                       anchor="w").pack(fill="x")
    notice = (
        "总结额外用一次所选模型额度，只发送有限的游戏界面/操作结果和现有笔记，不发送截图、目标或对话。"
        if external else
        "总结只在本机执行，不发送图像和对话。"
    )
    tk.Label(box,text=notice+" 只写玩法，请勿填个人信息。",wraplength=465,
             bg=bg,fg=dim,anchor="w",justify="left").pack(fill="x",pady=(5,4))
    status=tk.Label(box,text="",wraplength=465,bg=bg,fg="#ffc87b",anchor="w",justify="left")
    status.pack(fill="x")
    row=tk.Frame(box,bg=bg)
    row.pack(fill="x",pady=(5,0))

    def redraw():
        body.delete("1.0","end")
        body.insert("1.0","\n".join(n.text for n in profile.notes))
        learn.set(profile.learn)
        include.set(profile.include)

    def save(clear=False):
        nonlocal profile
        if clear and profile.notes and not messagebox.askyesno(
            "清空操作知识","清空此模型的全部笔记？总结和使用开关保持原样。",parent=top
        ):
            return
        try:
            next_profile = store.edit(profile,"" if clear else body.get("1.0","end-1c"),
                                      learn.get(),include.get())
            if next_profile is None:
                status.configure(text="另一个窗口刚更新了笔记。此处没有覆盖；复制未保存内容后重新打开。")
                return
            profile = next_profile
        except ValueError as exc:
            status.configure(text=str(exc))
            return
        except OSError:
            status.configure(text="此时无法保存；原文件已保留。")
            return
        redraw()
        status.configure(text="已保存；下次开始生效。")
    for text,cmd in (("保存",save),("清空笔记",lambda:save(True)),("返回",top.destroy)):
        tk.Button(row,text=text,command=cmd).pack(side="left",padx=(0,7))
    redraw()
    body.focus_set()
    top.bind("<Escape>",lambda _event:top.destroy())
    return top
