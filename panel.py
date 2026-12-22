import sys,ctypes
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import pilot as p
admin=bool(ctypes.windll.shell32.IsUserAnAdmin())
import tkinter as tk
import threading,time,queue,re,sys
from PIL import Image,ImageTk
from datetime import datetime
p.dpi()
app=tk.Tk()
app.title('幻影夜行  ·  PC 助手')
app.geometry('570x780')
app.resizable(False,False)
bg='#121a26';panel='#1b2737';mint='#62dec1';white='#eff5ff';muted='#9cafc5'
app.configure(bg=bg)
def text(s,x,y,size=11,color=white,bold=False):
    v=tk.Label(app,text=s,bg=bg,fg=color,font=('Microsoft YaHei UI',size,'bold' if bold else 'normal'),anchor='w')
    v.place(x=x,y=y);return v
text('幻影夜行',24,16,17,white,True)
text('PC   /   本地助手     0.2',350,26,10,mint)
preview=tk.Label(app,bg=panel,fg=muted,text='连接游戏窗口中…')
preview.place(x=26,y=75,width=518,height=291)
status=text('准备识别',24,380,13,mint,True)
detail=text('待机   ·   点击执行后按所选模式运行',24,421,10,muted)
mode=tk.StringVar(value='inspect')
for x,value,label in [(23,'inspect','只巡检'),(173,'task','领任务'),(320,'all','领任务和礼物')]:
    tk.Radiobutton(app,text=label,variable=mode,value=value,bg=bg,fg=white,activebackground=bg,activeforeground=white,selectcolor=panel,font=('Microsoft YaHei UI',10)).place(x=x,y=462)
def button(label,x,width,action,color):
    b=tk.Button(app,text=label,bg=color,fg=bg,font=('Microsoft YaHei UI',11,'bold'),relief='flat',command=action,cursor='hand2')
    b.place(x=x,y=514,width=width,height=50);return b
events=queue.Queue()
stop=threading.Event();cam=None;busy=False;closing=False;lastpage=None
def log(msg):events.put(('log',msg))
def runner(camera,method):
    try:
        from rewards import Collector,wait
        bot=Collector(camera,stop,log)
        log('5 秒后开始，切到游戏，勿移动鼠标')
        wait(stop,5)
        if p.gui.GetForegroundWindow()!=camera.h:
            log('等待游戏前台，请切换到游戏')
            for _ in range(150):
                wait(stop,.1)
                if p.gui.GetForegroundWindow()==camera.h:break
        bot.run(allow=method!='inspect',gifts=method!='task')
    except Exception as e:log('已停止 · '+str(e))
    finally:events.put(('done',None))
def start():
    global busy
    if busy or not cam or closing:return
    if not admin:
        log('请右键「启动助手.cmd」选择以管理员身份运行，普通模式仅观察')
        return
    log('本轮 · '+{'inspect':'只巡检','task':'领任务','all':'领任务和礼物'}[mode.get()])
    busy=True;stop.clear();go.configure(state='disabled')
    app.iconify()
    p.u.SetForegroundWindow(cam.h)
    threading.Thread(target=runner,args=(cam,mode.get()),daemon=True).start()
def halt():
    stop.set()
    if not busy:log('当前仅观察，无操作待执行')
go=button('执行一轮' if admin else '仅观察 · 查看运行说明',26,321,start,mint)
button('停止  F8',361,183,halt,'#ffbda7')
console=tk.Text(app,bg=panel,fg=white,font=('Microsoft YaHei UI',9),wrap='char',relief='flat',padx=10,pady=6,state='disabled')
console.place(x=26,y=580,width=518,height=142)
text('简中 16:9 窗口  ·  领取会改变库存  ·  执行时请勿移动鼠标',23,732,9,muted)
ocrq=queue.Queue(maxsize=1)
def ocrworker():
    try:
        from rapidocr_onnxruntime import RapidOCR
        ocr=RapidOCR(intra_op_num_threads=2,inter_op_num_threads=1)
        while True:
            page,im=ocrq.get()
            crop=im[109:151,310:433] if page=='daily' else im[38:76,212:391]
            lines=ocr(p.cv2.resize(crop,None,fx=2,fy=2),use_cls=False)[0] or []
            ratio=re.search(r'\d+\s*/\s*\d+',' '.join(x[1] for x in lines))
            if ratio:events.put(('ocr',(page,ratio[0])))
    except Exception as e:log('OCR 暂不可用 '+str(e)[:60])
threading.Thread(target=ocrworker,daemon=True).start()
lastocr=0;retry=0
def tick():
    global cam,busy,lastpage,lastocr,retry
    if busy and p.win32api.GetAsyncKeyState(0x77)&0x8000:stop.set()
    while not events.empty():
        kind,msg=events.get()
        if kind=='done':
            busy=False;go.configure(state='normal');app.deiconify()
        elif kind=='ocr':
            if msg[0]==lastpage:detail.configure(text=('日常进度   ' if lastpage=='daily' else '体力 AP   ')+msg[1]+'      ·      只读识别')
        else:
            console.configure(state='normal')
            console.insert('end',datetime.now().strftime('%H:%M:%S')+'   '+msg+'\n');console.see('end')
            console.configure(state='disabled')
    if closing and not busy:
        if cam:cam.close()
        app.destroy();return
    try:
        now=time.monotonic()
        if cam is None:
            if now<retry:app.after(300,tick);return
            retry=now+3;cam=p.Camera()
        if not p.gui.IsWindow(cam.h) or cam.handle.is_finished():
            if not busy:cam.close();cam=None
            raise RuntimeError('等待游戏窗口')
        t,page,score,xy,im=cam.read()
        if page!=lastpage:
            log('识别到 '+p.names[page]);lastpage=page;lastocr=0
            detail.configure(text='可从回执继续，执行时会先确认 OK' if page=='receipt' else '待机时只观察   ·   领取会改变库存')
        status.configure(text=p.names[page]+('    ·    匹配 %.1f%%'%(score*100) if score else '    ·    等待文字识别'))
        if page in ('daily','home') and now-lastocr>5 and not ocrq.full():
            ocrq.put((page,im));lastocr=now
        tile=im[34:572,2:958].copy()
        tile[-19:,:280]=0
        if page=='home':
            x,y=xy;_,_,w,h=p.gui.GetClientRect(cam.h)
            p.cv2.circle(tile,(round(x*956/w),round(y*538/h)),21,(190,234,75),3)
        photo=ImageTk.PhotoImage(Image.fromarray(tile[:,:,::-1]).resize((518,291)))
        preview.configure(image=photo);preview.image=photo
        go.configure(state='normal' if not busy else 'disabled')
    except Exception as e:
        go.configure(state='disabled');status.configure(text=str(e)[:26]);lastpage=None
        preview.configure(image='',text='等待可用画面');detail.configure(text='仅观察')
    app.after(150,tick)
def quit_app():
    global closing
    closing=True;stop.set()
app.protocol('WM_DELETE_WINDOW',quit_app)
app.bind('<Escape>',lambda e:halt())
log('已准备，按 F8 停止。启动后 5 秒内切到游戏。' if admin else '普通权限仅观察。操作请右键启动助手.cmd，以管理员身份运行。')
tick()
if '--smoke' in sys.argv:app.after(3500,quit_app)
app.mainloop()
