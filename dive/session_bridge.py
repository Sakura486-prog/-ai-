"""Game-task-only local IPC. No network listener, shell, raw inputs or saved frames."""
from __future__ import annotations
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import queue
import secrets
import threading
import time

import pywintypes
import win32api
import win32con
import win32file as wf
import win32pipe as wp
import win32security as sec

from steering import safe_reply

MAX_INPUT = 4096
MAX_OUTPUT = 384 * 1024
# FILE_FLAG_FIRST_PIPE_INSTANCE, PIPE_REJECT_REMOTE_CLIENTS, SECURITY_SQOS_PRESENT.
FIRST, LOCAL, SQOS_IDENTIFICATION = 0x00080000, 0x8, 0x00110000


def sid_string():
    token = sec.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        return sec.ConvertSidToStringSid(sec.GetTokenInformation(token, sec.TokenUser)[0])
    finally:
        token.Close()


def endpoint(suffix=""):
    tag = hashlib.sha256((sid_string()+"|"+str(Path(__file__).resolve().parent).casefold()
                          +"|"+suffix).encode()).hexdigest()[:24]
    return "\\\\.\\pipe\\PhantomPilotGame-"+tag


def message(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def reject(msg):
    return {"ok": False, "error": msg}


class Ticket:
    def __init__(self, request):
        self.request = request
        self.result = None
        self.done = threading.Event()
        self.deadline = time.monotonic()+3.0


class LocalPipe:
    def __init__(self, suffix=""):
        self.name = endpoint(suffix)
        self.events = queue.Queue(maxsize=2)
        self.stopping = threading.Event()
        sid = sid_string()
        # Explicit owner and protected user-only DACL. Keep default OS integrity boundary.
        sd = sec.ConvertStringSecurityDescriptorToSecurityDescriptor(
            f"O:{sid}D:P(A;;GA;;;{sid})", sec.SDDL_REVISION_1)
        sa = pywintypes.SECURITY_ATTRIBUTES()
        sa.SECURITY_DESCRIPTOR = sd
        self.h = wp.CreateNamedPipe(self.name, wp.PIPE_ACCESS_DUPLEX | FIRST,
                 wp.PIPE_TYPE_MESSAGE | wp.PIPE_READMODE_MESSAGE | wp.PIPE_NOWAIT | LOCAL,
                 1, MAX_OUTPUT, MAX_INPUT, 1000, sa)
        self.thread = threading.Thread(target=self._serve, name="game-session-ipc", daemon=True)
        self.thread.start()

    def _read(self, limit, timeout):
        until = time.monotonic()+timeout
        while not self.stopping.is_set() and time.monotonic() < until:
            try:
                _, n, _ = wp.PeekNamedPipe(self.h, 0)
                if n:
                    if n > limit:
                        raise ValueError("请求过大")
                    rc, raw = wf.ReadFile(self.h, limit)
                    if rc or not raw:
                        raise ValueError("无效请求")
                    return raw
            except pywintypes.error as e:
                if e.winerror != 232:
                    raise
            self.stopping.wait(.017)
        raise TimeoutError

    def _serve(self):
        h = self.h
        try:
            while not self.stopping.is_set():
                try:
                    wp.ConnectNamedPipe(h, None)
                except pywintypes.error as e:
                    if e.winerror == 536:
                        self.stopping.wait(.035)
                        continue
                    if e.winerror != 535:
                        try: wp.DisconnectNamedPipe(h)
                        except pywintypes.error: pass
                        self.stopping.wait(.05)
                        continue
                try:
                    req = json.loads(self._read(MAX_INPUT, 1.5).decode("utf-8"))
                    if not isinstance(req,dict) or req.get("v")!=1:
                        result=reject("协议不匹配")
                    else:
                        ticket=Ticket(req)
                        self.events.put_nowait(ticket)
                        ticket.done.wait(3.2)
                        result=ticket.result or reject("面板暂忙，请重试同一编号")
                    raw=message(result)
                    if len(raw)>MAX_OUTPUT:
                        raw=message(reject("回复超出大小限制"))
                    rc, count=wf.WriteFile(h,raw)
                    if rc or count!=len(raw):
                        raise OSError("pipe write")
                    self._read(4, 1.2)  # read receipt before disconnecting; no unbounded FlushFileBuffers
                except (ValueError, OSError, TimeoutError, queue.Full, pywintypes.error):
                    pass
                finally:
                    try: wp.DisconnectNamedPipe(h)
                    except pywintypes.error: pass
        finally:
            h.Close()

    def close(self):
        self.stopping.set()

    def tick(self, dispatch):
        try: ticket=self.events.get_nowait()
        except queue.Empty: return
        try:
            if time.monotonic()>=ticket.deadline or self.stopping.is_set():
                ticket.result=reject("请求过期")
            else:
                ticket.result=dispatch(ticket.request)
        except Exception:
            ticket.result=reject("面板尚未就绪")
        finally:
            ticket.done.set()


def request(req,suffix=""):
    name=endpoint(suffix)
    until=time.monotonic()+5
    raw=message(dict(req,v=1))
    if len(raw)>MAX_INPUT:
        raise ValueError("请求过长")
    while True:
        try:
            h=wf.CreateFile(name, win32con.GENERIC_READ|win32con.GENERIC_WRITE|win32con.READ_CONTROL,
                     0, None, win32con.OPEN_EXISTING, SQOS_IDENTIFICATION, None)
            break
        except pywintypes.error as e:
            if e.winerror not in (231,) or time.monotonic()>=until: raise
            time.sleep(.04)
    try:
        sd=sec.GetSecurityInfo(h, sec.SE_KERNEL_OBJECT, sec.OWNER_SECURITY_INFORMATION)
        if sec.ConvertSidToStringSid(sd.GetSecurityDescriptorOwner())!=sid_string():
            raise PermissionError("非当前 Windows 用户的会话")
        wp.SetNamedPipeHandleState(h,wp.PIPE_READMODE_MESSAGE|wp.PIPE_NOWAIT,None,None)
        rc,n=wf.WriteFile(h,raw)
        if rc or n!=len(raw):raise OSError("发送失败")
        while time.monotonic()<until:
            _,n,_=wp.PeekNamedPipe(h,0)
            if n:
                if n>MAX_OUTPUT: raise ValueError("无效回复")
                rc,raw=wf.ReadFile(h,MAX_OUTPUT)
                if rc:raise OSError("读取失败")
                wf.WriteFile(h,b"+")
                value=json.loads(raw)
                if not isinstance(value,dict):raise ValueError("无效回复")
                return value
            time.sleep(.02)
        raise TimeoutError("面板未在时限内回复")
    finally:
        h.Close()


class PanelBridge:
    def __init__(self, panel, suffix=""):
        self.panel=panel
        from session_control import LocalControl
        self.control=LocalControl(self)
        self.run_id=None
        self.meta={}
        self.dedup={}
        self.pipe=None
        try:
            self.pipe=LocalPipe(suffix)
        except (OSError,pywintypes.error):
            panel.log("本地会话接口不可用（可能已有同副本面板）；本机操作不受影响。")
        panel.app.bind("<Destroy>",self._on_destroy,add="+")
    def _on_destroy(self,event):
        if event.widget is self.panel.app and self.pipe:
            self.pipe.close()
    def start_run(self,opt,target):
        self.run_id=secrets.token_hex(10)
        self.dedup.clear()
        self.meta={"model":opt.model,"mode":opt.mode,"goal":safe_reply(opt.goal),"source":target}
    def tick(self):
        if self.pipe:
            self.pipe.tick(self.handle)
    def handle(self,req):
        cmd=req.get("op")
        p=self.panel
        if cmd in ("capabilities","models","config","configure","start"):
            return self.control.dispatch(req)
        if cmd in ("prompt-get","prompt-set","notes-get","notes-edit"):
            from session_notes import dispatch
            return dispatch(p,req)
        phase,epoch=p.steering.state() if p.steering else ("idle",0)
        active=bool(p.running and p.steering and not p.stop.is_set() and not p.closing and phase!="closed")
        if cmd=="status":
            return {"ok":True,**self.meta,"run":self.run_id,"active":active,"phase":phase,
                    "epoch":epoch,"status":str(p.status.cget("text"))[:100],
                    "page":str(p.pagetitle.cget("text"))[:100],
                    "last_step":str(p.outcome.cget("text"))[:100],
                    "dialogue":[[role,safe_reply(s)] for role,s in p.steering_log[-12:]]}
        if req.get("run")!=self.run_id or not self.run_id:
            return reject("会话已更换，请重新查询 status")
        if cmd=="stop":
            # Same cooperative cancellation as the visible Stop button. Pinned to this run.
            if not active: return reject("当前任务已结束或正在停止")
            p.cancel()
            return {"ok": True, "run": self.run_id, "state": "stopping"}
        if cmd=="send":
            rid=req.get("id")
            txt=req.get("text")
            if not isinstance(rid,str) or not(8<=len(rid)<=64) or not rid.isascii() or not rid.replace("-","").isalnum():
                return reject("缺少有效指令编号")
            if not isinstance(txt,str) or not txt.strip() or len(txt)>260:
                return reject("指令须为 1 至 260 字")
            if rid in self.dedup:
                old,out=self.dedup[rid]
                return out if old==txt else reject("指令编号冲突")
            if not active: return reject("当前没有可指挥的 AI 接管任务")
            if p.steering_dialog is not None:return reject("本机正在编辑 F9 指令")
            try: generation=p.steering.inject(txt)
            except ValueError as e:return reject(str(e))
            if generation is None:return reject("当前接管已结束")
            p._conversation_add("远程",txt)
            p.app.title(p.base_title)
            out={"ok":True,"run":self.run_id,"id":rid,"accepted_epoch":generation,
                 "state":"queued","note":"已送入当前任务，尚待模型处理"}
            if len(self.dedup)>=128: self.dedup.pop(next(iter(self.dedup)))
            self.dedup[rid]=(txt,out)
            return out
        if cmd=="preview":
            if not active or p.live_preview is None:return reject("本轮暂无可分享的游戏窗口预览")
            mode,page,pic=p.live_preview.snapshot()
            if mode!="live" or pic is None:return reject("当前游戏画面不可用："+mode)
            pic.thumbnail((800,450))
            buf=io.BytesIO();pic.convert("RGB").save(buf,"JPEG",quality=68)
            return {"ok":True,"run":self.run_id,"page":page,"format":"jpeg",
                    "size":list(pic.size),"image":base64.b64encode(buf.getvalue()).decode("ascii")}
        return reject("不支持的游戏会话操作")

