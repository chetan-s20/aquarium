"""Fish proposals and occlusion handling for the fixed overhead USB camera."""
from dataclasses import dataclass
import cv2
import numpy as np
from scipy.optimize import linear_sum_assignment
from top_calibration import MODEL, channels, water_view
from top_appearance import Appearance, BASELINE, MODEL as APPEARANCE_MODEL, features


def kernels():
    y,x = np.mgrid[-27:28,-27:28]
    for angle in np.arange(12)*np.pi/12:
        u = x*np.cos(angle)+y*np.sin(angle)
        v = y*np.cos(angle)-x*np.sin(angle)
        def band(offset):
            k = np.exp(-.5*((u/12)**2+((v-offset)/4)**2))
            return k/k.sum()
        yield (band(0)-.47*(band(14)+band(-14))).astype(np.float32)


KERNELS = list(kernels())


@dataclass
class Observation:
    pos: np.ndarray
    orange: bool
    confidence: float
    axis: np.ndarray
    appearance: np.ndarray


def detect(view, bg):
    gray, warm = channels(view)
    valid = np.zeros(gray.shape, np.uint8)
    valid[14:-10,17:-14] = 1
    valid[:57,114:155] = 0  # probe and clamp
    valid[:38,:100] = 0   # rim and the angled inlet's shadow
    # The inlet projects a diagonal stationary shadow across this corner.
    cv2.fillConvexPoly(valid, np.array([[0,0],[58,0],[86,72],[67,91],[0,31]],np.int32), 0)
    valid[:100,:33] = 0
    if np.mean(warm>10) > .06 or np.std(gray)<7:
        return []
    result = []
    amber = ((warm>9)&(valid>0)).astype(np.uint8)
    amber = cv2.morphologyEx(amber,cv2.MORPH_OPEN,np.ones((4,4),np.uint8))
    for cnt in sorted(cv2.findContours(amber,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0],
                      key=cv2.contourArea, reverse=True):
        area = cv2.contourArea(cnt)
        (_, _), sides, _ = cv2.minAreaRect(cnt)
        if not (160<area<1850 and 22<max(sides)<108 and max(sides)>1.45*min(sides)):
            continue
        mask = cv2.drawContours(np.zeros_like(valid),[cnt],0,1,-1)
        y,x = np.where(mask)
        pos = np.array([x.mean(),y.mean()])
        axis = np.linalg.eigh(np.cov([x,y]))[1][:,-1]
        result.append(Observation(pos,True,.96,axis,np.zeros(4)))
        break

    # Look for dark bodies with brighter water on their flanks in twelve orientations.
    # Cap highlights so a bubble or LED cannot create a high response on its own.
    dark = np.clip(.65*(90-gray)+.35*(bg-gray),-5,32)
    dark[warm>7] = 0
    peak = np.full(dark.shape, -np.inf, dtype=np.float32)
    orientations = np.zeros(dark.shape, dtype=np.uint8)
    for index, kernel in enumerate(KERNELS):
        response = cv2.filter2D(dark, -1, kernel)
        better = response > peak
        peak[better] = response[better]
        orientations[better] = index
    where = (peak==cv2.dilate(peak,np.ones((11,11),np.uint8))) & (peak>5.6) & (valid>0)
    for y,x in sorted(zip(*np.where(where)),key=lambda p:-peak[p]):
        angle = orientations[y,x]*np.pi/12
        axis = np.array([np.cos(angle),np.sin(angle)])
        pos = np.array([x,y],dtype=float)
        # Long vertical streaks along the right glass are reflections from the rim.
        if x > gray.shape[1]-22 and abs(axis[1]) > .88:
            continue
        line = np.rint(pos+np.arange(-18,19,3)[:,None]*axis).astype(int)
        if not ((line[:,0]>9)&(line[:,0]<184)&(line[:,1]>4)&(line[:,1]<237)).all():
            continue
        a,b = line.T
        # Bubble rings have compact, nearly white glints. Reject proposals
        # centred on them, while preserving dark bodies beneath adjacent bubbles.
        patch = view[max(0,y-8):y+9,max(0,x-8):x+9].astype(np.int16)
        bright = (patch.min(axis=2)>125) & (patch.max(axis=2)-patch.min(axis=2)<70)
        if bright.mean() > .075:
            continue
        depth = dark[b,a]
        if (depth>6).sum()<10 or np.median(depth)<10 or np.mean(valid[b,a])<.85:
            continue
        if any(np.linalg.norm(pos-t.pos)<16 or
               (not t.orange and abs(axis@t.axis)>.69 and
                abs((pos-t.pos)@np.array([-axis[1],axis[0]]))<13 and abs((pos-t.pos)@axis)<46)
               for t in result):
            continue
        side = np.rint(np.array([-axis[1],axis[0]])*14).astype(int)
        widths = []
        for sign in (-1,1):
            u,v = (line[3:-3]+sign*side).T
            widths.append(dark[v.clip(0,239),u.clip(0,191)].mean())
        # A shadow boundary has a dark flank on one side. A fish has a darker midline.
        if depth[3:-3].mean()-max(widths)<1.5 or np.max(gray[b,a])>128:
            continue
        appearance = np.array([depth.mean(),depth.std(),min(widths),max(widths)])/30
        confidence = min(.98,float(peak[y,x])/12)
        result.append(Observation(pos,False,confidence,axis,appearance))
    return result

@dataclass
class Identity:
    sample: Observation
    velocity: np.ndarray
    last: float
    hits: int
    confirmed: bool = False


class OverheadTracker:
    """IDs 1–3 are grey. Only direct, confirmed matches are published."""
    def __init__(self, names=None, background=None, use_appearance=True):
        self.names = names or {}
        if background is not None:
            self.bg = background
        elif MODEL.exists():
            with np.load(MODEL) as calibration:
                self.bg = calibration["bg"]
        else:
            self.bg = np.full((240, 192), 90, dtype=np.float32)
        self.tracks = {}
        self.previous = None
        self.appearance = Appearance() if use_appearance and (APPEARANCE_MODEL.exists() or BASELINE.exists()) else None

    def match(self, observations, now):
        visible = {}
        for orange, slots in ((True,['4']), (False,['1','2','3'])):
            found = [d for d in observations if d.orange == orange]
            active = [k for k in slots if k in self.tracks and
                      (self.tracks[k].confirmed or now-self.tracks[k].last < 12)]
            # Each identity can choose its own missed observation instead of stealing another fish.
            cost = np.full((len(active),len(found)+len(active)),1e4)
            for i,key in enumerate(active):
                old = self.tracks[key]
                dt = max(.001,now-old.last)
                cost[i,len(found)+i] = 1.05
                predicted = old.sample.pos+old.velocity*min(.65,dt)
                for j,d in enumerate(found):
                    distance = np.linalg.norm(predicted-d.pos)
                    gate = min(85,18+dt*65)
                    if distance>gate and not orange:
                        continue
                    angle = 1-abs(d.axis@old.sample.axis)
                    change = np.linalg.norm(old.sample.appearance-d.appearance)
                    if old.confirmed and dt > 12 and not orange and change > .25:
                        continue
                    cost[i,j] = (min(distance/gate,.7) if orange else
                                 distance/gate+.30*change+.26*angle+.13*(1-d.confidence))
            used = set()
            for i,j in zip(*linear_sum_assignment(cost)):
                if j>=len(found) or cost[i,j]>=1.05:
                    continue
                d = found[j]
                used.add(j)
                # One ambiguous silhouette between two predictions: keep both memories.
                alternatives = [l for l in range(len(active)) if l!=i and cost[l,j]<cost[i,j]+.12
                                and not np.any(np.delete(cost[l,:len(found)],j)<.85)]
                if alternatives and not orange:
                    continue
                key = active[i]
                track = self.tracks[key]
                dt = max(.02,now-track.last)
                if dt>.65:
                    track.velocity[:] = 0
                    track.hits = 0
                else:
                    velocity = np.clip((d.pos-track.sample.pos)/dt,-90,90)
                    track.velocity = .70*track.velocity+.30*velocity
                d.pos = .73*d.pos+.27*track.sample.pos if dt<.5 else d.pos
                d.appearance = .8*track.sample.appearance+.2*d.appearance
                track.sample, track.last = d,now
                track.hits += 1
                if track.hits >= (2 if orange else 4):
                    track.confirmed = True
                    visible[key] = d
            free = [k for k in slots if k not in active or
                    (not self.tracks[k].confirmed and now-self.tracks[k].last>.55)]
            for j,d in enumerate(found):
                if not free or j in used or d.confidence<.59:
                    continue
                if any(np.linalg.norm(d.pos-t.sample.pos)<15 for t in self.tracks.values()
                       if now-t.last<.45 and t.sample.orange==orange):
                    continue
                self.tracks[free.pop(0)] = Identity(d,np.zeros(2),now,1)
        return visible

    def update(self, frame, now):
        view = water_view(frame)
        smooth = view.astype(np.float32)
        if self.previous is not None:
            smooth = .55*smooth+.45*self.previous
        self.previous = smooth
        observations = detect(smooth.astype(np.uint8),self.bg)
        if self.appearance:
            supported = []
            for observation in observations:
                if observation.orange:
                    supported.append(observation)
                    continue
                descriptor = features(view, observation.pos, observation.axis)
                probability = self.appearance.score(descriptor)
                if probability < .10:
                    continue
                # The small training set provides supporting evidence, not a veto.
                observation.confidence = float(np.clip(
                    observation.confidence + .22*(probability-.5), 0, .99))
                observation.appearance = np.concatenate(
                    (observation.appearance, descriptor*.55/np.sqrt(descriptor.size)))
                supported.append(observation)
            observations = supported
            observations.sort(key=lambda observation: -observation.confidence)
        visible = self.match(observations,now)
        # Enlarge just the water, retain the original overhead orientation.
        canvas = cv2.resize(view,(384,480),interpolation=cv2.INTER_CUBIC)
        seen = {}
        for k,d in visible.items():
            x,y = d.pos
            b,g,r = cv2.mean(cv2.getRectSubPix(view,(9,9),(float(x),float(y))))[:3]
            seen[k] = dict(x=float(x/192), y=float(y/240), size=None,
                           color=f"#{int(r):02x}{int(g):02x}{int(b):02x}")
            pos = tuple(np.rint(d.pos*2).astype(int))
            color = [(245,228,55),(95,241,151),(244,140,252),(32,168,255)][int(k)-1]
            angle = np.degrees(np.arctan2(d.axis[1],d.axis[0]))
            cv2.ellipse(canvas,pos,(42,16),angle,0,360,color,2,cv2.LINE_AA)
            cv2.circle(canvas,pos,11,color,-1,cv2.LINE_AA)
            cv2.putText(canvas,self.names.get(k,k),(pos[0]-6,pos[1]+6),0,.55,(10,20,27),2,cv2.LINE_AA)
        panel = np.full((74,384,3),(30,23,15),np.uint8)
        cv2.putText(panel,f'TOP VIEW     {len(seen)} / 4 visible',(14,26),0,.59,(242,247,250),1,cv2.LINE_AA)
        missing = sorted(self.names.get(k,k) for k in ('1','2','3','4') if k not in visible)
        line = 'Out of sight    '+', '.join(missing) if missing else 'All four tracks visible'
        cv2.putText(panel,line,(14,54),0,.5,(194,181,159),1,cv2.LINE_AA)
        return np.vstack([canvas,panel]),seen
