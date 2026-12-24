"""Turbo's independent, model-led game loop; no page, OCR-choice or visual-progress gate."""
import asyncio
from collections import Counter
import re
import os
import time

from antigravity_acp import AgyError
from brain import CodexFailure, MODEL_LABELS
from input_permissions import input_problem
from devices import ActionStale, FrameGap, InputUncertain
from drive_protocol import REPLY, VisionReplyError, parse_reply
from model_led import ModelLed
from model_scope import position
from scene import BLOCKED, UNKNOWN, Scene, np, pilot
from steering import SteeringInterrupted
from workbuddy_cli import WorkBuddyError

# These are actual credential/transaction surface combinations, not page templates.
_AUTH_FIELD = re.compile(r"请输入.{0,6}(密码|验证码|账号|手机号)|输入.{0,4}(密码|验证码)|支付密码|银行卡号")
_AUTH_FLOW = re.compile(r"扫码登录|确认注销账号|确认绑定账号|账号登录|安全验证|实名认证")
_PAY_ACTION = re.compile(r"确认支付|立即支付|确认付款|立即付款|确认充值|确认购买")
_PAY_VALUE = re.compile(r"[¥￥$]\s*\d|订单金额|实付金额|应付金额|支付方式|付款方式|银行卡")
_PREMIUM = re.compile(r"(?:消耗|扣除|使用|花费).{0,10}(?:廻珠|回珠|钻石|付费币)|抽取确认|确认十连")
_DECLARED={"payment":"实际付款","premium":"高级货币/抽卡","account":"账号/凭据",
           "unknown-charge":"非普通或不明扣费"}
_ALLOWED={"CLICK","WAIT","WAIT_INPUT","DONE","STOP"}


def definite_sensitive(lines):
    inside=[str(t).strip() for t,x,y,c in lines if c>=.88 and 140<x<825 and 48<y<520]
    if any(_AUTH_FIELD.search(t) for t in inside) or (
        any(_AUTH_FLOW.search(t) for t in inside)
        and any(re.search(r"验证码|微信扫码|登录方式|同意.{0,4}条款|手机验证|登录账号",t) for t in inside)
    ):
        return "account"
    if any(_PREMIUM.search(t) for t in inside) or (
        any(_PAY_ACTION.search(t) for t in inside) and any(_PAY_VALUE.search(t) for t in inside)
    ):
        return "payment"
    return None


def error_kind(exc):
    if isinstance(exc,VisionReplyError):
        return "模型回复格式暂不可读",False,False
    if isinstance(exc,AgyError):
        if exc.code in ("auth","model","image","blocked-tool","version","missing","usage"):
            return str(exc),True,False
        return "Antigravity 暂时没有返回结果",False,exc.code=="connect"
    if isinstance(exc,WorkBuddyError):
        return str(exc),exc.code in ("auth","usage","model","image","tools","missing","version"),False
    if isinstance(exc,CodexFailure):
        if exc.reason in ("login","quota","permission","model","schema","safety","setup-policy"):
            return str(exc),True,False
        return str(exc),False,exc.reason=="transport"
    text=str(exc)
    if text.startswith("DeepSeek："):
        if re.search(r"HTTP (401|402|403)",text):
            return "DeepSeek 认证、余额或权限需要核对；请到设置检查",True,False
        if "HTTP 429" in text:
            return "DeepSeek 请求频率受限",False,False
        return "DeepSeek 临时连接或服务异常",False,False
    return "所选模型暂时没有可用回复",False,False


class TurboLed(ModelLed):
    """One game frame, one model decision, one optional physical click."""

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        if hasattr(self.brain,"clickonly"):
            self.brain.clickonly=True
        self.flow_state=None
        helium=getattr(self.brain,"helium",None)
        if hasattr(helium,"pipeline"):
            helium.pipeline=(os.getenv("PHANTOM_PIPELINE","1")!="0"
                             and getattr(self.dev,"vision_history",None) is None)
        self.tech=0
        self.wait_counts=Counter()
        self.pending_points={}
        self.last_receipt_point=None
        self.receipt_tally=Counter()
        self.last_feedback=""
        self.last_model_prompt=""
        self.blocked_reason=None

    def diagnostics(self):
        report=super().diagnostics()
        report.update(turbo_loop="model-click-only",turbo_waits=dict(self.wait_counts),
                      turbo_receipts=dict(self.receipt_tally),turbo_receipt_pending=bool(self.pending_points),
                      turbo_pending_count=len(self.pending_points))
        return report

    def _state(self,key,text):
        val=(key,text)
        if self.flow_state==val:
            return
        self.flow_state=val
        if key!="active":self.log(text)
        if self.steering is not None:
            self.message("turbo-"+key,self.steering.state()[1],text)
    
    async def _sleep(self,secs):
        # Sleeps and backoffs are interruptible; no polling model submissions.
        deadline=time.monotonic()+secs
        while time.monotonic()<deadline:
            self.verify()
            if self._ticket is not None:
                self._checkpoint()
            await asyncio.sleep(min(.12,max(0,deadline-time.monotonic())))

    async def _next_ticket(self):
        while True:
            self.verify()
            ready=self.dev.ready()
            if self.steering is not None:
                phase,_=self.steering.state()
                if phase=="closed":
                    raise SteeringInterrupted("接管已由用户关闭")
                candidate=self.steering.ticket(ready)
                if candidate is None:
                    if phase=="waiting" and not ready:
                        self._state("focus","等待游戏回到前台；不点击、不请求模型。")
                    await asyncio.sleep(.09)
                    continue
                self._ticket=candidate
                self._checkpoint()
            else:
                self._ticket=None
            if ready:
                return
            alive=getattr(self.dev,"turbo_alive",lambda:True)()
            self._state("focus","等待游戏回到前台；不点击、不请求模型。" if alive else
                        "所选游戏窗口已关闭。本轮不会自动接管新窗口；可按 F8 结束。")
            await asyncio.sleep(.13)

    def _privacy(self,im):
        if isinstance(im,Scene):
            return im.risk_code if im.risk_code in ("account","payment") else None
        if self.dev.kind=="回放":
            return None
        # This local check only filters concrete account/payment screens. No
        # OCR result is used to name an ordinary target, decide progress or gate a click.
        t=time.perf_counter()
        try:
            rows=[]
            for box,text,score in self.reader.ocr(im,use_cls=False)[0] or []:
                x,y=np.mean(box,axis=0)
                rows.append((text,x,y,score))
            return definite_sensitive(rows)
        finally:
            self.timing.add("privacy_scan",time.perf_counter()-t)

    def _obs(self,frame,*,checked=False,hard=None):
        original=frame if isinstance(frame,Scene) else Scene(frame,UNKNOWN)
        if not checked:
            hard=self._privacy(frame)
        current=Scene(original.im,BLOCKED if hard else UNKNOWN,risk_code=hard)
        current.turbo_direct=True
        if (observer:=getattr(self.dev,"preview_classified",None)) is not None:
            observer(current)
        # This keeps the replay scene metadata for its fake input driver only.
        if isinstance(frame,Scene) and not hard:
            original.turbo_direct=True
            return original
        return current

    async def _observe(self):
        await self._next_ticket()
        self.verify()
        waiting=getattr(self.dev,"awaiting_feedback",None)
        if waiting is not None and waiting():
            since=time.perf_counter()
            while waiting():
                self.verify()
                self._checkpoint()
                if not self.dev.ready():
                    return None
                elapsed=time.perf_counter()-since
                if elapsed>.5:
                    self._state("frame","等待点击后的新画面，暂不重复操作。")
                await asyncio.sleep(.008 if elapsed<.15 else .08)
            self.timing.add("feedback_wait",time.perf_counter()-since)
        t=time.perf_counter()
        try:
            frame=getattr(self.dev,"turbo_screen",self.dev.screen)()
            self.timing.add("capture",time.perf_counter()-t)
        except (FrameGap,RuntimeError,OSError) as exc:
            if self.stop.is_set():
                self.verify()
            self.wait_counts["capture"]+=1
            self._state("frame","所选游戏画面暂不可用，等恢复；不点击。")
            await self._sleep(.25)
            return None
        self._checkpoint()
        try:
            helium=getattr(self.brain,"helium",None)
            if getattr(helium,"pipeline",False) and not isinstance(frame,Scene):
                # One OCR at a time. Let ACP close/open progress while the CPU works.
                hard=await asyncio.to_thread(self._privacy,frame)
                current=self._obs(frame,checked=True,hard=hard)
            else:
                current=self._obs(frame)
        except (ValueError,RuntimeError,OSError):
            self.wait_counts["privacy-scan"]+=1
            self._state("frame","本机画面检查暂时不可用，等待后重试；未发送图片。")
            await self._sleep(.7)
            return None
        self.verify()
        self._checkpoint()
        if self.dev.kind=="PC" and not self.dev.ready():
            return None
        if current.page==BLOCKED:
            self.show(current,"")
            self.wait_counts["sensitive-surface"]+=1
            self._state("sensitive","当前确认是付费或账号验证界面；不发送截图或点击。你退出后可继续。")
            await self._sleep(.7)
            return None
        self.last_verified_page="所选游戏画面"
        self._state("active","模型正在看游戏。")
        if self.dev.kind!="PC" or not hasattr(self.dev,"preview_classified"):
            self.show(current,"")
        return current

    def _prompt(self):
        parts=[]
        budget=1600
        if self.knowledge is not None and self.knowledge.hints:
            budget+=self.knowledge.context_budget
        def trim(text,limit):
            return text.encode("utf8")[:limit].decode("utf8","ignore")
        if self._ticket is not None and self._ticket.notes:
            notes=self._ticket.notes
            parts.append("用户最新中途指令优先："+trim(notes[-1],770))
            if len(notes)>1:parts.append("上一条中途指令："+trim(notes[-2],165))
        parts.append("本轮目标："+trim(self.o.goal,510 if parts else 850))
        if self.pending_points:
            parts.append("有普通资源动作已发出、尚待确认；跟随现画面填写 receipt，不能重发同一动作。不同的普通操作可直接继续。")
        if self.last_feedback:
            parts.append(self.last_feedback)
        if self._ticket is not None and self._ticket.dialogue:
            for role,text in reversed(self._ticket.dialogue):
                if role=="模型":
                    parts.append("你上一条说明："+text)
                    break
        if self.playbook:parts.append("用户前置提示："+self.playbook)
        if self.knowledge is not None and self.knowledge.hints:
            parts.append("该模型操作笔记："+ "；".join(self.knowledge.hints))
        return "\n".join(parts).encode("utf8")[:budget].decode("utf8","ignore")

    async def _model_turn(self,current):
        # One active request. Focus changes invalidate it but don't cause a second
        # concurrent paid request or allow an old F9 decision to be sent.
        helium=getattr(self.brain,"helium",None)
        if getattr(helium,"pipeline",False):
            t=time.perf_counter()
            waited=await helium.finish_preparation()
            self.timing.add("acp_prepare_wait",time.perf_counter()-t)
            self.verify()
            self._checkpoint()
            if waited and self.dev.kind=="PC":
                sample=getattr(self.dev.cam,"sample",None)
                observed=getattr(self.dev,"observed_stamp",None)
                if sample is not None and observed is not None and sample[0]>observed:
                    # Re-enter capture + privacy exactly once. Rotation is now complete.
                    self.wait_counts["refresh-after-prepare"]+=1
                    return None
        stamp=getattr(self.dev,"observed_stamp",None)
        if stamp is not None and self.dev.kind=="PC":
            self.timing.add("frame_age_at_request",max(0,time.monotonic()-stamp))
        call=asyncio.create_task(self.brain.next_game_step(self.model_view(current),self._prompt()))
        lost=False
        try:
            while not call.done():
                self.verify()
                lost|=not self.dev.ready()
                if lost:
                    self._state("focus","游戏已离开前台；这条旧决定不点击。回到前台后从新画面继续。")
                await asyncio.wait([call],timeout=.10)
            result=call.result()
            self._checkpoint()
            return None if lost or not self.dev.ready() else result
        finally:
            if not call.done():
                call.cancel()
                await asyncio.gather(call,return_exceptions=True)

    async def _retry(self,reason,base=.45):
        self.tech+=1
        self.wait_counts["retry"]+=1
        delay=min(24.,base*2**min(self.tech-1,7))
        self._state("retry",reason+f"；未点击，约 {delay:g} 秒后重试。")
        await self._sleep(delay)

    async def _provider_fault(self,exc,starting=False):
        reason,manual,restart=error_kind(exc)
        if manual and self._pause_for_input(reason):
            self.flow_state=None
            return restart
        try:
            if not manual and getattr(self.brain,"helium",None) is not None:
                # A failed ACP request must not retain an old pending conversation.
                await self.brain.helium._end_session()
            if (restart or starting) and getattr(self.brain,"external",None) is None:
                await self.brain.close()
        except (RuntimeError,OSError):
            pass
        await self._retry(reason,10. if manual or "频率" in reason else 1.)
        return restart

    def _record_receipt(self,decoded,s):
        r=decoded.get("receipt")
        if self.last_receipt_point is None or r not in ("confirmed","not-executed"):
            return
        self.pending_points.pop(self.last_receipt_point,None)
        self.receipt_tally["model-"+r]+=1
        self.last_receipt_point=next(reversed(self.pending_points),None)
        self.last_checked="模型从新画面确认了上一资源结果"
        self.log(self.last_checked)
    
    def _same_pending(self,pt):
        return any(max(abs(a-b) for a,b in zip(pt,old))<=15 for old in self.pending_points)

    async def run(self):
        self.end=float("inf")
        self._watch_game=False
        if self.dev.kind == "PC":
            issue = input_problem(self.dev.cam.h)
            if issue:
                self.outcome_code = "setup-admin"
                raise RuntimeError(issue)
        startup=True
        self.log("Turbo 纯点击 · "+MODEL_LABELS.get(self.o.model,"所选模型")+"；只由模型决定下一步")
        try:
            if self.dev.kind=="PC" and not self.dev.ready():
                # As in the original panel, Start is an explicit focus handoff.
                # In-run focus loss never forces foreground activation.
                self.dev.activate()
            while True:
                try:
                    if startup:
                        await self._next_ticket()
                        t=time.perf_counter()
                        try:
                            await self.cancellable(self.brain.start())
                        except (RuntimeError,OSError,TimeoutError) as exc:
                            self.verify()
                            await self._provider_fault(exc,starting=True)
                            continue
                        self.timing.add("provider_start",time.perf_counter()-t)
                        startup=False
                        self.tech=0
                    step_started=time.perf_counter()
                    frame=await self._observe()
                    if frame is None:
                        continue
                    cursor=self.dev.idle_token()
                    self.decisions+=1
                    t=time.perf_counter()
                    try:
                        result=await self._model_turn(frame)
                    except SteeringInterrupted:
                        self.discarded_decisions+=1
                        continue
                    except (RuntimeError,OSError,TimeoutError) as exc:
                        self.verify()
                        self._checkpoint()
                        self.timing.add("model_roundtrip_failed",time.perf_counter()-t)
                        startup=await self._provider_fault(exc)
                        continue
                    if result is None:
                        continue
                    raw,seconds,*_=result
                    self.timing.add("model_roundtrip",seconds)
                    helium=getattr(self.brain,"helium",None)
                    if hasattr(helium,"last_prepare_wait") and not getattr(helium,"pipeline",False):
                        self.timing.add("acp_prepare_wait",helium.last_prepare_wait)
                    self.timing.add("observe_to_decision",time.perf_counter()-step_started)
                    if isinstance(raw,dict) and str(raw.get("action","")).lower() in ("click","tap","点击","点按") and (
                        raw.get("intent") in (None,"","none") and not raw.get("purpose")
                    ):
                        raw={**raw,"intent":"navigate"}
                    decoded,invalid,normalized=parse_reply(raw)
                    if decoded is None or decoded.get("action") not in _ALLOWED:
                        self.last_feedback="上一条不是有效的单个点击或等待；请重新给下一步。"
                        await self._retry(REPLY.get(invalid,"模型没有返回受支持的普通动作"))
                        continue
                    self.tech=0
                    self.reply_normalized+=int(normalized)
                    action=decoded["action"]
                    reply=decoded.get("reply")
                    self._record_receipt(decoded,frame)
                    if action in ("WAIT_INPUT","STOP"):
                        if self._pause_for_input("模型需要中途指令",reply):
                            continue
                        self._state("retry",reply or "模型暂时没有下一步；可以继续等待。")
                        await self._sleep(2.)
                        continue
                    if reply:
                        if self._ticket is not None and self.steering.model_note(self._ticket.epoch,reply):
                            self.message("model",self._ticket.epoch,reply)
                        elif self.steering is None:
                            self.log("模型："+reply)
                    if action=="DONE":
                        self._checkpoint()
                        self.outcome_code="done-with-unconfirmed-receipt" if self.pending_points else "goal-complete"
                        self.log("模型判断目标已完成"+("；之前的普通资源结果仍未核验，没有重发。" if self.pending_points else "。"))
                        if not self.pending_points:
                            await self._learn_after_done()
                        return True
                    if action=="WAIT":
                        self.wait_counts["model-wait"]+=1
                        await self._sleep(.38)
                        continue
                    effect=decoded.get("effect","ordinary")
                    if effect in _DECLARED:
                        self.last_feedback="上一条属于"+_DECLARED[effect]+"，未点击；可改走普通操作或返回。"
                        self._state("sensitive",self.last_feedback)
                        await self._sleep(.85)
                        continue
                    pt=position(decoded)
                    if not(7<=pt[0]<954 and 38<=pt[1]<547) or (pt[0]<107 and pt[1]<90):
                        self.rejected["outside"]+=1
                        self.last_feedback="坐标不在可见游戏区；重新选游戏内坐标。"
                        await self._sleep(.35)
                        continue
                    if self._same_pending(pt):
                        self.rejected["previous-receipt"]+=1
                        self.last_feedback="同一个资源动作未确认，没有重发；可点击不同的普通控件。"
                        await self._sleep(.45)
                        continue
                    if not self.dev.ready() or cursor!=self.dev.idle_token():
                        self.wait_counts["manual-or-focus"]+=1
                        self._state("focus","检测到窗口或鼠标变化；旧决定未点，重新看游戏。")
                        await self._sleep(.12)
                        continue
                    target=Scene(frame.im,frame.page)
                    target.turbo_direct=True
                    target.add("Y","Turbo 普通游戏点击",pt)
                    stroke=target.controls["Y"]
                    try:
                        tap_started=time.perf_counter()
                        self._arm_input()
                        if self.steering is not None and not hasattr(self.dev,"input_commit"):
                            with self.steering.commit(self._ticket):
                                self.dev.tap(target,stroke,self.stop)
                        else:
                            self.dev.tap(target,stroke,self.stop)
                    except InputUncertain:
                        self.pending_points[pt]=True
                        self.last_receipt_point=pt
                        self.last_feedback="上一点击可能已经发出，请用新画面核实；程序不会重发。"
                        self.log(self.last_feedback)
                        self.verify()
                        continue
                    except (FrameGap,ActionStale,RuntimeError,OSError):
                        self.verify()
                        self._state("focus","窗口、鼠标或捕获状态变化；等所选游戏后重新观察。")
                        await self._sleep(.14)
                        continue
                    finally:
                        self._disarm_input()
                    end=time.perf_counter()
                    self.timing.add("input_preflight_and_click",end-tap_started)
                    self.timing.add("observe_to_tap_done",end-step_started)
                    self.taps+=1
                    self.pointer_taps+=1
                    self.show(target,"Y")
                    self.last_checked=f"已发送 {self.taps} 次普通游戏点击"
                    self.log(self.last_checked)
                    getattr(self.dev,"trace",lambda **_:None)(
                        event="model-pointer-sent",page=UNKNOWN,key="Y",reason="turbo-direct-window",
                    )
                    self.last_feedback=""
                    if effect=="ordinary-resource":
                        self.pending_points[pt]=True
                        self.last_receipt_point=pt
                except SteeringInterrupted:
                    # Keep resource accounting and fresh re-observation after F9.
                    self.verify()
                    await asyncio.sleep(.055)
                    continue
        except RuntimeError:
            if self.stop.is_set():
                self.outcome_code="user-stop"
                return False
            self.outcome_code="device-or-program"
            raise
        finally:
            self._disarm_input()
            await self.brain.close()
