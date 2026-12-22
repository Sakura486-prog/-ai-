"""No Tencent inference. Launch real CLI for version/help, fake stdio for provider turns."""
import asyncio
import base64
import io
import json
import os
from pathlib import Path
import sys
import tempfile

from PIL import Image

from brain import Brain, DEEPSEEK, HELIUM, LOCAL, MODEL_LABELS, MODELS
from drive_protocol import VisionReplyError
from turbo_led import error_kind
from workbuddy_cli import MODEL, WORKBUDDY, WorkBuddyCLI, WorkBuddyError


FAKE=r'''
import json, os, sys, time
mode=sys.argv[1]
args=sys.argv[2:]
if args==["--version"]:
    print("2.191.3")
    raise SystemExit
assert "--no-session-persistence" in args and "--strict-mcp-config" in args
assert args[args.index("--tools")+1]==""
assert args[args.index("--model")+1]=="deepseek-v4.1-flash"
assert "CODEBUDDY_API_KEY" not in os.environ and "CODEBUDDY_BASE_URL" not in os.environ
assert os.getcwd()!=os.environ["CODEBUDDY_CONFIG_DIR"]
parts=json.loads(sys.stdin.buffer.readline())["message"]["content"]
assert "JSON Schema" in parts[0]["text"]
assert ("image" in [p["type"] for p in parts]) == (mode!="summary")
if mode=="summary":
    assert "复用证据" in parts[-1]["text"]
if mode=="wait":
    time.sleep(60)
if mode=="auth":
    print("HTTP 401 PRIVATE-SENTINEL",file=sys.stderr)
    raise SystemExit(2)
mid="deepseek-v4.1-flash"
print(json.dumps({"type":"system","subtype":"init","model":mid,"tools":[],"mcp_servers":[]}))
part={"type":"text","text":"JSON"}
if mode=="tool":
    part={"type":"tool_use","name":"Bash"}
print(json.dumps({"type":"assistant","message":{"model":"another-model" if mode=="model" else mid+"-1214","content":[part]}}))
ans='{"changes":[]}' if mode=="summary" else '{"action":"CLICK","x":300,"y":600}'
if mode=="invalid":
    ans="incomplete"
print(json.dumps({"type":"result","subtype":"success","is_error":False,"result":ans,
                  "usage":{"input_tokens":21,"output_tokens":4},
                  "modelUsage":{mid:{}}}))
'''


async def test():
    assert MODELS[0]==LOCAL and DEEPSEEK in MODELS and all(x in MODELS for x in HELIUM)
    assert WORKBUDDY in MODELS and WORKBUDDY!=DEEPSEEK
    assert MODEL_LABELS[WORKBUDDY].startswith("WorkBuddy")
    try:
        Brain(WORKBUDDY)
        raise AssertionError("no cloud consent")
    except PermissionError:
        pass
    assert isinstance(Brain(WORKBUDDY,external_approved=True).external,WorkBuddyCLI)
    buf=io.BytesIO()
    Image.new("RGB",(48,30),"green").save(buf,format="PNG")
    image="data:image/png;base64,"+base64.b64encode(buf.getvalue()).decode()
    schema={"type":"object"}
    os.environ["CODEBUDDY_API_KEY"]="FAKE-NOT-A-KEY"
    os.environ["CODEBUDDY_BASE_URL"]="http://never-called.invalid"
    with tempfile.TemporaryDirectory(prefix="phantom-workbuddy-check-") as base:
        base=Path(base)
        f=base/"mock.py"
        f.write_text(FAKE,encoding="utf-8")
        async def factory(mode):
            cli=WorkBuddyCLI(approved=True,argv=(sys.executable,str(f),mode),profile=base/"fake")
            await cli.start()
            return cli
        cli=await factory("ok")
        text,*counts=await cli.ask(image,"只看虚拟画面","输出一步",schema)
        assert json.loads(text)["action"]=="CLICK" and counts==[21,4]
        assert cli.active is None
        cli=await factory("summary")
        text,*_=await cli.summarize("复用证据","只总结",schema)
        assert json.loads(text)=={"changes":[]}
        for mode in ("auth","tool","model"):
            cli=await factory(mode)
            try:
                await cli.ask(image,"虚拟画面","输出一步",schema)
            except WorkBuddyError as exc:
                assert exc.code=={"tool":"tools"}.get(mode,mode)
                assert "PRIVATE-SENTINEL" not in str(exc)
                assert error_kind(exc)[1]
            else:
                raise AssertionError(mode)
        cli=await factory("invalid")
        try:
            await cli.ask(image,"虚拟画面","输出一步",schema)
        except VisionReplyError:
            pass
        else:
            raise AssertionError("invalid JSON accepted")
        cli=await factory("wait")
        task=asyncio.create_task(cli.ask(image,"虚拟画面","输出一步",schema))
        while cli.active is None and not task.done():
            await asyncio.sleep(.01)
        child=cli.active
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        assert child is not None and child.returncode is not None and cli.active is None

        if "--cli" in sys.argv:
            real=WorkBuddyCLI(approved=True,profile=base/"official-offline-check")
            await real.start()
            out,_,rc=await real._run(["--help"],b"",20)
            assert rc==0 and all(o.encode() in out for o in (
                "--tools","--strict-mcp-config","--no-session-persistence","--setting-sources",
                "--input-format","--output-format","--permission-mode",
            ))
            print("Official CLI version/help PASS (no inference, no login)")
    print("WorkBuddy CLI mock PASS: image, text summary, model identity, tool-free, auth, malformed, cancellation")


if __name__=="__main__":
    asyncio.run(test())

