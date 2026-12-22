"""Model is the primary game-window driver; OCR and macros are advisory tools."""
from collections import Counter, deque
import asyncio
import json
import time

from brain import MODEL_LABELS
from input_permissions import input_problem
from devices import ActionStale, FrameGap
from model_scope import DirectReader, REJECT, RESOURCE_KEYS, position, protect_position, recent
from drive_protocol import NAV_KEYS, REPLY, VisionReplyError, parse_reply
from gameplay_prompt import hint_safe
from scene import BLOCKED, Scene, TRANSITION, UNKNOWN, cv2, np, pilot, wait
from takeover import ResourceReceiptUnknown, Takeover
from steering import SteeringInterrupted


class FrameWaitExpired(RuntimeError):
    """No fresh capture before the bounded pause deadline."""


def progress_snapshot(scene):
    gray=cv2.cvtColor(scene.im[48:546, 20:940],cv2.COLOR_BGR2GRAY)
    thumb=cv2.resize(gray,(84,47),interpolation=cv2.INTER_AREA)
    return scene.page, scene.note, tuple(scene.controls), thumb


def same_progress(a,b):
    if a[:3]!=b[:3]:
        return False
    diff=cv2.absdiff(a[3],b[3])
    return float(diff.mean())<1.65 and np.mean(diff>=14)<.012


class ProgressWatch:
    """Bound failed transitions, not the number of normal operations."""
    def __init__(self):
        self.edges=deque(maxlen=12)
        self.unchanged=0

    def reset(self):
        self.edges.clear()
        self.unchanged=0

    def observe(self, old, new, location, intent):
        a,b=progress_snapshot(old),progress_snapshot(new)
        if same_progress(a,b):
            self.unchanged+=1
            if self.unchanged>=6:
                return "same-screen"
        else:
            self.unchanged=0
        if intent=="play":
            # Combat can legitimately alternate between the same views as turns
            # advance. Don't mistake that short sequence for a navigation loop.
            self.edges.clear()
            return None
        self.edges.append((a,b,location))
        recent=list(self.edges)
        for n in (2,3,4):
            if len(recent)<n*3:
                continue
            chunk=recent[-(n*3):]
            if all(
                z[2]==y[2] and same_progress(z[0],y[0]) and same_progress(z[1],y[1])
                for i,z in enumerate(chunk[n:])
                for y in (chunk[i % n],)
            ):
                return "route-loop"
        return None


class ModelLed(Takeover):
    def __init__(self, device, opts, stop=None, log=print, show=None, reader=None, brain=None, cloud_allowed=False, steering=None, message=None, playbook="", knowledge=None, turbo=None):
        super().__init__(device,opts,stop,log,show,reader or DirectReader(turbo=turbo),brain,cloud_allowed)
        self.turbo=turbo
        if hasattr(self.brain,"turbo_drive"):
            self.brain.turbo_drive=turbo is not None
        self._turbo_seen=set()
        self._turbo_pending=None
        self._turbo_receipts=Counter()
        self.pointer_taps=0
        self.rejected=Counter()
        self.inactive=Counter()
        self.memory=deque(maxlen=7)
        self.hint=""
        self.progress=ProgressWatch()
        self._watch_game=False
        self.last_reject=None
        self.last_confirm_gate=None
        self.retry_confirm=False
        self.last_turbo_gate=None
        self.reply_hint=None
        self.reply_normalized=0
        self._resource_sent=False
        self.steering=steering
        self.message=message or (lambda event, epoch, text: None)
        self._ticket=None
        self.discarded_decisions=0
        self.last_verified_page=UNKNOWN
        self.last_checked="尚未发送操作"
        self.frame_epoch=0
        self.frame_gaps=0
        self.loading_waits=0
        self.last_input_at=None
        self.loading_cap=(10.0,24.0)
        self.playbook=hint_safe(playbook)
        self.knowledge=knowledge
        self.knowledge_outcome=None

    def diagnostics(self):
        d=super().diagnostics()
        d.update(pointer_steps=self.pointer_taps,pointer_rejections=dict(self.rejected),
                 last_rejection=self.last_reject, reply_normalized=self.reply_normalized,
                 steer_discards=self.discarded_decisions, frame_gaps=self.frame_gaps, loading_waits=self.loading_waits)
        if self.turbo is not None:
            d["turbo_permissions"]={"ordinary_materials":self.turbo.materials,
                                    "natural_ap":self.turbo.ap,"free_rewards_and_dispatch":self.o.allow}
            d["turbo_receipts"]=dict(self._turbo_receipts)
            d["turbo_receipt_pending"]=self._turbo_pending is not None
        if self.last_confirm_gate is not None:
            d["last_confirm_gate"]=self.last_confirm_gate
        if self.last_turbo_gate is not None:
            d["last_turbo_gate"]=self.last_turbo_gate
        if self.knowledge_outcome is not None:
            d["operation_knowledge"]=self.knowledge_outcome
        return d

    def verify(self):
        super().verify()
        paused=self.steering is not None and self.steering.state()[0]!="running"
        if self._watch_game and not paused and not self.dev.ready():
            self.outcome_code="focus-lost"
            raise RuntimeError("游戏已关闭或离开前台；未发送下一步")

    def _checkpoint(self):
        if self.steering is None:
            return
        if self.dev.kind=="PC" and pilot.win32api.GetAsyncKeyState(0x78) & 0x8000:
            phase,_=self.steering.state()
            if phase!="editing":
                epoch=self.steering.pause()
                if epoch is not None:
                    self.message("hotkey",epoch,"")
        if not self.steering.current(self._ticket):
            raise SteeringInterrupted("旧决定未发送")

    async def _operator_ticket(self):
        if self.steering is None:
            return None
        while not self.stop.is_set():
            self.verify()
            phase, epoch=self.steering.state()
            ticket=self.steering.ticket(self.dev.ready())
            if ticket is not None:
                if phase=="waiting":
                    self.message("resumed",ticket.epoch,"已切回游戏，从新画面继续。")
                return ticket
            if phase=="closed":
                raise RuntimeError("本轮接管已关闭")
            await asyncio.sleep(.055)
        self.verify()

    def _pause_for_input(self, reason, detail=None):
        if self.steering is None:
            return False
        epoch=self.steering.pause(self._ticket)
        if epoch is None:
            return False
        self.message("stuck",epoch,
                     f"{reason}。最近观察：{self.last_verified_page}；{self.last_checked}。"
                     "可按 F9 提供下一步，或按 F8 结束。")
        if self.steering.model_note(epoch,detail):
            self.message("model",epoch,detail)
        return True

    def _arm_input(self):
        self._checkpoint()
        if self.steering is not None and hasattr(self.dev,"input_commit"):
            self.dev.input_checkpoint=self._checkpoint
            ticket=self._ticket
            self.dev.input_commit=lambda: self.steering.commit(ticket)

    def _disarm_input(self):
        if self.steering is not None and hasattr(self.dev,"input_commit"):
            self.dev.input_checkpoint=None
            self.dev.input_commit=None

    async def _settle_committed(self,s,k):
        recovering=False
        while True:
            try:
                if recovering:
                    await self.fresh_frame()
                return await self.settle(s,k)
            except FrameGap:
                recovering=True
            except SteeringInterrupted:
                # The original click was already sent. Validate the same
                # receipt after the person's pause, never send it a second time.
                self._ticket=await self._operator_ticket()
                recovering=True

    def buttons(self,s):
        controls=super().buttons(s)
        if self.turbo is not None and not self.turbo.ap:
            return {k:t for k,t in controls.items() if k not in ("Q","A")}
        return controls

    def can_use_daily(self,s):
        # Existing macro can use natural AP throughout; don't let it sidestep
        # the separate Turbo AP checkbox.
        return (self.turbo is None or self.turbo.ap) and super().can_use_daily(s)

    def _read_turbo_receipt(self, current, decision=None):
        pending=self._turbo_pending
        if pending is None:
            return
        before,charge,_=pending
        model=decision.get("receipt") if decision is not None else None
        local=self.turbo.receipt_verified(before,current,charge)
        if not local and model not in ("confirmed","not-executed"):
            return
        proof="local" if local else "model-observed" if model=="confirmed" else "model-not-executed"
        self._turbo_pending=None
        self._turbo_receipts[proof]+=1
        self.last_checked=(
            "上一资源步骤已由本机结果核实" if local else
            "模型从新画面判断上一资源步骤已执行" if model=="confirmed" else
            "模型从新画面判断上一资源步骤未执行"
        )
        self.memory.append(self.last_checked+"，不自动重发")
        self.log(self.last_checked)
        getattr(self.dev,"trace",lambda **_:None)(event="turbo-receipt-checked",page=current.page,key="Y",reason=proof)
        if local and self.knowledge is not None:
            self.knowledge.turbo_receipt(charge if isinstance(charge,str) else charge.kind)

    def _pending_blocks(self,point,commit):
        if self._turbo_pending is None:
            return False
        last_point=self._turbo_pending[2]
        return commit is not None or max(abs(a-b) for a,b in zip(point,last_point))<=24

    async def fresh_frame(self):
        since=None
        limit=None
        announced=False
        indicator=False
        try:
            while True:
                self._checkpoint()
                try:
                    s=self.frame()
                    if s.page!="正在下载资源":
                        if announced and self._ticket is not None:
                            self.message("frame-ready",self._ticket.epoch,"游戏已恢复，从当前新画面继续。")
                        if announced:
                            self.log("已收到可继续的游戏画面")
                        return s
                    indicator=True
                except FrameGap:
                    pass  # a callback lull is different from identical arriving pixels
                self.verify()
                self._checkpoint()
                if (validate:=getattr(self.dev,"validate_capture_wait",None)) is not None:
                    try:
                        validate()
                    except Exception:
                        self.outcome_code="device-read"
                        raise
                now=time.monotonic()
                if since is None:
                    since=now
                    self.frame_epoch+=1
                    self.frame_gaps+=1
                    long_load=(indicator or self.last_verified_page in (TRANSITION,"游戏资源下载")
                               or self._resource_sent or self._turbo_pending is not None
                               or self.last_input_at is not None and now-self.last_input_at<3)
                    limit=self.loading_cap[1 if long_load else 0]
                elif indicator:
                    limit=self.loading_cap[1]  # still bounded from the start
                if not announced:
                    announced=True
                    if self._ticket is not None:
                        self.message("frame-wait",self._ticket.epoch,
                                     "检测到游戏加载，暂不点击或请求模型。" if indicator else
                                     "等游戏给出新画面，这段时间不点击或请求模型。")
                    self.log("检测到游戏加载，等待完成" if indicator else "暂时没有新画面，等待游戏或捕获恢复")
                if now-since>=limit:
                    self.outcome_code="frame-wait-timeout"
                    raise FrameWaitExpired(
                        "等了 "+str(round(limit))+" 秒，游戏仍在加载" if indicator else
                        "等了 "+str(round(limit))+" 秒，游戏还没有新画面"
                    )
                delay=.26 if indicator else .055 if now-since<.65 else .14 if now-since<3 else .25
                await asyncio.sleep(delay)
        finally:
            if since is not None:
                self.timing.add("frame_wait",time.monotonic()-since)

    def frame(self):
        self._checkpoint()
        try:
            current=super().frame()
            self.last_verified_page=current.page
            self._checkpoint()
            return current
        except (SteeringInterrupted,FrameGap):
            raise
        except RuntimeError:
            if not self.stop.is_set() and self.outcome_code is None:
                self._checkpoint()
            if self.outcome_code is None:
                self.outcome_code="user-stop" if self.stop.is_set() else "device-read"
            raise

    def reject(self,s,reason,action=None,point=None):
        if self.knowledge is not None:
            self.knowledge.rejected(s.page,reason)
        self.rejected[reason]+=1
        self.last_reject=reason
        self.reply_hint=reason if reason in REPLY else None
        self.retry_confirm=reason=="confirm" and action is not None
        self.hint=REPLY[reason] if reason in REPLY else REJECT[reason]
        if self.retry_confirm:
            intent=action.get("intent")
            label=action.get("label","").casefold()
            self.last_confirm_gate={
                "reason":"undetermined-confirm-purpose",
                "proposed_intent":intent if intent in ("navigate","select","play","back","read") else "unknown",
                "label_class":"consent" if "同意" in label else "bare-confirm",
            }
            self.log("这一步跳过：确认按钮的实际用途不明，没有点。")
        elif reason=="resource" and action is not None and point is not None and self.turbo is not None and (
            detail:=self.turbo.reason_for_block(s,action,point)
        ):
            self.last_turbo_gate=detail
            self.hint={
                "ap-not-authorized":"看到了自然 AP 消耗，但本轮没勾选允许自然 AP",
                "materials-not-authorized":"看到了普通材料或金币消耗，但本轮没授权该资源",
                "resource-amount-or-balance-unverified":"该类资源已获准，但当前未核实具体消耗、余额或按钮用途",
                "ordinary-effect-unverified":"未核实这是普通战斗或强化操作，以及是否有消耗",
            }[detail]
            self.log(self.hint+"；没有点击，会继续找下一步")
        else:
            self.log(self.hint+"；没有点击，重新看画面")
        getattr(self.dev,"trace",lambda **_:None)(event="pointer-not-sent",page=s.page,key="Y",reason=reason)

    def repair_navigation(self,s):
        if not (self.reply_hint or self.retry_confirm):
            return {}
        return {
            k:t for k,t in self.buttons(s).items()
            if k in NAV_KEYS and not t.claim
        }

    def context(self,s,tools,nav=None):
        # Qwen's configured window is only 4096 tokens including the image.
        # Keep a conservative UTF-8 text budget; it is not a tokenizer count.
        parts=[]
        hints=self.knowledge.hints if self.knowledge is not None else ()
        knowledge_budget=self.knowledge.context_budget if hints else 0
        left=1660+knowledge_budget+(370 if self.turbo is not None else 0)

        def add(line, cap=None, truncate=False):
            nonlocal left
            limit=min(left-1, cap if cap is not None else left)
            if limit<=0:
                return
            raw=line.encode("utf-8")
            if len(raw)>limit:
                if not truncate:
                    return
                line=raw[:limit].decode("utf-8","ignore")
            parts.append(line)
            left-=len(line.encode("utf-8"))+1

        notes=list(self._ticket.notes) if self._ticket is not None else []
        if notes:
            prefix="本轮用户中途指令（按时间排序，冲突时最后一条优先）："
            while len(notes)>1 and len((prefix+json.dumps(notes,ensure_ascii=False)).encode("utf-8"))>1180:
                notes.pop(0)
            add(prefix+json.dumps(notes,ensure_ascii=False),1200,True)
        add("用户的目标："+self.o.goal,350 if notes else 660,True)
        if self._turbo_pending is not None:
            previous=self._turbo_pending[1]
            kind=previous if isinstance(previous,str) else previous.kind
            caption={"battle":"开始战斗/挑战","upgrade":"普通强化","sweep":"扫荡","ordinary":"普通游戏资源操作"}
            add("待核验：已提交"+caption.get(kind,"普通游戏资源操作")+"。看当前画面判断 receipt；不能重复同一击。"
                "没看到结算也可选择其他不消耗的操作继续观察，不用因为没看清就结束整个任务。")
        if self.retry_confirm:
            add("刚才跳过用途不明的「确认」。下一步 label 写出实际效果（如确认编成），"
                "资源说明要能从图中核实，不能只给「确认」换名。无明确效果就选可见的关闭、返回或其他路线。"
                "仍卡住就说明原因并等待指令。")
            if nav:
                add("本机已核实的返回也可用 NAVIGATE 和 key："+ "、".join(k+"="+t.label for k,t in nav.items())+"。")
        elif self.hint:
            add("上一步未点击："+self.hint+"。看当前新画面。")
        if tools:
            add("已获准资源工具："+ "、".join(k+"="+t.label for k,t in tools.items())+"。")
        if self.reply_hint:
            add("纠正这一项：单个 JSON。CLICK 要千分 x、y 和 intent；WAIT 等待；DONE 完成。")
            if nav:
                add("核实的返回路线可用 NAVIGATE 和 key："+ "、".join(k+"="+t.label for k,t in nav.items())+"。")
        if self._ticket is not None:
            for role,speech in reversed(self._ticket.dialogue):
                if role=="模型":
                    add("模型之前的话（只用于理解用户回复）："+speech,300,True)
                    break
        elif self.steering is None:
            add("此轮无中途输入面板，无法推进时选 STOP，不选 WAIT_INPUT。")
        if self.turbo is not None:
            add("Turbo：直接执行普通游戏确认、编成、战斗和已允许的普通资源操作。提交本次强化或开战时，用 CLICK + intent=play、写清动作。"
                +"普通强化材料/金币："+("已允许；" if self.turbo.materials else "未允许；")
                +"自然 AP："+("已允许。" if self.turbo.ap else "未允许。"))
        if self.playbook:
            add("用户预设的游戏背景/玩法（以最新中途指令、当前画面和安全规则为准）："+self.playbook)
        if hints:
            add("此模型的操作笔记（仅参考；以画面、用户指令和安全规则为准）：")
            for hint in hints:
                add("• "+hint)
        if self.can_use_daily(s):
            add("如果用户要做日常，可用 DAILY 子流程。")
        if s.page not in (UNKNOWN,TRANSITION):
            add("本机画面提示："+s.page+"；若不符，以图为准。")
        if not notes and self.goal_state.queue:
            add(self.goal_state.hint(s),220,True)
        if self.memory:
            add("最近操作："+"；".join(list(self.memory)[-5:]),280,True)
        if self.macro_summary:
            add("日常子流程结果："+self.macro_summary,200,True)
        return "\n".join(parts)

    def model_view(self,s):
        pic=s.picture(marked=False)
        frames=getattr(self.dev,"vision_history",None)
        if frames is None or s.page==BLOCKED or getattr(s,"risk_code",None):
            return pic
        return frames.bundle(pic,self.dev.observed_stamp)

    async def _prime_preview(self):
        """One local check overlaps model startup; clicks never use this frame."""
        observer=getattr(self.dev,"preview_classified",None)
        if observer is None or getattr(self.brain,"external",None) is not None:
            # DeepSeek session startup itself is immediate; the normal first
            # scan supplies privacy policy without a duplicate OCR pass.
            return
        until=time.monotonic()+.62
        while time.monotonic()<until and not self.stop.is_set():
            try:
                _,im=self.dev.preview_frame(None)
            except (RuntimeError,OSError):
                im=None
            if im is not None:
                t=time.perf_counter()
                try:
                    fresh=await asyncio.to_thread(self.reader.see,im,True)
                    observer(fresh)
                except Exception:
                    pass  # A local preview must never block the actual run.
                finally:
                    self.timing.add("preview_start_ocr",time.perf_counter()-t)
                return
            await asyncio.sleep(.07)

    def _summary_stopped(self):
        return self.stop.is_set() or bool(pilot.win32api.GetAsyncKeyState(0x77)&0x8000)

    async def _learn_after_done(self):
        if self.knowledge is None or not self.knowledge.active:
            return
        t=time.perf_counter()
        self._watch_game=False  # Game interaction has ended; focus isn't needed for text.
        if self.steering is not None:
            self.steering.close()

        async def once(coro):
            self.log("正在总结操作知识 · 只调用一次，不再操作游戏；F8 可取消总结")
            if self.steering is not None:
                self.message("knowledge-summary",self.steering.state()[1],"")
            return await self.cancellable(asyncio.wait_for(coro, timeout=23))

        try:
            result,added,corrected=await self.knowledge.finish(self.brain,once,self._summary_stopped)
        except Exception:
            result="stopped" if self._summary_stopped() else "unavailable"
            added=corrected=0
        finally:
            if self.knowledge.attempted:
                self.timing.add("knowledge_summary",time.perf_counter()-t)
        self.knowledge_outcome=result
        if result=="saved":
            self.log(f"操作知识已保存 · 新增 {added} 条，修正 {corrected} 条")
        elif result!="off":
            self.log("未更新操作知识 · "+{
                "no-evidence":"没有足够的已核实操作",
                "changed":"笔记已手动修改，保留当前版本",
                "stopped":"已取消总结",
                "no-update":"没有新的可核实知识",
                "invalid":"总结格式无效，不重试",
                "unavailable":"总结未完成，不重试；游戏任务结果保持不变",
            }[result])

    async def run(self):
        # This mode has no total decision, click or time ceiling. The parent
        # verifier still covers F8; individual model calls and resource receipts
        # keep their own timeouts.
        self.end=float("inf")
        if self.dev.kind == "PC":
            issue = input_problem(self.dev.cam.h)
            if issue:
                self.outcome_code = "setup-admin"
                raise RuntimeError(issue)
        started=time.perf_counter()
        try:
            try:
                # Let the existing camera feed begin locally while the model
                # loads. Await the one privacy check before sharing the reader.
                warm=asyncio.create_task(self._prime_preview())
                try:
                    await self.cancellable(self.brain.start())
                    self.timing.add("provider_start",time.perf_counter()-started)
                    await warm
                finally:
                    if not warm.done():
                        warm.cancel()
                        await asyncio.gather(warm,return_exceptions=True)
                    elif not warm.cancelled():
                        warm.exception()
            except Exception:
                self.outcome_code="user-stop" if self.stop.is_set() else "provider-start"
                raise
            provider=MODEL_LABELS.get(self.o.model,"所选模型")
            self.log(f"{'Turbo' if self.turbo is not None else '模型主控'} · {provider}，普通点击由模型直接选择")
            if self.dev.kind=="PC" and not self.dev.ready() and (
                self.steering is None or self.steering.state()[0]=="running"
            ):
                self.dev.activate()
                for _ in range(24):
                    if self.dev.ready():
                        break
                    wait(self.stop,.09)
            self._watch_game=True
            s=None
            last_epoch=None
            repeats=0
            waiting_since=None
            while True:
                try:
                    self._ticket=await self._operator_ticket()
                    epoch=self._ticket.epoch if self._ticket is not None else 0
                    if s is None or epoch!=last_epoch:
                        self.outcome_code=None
                        s=await self.fresh_frame()
                        last_epoch=epoch
                        self.progress.reset()
                        self.inactive.clear()
                        repeats=0
                        self.waits=0
                        waiting_since=None
                        self.outcome_code=None
                        self.hint=""
                        self.retry_confirm=False
                        self.reply_hint=None
                    self.verify()
                    if repeats>=6:
                        self.outcome_code="reply-unusable" if self.last_reject in REPLY else "no-executable-action"
                        detail="重看后仍无可执行动作："+(self.hint or "没有新的可行路线")
                        if self._pause_for_input(detail):
                            continue
                        raise RuntimeError(detail+"；停在当前画面")
                    self.goal_state.observe(s)
                    self._read_turbo_receipt(s)
                    options={k:t for k,t in self.buttons(s).items() if k in RESOURCE_KEYS}
                    nav=self.repair_navigation(s)
                    cursor=self.dev.idle_token()
                    observed_epoch=self.frame_epoch
                    issued=time.perf_counter()
                    self.decisions+=1
                    try:
                        raw,seconds,*_=await self.cancellable(
                            self.brain.next_game_step(self.model_view(s),self.context(s,options,nav))
                        )
                        self._checkpoint()
                        decoded,problem,normalized=parse_reply(raw)
                    except SteeringInterrupted:
                        self.discarded_decisions+=1
                        raise
                    except VisionReplyError as exc:
                        self._checkpoint()
                        decoded,problem,normalized=None,exc.code,False
                        seconds=time.perf_counter()-issued
                    except Exception:
                        self.timing.add("model_roundtrip_failed",time.perf_counter()-issued)
                        if not self.stop.is_set():
                            self._checkpoint()
                        if self.outcome_code is None:
                            self.outcome_code="user-stop" if self.stop.is_set() else "provider-call"
                        raise
                    self.verify()
                    self.timing.add("model_roundtrip",seconds)
                    if decoded is None:
                        self.reject(s,problem)
                        repeats+=1
                        s=await self.fresh_frame()
                        continue
                    if normalized:
                        self.reply_normalized+=1
                    kind=decoded["action"]
                    self._read_turbo_receipt(s,decoded)
                    reply=decoded.get("reply","")
                    if kind=="WAIT_INPUT":
                        if self._pause_for_input("模型正在等你的指令",reply):
                            continue
                        self.outcome_code="model-await-input"
                        raise RuntimeError("模型需要中途指令；当前设备不支持输入面板")
                    if kind=="STOP" and self._pause_for_input("模型暂时没有找到下一步",reply):
                        continue
                    if reply and self.steering is not None and self.steering.model_note(epoch,reply):
                        self.message("model",epoch,reply)
                    if kind=="DONE":
                        self._checkpoint()
                        if self._turbo_pending is not None:
                            self.log("模型判断目标完成，但上一资源动作仍未验证；没有重发。")
                            self.outcome_code="done-with-unconfirmed-receipt"
                            return True
                        self.outcome_code="goal-complete"
                        self.log("模型判断任务完成 · 停在当前画面")
                        await self._learn_after_done()
                        return True
                    if kind=="STOP":
                        self.outcome_code="model-stop"
                        raise RuntimeError("模型判断当前没有可继续的普通游戏操作；保留当前画面")
                    if kind=="WAIT":
                        if waiting_since is None:
                            waiting_since=time.monotonic()
                        if self.dev.kind!="回放":
                            wait(self.stop,.27)
                        after=await self.fresh_frame()
                        self.waits=self.waits+1 if same_progress(progress_snapshot(s),progress_snapshot(after)) else 0
                        if self.waits>=5 or time.monotonic()-waiting_since>=90:
                            self.outcome_code="waiting-without-change"
                            if self._pause_for_input("画面或流程持续没有推进"):
                                continue
                            raise RuntimeError("模型持续等待，仍没有继续操作；保留当前画面")
                        s=after
                        continue
                    self.waits=0
                    waiting_since=None
                    if cursor != self.dev.idle_token() or not self.dev.ready():
                        self.outcome_code="manual-or-focus"
                        raise RuntimeError("游戏离开前台或鼠标被手动接管；未发送本次操作")
                    self.verify()
                    if self._turbo_pending is not None and kind in ("DAILY","VERIFIED"):
                        self.reject(s,"previous-receipt")
                        repeats+=1
                        continue
                    if self.turbo is not None and kind in ("DAILY","VERIFIED") and decoded.get("effect") in ("payment","premium","account","unknown-charge"):
                        self.reject(s,"account" if decoded["effect"]=="account" else
                                    "resource" if decoded["effect"]=="unknown-charge" else "payment")
                        repeats+=1
                        continue
                    if kind=="DAILY":
                        if not self.can_use_daily(s):
                            self.reject(s,"no-route")
                            repeats+=1
                        else:
                            try:
                                self._arm_input()
                                self.macro_summary=self.daily_tool()
                            finally:
                                self._disarm_input()
                            self.memory.append("已执行日常工具，检查当前画面")
                            self.progress.reset()
                            self.reply_hint=None
                            self.hint=""
                            repeats=0
                        s=await self.fresh_frame()
                        continue

                    old=s
                    s=await self.fresh_frame()
                    if self.frame_epoch!=observed_epoch:
                        self.log("加载后重新观察，之前的点击计划已取消")
                        continue
                    charge=None
                    if kind=="VERIFIED":
                        k=decoded["key"]
                        tool=self.buttons(s).get(k)
                        previous=options.get(k)
                        if tool is None or previous is None or tool.xy!=previous.xy or old.page!=s.page:
                            self.reject(s,"no-route")
                            repeats+=1
                            continue
                        target=tool
                        target_scene=s
                        identity=self.ident(s,k)
                    else:
                        k="Y"
                        if kind=="NAVIGATE":
                            code=decoded["key"]
                            prior=nav.get(code)
                            found=self.repair_navigation(s).get(code)
                            if prior is None or found is None or prior.xy!=found.xy or old.page!=s.page:
                                self.reject(s,"no-route")
                                repeats+=1
                                continue
                            pt=found.xy
                            decoded={"intent":"back","label":found.label}
                        else:
                            pt=position(decoded)
                        why=protect_position(old,decoded,pt,turbo=self.turbo) or protect_position(s,decoded,pt,turbo=self.turbo)
                        if why is None and self.turbo is not None:
                            charge=self.turbo.charge_for(s,decoded,pt)
                            if charge!=self.turbo.charge_for(old,decoded,pt):
                                why="changed"
                            elif charge is not None and charge in self._turbo_seen:
                                why="later"
                            elif charge is None:
                                charge=self.turbo.committed_kind(s,decoded,pt)
                            if why is None and self._pending_blocks(pt,charge):
                                why="previous-receipt"
                        marker=(s.page,pt[0]//40,pt[1]//34)
                        if why is None and self.inactive[marker]>=2:
                            why="later"
                        if why is None and not recent(old.im,s.im,pt):
                            why="changed"
                        if why:
                            self.reject(s,why,decoded,pt)
                            repeats+=1
                            continue
                        target_scene=Scene(s.im,s.page,note=s.note)
                        target_scene.model_pointer=True
                        target_scene.add(k,"Turbo 普通游戏资源" if charge is not None else "普通游戏点击",pt)
                        target=target_scene.controls[k]

                    self.show(target_scene,k)
                    try:
                        t=time.perf_counter()
                        self._arm_input()
                        if self.steering is not None and not hasattr(self.dev,"input_commit"):
                            # The companion is supported only on PC and input-free replay.
                            with self.steering.commit(self._ticket):
                                self.dev.tap(target_scene,target,self.stop)
                        else:
                            self.dev.tap(target_scene,target,self.stop)
                        self.timing.add("input_preflight_and_click",time.perf_counter()-t)
                    except SteeringInterrupted:
                        raise
                    except FrameGap:
                        # PC.tap raises this only in the checks before mouse-down.
                        self.log("点击前游戏正在加载，没有发出这一击")
                        s=await self.fresh_frame()
                        continue
                    except ActionStale:
                        self.reject(s,"changed")
                        repeats+=1
                        s=await self.fresh_frame()
                        continue
                    except RuntimeError:
                        self.outcome_code="user-stop" if self.stop.is_set() else "device-input"
                        raise
                    finally:
                        self._disarm_input()
                    self.waits=0
                    self.hint=""
                    self.retry_confirm=False
                    self.reply_hint=None
                    repeats=0
                    self.taps+=1
                    self.last_input_at=time.monotonic()
                    if k=="Y":
                        self.pointer_taps+=1
                        self.last_checked=f"已发送 {self.taps} 步；最近一步是普通点击"
                        self.log(f"点击模型所选位置 · {pt[0]},{pt[1]}")
                        getattr(self.dev,"trace",lambda **_:None)(event="model-pointer-sent",page=s.page,key=k,reason="game-only")
                        if charge is not None:
                            if not isinstance(charge,str):
                                self._turbo_seen.add(charge)
                            self._turbo_pending=(s,charge,pt)
                            self.last_checked="普通资源动作已发送，正在从当前画面核对结果；没有重发"
                            self.log(self.last_checked)
                            self.progress.reset()
                            s=await self.fresh_frame()
                            self._read_turbo_receipt(s)
                            continue
                        after=await self.fresh_frame()
                        if self.knowledge is not None:
                            self.knowledge.moved(s,after,decoded["intent"],pt)
                        blocked=self.progress.observe(s,after,marker,decoded["intent"])
                        if blocked:
                            self.outcome_code=blocked
                            detail=("连续点击后界面没有推进" if blocked=="same-screen"
                                    else "多次走了同一段路线，没有观察到新进展")
                            if self._pause_for_input(detail):
                                continue
                            raise RuntimeError(detail+"；保留当前画面")
                        if self.progress.unchanged:
                            self.inactive[marker]+=1
                            self.memory.append("普通点击后，画面暂未明显改变")
                        else:
                            self.inactive.clear()
                            self.memory.append("模型点击后已看新画面"+("："+after.page if after.page!=UNKNOWN else ""))
                        s=after
                        continue

                    # A resource request never becomes a raw click. If sent and its
                    # receipt is missing, don't explore/cancel/duplicate blindly.
                    self.sent.add(identity)
                    if target.claim:
                        self.claims.add(s.page)
                    self._resource_sent=True
                    after,ok=await self._settle_committed(s,k)
                    if not ok:
                        raise RuntimeError("资源操作已发出但回执未确认，已经停止以避免重复")
                    self._resource_sent=False
                    if self.knowledge is not None:
                        self.knowledge.receipt(s.page,after.page,k)
                    self.last_checked=f"已发送 {self.taps} 步；最近一次资源回执已核实"
                    if k=="Q":
                        self.last_confirm=True
                        self.stage_id=s.note
                    if k=="A":
                        self.ap_rule=(s.ap-s.cost,s.cost)
                        self.last_confirm=False
                    self.memory.append("已核实资源步骤："+target.label+" → "+after.page)
                    self.progress.reset()
                    s=after
                except FrameWaitExpired as exc:
                    if self._resource_sent:
                        raise ResourceReceiptUnknown("长时间收不到新画面，已发资源操作的回执未确认，不会重发") from exc
                    if self._pause_for_input(str(exc)+"；可切回游戏后继续重试"):
                        s=None
                        continue
                    raise
                except SteeringInterrupted:
                    # Already sent steps/receipts remain accounted for; only
                    # pre-intervention decisions and their frames are abandoned.
                    s=None
                    self._disarm_input()
                    continue
        except Exception as exc:
            if self._resource_sent or isinstance(exc,ResourceReceiptUnknown):
                self.outcome_code="resource-receipt-unknown"
            elif self.stop.is_set():
                self.outcome_code="user-stop"
            elif self.outcome_code is None:
                self.outcome_code="program-error"
            raise
        finally:
            self._disarm_input()
            await self.brain.close()
            self.log(
                f"本轮 · {self.taps} 步已发送，{sum(self.rejected.values())} 步未发送，"
                f"{self.reply_normalized} 条回复已自动整理，{self.decisions} 次模型决策"
            )

