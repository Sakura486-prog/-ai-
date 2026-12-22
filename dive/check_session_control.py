"""End-to-end local typed controls using the real panel, real pipe, fake model & replay only."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import asyncio, threading, time
from contextlib import ExitStack
from unittest.mock import patch
import tkinter as tk
import session_bridge as bridge
import panel as ui
from check_session_bridge import client,suffix
from tkinter import messagebox
from tempfile import TemporaryDirectory
from gameplay_prompt import PromptSettings
from model_knowledge import KnowledgeStore

def test():
    root=tk.Tk();root.withdraw();root.deiconify=lambda:None
    real=bridge.PanelBridge
    with patch.object(bridge,"PanelBridge",lambda p:real(p,suffix)): p=ui.Panel(root)
    done=threading.Event();failure=[]
    remote=[dict(source="replay",mode="turbo",goal="模拟，报告进度",resources=False,multiframe=False,model=ui.HELIUM[0])][0]
    class Fake:
        clickonly=False
        async def start(self):pass
        async def close(self):pass
        async def next_game_step(self,image,prompt):
            return {"action":"WAIT_INPUT","reply":"模拟助手：等待下一条指令。"},0,0,0
    def verify():
        try:
            caps=client(op="capabilities");assert caps["ok"] and caps["protocol"]==2 and "pc" in caps["sources"],caps
            q=client(op="config");assert q["editable"] and q["revision"],q
            assert not client(op="configure",config=dict(remote,mode="shell"))["ok"]
            assert not client(op="configure",config=dict(remote,resources=True))["ok"]
            a=client(op="configure",revision=q["revision"],config=remote)
            assert a["ok"] and a["config"]==remote and a["required_grants"],a
            start=dict(op="start",config=remote,revision=a["revision"],id="test-start-00001",grants=[])
            assert client(**start)["code"]=="consent"
            bad=dict(start,grants=["authorize:anything"]);assert not client(**bad)["ok"]
            start["grants"]=a["required_grants"]
            first=client(**start);assert first["ok"],first
            assert client(**start)==first
            assert client(**dict(start,id="another-0001"))["code"]=="busy"
            assert client(**dict(start,config=dict(remote,goal="别改另一个任务")))["code"]=="id_conflict"
            assert not client(op="stop",run="wrong-run")["ok"]
            deadline=time.monotonic()+8
            while time.monotonic()<deadline:
                z=client(op="status")
                if z["phase"]=="editing":break
            assert z["phase"]=="editing" and z["run"]==first["run"] and z["dialogue"],z
            assert client(op="stop",run=first["run"])["ok"]
            while time.monotonic()<deadline+1:
                if client(op="config")["editable"]:break
            assert client(op="config")["editable"]
            assert client(**start)==first
            assert client(**dict(start,id="new-attempt-0002"))["code"]=="stale_config"
            pc=dict(remote,source="pc",resources=True,multiframe=True)
            cfg=client(op="configure",config=pc)
            assert cfg["config"]==pc and {"control:pc","mode:turbo","resources:ordinary","multiframe:"+remote["model"]}.issubset(cfg["required_grants"]),cfg
            assert not client(op="start",config=pc,revision=cfg["revision"],id="deny-real-game",grants=[])["ok"]
        except BaseException as e:failure.append(e)
        finally:done.set()
    try:
        with TemporaryDirectory() as tmp, ExitStack() as ctx:
            p.gameplay_prompt=PromptSettings(Path(tmp)/"prompt.json");p.knowledge_store=KnowledgeStore(Path(tmp)/"knowledge")
            ctx.enter_context(patch.object(ui,"Brain",lambda *args,**kw:Fake()))
            ctx.enter_context(patch.object(messagebox,"askyesno",side_effect=AssertionError("unexpected remote dialog")))
            t=threading.Thread(target=verify,daemon=True);t.start()
            end=time.monotonic()+30
            while time.monotonic()<end and not done.is_set():
                root.update();time.sleep(.006)
            if failure:raise failure[0]
            assert done.is_set(),"test timed out"
            print("PASS UI+real Windows pipe: capabilities/configure/start/late retry/stale revision/consent/busy/status/stop; 3-frame PC intent validated, no PC start or external inference.")
    finally:
        p.stop.set();root.destroy();p.remote.pipe.thread.join(1)

if __name__=="__main__":test()
