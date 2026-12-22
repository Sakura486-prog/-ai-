"""Local-only client. Run with the same Windows account as the game assistant."""
import argparse
import base64
from contextlib import contextmanager
import ctypes
import json
from pathlib import Path
import secrets
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
from session_bridge import endpoint, request, sid_string
import pywintypes
import win32api
import win32event
import win32gui
import win32security as sec
import psutil

PANEL=Path(__file__).resolve().with_name("panel.py")
PROJECT=PANEL.parent.parent
FIELDS=("model","source","mode","goal","multiframe","resources")


def failure(msg):
    return {"ok":False,"error":msg}


@contextmanager
def launch_mutex():
    sid=sid_string()
    sa=pywintypes.SECURITY_ATTRIBUTES()
    sa.SECURITY_DESCRIPTOR=sec.ConvertStringSecurityDescriptorToSecurityDescriptor(
        f"O:{sid}D:P(A;;GA;;;{sid})",sec.SDDL_REVISION_1)
    name="Local\\"+endpoint().rsplit("\\",1)[-1]+"-launch"
    handle=win32event.CreateMutex(sa,False,name)
    acquired=False
    try:
        owner=sec.GetSecurityInfo(handle,sec.SE_KERNEL_OBJECT,sec.OWNER_SECURITY_INFORMATION)
        if sec.ConvertSidToStringSid(owner.GetSecurityDescriptorOwner())!=sid:
            raise PermissionError("启动锁不属于当前 Windows 用户")
        wait=win32event.WaitForSingleObject(handle,10000)
        acquired=wait in (0,0x80) # WAIT_OBJECT_0 or WAIT_ABANDONED
        if not acquired:
            raise TimeoutError("已有启动请求正在处理，请稍后查询 status")
        yield
    finally:
        if acquired:
            win32event.ReleaseMutex(handle)
        handle.Close()


def process_session(pid):
    number=ctypes.c_uint32()
    if not ctypes.windll.kernel32.ProcessIdToSessionId(pid,ctypes.byref(number)):
        return None
    return number.value


def panel_identity():
    """Use only process/window metadata. Unreadable potential panel => no new launch."""
    current=process_session(win32api.GetCurrentProcessId())
    if current is None or current==0:
        return "无法确定普通桌面会话"
    seen=[]
    def visit(hwnd,_):
        if win32gui.GetWindowText(hwnd).startswith("夜行视觉 · OpenSkydive "):
            seen.append(hwnd)
    try:
        win32gui.EnumWindows(visit,None)
    except pywintypes.error:
        return "无法核查当前桌面是否已有助手"
    # A hidden legacy panel may not have a visible window; check command line too.
    if seen:
        return "发现已运行的夜行视觉窗口"
    for proc in psutil.process_iter(["pid","name"],ad_value=None):
        try:
            name=proc.info["name"]
            if name and not name.lower().startswith("python"):
                continue
            session=process_session(proc.pid)
            if session is not None and session!=current:
                continue
            if not name:
                return "存在无法核查身份的同桌面进程；暂不重复启动"
            args=proc.cmdline()
            if not args:
                return "无法核查已有 Python 进程身份"
            # All supported entry points use panel.py. Resolve relative path against cwd.
            for item in args[1:]:
                path=Path(item)
                if path.name.casefold()!="panel.py":
                    continue
                if not path.is_absolute():
                    path=Path(proc.cwd())/path
                if path.resolve()==PANEL:
                    return f"发现同一助手进程 PID {proc.pid}"
        except (psutil.NoSuchProcess,psutil.ZombieProcess):
            continue
        except (psutil.AccessDenied,OSError,ValueError):
            return "存在无法核查身份的 Python 进程；请先在本机确认助手状态"
    return ""


def normal_level():
    from input_permissions import self_level
    return 8192<=self_level()<12288


def launch():
    with launch_mutex():
        try:
            status=request({"op":"status"})
            if status.get("ok"):
                return {"ok":True,"state":"existing","status":status}
            return failure("现有面板没有返回有效状态，请勿重复启动")
        except pywintypes.error as e:
            if e.winerror!=2:raise
        if not normal_level():
            return failure("仅允许从普通权限桌面启动助手；不会请求提升权限")
        existing=panel_identity()
        if existing:
            return failure(existing+"；请用现有窗口，或关闭旧窗口后重试。")
        if not PANEL.is_file():
            return failure("未找到原版助手入口")
        # Fixed checkout and current ordinary Python; no shell, arbitrary args or UAC.
        child=subprocess.Popen([sys.executable,"-I","-B",str(PANEL)],cwd=str(PROJECT),
                               shell=False,close_fds=True,creationflags=subprocess.CREATE_NO_WINDOW)
        until=time.monotonic()+15
        while time.monotonic()<until:
            if child.poll() is not None:
                return failure("助手进程已退出，请本地打开原启动器检查")
            try:
                result=request({"op":"status"})
                if result.get("ok"):
                    return {"ok":True,"state":"launched","pid":child.pid,"status":result}
                return failure("助手已启动但接口暂未就绪，请查询 status")
            except pywintypes.error as e:
                if e.winerror not in (2,231):raise
            time.sleep(.25)
        return {"ok":False,"state":"starting","pid":child.pid,"error":"助手启动中，请查询 status；不会再次启动"}


def config_args(p,required=False):
    for field in FIELDS:
        kwargs={"required":required}
        if field in ("multiframe","resources"):
            kwargs["choices"]=("on","off")
        p.add_argument("--"+field,**kwargs)
    p.add_argument("--revision",required=required,help="当前配置返回的完整版本标识")


def parser():
    p=argparse.ArgumentParser(description="夜行视觉本地协作接口（游戏任务专用）")
    ops=p.add_subparsers(dest="op",required=True)
    for name in ("launch","launch-game","capabilities","models","config","status"):
        ops.add_parser(name)
    ops.add_parser("prompt-get",help="查询前置提示词和版本")
    prompt=ops.add_parser("prompt-set",help="修改全局前置提示词（仅空闲）")
    prompt.add_argument("--revision",required=True)
    prompt.add_argument("--mode",required=True,choices=("default","custom","disabled"))
    prompt.add_argument("--text")
    notes=ops.add_parser("notes-get",help="查询指定模型的操作记忆")
    notes.add_argument("--model",required=True)
    edit=ops.add_parser("notes-edit",help="增改删指定模型单项记忆（仅空闲）")
    edit.add_argument("--model",required=True)
    edit.add_argument("--revision",required=True)
    edit.add_argument("--action",required=True,choices=("append","replace","remove"))
    edit.add_argument("--note-id")
    edit.add_argument("--text")
    cfg=ops.add_parser("configure",help="修改待启动任务设置，不执行操作")
    config_args(cfg)
    start=ops.add_parser("start",help="明确提供完整配置，并逐项授权本轮任务")
    config_args(start,required=True)
    start.add_argument("--id",required=True,help="唯一请求编号；重试复用同一编号")
    start.add_argument("--grant",action="append",default=[],dest="grants",
                       help="逐项授权；可重复使用。见 config 返回的 required_grants")
    send=ops.add_parser("send")
    send.add_argument("--run",required=True)
    send.add_argument("--id",help="重试请复用同一编号")
    send.add_argument("text")
    stop=ops.add_parser("stop")
    stop.add_argument("--run",required=True)
    preview=ops.add_parser("preview")
    preview.add_argument("--run",required=True)
    preview.add_argument("--out",required=True,help="新的 .jpg 路径；不会覆盖已有文件")
    return p


def payload(args):
    args=dict(args)
    if args["op"]=="models":args["op"]="capabilities"
    if args["op"]=="send":args["id"]=args.get("id") or secrets.token_hex(10)
    if args["op"] in ("configure","start"):
        config={}
        for field in FIELDS:
            val=args.pop(field)
            if val is not None:
                config[field]=(val=="on") if field in ("multiframe","resources") else val
        args["config"]=config
        if args.get("revision") is None:args.pop("revision",None)
        if args["op"]=="configure" and not config:
            raise ValueError("至少提供一个待修改设置")
    if args["op"]=="prompt-set":
        if args["mode"]=="custom" and args.get("text") is None:
            raise ValueError("自定义提示词需要 --text")
        if args.get("text") is None:args.pop("text",None)
    if args["op"]=="notes-edit":
        if args["action"]!="append" and not args.get("note_id"):
            raise ValueError("替换或删除记忆时须提供 --note-id")
        if args["action"]!="remove" and args.get("text") is None:
            raise ValueError("新增或替换记忆时须提供 --text")
        for key in ("text","note_id"):
            if args.get(key) is None:args.pop(key,None)
    return args


def main(argv=None):
    args=vars(parser().parse_args(argv))
    out=args.pop("out",None)
    try:
        args=payload(args)
        if args["op"]=="launch-game":
            import contextlib, io
            from normal_game import normal_game
            with launch_mutex(), io.StringIO() as output, contextlib.redirect_stdout(output):
                rc=normal_game(); msg=output.getvalue().strip()
                value={"ok":rc==0,"message" if rc==0 else "error":msg}
        else:
            value=launch() if args["op"]=="launch" else request(args)
        if value.get("ok") and out is not None:
            path=Path(out).resolve()
            if path.suffix.lower() not in (".jpg",".jpeg"): raise ValueError("请选择 .jpg 文件名")
            pixels=base64.b64decode(value.pop("image"),validate=True)
            with path.open("xb") as f:f.write(pixels)
            value["file"]=str(path)
        print(json.dumps(value,ensure_ascii=False))
        return 0 if value.get("ok") else 2
    except (OSError,ValueError,pywintypes.error) as e:
        code=getattr(e,"winerror",None)
        msg={2:"未发现新版面板；可用 launch 启动原助手或手动重开",5:"当前 Windows 权限无法访问该会话；没有自动提权",
             109:"会话已断开",231:"面板接口忙"}.get(code,str(e))
        err={"ok":False,"error":msg}
        if args["op"] in ("send","start"):err["request_id"]=args.get("id")
        print(json.dumps(err,ensure_ascii=False))
        return 2


if __name__=="__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
