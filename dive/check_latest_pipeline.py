"""Offline test. No device, game, credentials or network required."""
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import patch
import importlib.util
import sys
import time
from PIL import Image
from antigravity_acp import Antigravity, HELIUM, AgyError
from vision_frames import FramePreference, FrameBundle


class Wire(Antigravity):
    def __init__(self, enabled=True):
        super().__init__(HELIUM[2])
        self.proc=NS(returncode=None,stdin=None)
        self.can_close=True
        self.pipeline=enabled
        self.workspace=Path(".")
        self.requests=[]
        self.sessions=0
        self.busy=False
        self.fail=False

    async def _rpc(self,method,params,secs):
        assert not self.busy, "overlapping ACP readers"
        self.busy=True
        try:
            if method=="session/new":
                await asyncio.sleep(.020)
                if self.fail:
                    raise AgyError("connect")
                self.sessions+=1
                opts=[dict(id=k,currentValue=v,options=[dict(value=v)])
                      for k,v in (("model","gemini-helium"),("thought_level","low"))]
                return dict(sessionId=str(self.sessions),configOptions=opts)
            if method=="session/close":
                await asyncio.sleep(.010)
                return {}
            assert method=="session/prompt"
            images=[b["data"] for b in params["prompt"] if b["type"]=="image"]
            self.requests.append((params["sessionId"],images))
            self.chunks.append("ok")
            return dict(stopReason="end_turn")
        finally:
            self.busy=False


def camera():
    # Import the actual adapter without loading Windows drivers.
    scene=NS(HOME="",START="",cv2=None,fresh=None,np=None,signature_delta=None,
             start_visible=None,wait=None,pilot=NS(FrameGap=RuntimeError))
    gate=NS(home_gate=None,navigation_gate=None)
    spec=importlib.util.spec_from_file_location("test_pc",Path(__file__).with_name("devices.py"))
    mod=importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules,scene=scene,home_gate=gate):
        spec.loader.exec_module(mod)
    pc=mod.PC.__new__(mod.PC)
    pc.cam=NS(sample=(1,None),stream_closed=False,h=1)
    pc.cam.read=lambda **kwargs:(pc.cam.sample[0],None,None,None,pc.cam.sample[1])
    scene.pilot.gui=NS(GetClientRect=lambda h:(),ClientToScreen=lambda *args:())
    pc.after_release=2
    assert pc.awaiting_feedback()
    try:
        pc.turbo_screen()
    except mod.FrameGap:
        pass
    else:
        raise AssertionError("stale capture")
    for n in range(3,103):
        pc.cam.sample=(n,n)
    assert not pc.awaiting_feedback() and pc.turbo_screen()==102
    assert pc.after_release is None


def frame(n):
    return Image.new("RGB",(956,538),(20*n,0,0))


async def bench(enabled):
    w=Wire(enabled)
    await w._open()
    t=time.perf_counter()
    for i in range(8):
        if i:
            await asyncio.sleep(.045)  # synthetic inter-step work
        assert await w.ask("step","test",{},frame(i))=="ok"
    elapsed=time.perf_counter()-t
    assert [s for s,_ in w.requests]==list(map(str,range(1,9)))
    assert all(len(img)==1 for _,img in w.requests)
    assert len({imgs[0] for _,imgs in w.requests})==8
    await w._end_session()
    assert w.sid is None and w._rotation is None
    return elapsed


def loop_module():
    # Load production loop with only the Windows integration imports stubbed.
    class Scene:
        def __init__(self,im,page,risk_code=None):
            self.im,self.page,self.risk_code=im,page,risk_code
    stubs=dict(brain=NS(CodexFailure=RuntimeError,MODEL_LABELS={}),
        input_permissions=NS(input_problem=None),devices=NS(ActionStale=RuntimeError,
        FrameGap=RuntimeError,InputUncertain=RuntimeError),
        drive_protocol=NS(REPLY={},VisionReplyError=RuntimeError,parse_reply=None),
        model_led=NS(ModelLed=object),model_scope=NS(position=None),
        scene=NS(BLOCKED="blocked",UNKNOWN="unknown",Scene=Scene,np=None,pilot=None),
        steering=NS(SteeringInterrupted=RuntimeError),workbuddy_cli=NS(WorkBuddyError=RuntimeError))
    spec=importlib.util.spec_from_file_location("test_turbo",Path(__file__).with_name("turbo_led.py"))
    mod=importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules,**stubs):
        spec.loader.exec_module(mod)
    return mod.TurboLed


async def refresh_test():
    cls=loop_module()
    a=cls.__new__(cls)
    w=Wire()
    await w.ask("one","test",{},frame(1))
    a.brain=NS(helium=w)
    a.dev=NS(kind="PC",cam=NS(sample=(2,None)),observed_stamp=1,ready=lambda:True)
    a.timing=NS(add=lambda *args:None)
    a.wait_counts={"refresh-after-prepare":0}
    a.verify=a._checkpoint=lambda:None
    assert await a._model_turn(None) is None
    assert a.wait_counts["refresh-after-prepare"]==1 and len(w.requests)==1
    a.dev.observed_stamp=2
    a.model_view=lambda f:f
    a._prompt=lambda:"step"
    a.brain.next_game_step=lambda f,prompt:w.ask(prompt,"test",{},f)
    assert await a._model_turn(frame(2))=="ok"
    assert len(w.requests)==2
    await w._end_session()


async def main():
    await refresh_test()
    with TemporaryDirectory() as d:
        pref=FramePreference(Path(d)/"frames.json")
        assert not pref.load()
        pref.save(True)
        assert pref.load()
    camera()
    w=Wire()
    await w.ask("multi","test",{},FrameBundle(frame(1),None,None,None,None))
    assert w._rotation is None
    await w.ask("one","test",{},frame(2))
    await w.ask("summary","test",{})
    assert w.requests[-1]==("3",[]) and w.sid is None
    await w.ask("one","test",{},frame(3))
    w.fail=True
    try:
        await w.ask("failed","test",{},frame(4))
    except AgyError as exc:
        assert exc.code=="connect" and w.sid is None
    else:
        raise AssertionError("rotation failure not propagated")
    assert len(w.requests)==4
    w.fail=False
    await w.ask("recover","test",{},frame(5))
    await asyncio.sleep(.014)
    await w._end_session()
    assert w.sid is None and not w.busy
    print("PASS. Synthetic 8-step seconds, serial / pipelined:",await bench(False),await bench(True))


if __name__=="__main__":
    asyncio.run(main())
