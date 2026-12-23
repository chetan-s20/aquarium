"""Record the shared USB feed in one-minute files. Never overwrite old recordings."""
import shutil
import time
from pathlib import Path
import cv2

ROOT = Path(__file__).resolve().parents[1]/'data/overhead'
ROOT.mkdir(parents=True,exist_ok=True)
while shutil.disk_usage(ROOT).free > 10*1024**3 and not (ROOT/'STOP').exists():
    cap = cv2.VideoCapture('http://127.0.0.1:8081/tank-1.mjpg')
    if not cap.isOpened():
        time.sleep(3)
        continue
    try:
        while shutil.disk_usage(ROOT).free > 10*1024**3:
            path = ROOT/time.strftime('top-%Y%m%d-%H%M%S.mp4')
            if path.exists():
                break
            writer = None
            start = time.monotonic()
            n = 0
            try:
                while time.monotonic()-start < 60:
                    ok, frame = cap.read()
                    if not ok or (ROOT/'STOP').exists():
                        break
                    if writer is None:
                        writer = cv2.VideoWriter(str(path),cv2.VideoWriter_fourcc(*'mp4v'),12,frame.shape[1::-1])
                        if not writer.isOpened():
                            raise RuntimeError('Cannot open video writer')
                    if n <= (time.monotonic()-start)*12:
                        writer.write(frame)
                        n += 1
            finally:
                if writer is not None:
                    writer.release()
            print(path.name,n,flush=True)
            if not ok or (ROOT/'STOP').exists():
                break
    finally:
        cap.release()
    time.sleep(2)
