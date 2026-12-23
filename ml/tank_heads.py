"""Local four-fish tracker. Coordinates are in a stabilized front view."""
from dataclasses import dataclass
import cv2
import numpy as np
from scipy.optimize import linear_sum_assignment


class Stabilizer:
    """Match background corners to a reference, ignoring the usual swimming band."""
    def __init__(self):
        self.ref = None
        self.matrix = np.eye(2, 3, dtype=np.float32)
        self.misses = 0

    def apply(self, frame):
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        h, w = gray.shape
        if self.ref is None:
            mask = np.full_like(gray, 255)
            mask[int(.35*h):int(.68*h), int(.23*w):] = 0
            self.points = cv2.goodFeaturesToTrack(gray, 160, .012, 9, mask=mask)
            if self.points is not None:
                self.ref = gray
            return frame
        pts, good, err = cv2.calcOpticalFlowPyrLK(self.ref, gray, self.points, None)
        keep = ((good == 1) & (err < 25)).ravel()
        if keep.sum() >= 8:
            matrix, inliers = cv2.estimateAffinePartial2D(pts[keep], self.points[keep],
                                                          ransacReprojThreshold=3)
            corners = np.float32([[0,0],[w,0],[0,h],[w,h]])
            if (matrix is not None and inliers.sum() >= max(7, .45*keep.sum())
                    and np.max(np.abs(cv2.transform(corners[None],matrix)[0]-corners)
                               / [w,h]) < .13):
                self.matrix = matrix
                self.misses = 0
                return cv2.warpAffine(frame, self.matrix, (w, h))
        self.misses += 1
        if self.misses >= 6:
            self.ref = None
            self.misses = 0
        return frame


@dataclass
class Track:
    pos: np.ndarray
    velocity: np.ndarray
    patch: np.ndarray
    time: float
    hits: int = 1


def gravel_boundary(frame, water):
    """Refine the lower bound at the continuous dark gravel strip in the reference view."""
    left, top, right, bottom = water
    h,w = frame.shape[:2]
    strip = frame[:,int(w*(left+.03)):int(w*(right-.05))]
    dark = (cv2.cvtColor(strip,cv2.COLOR_BGR2GRAY)<40).mean(axis=1)
    rows = np.where((dark>.82) & (np.arange(h)>.47*h) & (np.arange(h)<bottom*h))[0]
    if rows.size:
        bottom = min(bottom, (rows[0]+14)/h)
    return left, top, right, bottom


class HeadTracker:
    def __init__(self, water, weights=None, names=None):
        from train_tank_heads import network, MODEL, torch
        from safetensors.torch import load_file
        torch.set_num_threads(2)
        self.model = network().eval()
        self.model.load_state_dict(load_file(str(weights or MODEL)))
        self.water = self.bounds = water
        self.names = names or {}
        self.tracks = {}
        self.stabilizer = Stabilizer()

    def detect(self, frame):
        import torch
        # Mirroring the view reduces bias toward a particular swimming direction.
        small = cv2.resize(frame, (320, 240))
        batch = np.stack([small, small[:, ::-1]])
        with torch.inference_mode():
            maps = self.model(torch.from_numpy(batch).permute(0,3,1,2).float()/127.5-1).sigmoid().numpy()
        maps = (maps[0] + np.roll(maps[1,:,:,::-1], 1, axis=2)) / 2
        left, top, right, bottom = self.water
        results = []
        for kind, heat in enumerate(maps):
            peaks = (heat == cv2.dilate(heat, np.ones((3,3), np.uint8))) & (heat > .33)
            for y, x in zip(*np.where(peaks)):
                if not (left < x/40 < right and top < y/30 < bottom):
                    continue
                region = heat[y-1:y+2, x-1:x+2]
                my, mx = np.indices(region.shape)
                pos = np.array([x-1+(mx*region).sum()/region.sum(),
                                y-1+(my*region).sum()/region.sum()]) / [40,30]
                patch = cv2.getRectSubPix(small, (32,24), tuple(pos*[320,240]))
                # Orange tracks require warm pixels, not just a model response.
                b, g, r = cv2.split(patch.astype(float))
                if kind and np.mean((r > b+20) & (r > g+10)) < .045:
                    continue
                desc = cv2.resize(patch,(6,4)).astype(float).ravel()/255
                results.append((heat[y,x],kind,pos,desc))
        selected = []
        for item in sorted(results, key=lambda a: -a[0]):
            if all(np.linalg.norm((item[2]-p[2])*[1,.75]) > .057 for p in selected):
                selected.append(item)
        return selected

    def match(self, detections, now):
        visible = {}
        for kind, keys in [(0, ('1','2','3')), (1, ('4',))]:
            candidates = [d for d in detections if d[1] == kind]
            if not candidates:
                continue
            costs = np.full((len(keys),len(candidates)), 10.)
            for i, key in enumerate(keys):
                old = self.tracks.get(key)
                for j, (score, _, pos, patch) in enumerate(candidates):
                    if old is None or now-old.time > 4:
                        if score >= .44:
                            costs[i,j] = .19 - .08*score
                        continue
                    dt = now-old.time
                    predicted = old.pos + old.velocity*min(.45,dt)
                    dist = np.linalg.norm((pos-predicted)*[1,.75])
                    if dist < min(.32,.085+.35*dt):
                        costs[i,j] = dist + .22*np.abs(old.patch-patch).mean() - .055*score
            for i,j in zip(*linear_sum_assignment(costs)):
                if costs[i,j] >= 1:
                    continue
                key = keys[i]
                score, _, pos, patch = candidates[j]
                old = self.tracks.get(key)
                if old is None or now-old.time > 4:
                    self.tracks[key] = Track(pos,np.zeros(2),patch,now)
                    continue
                dt = max(.02, now-old.time)
                velocity = .72*old.velocity+.28*np.clip((pos-old.pos)/dt,-.45,.45)
                hits = old.hits+1 if dt < .45 or old.hits >= 3 else 1
                self.tracks[key] = Track(.7*pos+.3*old.pos, velocity, .85*old.patch+.15*patch, now, hits)
                if hits >= 3:
                    visible[key] = self.tracks[key].pos
        return visible

    def update(self, frame, now):
        if self.stabilizer.ref is None:
            self.water = gravel_boundary(frame, self.bounds)
        frame = self.stabilizer.apply(frame)
        aligned = self.stabilizer.ref is not None and not self.stabilizer.misses
        visible = self.match(self.detect(frame), now) if aligned else {}
        left, top, right, bottom = self.water
        h,w = frame.shape[:2]
        seen = {}
        for key, pos in visible.items():
            px = tuple(pos*[w,h])
            b,g,r = cv2.mean(cv2.getRectSubPix(frame,(24,18),px))[:3]
            seen[key] = dict(x=float(np.clip((pos[0]-left)/(right-left),0,1)),
                             y=float(np.clip((pos[1]-top)/(bottom-top),0,1)),size=None,
                             color=f"#{int(r):02x}{int(g):02x}{int(b):02x}")
        for key, pos in visible.items():
            x,y = (pos*[w,h]).astype(int)
            color = [(255,220,60),(100,245,100),(255,135,230),(0,150,255)][int(key)-1]
            cv2.circle(frame,(x,y),21,color,2,cv2.LINE_AA)
            cv2.rectangle(frame,(x-10,y-44),(x+10,y-23),color,-1)
            cv2.putText(frame,self.names.get(key,key),(x-6,y-28),0,.53,(0,0,0),2,cv2.LINE_AA)
        lost = [self.names.get(k,k) for k,t in self.tracks.items()
                if k not in visible and t.hits>=3 and now-t.time<4]
        label = f'{len(seen)} visible' + ('    Lost sight of ' + ', '.join(lost) if lost else '')
        if not aligned:
            label = "Aligning camera"
        cv2.rectangle(frame,(8,8),(20+cv2.getTextSize(label,0,.54,1)[0][0],39),(26,30,32),-1)
        cv2.putText(frame,label,(15,29),0,.54,(255,255,255),1,cv2.LINE_AA)
        return frame, seen
