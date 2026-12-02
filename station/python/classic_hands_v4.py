"""Refine only the existing pose hand points; preserve the 33-point schema."""
import math
import numpy as np


class HandRefiner:
    def __init__(self):
        self.previous = {}
        self.confirmations = {}

    def apply(self, person_id, pose, details, now):
        out = pose.copy()
        sources = {}
        for side, elbow, wrist, tips in (('left',13,15,(17,19,21)), ('right',14,16,(18,20,22))):
            detail = next((d for d in details if d['kind'] == 'hand' and d['person_id'] == person_id
                           and d['part'] == side and len(d['points']) == 21), None)
            sources[side] = 'pose'
            if detail:
                for target, source in zip((wrist, *tips), (0,20,8,4)):
                    out[target,:2] = detail['points'][source][:2]
                sources[side] = detail.get('tracking','hand_refined')
            key = person_id, side
            if detail:
                seen,count=self.confirmations.get(key,(-1.,0))
                if sources[side]!='hand_tracked':
                    previous=self.previous.get(key)
                    continuous=count>=2 and previous and now-previous[0]<.45
                    count=count+1 if now-seen<.6 or continuous else 1
                    seen=now
                self.confirmations[key]=(seen,count)
                if count<2:sources[side]='hand_pending'
            else:
                self.confirmations.pop(key,None)
            previous = self.previous.get(key)
            if not detail:
                self.previous.pop(key,None)
                previous=None
            detected_wrist=out[wrist,:2].copy()
            recent=bool(detail and previous and now-previous[0]<.4)
            if recent:
                delta=np.linalg.norm((detected_wrist-previous[2])*[640,480])
                alpha=.25 if delta<4 else (.7 if delta<12 else 1.)
                out[wrist,:2]=previous[2]+alpha*(detected_wrist-previous[2])
            offsets = {}
            forearm = math.hypot((out[wrist,0]-out[elbow,0])*640, (out[wrist,1]-out[elbow,1])*480)
            for i in tips:
                if not detail and (out[i,3] < .3 or out[wrist,3] < .3):
                    continue
                offset = out[i,:2]-detected_wrist
                if not detail and math.hypot(offset[0]*640, offset[1]*480) > max(25, forearm*.9):
                    out[i,3] = 0
                    continue
                # Smooth local finger offsets; the wrist follows the current frame.
                if recent and i in previous[1]:
                    delta=np.linalg.norm((offset-previous[1][i])*[640,480])
                    alpha=.25 if delta<4 else (.7 if delta<12 else 1.)
                    offset = alpha*offset + (1-alpha)*previous[1][i]
                out[i,:2] = out[wrist,:2]+offset
                offsets[i] = offset
            if detail:self.previous[key] = now, offsets, out[wrist,:2].copy()
        self.previous = {key:value for key,value in self.previous.items() if now-value[0] < 2}
        self.confirmations={key:value for key,value in self.confirmations.items() if now-value[0]<2}
        return out, sources
