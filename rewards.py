"""Bounded local collection of free task rewards and inbox gifts."""
import time,re
import pilot as p
from pilot import cv2,np
from rapidocr_onnxruntime import RapidOCR
TABS=['日常','普通','限时']
def wait(stop,seconds):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        p.abort(stop);time.sleep(.04)
def crop(im,x,y,w=35,h=13):
    return im[max(0,y-h):y+h,max(0,x-w):x+w]
def enabled(im,pt):
    if not pt:return False
    b,g,r=crop(im,*pt).mean((0,1))
    return r>166 and r-b>54 and r-g>36
class Screen:
    def __init__(self,im,ocr):
        self.im=im
        self.lines=[]
        for box,text,score in ocr(im,use_cls=False)[0] or []:
            x,y=np.mean(box,axis=0).round().astype(int)
            if y>35 and score>.75:self.lines.append((re.sub(r'\s','',text),int(x),int(y),score))
        self.title=' '.join(t for t,x,y,c in self.lines if 250<x<710 and 40<y<200)
        self.words=' '.join(t for t,x,y,c in self.lines if 100<x<860 and 45<y<535)
        self.anchor=p.identify(cv2.cvtColor(im,cv2.COLOR_BGR2GRAY))
        self.home=self.anchor[0]=='home'
        self.close=self.loc('关闭',200,740,365,552)
        self.claim=self.loc('一键领取|全部领取|批量领取|全部收取|一键收取',240,880,395,551)
        self.task=bool(self.loc('任务',405,550,40,99) and self.close and self.loc('日常',64,184,117,180))
        self.mail=bool(self.loc('礼物|礼物箱|礼物盒|礼物列表|礼物一览',305,650,38,105) and self.close)
        self.tab=None
        if self.task:
            for i,y in enumerate((151,220,289)):
                b,g,r=crop(im,130,y).mean((0,1))
                if r-b>34 and g-b>28:self.tab=i
        self.receipt=bool(self.loc('领取道具|获得道具|领取奖励|获得奖励|领取成功',315,645,41,105) and re.search('已领取|已获得|获得以下|领取成功',self.title) and self.loc('OK|确定|关闭',350,610,390,550))
        self.popup=self.receipt or bool(self.loc('获得道具|获得奖励|领取成功|领取完成|等级提升|等级上升',300,660,40,170) and self.loc('OK|确定|关闭',350,610,380,550))
        self.blocked=bool(re.search('消耗廻珠|消耗回珠|确认购买|付费|选择以下|自行选择|请选择|是否使用|确认消耗|充值|支付|前往商店|是否购买|购买确认|花费|兑换确认',self.words))
    def loc(self,pattern,x1,x2,y1,y2):
        hits=[(x,y) for t,x,y,c in self.lines if c>.86 and x1<x<x2 and y1<y<y2 and re.fullmatch(pattern,t)]
        return hits[0] if len(hits)==1 else None
    def badge(self,y):
        return next((t for t,x,v,c in self.lines if x>910 and abs(v-y)<11 and t.isdigit()),'—')
    def state(self):
        if self.blocked:return '需要人工处理'
        if self.home:return '主页'
        if self.task and self.tab!=None:return TABS[self.tab]
        if self.mail:return '礼物'
        if self.popup:return '奖励弹窗'
        return '未知页面'
class Collector:
    def __init__(self,cam,stop,log,debug=None):
        self.cam,self.stop,self.log,self.debug=cam,stop,log,debug
        self.ocr=RapidOCR(intra_op_num_threads=3,inter_op_num_threads=1)
        self.count=0
        self.deadline=time.monotonic()+160
    def guard(self):
        p.abort(self.stop)
        if time.monotonic()>self.deadline:raise RuntimeError('本轮超时')
        if p.gui.GetForegroundWindow()!=self.cam.h:raise RuntimeError('游戏失去前台')
    def scan(self):
        self.guard()
        im=self.cam.read()[4]
        s=Screen(im,self.ocr)
        self.guard()
        if self.debug:self.debug(self.count,s)
        if s.blocked:raise RuntimeError('出现确认或选择提示')
        return s
    def press(self,s,pt,label):
        self.guard()
        if not pt or self.count>=25:raise RuntimeError('找不到按钮或达到操作上限 '+label)
        x,y=pt;h=self.cam.h
        if p.find()!=h:raise RuntimeError('游戏窗口已更换')
        _,_,w,b=p.gui.GetClientRect(h)
        target=(round((x*1284/960-2)*w/1280),round((y*767/573-45)*b/720))
        point=p.gui.ClientToScreen(h,target)
        def check():
            self.guard()
            if p.gui.WindowFromPoint(point)!=h or p.gui.ClientToScreen(h,target)!=point:raise RuntimeError('目标被遮挡')
            now=self.cam.read()[4]
            for a,c in ((x,y),(480,68)) if not s.home else ((x,y),(754,423)):
                d=cv2.absdiff(crop(now,a,c),crop(s.im,a,c))
                if d.mean()>(32 if s.home else 19):raise RuntimeError('按钮或标题已变化')
        check()
        if p.win32api.GetAsyncKeyState(1)&0x8000:raise RuntimeError('正在使用鼠标')
        p.win32api.SetCursorPos(point)
        wait(self.stop,.13);check()
        if p.gui.GetCursorPos()!=point:raise RuntimeError('鼠标已移动')
        self.count+=1
        self.log('操作 '+label)
        p.win32api.mouse_event(2,0,0)
        try:time.sleep(.06)
        finally:p.win32api.mouse_event(4,0,0)
        wait(self.stop,.85)
        return self.after_click(s,label)
    def after_click(self,old,label):
        # A slow server can leave the original button enabled for several seconds.
        deadline=time.monotonic()+13
        while True:
            new=self.scan()
            if new.state()!='未知页面' and new.state()!=old.state():return new
            if new.state()=='未知页面' and '领取确认' in new.words:return new
            if time.monotonic()>=deadline:
                if new.state()==old.state() and label.endswith('一键领取') and new.claim and not enabled(new.im,new.claim):return new
                raise RuntimeError('未看到明确页面变化，已停止，不重试点击')
            wait(self.stop,.35)
    def dismiss(self,s):
        if not s.popup:raise RuntimeError('未识别回执')
        if s.receipt:
            items=[]
            for t,x,y,_ in s.lines:
                if 200<x<510 and 160<y<445:
                    amount=next((v.strip(chr(34)) for v,a,b,c in s.lines if 550<a<780 and abs(b-y)<14 and re.search(r'[xX×]\d+',v)),None)
                    if amount:items.append(t+amount)
            self.log('游戏回执 · '+('，'.join(items) or '领取成功'))
        return self.press(s,s.loc('OK|确定|关闭',350,610,380,550),'关闭奖励结果')
    def collect(self,s,name,allow):
        can=enabled(s.im,s.claim)
        self.log(name+(' · 可领取' if can else ' · 未检测到可用领取按钮'))
        if not can or not allow:return s
        s=self.press(s,s.claim,name+'一键领取')
        for _ in range(4):
            if s.state()==name:break
            if s.popup:s=self.dismiss(s)
            elif name=='礼物' and re.search('是否.*领取|一键领取确认|领取确认|全部领取确认',s.words) and s.loc('取消',200,485,280,548):
                s=self.press(s,s.loc('确定|确认|领取',490,730,280,548),'确认领取免费礼物')
            else:break
        if s.state()!=name:raise RuntimeError(name+'领取后出现未识别页面，保留现场')
        if not s.claim or enabled(s.im,s.claim):raise RuntimeError('未能确认按钮失效，未重复点击')
        self.log(name+' · 领取按钮已失效')
        return s
    def run(self,allow=False,gifts=True):
        s=self.scan()
        if s.receipt:s=self.dismiss(s)
        for _ in range(2):
            if s.home or s.mail or s.task:break
            wait(self.stop,.5)
            s=self.scan()
        if s.home:
            self.log('开始 · 任务 '+s.badge(175)+'  礼物 '+s.badge(104))
            s=self.press(s,s.loc('任务',875,947,199,238),'打开任务')
        if s.task:
            for i,name in enumerate(TABS):
                if not s.task or s.tab is None:raise RuntimeError('任务分类无法确认')
                if s.tab!=i:
                    y=151+i*69
                    s=self.press(s,s.loc(name,60,197,y-23,y+23),'切换'+name)
                if s.state()!=name:raise RuntimeError('未进入'+name)
                s=self.collect(s,name,allow)
            s=self.press(s,s.close,'关闭任务')
            if not s.home:raise RuntimeError('未回到主页')
        elif not (s.mail and gifts):raise RuntimeError('请从主页、任务或礼物列表启动')
        if gifts:
            if s.home:s=self.press(s,s.loc('礼物',875,947,129,168),'打开礼物')
            if not s.mail:raise RuntimeError('未识别礼物列表')
            s=self.collect(s,'礼物',allow)
            s=self.press(s,s.close,'关闭礼物')
        if not s.home:raise RuntimeError('未回到主页')
        self.log('结束 · 主页任务提示 '+s.badge(175)+'  礼物 '+s.badge(104))
