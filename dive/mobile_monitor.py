"""Private, explicitly launched HTTPS monitor for the local PhantomPilot session.
The web layer can never read the desktop: its only data source is the scoped game pipe.
"""
import asyncio
import base64
import contextlib
import socket
import ipaddress
import json
import os
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from aiohttp import web
STATIC = Path(__file__).resolve().parent / "mobile_static"
ASSETS = {"": "index.html", "index.html": "index.html", "monitor.css": "monitor.css",
          "monitor.js": "monitor.js", "manifest.webmanifest":"manifest.webmanifest", "icon.svg":"icon.svg"}
def reply(ok=False, error="", status=200, **kw):
    data={"ok":ok,**kw}
    if error: data["error"]=error
    return web.json_response(data,status=status)

def valid_origin(raw):
    from urllib.parse import urlsplit
    p=urlsplit(raw)
    if p.scheme!="https" or p.username or p.password or p.path not in ("","/") or p.query or p.fragment or p.port not in (None,443):
        raise ValueError("需要访问受控的 HTTPS 站点根地址。")
    host=p.hostname or ""
    if not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",host) or host=="localhost.localdomain":
        raise ValueError("需要私有通道的完整主机名。")
    return "https://"+host


class Monitor:
    def __init__(self, origin, port, bridge):
        self.origin=valid_origin(origin);self.authority=self.origin[8:];self.internal=f"127.0.0.1:{port}"
        self.bridge=bridge; self.code=f"{secrets.randbelow(10**10):010d}";self.bad=[];self.sessions={}
        self.pipe=asyncio.Lock(); self.preview=asyncio.Lock();self.last_frame=0.;self.last_send=0.;self.life=time.monotonic()+12*3600
    def session(self, req):
        key=req.cookies.get("pp_monitor","");s=self.sessions.get(key)
        if not s or s["ip"]!=req.remote or time.monotonic()>s["end"]:return None
        return s
    async def call(self, payload):
        # One outstanding pipe call; discard busy polls instead of accumulating stale frames.
        try:
            await asyncio.wait_for(self.pipe.acquire(),timeout=.10 if payload["op"]=="preview" else 2.0)
        except asyncio.TimeoutError:
            return {"ok":False,"error":"本地助手忙，请稍后再试。","busy":True}
        try:
            return await asyncio.to_thread(self.bridge,payload)
        except Exception:
            return {"ok":False,"error":"当前连不到助手。请打开原助手；已打开的旧版本需要在任务结束后重新启动。"}
        finally:
            self.pipe.release()
    @web.middleware
    async def guard(self, req, handler):
        try:
            addr=ipaddress.ip_address(req.remote)
        except (ValueError,TypeError):
            return reply(error="局域网地址无效。",status=403)
        if (not addr.is_loopback or req.host not in {self.authority,self.internal}
                or req.headers.get("Sec-Fetch-Site","")=="cross-site"
                or req.headers.get("Origin",self.origin)!=self.origin
                or (req.method=="POST" and req.headers.get("Origin")!=self.origin)):
            return reply(error="来源不匹配。",status=403)
        if time.monotonic()>self.life: return reply(error="本次监看已到期，请在电脑上重启监看页。",status=403)
        try:resp=await handler(req)
        except web.HTTPException as e:resp=e
        resp.headers.update({"Cache-Control":"no-store","X-Content-Type-Options":"nosniff","Referrer-Policy":"no-referrer",
          "X-Frame-Options":"DENY","Permissions-Policy":"camera=(), microphone=(), geolocation=()",
          "Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; connect-src 'self'; manifest-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"})
        return resp
    async def static(self,req):
        name=req.match_info.get("name","")
        if name not in ASSETS or not (STATIC/ASSETS[name]).is_file(): raise web.HTTPNotFound()
        if req.method!="GET":raise web.HTTPMethodNotAllowed(req.method,["GET"])
        return web.FileResponse(STATIC/ASSETS[name])
    async def api(self,req):
        op=req.match_info["op"];now=time.monotonic()
        if op not in {"pair","session","frame","status","send","stop"}:return reply(error="未知请求。",status=404)
        if (op in {"pair","send","stop"})!=(req.method=="POST") or req.method not in {"GET","POST"}:
            return reply(error="方法不符。",status=405)
        body={}
        if req.method=="POST":
            if req.content_type!="application/json":return reply(error="格式不符。",status=415)
            try:body=await req.json()
            except (ValueError,UnicodeDecodeError):return reply(error="格式不符。",status=400)
            if not isinstance(body,dict):return reply(error="格式不符。",status=400)
        if op=="pair":
            self.bad=[t for t in self.bad if now-t<60]
            if len(self.bad)>=6:return reply(error="尝试过多，请一分钟后再试。",status=429)
            if not secrets.compare_digest(str(body.get("code","")).strip().encode(),self.code.encode()):
                self.bad.append(now);return reply(error="配对码不正确。",status=401)
            if len(self.sessions)>=4:self.sessions.pop(next(iter(self.sessions)))
            token=secrets.token_urlsafe(32);csrf=secrets.token_urlsafe(28)
            self.sessions[token]={"ip":req.remote,"csrf":csrf,"end":self.life}
            resp=reply(True,csrf=csrf);resp.set_cookie("pp_monitor",token,secure=True,httponly=True,samesite="Strict",path="/");return resp
        session=self.session(req)
        if not session:return reply(error="请先在手机上配对。",status=401)
        if op=="session":return reply(True,csrf=session["csrf"])
        if req.method=="POST" and not secrets.compare_digest(req.headers.get("X-CSRF-Token","").encode(),session["csrf"].encode()):
            return reply(error="请刷新后再操作。",status=403)
        if op=="status":
            data=await self.call({"op":"status"})
            return web.json_response(data,status=200 if data.get("ok") else 503)
        run=req.query.get("run","") if op=="frame" else body.get("run","")
        if not isinstance(run,str) or not re.fullmatch(r"[a-zA-Z0-9-]{1,96}",run):return reply(error="任务编号无效。",status=400)
        if op=="frame":
            if self.preview.locked() or now-self.last_frame<.26:return reply(error="稍后刷新。",status=429)
            async with self.preview:
                self.last_frame=now;res=await self.call({"op":"preview","run":run})
                if not res.get("ok"):return reply(error=res.get("error","当前无可显示的游戏画面。"),status=503 if res.get("busy") else 409)
                try:
                    raw=base64.b64decode(res["image"],validate=True)
                    if not raw.startswith(b"\xff\xd8") or len(raw)>600_000:raise ValueError()
                except (ValueError,KeyError,TypeError):return reply(error="预览暂不可用。",status=503)
                return web.Response(body=raw,content_type="image/jpeg")
        payload={"op":op,"run":run}
        if op=="send":
            if now-self.last_send<.5:return reply(error="操作太快。",status=429)
            text=body.get("text");mid=body.get("id")
            if not isinstance(text,str) or not text.strip() or len(text)>260 or not isinstance(mid,str) or not re.fullmatch(r"[A-Za-z0-9-]{8,64}",mid):
                return reply(error="请输入 1–260 字游戏指令。",status=400)
            payload.update(text=text,id=mid);self.last_send=now
        res=await self.call(payload)
        return web.json_response(res,status=200 if res.get("ok") else (503 if res.get("busy") else 409))
    def app(self):
        app=web.Application(middlewares=[self.guard],client_max_size=4096)
        app.router.add_route("*","/api/{op}",self.api);app.router.add_get("/",self.static);app.router.add_get("/{name}",self.static)
        return app

def tailscale_cli():
    # Do not start ANY private tunnel without an explicit owner launch.
    f=Path(os.environ["ProgramFiles"])/"Tailscale/tailscale.exe"
    if not f.is_file():raise ValueError("未安装电脑端 Tailscale。请先通过官方客户端配置私有网络。")
    return str(f)

def ts_state(cli):
    def query(args):
        p=subprocess.run([cli,*args],capture_output=True,timeout=10)
        if p.returncode:raise ValueError("无法查询 Tailscale 状态；请先在 Windows 开启并登录 Tailscale。")
        return json.loads(p.stdout)
    j=query(["status","--json"]);dns=j.get("Self",{}).get("DNSName","").rstrip(".")
    if j.get("BackendState")!="Running" or not j.get("TailscaleIPs") or not dns.endswith(".ts.net"):
        raise ValueError("Windows 尚未连上 Tailscale。请登录电脑端，再让 iPhone 连入同一私有网络。")
    if query(["serve","status","--json"]):
        raise ValueError("当前设备已有 Tailscale Serve 服务，为避免覆盖，不自动启动。")
    return valid_origin("https://"+dns)

async def serve():
    from session_bridge import request
    cli=tailscale_cli();origin=ts_state(cli)
    # Reserve a fresh port on loopback only; no network port/firewall changes.
    sock=socket.socket(); sock.bind(("127.0.0.1",0));sock.listen(32);sock.setblocking(False)
    port=sock.getsockname()[1];monitor=Monitor(origin,port,request)
    runner=web.AppRunner(monitor.app(),access_log=None);await runner.setup()
    child=None
    try:
        await web.SockSite(runner,sock).start()
        print("即将仅在本账户的 Tailscale 私有网络提供手机监看。关闭本窗口即停止。")
        print("手机网址："+origin+"\n本次配对码："+monitor.code+"\n请不要把配对码转发给其他人。",flush=True)
        # Foreground default: no --bg, no Funnel and no router or firewall changes.
        child=await asyncio.create_subprocess_exec(cli,"serve","--https=443",f"http://127.0.0.1:{port}")
        try: code=await asyncio.wait_for(child.wait(),timeout=12*3600)
        except asyncio.TimeoutError: return
        if code:raise ValueError("Tailscale 私有通道未就绪；请看电脑端提示。未开放公网入口。")
    finally:
        if child and child.returncode is None:
            with contextlib.suppress(ProcessLookupError):child.terminate()
            with contextlib.suppress(asyncio.TimeoutError):await asyncio.wait_for(child.wait(),3)
        await runner.cleanup();sock.close()

if __name__=="__main__":
    try:
        if sys.argv[1:]==["--check"]:
            print("私有地址已就绪："+ts_state(tailscale_cli())+"（只检查，未开启服务）")
        elif not sys.argv[1:]:asyncio.run(serve())
        else:raise ValueError("未知参数。")
    except KeyboardInterrupt:pass
    except (ValueError,OSError,RuntimeError,subprocess.SubprocessError) as exc:print(exc);sys.exit(2)
