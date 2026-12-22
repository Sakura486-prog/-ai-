"""Isolated UI + two real local Windows pipe endpoints; no game inputs/cloud model."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import asyncio
import base64
import io
import json
import os
import subprocess
import threading
import time
import tkinter as tk
from uuid import uuid4
from unittest.mock import patch
from PIL import Image

import session_bridge as bridge
import panel as ui
from takeover import TURBO
from steering import RunSteering
from scene import Scene,HOME,BLOCKED,np
from live_preview import LivePreview

suffix=uuid4().hex
child_script="""import sys,json;sys.path.insert(0,sys.argv[1]);from session_bridge import request
result=request(json.loads(sys.stdin.buffer.read().decode('utf-8')),sys.argv[2])
sys.stdout.buffer.write(json.dumps(result,ensure_ascii=False).encode('utf-8'))"""
def client(**req):
    p=subprocess.run([sys.executable,"-I","-B","-c",child_script,str(Path(__file__).parent),suffix],
                     input=json.dumps(req).encode(),capture_output=True,timeout=7)
    if p.returncode:raise RuntimeError(p.stderr.decode(errors="replace"))
    return json.loads(p.stdout.decode())

def test():
    root=tk.Tk();root.withdraw()
    root.deiconify=lambda:None
    boot=bridge.PanelBridge
    with patch.object(bridge,"PanelBridge",lambda p:boot(p,suffix)):
        panel=ui.Panel(root)
    assert panel.remote.pipe
    # The actual begin/work/tick pathway is untouched. Replace only the charged
    # model and physical device during the replay.
    class ControlledBrain:
        clickonly=False
        calls=0
        async def start(self):pass
        async def close(self):pass
        async def next_game_step(self,image,prompt):
            self.calls+=1
            if self.calls==1:
                return {"action":"WAIT_INPUT","reply":"目前在模拟关卡，等待指令。"},0,0,0
            assert "遥控测试：只报告进度" in prompt
            return {"action":"DONE","reply":"已收到，模拟进度为二。"},0,0,0
    fake=ControlledBrain()
    class TestTurbo(ui.TurboLed):
        def __init__(self,*args,**kw):
            kw["brain"]=fake
            super().__init__(*args,**kw)
    answered=[]
    failures=[]
    active=threading.Event()
    def run_client():
        try:
            end=time.monotonic()+12
            while time.monotonic()<end:
                q=client(op="status")
                if q["active"] and q["phase"]=="editing":break
                time.sleep(.02)
            else:raise AssertionError("model didn't ask")
            assert q["run"] and any("等待指令" in t for _,t in q["dialogue"]),q
            assert not client(op="send",run="stale",id="id-123456",text="旧场次")["ok"]
            assert not client(op="shell",run=q["run"])["ok"]
            assert not client(op="send",run=q["run"],id="id-123456",text="密码：dummy")["ok"]
            orig=dict(op="send",run=q["run"],id="id-123456",text="遥控测试：只报告进度")
            accepted=client(**orig);assert accepted["ok"],accepted
            assert client(**orig)==accepted
            for _ in range(12):
                state=client(op="status")
                if not state["active"] and any("进度为二" in t for _,t in state["dialogue"]): break
            else:raise AssertionError(state)
            assert state["run"]==q["run"] and len([t for r,t in state["dialogue"] if r=="远程"])==1
            assert not client(op="preview",run=q["run"])["ok"]
            answered.append(True)
        except BaseException as e:failures.append(e)
        finally:active.set()
    try:
        panel.mode.set(TURBO)
        assert panel.src.current() in (0,1)
        with patch.object(ui,"TurboLed",TestTurbo):
            panel.begin()
            t=threading.Thread(target=run_client,daemon=True);t.start()
            until=time.monotonic()+20
            while not active.is_set() and time.monotonic()<until:
                root.update();time.sleep(.006)
            assert not failures,failures
            assert answered and fake.calls==2,"timeout or unexpected inference"
        # Real preview export path, except a synthetic game-only producer.
        img=np.full((573,960,3),96,np.uint8)
        stamp=[time.monotonic()]
        feed=LivePreview(lambda _:(stamp[0],img))
        feed.classify(Scene(img,HOME))
        panel.live_preview=feed;panel.running=True;panel.steering=RunSteering()
        snap=panel.remote.handle({"op":"preview","run":panel.remote.run_id})
        assert snap["ok"],snap
        opened=Image.open(io.BytesIO(base64.b64decode(snap["image"])))
        assert opened.width<=800 and max(opened.getpixel((8,9)))<12
        feed.classify(Scene(img,BLOCKED,risk_code="payment"))
        assert not panel.remote.handle({"op":"preview","run":panel.remote.run_id})["ok"]
        feed.classify(Scene(img,HOME));stamp[0]-=2
        assert not panel.remote.handle({"op":"preview","run":panel.remote.run_id})["ok"]
        print("PASS actual hidden panel begin/work/step: separate-process IPC status->send->model reply; idempotency, stale/unsupported/secret rejection, private/fresh game-only preview; 2 fake decisions, no live models or inputs.")
    finally:
        panel.stop.set()
        root.destroy()
        panel.remote.pipe.thread.join(1)

if __name__=="__main__":test()

