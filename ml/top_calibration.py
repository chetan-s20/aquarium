"""Calibrate the fixed overhead view from completed, stationary clips."""
from pathlib import Path
import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT/'ml/models/top_background.npz'
SIZE = (192,240)
# Inside the rim of tank 1, clockwise from the upper left.
CORNERS = np.float32([[69,0],[404,0],[459,479],[95,479]])
M = cv2.getPerspectiveTransform(CORNERS,np.float32([[0,0],[191,0],[191,239],[0,239]]))


def water_view(frame):
    return cv2.warpPerspective(cv2.resize(frame,(640,480)), M, SIZE)


def channels(view):
    b,g,r = cv2.split(cv2.GaussianBlur(view,(9,9),0).astype(np.float32))
    gray = .7*b+.3*g
    scale = max(20.,float(np.median(gray[30:200,30:160])))
    return gray*90/scale, (r-g)*90/scale


def calibrate(files, output=MODEL):
    samples = []
    for path in files:
        cap = cv2.VideoCapture(str(path))
        while True:
            for _ in range(11):
                cap.grab()
            ok, frame = cap.read()
            if not ok:
                break
            g, red = channels(water_view(frame))
            if np.mean(red>12)<.05 and 10 < np.std(g) < 60:
                samples.append(g)
        cap.release()
    if len(samples)<30:
        raise ValueError('Need at least 30 seconds of steady tank footage')
    # Ignore the brightest glare and the darkest moving silhouettes.
    bg = np.percentile(samples,82,axis=0).astype(np.float32)
    bg = cv2.GaussianBlur(np.clip(bg,62,102),(13,13),0)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(output,bg=bg)
    print(len(samples), 'calibration samples')


if __name__ == '__main__':
    import sys
    calibrate(sys.argv[1:])
