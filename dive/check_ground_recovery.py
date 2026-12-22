"""Regression of target recovery; optional masked live-frame fixture, simulation only."""
import argparse
import asyncio
from pathlib import Path
import time

from acceptance import Fake, MissingOrdinaryReader, Replay, load
from brain import LOCAL
from daily import DailyReader
from devices import frame_check
from grounding import CONTENT, candidates, check_proposal, to_model_xy
from runner import Options
from scene import Scene, cv2, np, BLOCKED
from takeover import TAKEOVER, Takeover


def proposal(word, *, label=None, delta=(0,0)):
    x, y = to_model_xy(word[1]+delta[0], word[2]+delta[1])
    return dict(action="POINT",x=x,y=y,label=label or word[0],evidence="visible_label")


class Points(Fake):
    def __init__(self, answers, raw):
        super().__init__(*answers)
        self.raw = iter(raw)
        self.hints = []

    async def ground(self, _image, goal, _visible):
        self.hints.append(goal)
        return next(self.raw), 0, 0, 0


def run(device, reader, goal, brain=None):
    ctl=Takeover(device, Options(LOCAL, TAKEOVER, goal, False, 10, 120), reader=reader,
                 brain=brain, log=lambda s: print(s,flush=True))
    assert asyncio.run(ctl.run())
    return ctl


def generic(frames, rd):
    reader=MissingOrdinaryReader(rd)
    s=reader.see(frames["stage"],False)
    fresh=reader.see(frames["stage_motion"],False)
    word=next(it for it in candidates(s) if it[0]=="主线关卡")
    alias=proposal(word,label="进入主線按鈕",delta=(-20,10))
    v,_=check_proposal(alias,s,fresh)
    assert v and v.controls["Z"].xy==next(w[1:3] for w in candidates(fresh) if w[0]==word[0])
    # Inexact OCR/model spelling can only resolve beside a unique local control.
    assert check_proposal(proposal(word,label="主线门卡",delta=(15,6)),s,fresh)[0] is not None
    assert check_proposal(proposal(word,label="主线门卡",delta=(70,23)),s,fresh)[0] is None
    assert check_proposal(proposal(word,delta=(120,0)),s,fresh)[0] is None
    assert check_proposal(proposal(word,label="购买确认"),s,fresh)[1]=="blocked-target"

    # A failed point is re-read once, with a precise reason and observed candidate
    # locations. No click is emitted while the point is being corrected.
    wrong=proposal(word,delta=(150,0))
    sim=Replay(frames,start="stage")
    fake=Points(("POINT","DONE"),(wrong,alias))
    ctl=run(sim,reader,"定位主线入口并停在目录，不开始战斗。",fake)
    assert sim.actions==[("stage","Z")]
    assert ctl.ground_failures=={"position-offset":1} and ctl.optical_recoveries==1
    assert "位置离按钮太远" in fake.hints[1] and "主线关卡" in fake.hints[1]

    # Another harmless, now independently verified route remains after both
    # coordinate proposals are rejected.
    sim=Replay(frames,start="stage")
    fake=Points(("POINT","H","DONE"),(wrong,wrong))
    ctl=run(sim,reader,"看看入口，定位失败便原路退出。",fake)
    assert sim.actions==[("stage","H")] and ctl.ground_failures=={"position-offset":2}
    print("fixture regression: alias+offset; one recovery; two misses then safe alternate OK")


class Story(Replay):
    def __init__(self, frames):
        super().__init__(frames,start="stage")

    def tap(self, s, t, stop):
        target=self.frames["stage_motion" if self.at=="stage" else self.at]
        ok,reason=frame_check(s,target,t)
        assert ok,reason
        self.actions.append((self.at,t.key,t.label))
        self.at={
            ("stage","F"):"selector",
            ("selector","Z"):"demo_story",
        }[self.at,t.key]


def current(frames, rd, source, with_qwen):
    im=np.zeros((573,960,3),np.uint8)
    mask=cv2.imdecode(np.fromfile(source,np.uint8),1)
    assert mask.shape==(538,956,3)
    im[34:572,2:958]=mask
    s=rd.see(im)
    assert s.page==CONTENT and s.controls["X"].label=="关闭普通选择面板"
    word=next(w for w in candidates(s) if w[0]=="原作再现")
    assert [w[0] for w in candidates(s)]==["原作再现"]  # locked chapter omitted
    # The capture is real. Deliberate motion and overlay here are simulated.
    changed=im.copy(); changed[145:288,94:397]=np.flip(changed[145:288,94:397],1)
    cover=im.copy(); cover[377:432,177:333]=0
    dim=im//2
    shifted=im.copy(); shifted[365:450,151:352]=np.roll(im[365:450,151:352],21,axis=1)
    chosen,reason=check_proposal(proposal(word,delta=(50,-25)),s,s)
    assert chosen and chosen.controls["Z"].xy==word[1:3],reason
    assert frame_check(chosen,changed,chosen.controls["Z"])[0]
    for unsafe in (cover,dim,shifted):
        assert not frame_check(chosen,unsafe,chosen.controls["Z"])[0]
    assert check_proposal(proposal(word,label="福冈分校篇"),s,s)[0] is None
    assert check_proposal(proposal(word),s,Scene(cover,BLOCKED))[1]=="changed-page"
    assert frame_check(s,im,s.controls["X"])[0]
    assert not frame_check(s,dim,s.controls["X"])[0]
    # A menu whose only enabled tile is obscured still has its independent exit.
    only_exit=rd.see(cover)
    assert only_exit.page==CONTENT and not candidates(only_exit)
    ctl=Takeover(Replay(frames, start="stage"),
                 Options(LOCAL, TAKEOVER, "过主线", False, 8), reader=rd, brain=Fake())
    assert ctl.safe_retreat(only_exit)=="X"
    assert frame_check(only_exit,cover,only_exit.controls["X"])[0]

    if with_qwen:
        frames["selector"]=im
        frames["demo_story"]=Scene(im,"原作再现目录",note="已进入原作再现，验收模拟目的页")
        dev=Story(frames)
        t=time.perf_counter()
        ctl=run(dev,rd,"在关卡列表打开主线关卡，再打开原作再现。到原作再现目录就停，不开战，不消耗体力。")
        assert [(p,k) for p,k,_ in dev.actions]==[("stage","F"),("selector","Z")],dev.actions
        assert ctl.grounded_clicks==1
        print("actual local Qwen:",round(time.perf_counter()-t,2),ctl.decisions,dev.actions,ctl.diagnostics())
    print("real selector: one enabled story / one blocked; artwork, dim, moved, covered target, exit gates OK")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--fixture",type=Path)
    p.add_argument("--qwen",action="store_true")
    a=p.parse_args()
    f=load()
    f["located_story"]=Scene(f["stage"],"主线入口目录")
    reader=DailyReader()
    generic(f,reader)
    if a.fixture is not None:
        current(f,reader,a.fixture,a.qwen)

