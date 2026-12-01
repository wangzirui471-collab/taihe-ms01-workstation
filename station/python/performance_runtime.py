"""Bounded hand refinement and responsive inference for the existing viewer."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError
import copy
import math
from collections import deque
from detail_geometry import square_box


class HandSchedule:
    def __init__(self,budget=1,global_every=4):
        self.budget=max(1,int(budget))
        self.global_every=max(2,int(global_every))
        self.frame=0
        self.clock=0
        self.served={}

    def mark(self,keys):
        for key in keys:
            self.clock+=1
            self.served[key]=self.clock

    def plan(self,keys):
        keys=sorted(set(keys))
        alive=set(keys)
        self.served={key:value for key,value in self.served.items() if key in alive}
        if not keys:return 'none',[]
        self.frame+=1
        if (self.frame-1)%self.global_every==0:return 'global',[]
        selected=sorted(keys,key=lambda key:(self.served.get(key,-1),key))[:self.budget]
        self.mark(selected)
        return 'roi',selected


class HandDetailCache:
    @staticmethod
    def trusted_side(key,detail):
        return detail.get('hand_side')==key[1] and detail.get('hand_side_score',0)>=.75

    def __init__(self,ttl=.3,max_shift=.08):
        self.ttl,self.max_shift=ttl,max_shift
        self.entries={}

    def scheduled_keys(self,anchors,now):
        observed={key for key,(stamp,detail,_) in self.entries.items()
                  if now-stamp<=self.ttl and self.trusted_side(key,detail)}
        keys=[]
        for pid,part,x,y,_ in anchors:
            key=pid,part
            duplicate=key not in observed and any((other,side) in observed and other==pid
                and side!=part and math.hypot(x-ox,y-oy)<.07 for other,side,ox,oy,_ in anchors)
            if not duplicate:keys.append(key)
        return keys

    def roi(self,people,key,width,height,now):
        entry=self.entries.get(key)
        if entry is None or now-entry[0]>self.ttl:return None
        poses={pid:arr for pid,arr,_ in people}
        if key[0] not in poses:return None
        arr=poses[key[0]];index=15 if key[1]=='left' else 16
        x,y=float(arr[index,0]),float(arr[index,1])
        if arr[index,3]<.3 or not(0<=x<=1 and 0<=y<=1):return None
        for pid,other in poses.items():
            for side,i in (('left',15),('right',16)):
                if ((pid,side)!=key and other[i,3]>=.3 and math.hypot(x-other[i,0],y-other[i,1])<.04
                        and (pid!=key[0] or not self.trusted_side(key,entry[1]))):
                    return None
        _,detail,old=entry;dx,dy=x-old[0],y-old[1]
        if math.hypot(dx,dy)>self.max_shift:return None
        xs=[(p[0]+dx)*width for p in detail['points']]
        ys=[(p[1]+dy)*height for p in detail['points']]
        return square_box((min(xs)+max(xs))/2,(min(ys)+max(ys))/2,
                          max(36,1.7*max(max(xs)-min(xs),max(ys)-min(ys))+10),width,height)

    def resolve(self,people,current,now,attempted=()):
        poses={pid:arr for pid,arr,_ in people}
        alive={(pid,side) for pid in poses for side in ('left','right')}
        wrists=[]
        for pid,arr in poses.items():
            for side,index in (('left',15),('right',16)):
                x,y=float(arr[index,0]),float(arr[index,1])
                if arr[index,3]>=.3 and 0<=x<=1 and 0<=y<=1:
                    wrists.append(((pid,side),x,y))
        crowded=set();foreign=set()
        for n,(key,x,y) in enumerate(wrists):
            for other,ox,oy in wrists[n+1:]:
                if math.hypot(x-ox,y-oy)<.04:
                    crowded.update((key,other))
                    if key[0]!=other[0]:foreign.update((key,other))
        semantic={key for key,(_,detail,_) in self.entries.items() if self.trusted_side(key,detail)}
        semantic.update((d['person_id'],d['part']) for d in current
                        if d['kind']=='hand' and self.trusted_side((d['person_id'],d['part']),d))
        def safe(key):return key not in crowded or (key in semantic and key not in foreign)
        self.entries={key:value for key,value in self.entries.items()
                      if key in alive and safe(key) and now-value[0]<=self.ttl}
        details=list(current)
        fresh=set()
        for detail in current:
            key=detail['person_id'],detail['part']
            if detail['kind']!='hand' or key not in alive:continue
            index=15 if key[1]=='left' else 16
            arr=poses[key[0]]
            if safe(key):
                self.entries[key]=(now,copy.deepcopy(detail),(float(arr[index,0]),float(arr[index,1])))
            fresh.add(key)
        # One failed ROI is not proof the hand disappeared. Keep the last real
        # observation only within the hard TTL and current wrist/crowding gates.
        for key,(observed,detail,old_wrist) in list(self.entries.items()):
            if key in fresh:continue
            index=15 if key[1]=='left' else 16
            arr=poses[key[0]]
            x,y=float(arr[index,0]),float(arr[index,1])
            dx,dy=x-old_wrist[0],y-old_wrist[1]
            if arr[index,3]<.3 or not(0<=x<=1 and 0<=y<=1) or math.hypot(dx,dy)>self.max_shift:
                self.entries.pop(key,None)
                continue
            tracked=copy.deepcopy(detail)
            tracked['points']=[[p[0]+dx,p[1]+dy,p[2]] for p in detail['points']]
            tracked['tracking']='hand_tracked'
            tracked['age_ms']=round((now-observed)*1000,1)
            tracked['source']='short_hand_tracking'
            details.append(tracked)
        return details


class ResponsiveInference:
    """Only one submitted frame at a time; the caller pumps UI while it runs."""
    def __init__(self):
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='ms01-inference')

    def call(self,function,*args,pump=None,**kwargs):
        future=self.executor.submit(function,*args,**kwargs)
        while True:
            try:return future.result(timeout=.003)
            except TimeoutError:
                if future.done():return future.result()
                if pump:pump()

    def close(self):self.executor.shutdown(wait=True,cancel_futures=True)
    def __enter__(self):return self
    def __exit__(self,*_):self.close()


class LivePreview:
    """Refresh current IR while one model job runs; never queue camera frames.

    Skeletons remain in their own pane and expire. They are not projected onto
    a newer image. FPS counts unique received frames, never imshow calls.
    """
    def __init__(self,fps=30,skeleton_ttl=.5):
        self.period=1/max(1,float(fps));self.next_at=0.
        self.skeleton_ttl=skeleton_ttl;self.frames=0;self.sequence=None
        self.times=deque(maxlen=90)

    def due(self,now):
        return now+1e-8>=self.next_at

    def observe(self,sequence,now):
        if sequence==self.sequence:return False
        self.next_at=now+self.period if now-self.next_at>self.period else self.next_at+self.period
        self.sequence=sequence;self.frames+=1;self.times.append(now)
        return True

    @property
    def fps(self):
        return ((len(self.times)-1)/(self.times[-1]-self.times[0])
                if len(self.times)>1 and self.times[-1]>self.times[0] else 0.)

    def compose(self,rgb,inferred_canvas,age,mirror=False):
        import numpy as np
        h,w=rgb.shape[:2]
        canvas=np.zeros_like(inferred_canvas) if inferred_canvas is not None else np.zeros((h+72,w*2,3),dtype='uint8')
        if inferred_canvas is not None and age<=self.skeleton_ttl:
            canvas[:,w:]=inferred_canvas[:,w:]
        canvas[32:32+h,:w]=rgb[:,::-1] if mirror else rgb
        return canvas
