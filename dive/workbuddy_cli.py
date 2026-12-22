"""Official WorkBuddy Code CLI transport. No desktop relay, tokens, or listening port."""
import argparse
import asyncio
import base64
import binascii
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from drive_protocol import VisionReplyError, unfence

WORKBUDDY = "workbuddy-code-deepseek"
MODEL = "deepseek-v4.1-flash"
MIN_VERSION = (2, 189, 0)
MAX_STDOUT = 1024 * 1024
_LOGIN_HINT = "双击「登录 WorkBuddy 官方 CLI.cmd」，登录有 CLI 权限的同一个 WorkBuddy 账号。"
_ERRORS = {
    "missing": "找不到 PhantomPilot 专用的官方 WorkBuddy Code CLI 或 Node.js。",
    "version": "WorkBuddy Code CLI 版本不支持此接入，请更新官方 CLI。",
    "auth": "WorkBuddy Code CLI 尚未登录或账号没有 CLI 权限。" + _LOGIN_HINT,
    "usage": "WorkBuddy 积分或调用频率受限，请在 WorkBuddy 套餐与用量查看。",
    "model": "当前 WorkBuddy CLI 未返回指定的 DeepSeek V4.1 Flash；没有自动换用其他模型。",
    "image": "WorkBuddy 只接收裁剪的 PNG/JPEG 游戏画面；当前模型可能不支持图片。",
    "tools": "WorkBuddy CLI 未按要求禁用工具；未采用该结果。",
    "timeout": "WorkBuddy CLI 请求超时。",
    "transport": "WorkBuddy CLI 暂时无法连接。请检查网络，助手不会切换模型。",
    "protocol": "WorkBuddy CLI 返回了不可识别的结果，助手不会使用它操作。",
}
_ENV_KEEP = frozenset(
    "SYSTEMROOT WINDIR SYSTEMDRIVE COMSPEC USERPROFILE USERNAME USERDOMAIN HOMEDRIVE HOMEPATH "
    "LOCALAPPDATA APPDATA PROGRAMDATA PROGRAMFILES PROGRAMFILES(X86) PATH PATHEXT TEMP TMP "
    "HTTP_PROXY HTTPS_PROXY ALL_PROXY NO_PROXY".split()
)
_MODEL_ID = re.compile(r"(?:workbuddy/)?deepseek-v4\.1-flash(?:[-_]1214)?", re.I)
_IMAGE = re.compile(r"data:(image/(?:jpeg|png));base64,([A-Za-z0-9+/]+={0,2})")


class WorkBuddyError(RuntimeError):
    def __init__(self, code):
        self.code = code if code in _ERRORS else "protocol"
        super().__init__(_ERRORS[self.code])


def directories():
    appdata = os.environ.get("LOCALAPPDATA")
    if not appdata:
        raise WorkBuddyError("missing")
    root = Path(appdata) / "PhantomPilot" / "workbuddy-cli"
    return root, root / "profile"


def command():
    root, _ = directories()
    node = shutil.which("node.exe") or shutil.which("node")
    if not node:
        node = next((str(p) for p in (
            Path(r"E:\node.exe"), Path(r"C:\Program Files\nodejs\node.exe")
        ) if p.is_file()), None)
    entry = root / "node_modules" / "@tencent-ai" / "codebuddy-code" / "bin" / "codebuddy"
    if not node or not entry.is_file():
        raise WorkBuddyError("missing")
    return [node, str(entry)]


def child_env(profile):
    # Do not inherit API-key/base-url/model overrides from other integrations.
    env = {k: v for k, v in os.environ.items() if k.upper() in _ENV_KEEP}
    env.update(
        CODEBUDDY_CONFIG_DIR=str(profile),
        DISABLE_AUTOUPDATER="1",
        CODEBUDDY_DISABLE_AUTO_MEMORY="1",
        CODEBUDDY_DISABLE_PARENT_MEMORY="1",
        CODEBUDDY_CODE_DISABLE_BACKGROUND_TASKS="1",
    )
    return env


def failure(text):
    if re.search(r"(?i)(\b401\b|\b403\b|not (?:logged|signed) in|/login|sign in|订阅权限|未登录|登录失效|CLI (?:权限|访问))",text):
        return WorkBuddyError("auth")
    if re.search(r"(?i)(\b402\b|\b429\b|quota|rate.limit|积分不足|余额不足)",text):
        return WorkBuddyError("usage")
    if re.search(r"(?i)(image.{0,30}(?:unsupported|not supported)|不支持(?:输入)?图片)",text):
        return WorkBuddyError("image")
    if re.search(r"(?i)(unknown model|invalid model|model.{0,30}(?:not found|unavailable)|模型(?:不可用|未找到))",text):
        return WorkBuddyError("model")
    if re.search(r"(?i)(econn(?:reset|refused)|enotfound|timeout|network|socket hang up|网络)",text):
        return WorkBuddyError("transport")
    return WorkBuddyError("protocol")


def image_part(value):
    match = _IMAGE.fullmatch(value) if isinstance(value,str) and len(value) <= 4_000_000 else None
    if not match:
        raise WorkBuddyError("image")
    kind,data = match.groups()
    try:
        raw = base64.b64decode(data,validate=True)
    except (ValueError,binascii.Error):
        raise WorkBuddyError("image") from None
    magic = b"\xff\xd8\xff" if kind == "image/jpeg" else b"\x89PNG\r\n\x1a\n"
    if not raw.startswith(magic):
        raise WorkBuddyError("image")
    return {"type":"image","source":{"type":"base64","media_type":kind,"data":data}}


def decode(stdout,stderr,returncode):
    if len(stdout) > MAX_STDOUT:
        raise WorkBuddyError("protocol")
    events=[]
    for line in stdout.decode("utf-8-sig","replace").splitlines():
        try:
            event=json.loads(line)
        except ValueError:
            continue
        if isinstance(event,dict):
            events.append(event)
    results=[e for e in events if e.get("type")=="result"]
    err=stderr.decode("utf-8","replace")[-4000:]
    if returncode or not results:
        raise failure(err+"\n"+stdout.decode("utf-8","replace")[-4000:])
    result=results[-1]
    if result.get("is_error") or result.get("subtype") not in (None,"success"):
        raise failure(err+"\n"+json.dumps(result,ensure_ascii=False)[:4000])
    init=[e for e in events if e.get("type")=="system" and e.get("subtype")=="init"]
    if not init:
        raise WorkBuddyError("protocol")
    if any(e.get("tools") or e.get("mcp_servers") for e in init):
        raise WorkBuddyError("tools")
    ids=[e.get("model") for e in init]
    usage_ids=result.get("modelUsage")
    if isinstance(usage_ids,dict):
        ids.extend(usage_ids)
    seen=[]
    text=[]
    for e in events:
        m=e.get("message")
        if e.get("type")!="assistant" or not isinstance(m,dict):
            continue
        if m.get("model"):
            seen.append(m["model"])
        parts=m.get("content",[])
        if isinstance(parts,list):
            for p in parts:
                if not isinstance(p,dict):
                    continue
                if p.get("type")=="tool_use":
                    raise WorkBuddyError("tools")
                if p.get("type")=="text" and isinstance(p.get("text"),str):
                    text.append(p["text"])
    # Do not use a fallback model's coordinates. The init and actual server
    # model identifiers may differ by the official Flash release suffix.
    ids.extend(seen)
    ids=[s for s in ids if isinstance(s,str) and s not in ("","<synthetic>")]
    if not ids or any(not _MODEL_ID.fullmatch(s) for s in ids):
        raise WorkBuddyError("model")
    data=result.get("structured_output")
    if not isinstance(data,dict):
        raw=result.get("result") or "".join(text)
        try:
            data=json.loads(unfence(raw)) if isinstance(raw,str) else None
        except (ValueError,TypeError):
            data=None
    if not isinstance(data,dict):
        raise VisionReplyError("reply-not-object")
    usage=result.get("usage")
    usage=usage if isinstance(usage,dict) else {}
    counts=tuple(v if type(v) is int and v>=0 else 0 for v in (
        usage.get("input_tokens"),usage.get("output_tokens")
    ))
    return json.dumps(data,ensure_ascii=False,separators=(",",":")),*counts


class WorkBuddyCLI:
    def __init__(self, *, approved=False, argv=None, profile=None, spawn=asyncio.create_subprocess_exec):
        if not approved:
            raise PermissionError("本轮没有同意把裁剪游戏画面发给 WorkBuddy。")
        self.argv=tuple(argv) if argv else None
        self.profile=Path(profile) if profile else None
        self.spawn=spawn
        self.active=None
        self.model=MODEL

    async def start(self):
        if self.argv is None:
            self.argv=tuple(command())
        if self.profile is None:
            _,self.profile=directories()
        self.profile.mkdir(parents=True,exist_ok=True)
        out,_,code=await self._run(["--version"],b"",10)
        matches=re.findall(r"(\d+)\.(\d+)\.(\d+)",out.decode("utf-8","replace"))
        if code or not matches or tuple(map(int,matches[-1]))<MIN_VERSION:
            raise WorkBuddyError("version")

    async def _run(self,args,payload,seconds):
        if self.active is not None or self.argv is None or self.profile is None:
            raise WorkBuddyError("protocol")
        with tempfile.TemporaryDirectory(prefix="phantom-workbuddy-") as tmp:
            try:
                self.active=await self.spawn(
                    *self.argv,*args,cwd=tmp,env=child_env(self.profile),
                    stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),
                )
                proc=self.active
                out,err=await asyncio.wait_for(proc.communicate(payload),timeout=seconds)
                return out,err,proc.returncode
            except TimeoutError:
                raise WorkBuddyError("timeout") from None
            except OSError:
                raise WorkBuddyError("transport") from None
            finally:
                await self.close()

    async def _request(self,content,prompt,schema):
        shape=json.dumps(schema,ensure_ascii=False,separators=(",",":"))
        message={"type":"user","message":{"role":"user","content":[
            {"type":"text","text":prompt+"\n只输出符合此 JSON Schema 的 JSON 对象，不使用任何工具：\n"+shape},
            *content,
        ]}}
        args=["-p","--model",MODEL,"--input-format","stream-json","--output-format","stream-json",
              "--verbose","--tools","","--permission-mode","dontAsk","--strict-mcp-config",
              "--mcp-config",'{"mcpServers":{}}',"--setting-sources","project",
              "--no-session-persistence","--max-turns","1",
              "--system-prompt","You are a single-turn vision classifier. Return only the requested JSON object."]
        payload=(json.dumps(message,ensure_ascii=False,separators=(",",":"))+"\n").encode("utf-8")
        return decode(*(await self._run(args,payload,65)))

    async def ask(self,image,task,prompt,schema):
        if isinstance(image,list):
            content=[image_part(p["image_url"]["url"]) if p["type"]=="image_url"
                     else {"type":"text","text":p["text"]} for p in image]
            if not 1<=sum(p["type"]=="image" for p in content)<=3:
                raise WorkBuddyError("image")
        else:
            content=[image_part(image)]
        return await self._request([*content,{"type":"text","text":task}],prompt,schema)

    async def summarize(self,data,prompt,schema):
        return await self._request([{"type":"text","text":data}],prompt,schema)

    async def close(self):
        proc,self.active=self.active,None
        if proc is None or proc.returncode is not None:
            return
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(proc.wait(),timeout=2)
        except TimeoutError:
            pass


def login():
    """Run only from the human-invoked login launcher; never from a game run."""
    argv=command()
    _,profile=directories()
    profile.mkdir(parents=True,exist_ok=True)
    print("这是 PhantomPilot 专用的官方 WorkBuddy Code 登录。请登录相同的 WorkBuddy 账号；登录完成后退出这里。",flush=True)
    with tempfile.TemporaryDirectory(prefix="phantom-workbuddy-login-") as tmp:
        # The ordinary interactive CLI prompts for authentication on first use.
        return subprocess.call([*argv],cwd=tmp,env=child_env(profile))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--login",action="store_true",required=True)
    parser.parse_args()
    try:
        raise SystemExit(login())
    except WorkBuddyError as exc:
        print(exc)
        raise SystemExit(1)

