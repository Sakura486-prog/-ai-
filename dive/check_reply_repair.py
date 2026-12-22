"""Reply normalization and no-input recovery (local fake providers only)."""
import asyncio
import json

from brain import LOCAL
from check_model_pointer import Fake, TestGame, Unread, click
from drive_protocol import VisionReplyError, parse_reply
from model_led import ModelLed
from model_scope import scope
from runner import Options
from scene import Scene, UNKNOWN, np
from takeover import TAKEOVER


def parser():
    def check(raw,action,x=None,y=None,reason=None):
        step,why,_=parse_reply(raw)
        if reason is not None:
            assert step is None and why==reason,(raw,step,why)
        else:
            assert why is None and step["action"]==action,(raw,step,why)
            if x is not None:
                assert (step["x"],step["y"])==(x,y)
    check({"action":"tap","coordinates":["645","320.5"],"intent":"navigation"},"CLICK",645,320.5)
    check({"type":"click","point":{"x":401,"y":301},"target_label":"入口"},"CLICK",401,301)
    check({"action":{"type":"click","x":52,"y":401,"intent":"read"}},"CLICK",52,401)
    check({"action":"done"},"DONE")
    check({"action":"wait","intent":"none"},"WAIT")
    check({"action":"click","x":320,"y":650},"",reason="reply-safety-intent")
    check({"action":"click","x":320,"y":650,"intent":"purchase","label":"按钮"},"",reason="reply-safety-intent")
    check({"action":"click","x":320,"y":650,"intent":"navigate","purpose":"purchase"},"",reason="reply-safety-intent")
    check({"action":"click","x":320,"y":650,"intent":"navigate","label":"继续","target_label":"充值"},"",reason="reply-conflict")
    check({"action":"click","type":"press_key","x":320,"y":650},"",reason="reply-action")
    check({"action":"click","x":-1,"y":650,"label":"入口"},"",reason="reply-coordinate-range")
    check({"action":"click","point":[201,201],"x":200,"y":650,"label":"入口"},"",reason="reply-conflict")
    check({"action":"click","x":320},"",reason="reply-coordinates")
    check({"action":"click","actions":[{},{}]},"",reason="reply-conflict")
    check({"action":"navigate","key":"A"},"",reason="reply-key")
    check({"action":"verified","key":"R"},"VERIFIED")
    check({"action":"navigate","key":"x"},"NAVIGATE")
    print("canonical aliases, numeric strings, stable JSON; conflicts/unsafe intent/missing geometry rejected")


class Mixed(Fake):
    def __init__(self,*actions):
        super().__init__(*actions)
        self.prompts=[]

    async def next_game_step(self,image,task):
        self.prompts.append(task)
        raw,*rest=await super().next_game_step(image,task)
        if isinstance(raw,Exception):
            raise raw
        return raw,*rest


def img():
    im=np.zeros((573,960,3),np.uint8)
    im[380:428,202:314]=170
    return im


def run(model,reader=None,expect=None):
    d=TestGame(img())
    ctl=ModelLed(d,Options(LOCAL,TAKEOVER,"看当前的游戏功能",False,None),
                 reader=reader or Unread(),brain=model,log=lambda _:None)
    try:
        ok=asyncio.run(ctl.run())
    except RuntimeError:
        if expect is None:
            raise
    else:
        assert expect is None and ok
    if expect is not None:
        assert ctl.outcome_code==expect,ctl.diagnostics()
    return d,ctl


def repair():
    wrong=VisionReplyError("reply-incomplete")
    right=click(260,404)
    reply={"action":"tap","position":[str(right["x"]),right["y"]],"intent":"navigation"}
    done={"action":"done"}
    d,c=run(Mixed({"action":"click","x":454},wrong,reply,done))
    assert len(d.clicked)==1 and c.decisions==4 and c.reply_normalized==2
    assert c.rejected=={"reply-coordinates":1,"reply-incomplete":1}
    assert "纠正这一项" in c.brain.prompts[1]

    class CloseHint(Unread):
        def see(self,image,a):
            s=super().see(image,a)
            s.add("X","关闭普通选择面板",(260,404))
            return s

    d,c=run(Mixed({"action":"click","x":454},{"action":"navigate","key":"X"},done),CloseHint())
    assert len(d.clicked)==1 and "X=关闭普通选择面板" in c.brain.prompts[1]
    d,c=run(Mixed({"action":"NAVIGATE","key":"X"},done),CloseHint())
    assert not d.clicked and c.rejected=={"no-route":1},"named fallback must not be executed when not offered"

    d,c=run(Mixed(*([{"action":"click"}]*8)),expect="reply-unusable")
    assert not d.clicked and c.decisions==6 and c.last_reject=="reply-coordinates"
    d,c=run(Mixed(RuntimeError("模拟 API 网络断开")),expect="provider-call")
    assert not d.clicked and c.decisions==1 and not c.rejected

    class Tender(Unread):
        def see(self,image,a):
            s=super().see(image,a)
            _,s.pointer_guards=scope([("充值",260,404,.99)],UNKNOWN)
            return s

    d,c=run(Mixed(reply,done),Tender())
    assert not d.clicked and c.rejected=={"payment":1}
    print("fresh replan resumes after malformed responses, optional model-selected exit, real goods still blocked")


def transport():
    from deepseek_vision import DeepSeekVision
    from check_scope import FakeSession
    payload=lambda content,status: json.dumps({"choices":[{"finish_reason":status,"message":{"content":content}}]}).encode()
    async def t():
        for content,status,reason in [
            ('```json\n{"action":"CLICK","x":"200","y":"311","intent":"read"}\n```',"stop",None),
            ('{"action":"CL',"length","reply-incomplete"),
            ("invalid JSON","stop","reply-not-object"),
        ]:
            m=FakeSession(raw=payload(content,status))
            ext=DeepSeekVision("safe-test-key-only-123",approved=True,session_factory=lambda **_:m)
            await ext.start()
            try:
                ans,*_=await ext.ask("data:image/png;base64,AA","q","p",{})
                assert reason is None and json.loads(ans)["action"]=="CLICK"
            except VisionReplyError as exc:
                assert reason==exc.code
            finally:
                await ext.close()
    asyncio.run(t())
    print("DeepSeek response parsing: fenced object, truncated output, invalid object are distinct")


if __name__=="__main__":
    parser()
    repair()
    transport()

