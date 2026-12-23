"""Fit the overhead appearance classifier on manually marked body patches."""
from pathlib import Path
import cv2
import numpy as np
from sklearn.linear_model import LogisticRegression
from top_calibration import water_view
from top_appearance import features, MODEL

DATA = Path(__file__).resolve().parents[1] / "data" / "overhead"
# Body centers and body-axis angles on the 288x360 contact sheet.
# The final clip is held out in its entirety.
MARKS = {
    "top-20261223-131142.mp4": [
        (180,150,149,90), (324,178,145,80), (468,174,150,90),
    ],
    "top-20261223-131242.mp4": [
        (36,156,140,90), (180,188,119,115), (324,171,142,93),
        (468,130,159,80), (612,155,150,90),
    ],
    "top-20261223-131342.mp4": [
        (36,141,143,90), (180,130,152,105), (324,153,145,105),
        (468,143,142,90), (612,145,139,105),
    ],
    "top-20261223-140940.mp4": [
        (180,136,265,35), (240,140,265,35), (300,145,290,145),
        (360,152,237,100),
    ],
    "top-20261223-141040.mp4": [
        (180,226,240,90), (360,146,153,30), (420,152,175,90),
    ],
}
# Fixed bubbles, gravel highlights, and probe area visible across these clips.
NEGATIVES = [(47,118),(49,185),(56,275),(144,309),(211,309),(248,310),(231,55)]
NEW_NEGATIVES = [(100,44),(94,73),(100,102),(55,150),(57,230),(58,302),(241,66)]


def dataset(names, augment):
    rng = np.random.default_rng(42)
    data, labels = [], []
    for name in names:
        cap = cv2.VideoCapture(str(DATA/name))
        for frame_id,x,y,angle in MARKS[name]:
            cap.set(cv2.CAP_PROP_POS_FRAMES,frame_id)
            ok,frame = cap.read()
            if not ok:
                continue
            view = water_view(frame)
            negatives = NEGATIVES + (NEW_NEGATIVES if "-14" in name else [])
            for px,py,deg,label in [(x,y,angle,1)]+[(a,b,angle,0) for a,b in negatives]:
                for _ in range(augment):
                    center = np.array([px,py])/1.5+rng.normal(0,2,2)
                    theta = np.radians(deg+rng.normal(0,8))
                    axis = [np.cos(theta),np.sin(theta)]
                    data.append(features(view,center,axis))
                    labels.append(label)
        cap.release()
    return np.asarray(data),np.asarray(labels)


if __name__ == "__main__":
    from sklearn.metrics import balanced_accuracy_score
    x,y=dataset(list(MARKS)[:-1],24)
    test,truth=dataset(list(MARKS)[-1:],1)
    mean=x.mean(axis=0)
    scale=np.maximum(x.std(axis=0),.08)
    model=LogisticRegression(C=.12,class_weight="balanced",max_iter=400)
    model.fit((x-mean)/scale,y)
    pred=model.predict((test-mean)/scale)
    print("train patches",len(y),"held-out patches",len(truth),
          "balanced accuracy",round(balanced_accuracy_score(truth,pred),3))
    print("held-out fish patches",int(((truth==1)&(pred==1)).sum()),"/",int((truth==1).sum()))
    MODEL.parent.mkdir(exist_ok=True)
    np.savez_compressed(MODEL,mean=mean,scale=scale,weights=model.coef_[0],bias=model.intercept_[0])
