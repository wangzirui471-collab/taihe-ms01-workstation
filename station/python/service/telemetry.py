"""Frame rates and expiry of exported recognition data."""
import time
from collections import deque
from atomic_json import publish_json

class Rate:
    def __init__(self):self.values=deque(maxlen=90)
    def add(self,value,now):
        if not self.values or value!=self.values[-1][0]:self.values.append((value,now))
    def get(self,source=False,now=None):
        if len(self.values)<2:return 0.
        now=time.monotonic() if now is None else now
        if now-self.values[-1][1]>1:return 0.
        a,b=self.values[0],self.values[-1]
        return round(((b[0]-a[0]) if source else len(self.values)-1)/max(.0001,b[1]-a[1]),2)

def expire_keypoints(out,sid,sequence,result_at,now):
    if now-result_at<=.5:return False
    publish_json(out/'keypoints.json',dict(stale=True,session=sid,last_sequence=sequence,
        reason='result_expired_500ms',people=[],hands21=[]))
    return True

