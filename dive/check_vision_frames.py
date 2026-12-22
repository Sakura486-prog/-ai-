"""Use synthetic game pixels and intercepted transports; no model requests or inputs."""
import asyncio
import base64
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import importlib.util
import tkinter as tk

import numpy as np
from PIL import Image

from antigravity_acp import HELIUM
from brain import Brain, DEEPSEEK, LOCAL, NumberedProvider, WORKBUDDY
from check_codex_vision import Server, final
from live_preview import LivePreview
from model_led import ModelLed
from scene import BLOCKED, UNKNOWN, Scene
from vision_frames import FrameBundle, FrameMemory, FramePreference, roles


def image_of(data):
    if isinstance(data,dict):
        data=data["data"]
    return Image.open(BytesIO(base64.b64decode(data.split(",",1)[-1])))


def chart(captions,pics,counts,local=False):
    assert len(pics)==counts
    assert [im.size for im in pics] == [(956,538)]+[(448,252) if local else (640,360)]*(counts-1)
    if counts>1:
        assert "A 当前帧" in captions and "B 历史帧" in captions and "C 上一击反馈" in captions
        assert "坐标仅以 A" in captions
        assert pics[-1].getpixel((pics[-1].width//2,pics[-1].height//2))[0]>172
        assert pics[0].getpixel((478,269))[0]<110
    else:
        assert not any(p in captions for p in ("A 当前帧","B 历史帧","C 上一击反馈"))


def samples():
    clock=[10.0]
    allowed=[True]
    mem=FrameMemory()
    state=[None,None]
    feed=LivePreview(lambda after:state if state[0]!=after else (state[0],None),
                     clock=lambda:clock[0],history=mem,history_allowed=lambda:allowed[0])
    base=np.full((573,960,3),96,np.uint8)
    pulse=base.copy()
    pulse[260:350,360:590]=220  # transient toast region
    cover=np.zeros_like(base)   # abrupt private transition, not a safe extra frame
    feed.classify(Scene(base,UNKNOWN))

    def emit(t,im=base):
        clock[0]=t
        state[:]=[t,im]
        return feed.poll()[0]

    assert emit(10.00)=="live"
    assert emit(10.10)=="live"
    mem.clicked(10.16)
    assert emit(10.20)=="live"
    assert emit(10.30,pulse)=="live"
    assert emit(10.40)=="live"
    assert emit(10.59,cover)=="checking"
    assert emit(10.70)=="live"
    assert emit(10.82)=="live"
    view=Scene(base,UNKNOWN)
    ctl=SimpleNamespace(dev=SimpleNamespace(vision_history=mem,observed_stamp=10.82))
    frames=ModelLed.model_view(ctl,view)
    assert isinstance(frames,FrameBundle) and frames.feedback.stamp==10.30
    assert frames.earlier.stamp==10.40 and frames.current.size==(956,538)
    assert len([im for _,im in roles(frames) if im is not None])==3
    assert "点击后 +0.14s" in roles(frames)[2][0]
    # No later capture is ever mixed into a current-coordinate decision.
    assert mem.bundle(frames.current,10.29).feedback.stamp==10.20
    # A cover or missing image cannot masquerade as a post-click observation.
    early=roles(mem.bundle(frames.current,10.17))
    assert early[2][1] is None and "无可用" in early[2][0]
    assert emit(10.91)=="live"
    feed.classify(Scene(base,BLOCKED,risk_code="account"))
    assert emit(11.01)=="blocked"
    assert mem.bundle(frames.current,11.01).feedback is None
    feed.classify(view)
    assert emit(11.10)=="live"
    allowed[0]=False
    assert emit(11.20)=="live"   # Existing local preview behavior unchanged.
    assert mem.bundle(frames.current,11.20).earlier is None
    feed.close()
    assert mem.bundle(frames.current,11.20) is frames.current
    return frames


def panel_pref():
    path=Path(__file__).with_name("panel.py")
    spec=importlib.util.spec_from_file_location("vision_frames_check_panel",path)
    pan=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pan)
    with TemporaryDirectory() as temp:
        pref=FramePreference(Path(temp)/"prefs.json")
        assert not pref.load()
        for previous in (False,True):
            root=tk.Tk()
            root.withdraw()
            with patch.object(pan,"FramePreference",lambda:pref):
                panel=pan.Panel(root)
            assert panel.multiframe.get() is previous
            panel.src.set(pan.DESK)
            panel.mode.set(pan.TURBO)
            panel.configure()
            assert str(panel.multiframe_button.cget("state"))=="normal"
            assert "3帧" in str(panel.multiframe_button.cget("text"))
            if not previous:
                panel.multiframe_button.invoke()
                assert pref.load()
            panel.close()
        pref.save(False)
        assert not pref.load()


DATA='{"action":"DONE","x":0,"y":0,"intent":"none","label":"","key":"","reply":""}'


async def wire(frames):
    for enabled,image in ((False,frames.current),(True,frames)):
        n=3 if enabled else 1
        q=Brain(LOCAL)
        q.provider=NumberedProvider(model="pilot-local",base_url="http://127.0.0.1:1/v1",api_key="offline")
        calls=[]
        async def mocked_local(ctx):
            calls.append(q.provider._payload(ctx,stream=False,stream_options=False)["messages"][1]["content"])
            return DATA,0,0
        q._local_request=mocked_local
        await q.next_game_step(image,"test")
        assert len(calls)==1
        p=calls.pop()
        chart("".join(x["text"] for x in p if x["type"]=="text"),
              [image_of(x["image_url"]["url"]) for x in p if x["type"]=="image_url"],n,local=True)

        codex=Brain("gpt-6-luna")
        class Capture(Server):
            async def request(self, method, params):
                if method=="turn/start":
                    calls.append(params["input"])
                    params={**params,"input":sorted(params["input"],key=lambda x:x["type"]!="image")}
                return await super().request(method,params)
        codex.server=Capture(final())
        await codex.next_game_step(image,"test")
        assert len(calls)==1 and sum(m=="turn/start" for m,_ in codex.server.requests)==1
        p=calls.pop()
        chart("".join(x["text"] for x in p if x["type"]=="text"),
              [image_of(x["url"]) for x in p if x["type"]=="image"],n)

        agy=Brain(HELIUM[0],external_approved=True)
        agy.helium.proc=object()
        agy.helium.sid="fixture"
        async def rpc(method,params,_):
            assert method=="session/prompt"
            calls.append(params["prompt"])
            agy.helium.chunks.append(DATA)
            return {"stopReason":"end_turn"}
        async def end():
            pass
        agy.helium._rpc=rpc
        agy.helium._end_session=end
        await agy.next_game_step(image,"test")
        assert len(calls)==1
        p=calls.pop()
        chart("".join(x["text"] for x in p if x["type"]=="text"),
              [image_of(x) for x in p if x["type"]=="image"],n)

        ds=Brain(DEEPSEEK,external_key="sk-offline-fixture",external_approved=True)
        async def deep(content,*_):
            calls.append(content)
            return DATA,0,0
        ds.external._request=deep
        await ds.next_game_step(image,"test")
        assert len(calls)==1
        p=calls.pop()
        chart("".join(x["text"] for x in p if x["type"]=="text"),
              [image_of(x["image_url"]["url"]) for x in p if x["type"]=="image_url"],n)

        wb=Brain(WORKBUDDY,external_approved=True)
        wb.external._request=deep
        await wb.next_game_step(image,"test")
        assert len(calls)==1
        p=calls.pop()
        chart("".join(x["text"] for x in p if x["type"]=="text"),
              [image_of(x["source"]) for x in p if x["type"]=="image"],n)


if __name__=="__main__":
    seq=samples()
    asyncio.run(wire(seq))
    panel_pref()
    print("PASS 3-frame: short toast at click+0.14 s, bounded prior/receipt, privacy/focus/close, actual panel persistent option; 5 offline request formats, one turn each, disabled still one image")

