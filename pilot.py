"""Local, window-scoped Phantom Parade navigation. No account or network access."""
import sys, ctypes, time, threading, re
from pathlib import Path
BASE=Path(__file__).resolve().parent
sys.path.insert(0,str(BASE/'lib'))
import cv2, numpy as np, win32gui as gui, win32process, win32api
from windows_capture import WindowsCapture
u=ctypes.windll.user32
def dpi():
    if not u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4)):
        raise RuntimeError('无法确认屏幕缩放')
def find():
    found=[]
    def visit(h,_):
        if gui.IsWindowVisible(h) and gui.GetClassName(h)=='UnityWndClass' and re.fullmatch(r'Jujutsukaisen Phantomparade [0-9.]+',gui.GetWindowText(h)):
            found.append(h)
    gui.EnumWindows(visit,None)
    if len(found)!=1: raise RuntimeError('需要一个可见的幻影夜行游戏窗口')
    return found[0]
names={'receipt':'领取道具回执','daily':'日常任务','home':'主界面','testframe':'新手介绍','novice':'新手任务','unknown':'未识别'}
with np.load(BASE/'anchors.npz') as z: anchors=dict(z)
def identify(gray):
    for page,n in [('receipt',3),('daily',4),('home',4),('novice',3),('testframe',2)]:
        points=[]; scores=[]
        for i in range(n):
            k=page+str(i)
            x,y=map(int,anchors[k+'xy']); a=anchors[k]; h,w=a.shape
            dx,dy=10,10
            roi=gray[y-dy:y+h+dy,x-dx:x+w+dx]
            _,v,_,(j,l)=cv2.minMaxLoc(cv2.matchTemplate(roi,a,cv2.TM_CCOEFF_NORMED))
            hit=roi[l:l+h,j:j+w]
            if v<.79 or abs(float(hit.mean()-a.mean()))>(56 if k=="home0" else 30): break
            points.append((x-dx+j+w//2,y-dy+l+h//2))
            scores.append(v)
        else:
            return page,min(scores),points[0 if page=='home' else 1]
    return 'unknown',0,None
class FrameGap(RuntimeError):
    """The selected game window is valid, but its camera hasn't delivered a new frame."""
class Camera:
    def __init__(self):
        dpi()
        self.h=find()
        self.pid=win32process.GetWindowThreadProcessId(self.h)[1]
        self.sample=None
        self.stream_closed=False
        self.cap=WindowsCapture(window_hwnd=self.h,cursor_capture=False,minimum_update_interval=100)
        @self.cap.event
        def on_frame_arrived(frame,control):
            if self.sample and time.monotonic()-self.sample[0]<.085:return
            bgr=cv2.cvtColor(frame.frame_buffer,cv2.COLOR_BGRA2BGR)
            self.sample=(time.monotonic(),bgr)
        @self.cap.event
        def on_closed():
            self.stream_closed=True
            self.sample=None
        self.handle=self.cap.start_free_threaded()
    def read(self,identify_page=True,max_age=.65):
        dpi()
        if not gui.IsWindow(self.h) or gui.IsIconic(self.h) or win32process.GetWindowThreadProcessId(self.h)[1]!=self.pid:
            raise RuntimeError('窗口关闭或最小化')
        if self.stream_closed:
            raise RuntimeError('游戏捕获已经关闭')
        _,_,cw,ch=gui.GetClientRect(self.h)
        if cw<=0 or ch<=0 or abs(cw/ch-16/9)>.015:
            raise RuntimeError('请用 16:9 窗口模式')
        s=self.sample
        if not s or (max_age is not None and time.monotonic()-s[0]>max_age):
            raise FrameGap('没有新画面')
        img=s[1];h,w=img.shape[:2]
        if not 0<=w-cw<=12 or not 0<=h-ch<110:
            raise RuntimeError('请用 16:9 窗口模式')
        left=(w-cw)//2;top=h-ch-left
        if top<0:raise RuntimeError('无法定位游戏区域')
        # Reference samples have a 2 px horizontal border and 45 px title bar.
        canvas=np.zeros((767,1284,3),np.uint8)
        canvas[45:765,2:1282]=cv2.resize(img[top:top+ch,left:left+cw],(1280,720))
        view=cv2.resize(canvas,(960,573),interpolation=cv2.INTER_AREA)
        page,score,point=identify(cv2.cvtColor(view,cv2.COLOR_BGR2GRAY)) if identify_page else ("unknown",0,None)
        xy=None
        if point:
            x,y=point
            xy=(round((x*1284/960-2)*cw/1280),round((y*767/573-45)*ch/720))
        return s[0],page,score,xy,view
    def close(self):
        if not self.handle.is_finished():self.handle.stop()
def abort(stop):
    if stop.is_set() or win32api.GetAsyncKeyState(0x77)&0x8000:
        stop.set()
        raise RuntimeError('用户已停止')
def stable(cam,stop,expect=None,limit=3):
    end=time.monotonic()+limit;prev=None;count=0;last=0
    while time.monotonic()<end:
        abort(stop)
        t,page,score,xy,_=cam.read()
        if t!=last:
            last=t
            if page in ('home','daily') and (expect is None or expect==page):
                count=count+1 if prev==(page,xy) else 1;prev=(page,xy)
                if count>=3:return page,xy
            else:count=0
        time.sleep(.035)
    raise RuntimeError('页面未按预期变化，停止且不重试')
def click(cam,page,xy,mode,stop):
    abort(stop)
    h=cam.h
    if mode not in ('background','foreground') or page not in ('daily','home'):raise RuntimeError('未准许的动作')
    if find()!=h:raise RuntimeError('窗口变化')
    _,now,confidence,target,_=cam.read()
    if now!=page or xy!=target or confidence<.81:raise RuntimeError('目标变化')
    x,y=xy
    _,_,w,hgt=gui.GetClientRect(h)
    if not ((page=='daily' and .36<x/w<.41 and .87<y/hgt<.93) or (page=='home' and .93<x/w<.97 and .29<y/hgt<.34)):
        raise RuntimeError('目标超出允许范围')
    if mode=='background':
        p=x|(y<<16)
        for msg,key in [(0x200,0),(0x201,1),(0x202,0)]:
            if not u.PostMessageW(h,msg,key,p):
                raise RuntimeError('窗口拒绝消息。请改用前台模式，若权限不同请检查客户端启动方式')
            time.sleep(.045)
    else:
        pt=gui.ClientToScreen(h,xy)
        def check():
            if gui.GetForegroundWindow()!=h or gui.WindowFromPoint(pt)!=h or gui.ClientToScreen(h,xy)!=pt:
                raise RuntimeError('游戏不在前台或被遮挡')
        check()
        if win32api.GetAsyncKeyState(1)&0x8000:raise RuntimeError('鼠标正在使用')
        win32api.SetCursorPos(pt);time.sleep(.12);check();abort(stop)
        _,new_page,new_score,new_xy,_=cam.read()
        if gui.GetCursorPos()!=pt or new_page!=page or new_score<.81 or new_xy!=xy:raise RuntimeError('鼠标或页面变化')
        check();abort(stop)
        win32api.mouse_event(2,0,0)
        try:time.sleep(.06)
        finally:win32api.mouse_event(4,0,0)
def navigate(cam,mode,stop,log):
    start,_=stable(cam,stop)
    route=['home','daily','home'] if start=='daily' else ['daily','home']
    for goal in route:
        page,xy=stable(cam,stop,start)
        log(names[page]+' → '+names[goal]+'  '+str(xy))
        click(cam,page,xy,mode,stop)
        stable(cam,stop,goal,5)
        log('已验证 · '+names[goal])
        start=goal
    log('巡检成功，已返回主界面')
if __name__=='__main__':
    cam=Camera()
    try:
        time.sleep(.9)
        print(cam.read()[1:4],flush=True)
        if '--check' in sys.argv:print(stable(cam,threading.Event()))
    finally:cam.close()
