
"""Offline regression for the installed Codex 0.179.0 App Server contract."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from PIL import Image
from brain import Brain, POINTER_SCHEMA_KEY, schema
from openskydive.providers.codex_error import CodexFailure, codex_failure
from openskydive.providers.codex_server import CodexAppServer
from run_trace import RunTrace
from takeover import TAKEOVER
from drive_protocol import parse_reply

TOKEN="DO_NOT_LOG_MOCK_PRIVATE_VALUE"
MODEL="gpt-6-luna"
DATA = {"action":"DONE","x":0,"y":0,"intent":"none","label":"","key":"","reply":""}
PAIR={"threadId":"one","turnId":"a"}


def event(method, **values):
    return {"method":method,"params":{**PAIR,**values}}


def final():
    return [
        event("item/completed",item={"type":"agentMessage","text":json.dumps(DATA)}),
        event("turn/completed",turn={"id":"a","status":"completed"}),
    ]


def error(info, retry):
    return event("error",error={"codexErrorInfo":info,"message":TOKEN},willRetry=retry)


class Server:
    def __init__(self, events, session=None):
        self.events=asyncio.Queue()
        self.events_after_submit=events
        self.requests=[]
        self.session=session
    async def request(self,method,params):
        self.requests.append((method,params))
        if method=="thread/start":
            return self.session or {
                "thread":{"id":"one"},"modelProvider":"openskydive","model":MODEL,
                "sandbox":{"type":"readOnly","networkAccess":False},
            }
        if method=="turn/start":
            spec=params["outputSchema"]
            if set(spec["required"])!=set(spec["properties"]):
                raise codex_failure({"code":-32602,"message":"Invalid schema for response_format codex_output_schema"},method)
            assert params["input"][0]["type"]=="image"
            for row in self.events_after_submit:
                self.events.put_nowait(row)
            return {"turn":{"id":"a"}}
        return {}


async def cases():
    image=Image.new("RGB",(956,538))
    async def case(events, expected=None, session=None):
        b=Brain(MODEL)
        b.server=Server(events,session)
        try:
            result=await b.next_game_step(image,"test task")
        except CodexFailure as exc:
            assert expected==exc.reason and TOKEN not in str(exc),exc.diagnostic()
            evidence=exc.diagnostic()
        else:
            assert expected is None and parse_reply(result[0])[0]["action"]=="DONE"
            evidence=None
        n=sum(method=="turn/start" for method,_ in b.server.requests)
        assert n==(0 if expected=="setup-policy" else 1)
        return evidence,b.server.requests

    assert set(schema([POINTER_SCHEMA_KEY])["required"])==set(DATA)
    report,requests=await case([error({"responseStreamDisconnected":{"httpStatusCode":503}},True),*final()])
    assert not report and [m for m,_ in requests]==["thread/start","turn/start","thread/unsubscribe"]
    report,requests=await case([error("usageLimitExceeded",False)],"quota")
    assert report=={"phase":"turn","reason":"quota"}
    assert [m for m,_ in requests][-2:]==["turn/interrupt","thread/unsubscribe"]
    report,requests=await case([error("misalignmentPolicyViolation",True),*final()],"safety")
    assert report["reason"]=="safety" and any(m=="turn/interrupt" for m,_ in requests)
    report,requests=await case([event("turn/completed",turn={
        "id":"a","status":"failed","error":{
            "codexErrorInfo":{"httpConnectionFailed":{"httpStatusCode":401}},"message":TOKEN,
        },
    })],"login")
    assert report=={"phase":"turn","reason":"login","http":401}
    assert not any(m=="turn/interrupt" for m,_ in requests)
    await case([], "setup-policy", {
        "thread":{"id":"one"},"modelProvider":"openskydive","model":MODEL,
        "sandbox":{"type":"readOnly","networkAccess":True},
    })
    await case([None],"transport")
    await case([event("turn/completed",turn={"id":"a","status":"completed"})],"missing-output")


async def rpc():
    server=CodexAppServer()
    # A mocked stdio server produces the realistic JSON-RPC shape. No process launched.
    reader=asyncio.StreamReader()
    server.process=SimpleNamespace(stdout=reader)
    server._reader=asyncio.create_task(server._read())
    async def reply(message):
        payload={"id":message["id"],"error":{"code":-32602,
            "message":"Invalid schema for response_format codex_output_schema. "+TOKEN}}
        reader.feed_data((json.dumps(payload)+"\n").encode())
    server._write=reply
    try:
        try:
            await server.request("account/read",{})
        except CodexFailure as exc:
            assert exc.diagnostic()=={"phase":"account/read","reason":"schema"}
            assert TOKEN not in str(exc)
        else:
            raise AssertionError("RPC detail was lost")
    finally:
        reader.feed_eof()
        await server._reader

    for raw,reason in (
        ({"codexErrorInfo":"modelNotFound"},"model"),
        ({"code":-32602,"message":"Model not supported when using Codex with a ChatGPT account "+TOKEN},"model"),
        ({"codexErrorInfo":{"responseStreamConnectionFailed":{"httpStatusCode":429}}},"rate"),
        ({"codexErrorInfo":{"httpConnectionFailed":{"httpStatusCode":403}}},"permission"),
        ({"code":-32602,"message":"invalid image "+TOKEN},"image"),
        ({"message":TOKEN},"rejected"),
    ):
        exc = codex_failure(raw,"turn/start")
        assert exc.reason==reason and TOKEN not in str(exc)
        with TemporaryDirectory() as d:
            trace=RunTrace("PC",TAKEOVER,MODEL,None,root=d)
            trace.finish(False,exc,{"codex_failure":exc.diagnostic()})
            saved=trace.file.read_text(encoding="utf8")
            assert TOKEN not in saved and json.loads(saved)["codex_failure"]["reason"]==reason


if __name__=="__main__":
    asyncio.run(cases())
    asyncio.run(rpc())
    print("PASS: strict Luna wire schema; same-turn retry; categorized quota/auth/transport/permissions; no resend; no logs with raw text")
