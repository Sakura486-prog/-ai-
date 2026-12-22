"""Owner-started Cloudflare Quick Tunnel, exact email PIN required, plus app pairing."""
import asyncio
import contextlib
import hashlib
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

from aiohttp import ClientSession, ClientTimeout, web
sys.path.insert(0,str(Path(__file__).resolve().parent))
from mobile_monitor import Monitor, reply, valid_origin

TOOL=Path(__file__).resolve().parent/"mobile_tools/cloudflared-2026.12.2.exe"
DIGEST="6957105acaf646bd45a85f651057bde93738a7124dc41d6324f8abfe530a7264"
QUICK=r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.trycloudflare\.com"

def exact_email(s):
    s=s.strip()
    pattern=r"[a-zA-Z0-9][a-zA-Z0-9._%+\-]{0,63}@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+"
    if len(s)>254 or not re.fullmatch(pattern,s) or ".." in s:raise ValueError("需填写一个确切邮箱。不能使用通配符、域名名单或多地址。")
    return s

def verify_tool():
    with TOOL.open("rb") as f:
        digest=hashlib.file_digest(f,"sha256").hexdigest()
    if digest!=DIGEST:raise ValueError("cloudflared 文件与已核对的官方版本不一致，已停止。")
    return str(TOOL)

def argv_for(tool,config,port,email):
    return [tool,"tunnel","--config",str(config),"--no-autoupdate","--url",f"http://127.0.0.1:{port}",
            "--allowed-mail",exact_email(email)]

def is_gate(url,status,location,body):
    # Fail closed on errors, edge 200 "OK", an origin response, or an unrelated redirect.
    host=urlsplit(location).hostname or ""
    if status in (301,302,303,307,308) and ((host.endswith(".cloudflareaccess.com") and urlsplit(location).scheme=="https") or
        (not host and location.startswith("/cdn-cgi/access/login")) or
        (location.startswith(url+"/cdn-cgi/access/login"))):return True
    txt=body.lower()
    return status in (200,401,403) and ("cloudflare access" in txt or "trycloudflare" in txt or "cloudflare" in txt) and (
        'type="email"' in txt or "one-time pin" in txt or "one-time password" in txt) and ("email" in txt or "sign in" in txt)

async def confirm_gateway(origin,probe,marker):
    # Never inputs an address or requests a PIN; just check what a logged-out visitor sees.
    async with ClientSession(timeout=ClientTimeout(total=6),trust_env=True) as client:
        for _ in range(5):
            try:
                async with client.get(origin+probe,allow_redirects=False) as r:
                    body=(await r.content.read(16000)).decode("utf-8","replace")
                    if r.headers.get("X-Monitor-Probe")==marker or marker in body:
                        raise ValueError("未登录请求到达了源站，已关闭入口，不会发送游戏画面。")
                    if is_gate(origin,r.status,r.headers.get("Location",""),body):return
            except ValueError:raise
            except (OSError,asyncio.TimeoutError):pass
            await asyncio.sleep(2)
    raise ValueError("未能确认外侧邮箱验证页。为避免意外公开，已关闭临时入口。")

async def run_cloud(email):
    from session_bridge import request
    tool=verify_tool();email=exact_email(email)
    sock=socket.socket();sock.bind(("127.0.0.1",0));sock.listen(32);sock.setblocking(False)
    port=sock.getsockname()[1];state={"unlocked":False};probe="/__privacy_"+secrets.token_hex(12);marker=secrets.token_hex(20)
    monitor=Monitor("https://waiting.invalid",port,request)
    @web.middleware
    async def privacy_gate(req,handler):
        if not state["unlocked"]:
            if req.path==probe:return web.Response(text=marker,headers={"X-Monitor-Probe":marker,"Cache-Control":"no-store"})
            return reply(error="尚未核实远端身份验证。",status=503)
        return await handler(req)
    app=monitor.app();app.middlewares.insert(0,privacy_gate)
    runner=web.AppRunner(app,access_log=None);await runner.setup()
    child=None;drain=None
    try:
        await web.SockSite(runner,sock).start()
        with tempfile.TemporaryDirectory(prefix="phantom-remote-") as td:
            cfg=Path(td)/"empty.yml";cfg.write_text("{}\n",encoding="ascii")
            env={k:v for k,v in os.environ.items() if not k.upper().startswith(("TUNNEL_","CLOUDFLARED_"))}
            child=await asyncio.create_subprocess_exec(*argv_for(tool,cfg,port,email),env=env,cwd=td,
                    stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT)
            async def read_url():
                while True:
                    line=await child.stdout.readline()
                    if not line:raise ValueError("Cloudflare 未返回临时网址，已停止。")
                    match=re.search(QUICK+r"(?![a-z0-9.-])",line.decode("utf-8","replace"))
                    if match:return valid_origin(match.group())
            origin=await asyncio.wait_for(read_url(),45)
            async def consume():
                while await child.stdout.readline():pass
            drain=asyncio.create_task(consume())
            monitor.origin=origin;monitor.authority=origin[8:]
            await confirm_gateway(origin,probe,marker)
            state["unlocked"]=True
            print("手机 5G/Wi-Fi 打开："+origin,flush=True)
            print("邮箱验证后输入本次配对码："+monitor.code,flush=True)
            print("仅在当前窗口运行，Ctrl+C 可随时结束监看。",flush=True)
            try:code=await asyncio.wait_for(child.wait(),12*3600)
            except asyncio.TimeoutError:return
            if code:raise ValueError("Cloudflare 通道已断开；本次监看结束。")
    finally:
        state["unlocked"]=False
        if child and child.returncode is None:
            with contextlib.suppress(ProcessLookupError):child.terminate()
            with contextlib.suppress(asyncio.TimeoutError):await asyncio.wait_for(child.wait(),4)
        if drain:
            drain.cancel()
            with contextlib.suppress(asyncio.CancelledError):await drain
        await runner.cleanup();sock.close()

if __name__=="__main__":
    try:
        if sys.argv[1:]==["--check"]:
            verify_tool();print("项目内的官方 cloudflared 已验证。未启动通道。",flush=True)
        elif not sys.argv[1:]:
            print("手机远程监看：Cloudflare 将中继游戏预览、任务状态及指令。关闭窗口后临时网址失效。")
            email=exact_email(input("仅允许哪个邮箱通过验证码登录？ "))
            if input("确认使用 Cloudflare 临时中继？输入“开启”继续： ").strip()=="开启":
                asyncio.run(run_cloud(email))
        else:raise ValueError("请从手机远程监看入口启动。")
    except KeyboardInterrupt:pass
    except (ValueError,OSError,RuntimeError,asyncio.TimeoutError,subprocess.SubprocessError) as e:
        print(str(e) or "远程连接超时。");sys.exit(2)
