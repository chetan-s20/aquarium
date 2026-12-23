"""Track every fish in a tank video and send each fish's positions to the dashboard.

    # recorded video of the tank (side view), positions every 5 s, results to API + CSV
    python ml/track_fish.py --source tank.mp4 --start 2026-11-19T06:00:00Z --tank tank-a \\
        --api http://127.0.0.1:8000 --csv tracks.csv --background empty_tank.jpg --max-fish 12
    # live camera 0
    python ml/track_fish.py --source 0 --tank tank-a --api http://127.0.0.1:8000 --background empty_tank.jpg

Pipeline (OpenCV + Roboflow `trackers`):
  1. find fish: difference from a photo of the EMPTY tank (--background, recommended) or a slowly
     learned background (MOG2). Plain MOG2 slowly "forgets" a fish that stops moving, so a sick fish
     resting on the bottom would vanish; the empty-tank photo avoids that.
  2. link detections frame to frame with ByteTrack (trackers.ByteTrackTracker).
  3. re-link: when ByteTrack loses a fish (crossing, hiding) and starts a new track, give it back to
     the nearest recently-lost fish, so one fish keeps one id. Never more than --max-fish fish.
  4. every --sample-every seconds, record x/y (0..1 of the water area), body size and colour.

Limits: identity can still swap when two similar fish cross. For identity guaranteed across
a whole day use TRex or idtracker.ai and post their per-fish trajectories to the same endpoint
(POST /tanks/{tank}/fish-positions). See docs/PLAN.md.
"""
import argparse
import csv
import json
import math
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2
import numpy as np
import supervision as sv
from trackers import ByteTrackTracker

sys.path.insert(0, str(Path(__file__).parent))
from vision import SCENE_CHANGE  # noqa: E402


def yolo_detector(weights: str, conf: float = 0.25):
    """Detector from trained YOLO weights: frame -> (xyxy boxes, confidences). See train_fish_detector.py."""
    from ultralytics import YOLO

    model = YOLO(weights)

    def detect(frame: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        boxes = model.predict(frame, conf=conf, verbose=False)[0].boxes
        return boxes.xyxy.cpu().numpy().astype(np.float32), boxes.conf.cpu().numpy().astype(np.float32)

    return detect


class FishTracker:
    def __init__(self, fps: float, max_fish: int = 50, min_area: int = 40, background: np.ndarray | None = None,
                 relink_seconds: float = 30.0, relink_distance: float = 0.25, detector=None):
        """detector: optional frame -> (xyxy, confidence), e.g. yolo_detector(); replaces background subtraction."""
        self.detector = detector
        self.fps = fps
        self.max_fish = max_fish
        self.min_area = min_area
        self.background = None if background is None else cv2.GaussianBlur(background, (5, 5), 0)
        self.mog = cv2.createBackgroundSubtractorMOG2(history=2000, varThreshold=25, detectShadows=False)
        self.kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        self.bytetrack = ByteTrackTracker(frame_rate=fps, lost_track_buffer=int(fps * 2),
                                          track_activation_threshold=getattr(detector, "activation", 0.5),
                                          minimum_consecutive_frames=2)
        self.relink_frames = relink_seconds * fps
        self.relink_distance = relink_distance
        self.track_to_fish: dict[int, str] = {}
        self.last: dict[str, dict] = {}  # fish key -> {frame, x, y, size, color}
        self.frame_no = 0

    def _mask(self, frame: np.ndarray) -> np.ndarray:
        blur = cv2.GaussianBlur(frame, (5, 5), 0)
        if self.background is not None:
            diff = cv2.cvtColor(cv2.absdiff(blur, self.background), cv2.COLOR_BGR2GRAY)
            _, mask = cv2.threshold(diff, 30, 255, cv2.THRESH_BINARY)
        else:
            mask = self.mog.apply(blur, learningRate=0.0005)
            if cv2.countNonZero(mask) > SCENE_CHANGE * mask.size:
                self.mog.apply(blur, learningRate=1.0)  # camera moved or light changed: start again from this view
                return np.zeros_like(mask)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, self.kernel)
        return cv2.morphologyEx(mask, cv2.MORPH_CLOSE, self.kernel)

    def _fish_for(self, tid: int, x: float, y: float) -> str | None:
        if tid in self.track_to_fish:
            return self.track_to_fish[tid]
        active = set(self.track_to_fish.values())
        lost = [k for k, v in self.last.items() if k not in active or self.frame_no - v["frame"] > 1]
        recent = [k for k in lost if self.frame_no - self.last[k]["frame"] <= self.relink_frames]
        pool = recent if len(self.last) < self.max_fish else lost  # tank full: must be a known fish
        best = min(pool, key=lambda k: math.hypot(self.last[k]["x"] - x, self.last[k]["y"] - y), default=None)
        if best is not None and (len(self.last) >= self.max_fish or
                                 math.hypot(self.last[best]["x"] - x, self.last[best]["y"] - y) <= self.relink_distance):
            key = best
        elif len(self.last) >= self.max_fish:
            return None  # every fish is already placed: an extra blob (reflection, split fish), not a new fish
        else:
            key = str(len(self.last) + 1)
        for old_tid, k in list(self.track_to_fish.items()):  # a fish has one live track at a time
            if k == key:
                del self.track_to_fish[old_tid]
        self.track_to_fish[tid] = key
        return key

    def update(self, frame: np.ndarray) -> dict[str, dict]:
        """Returns the fish seen in this frame: key -> {x, y, size, color}."""
        self.frame_no += 1
        h, w = frame.shape[:2]
        if self.detector is not None:
            mask = None
            xyxy, conf = self.detector(frame)
        else:
            mask = self._mask(frame)
            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            boxes = [cv2.boundingRect(c) for c in contours if cv2.contourArea(c) >= self.min_area]
            xyxy = np.array([[x, y, x + bw, y + bh] for x, y, bw, bh in boxes], dtype=np.float32).reshape(-1, 4)
            conf = np.ones(len(xyxy), np.float32)
        if not len(xyxy):
            self.bytetrack.update(sv.Detections.empty())
            return {}
        dets = sv.Detections(xyxy=xyxy, confidence=conf, class_id=np.zeros(len(xyxy), int))
        tracked = self.bytetrack.update(dets)
        seen = {}
        for (x1, y1, x2, y2), tid in zip(tracked.xyxy, tracked.tracker_id):
            if tid is None or tid < 0:
                continue
            cx, cy = (x1 + x2) / 2 / w, (y1 + y2) / 2 / h
            key = self._fish_for(int(tid), cx, cy)
            if key is None:
                continue
            roi = (slice(int(y1), int(y2) + 1), slice(int(x1), int(x2) + 1))
            b, g, r = cv2.mean(frame[roi], mask=None if mask is None else mask[roi])[:3]
            info = {"x": round(float(cx), 4), "y": round(float(cy), 4), "size": round(float(max(x2 - x1, y2 - y1) / w), 4),
                    "color": f"#{int(r):02x}{int(g):02x}{int(b):02x}", "frame": self.frame_no}
            self.last[key] = info
            seen[key] = info
        return seen


def post(api: str, key: str, tank: str, positions: list[dict]) -> bool:
    body = json.dumps({"positions": positions}).encode()
    req = urllib.request.Request(f"{api.rstrip('/')}/tanks/{tank}/fish-positions", body, method="POST",
                                 headers={"Content-Type": "application/json", "X-Device-Key": key})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            print(f"  sent {len(positions)} positions: {r.read().decode()}")
            return True
    except urllib.error.HTTPError as e:
        print(f"  API rejected batch: {e.code} {e.read().decode()[:300]}", file=sys.stderr)
        return 400 <= e.code < 500 and e.code not in (408, 429)
    except OSError as e:
        print(f"  API unreachable ({e})", file=sys.stderr)
    return False


def newest_frames(cap):
    """Drain MJPEG while inference or a network POST is busy. Never queue old positions."""
    from queue import Empty, Queue
    pending = Queue(maxsize=1)

    def read():
        try:
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                try:
                    pending.get_nowait()
                except Empty:
                    pass
                pending.put(frame)
        finally:
            pending.put(None)

    threading.Thread(target=read, daemon=True).start()
    return pending


def main():
    ap = argparse.ArgumentParser(description="Track individual fish (OpenCV + ByteTrack)")
    ap.add_argument("--source", required=True, help="video file, or camera index like 0")
    ap.add_argument("--tank", required=True, help="tank id in the dashboard, e.g. tank-a")
    ap.add_argument("--roi", help="water area in the frame as x,y,w,h pixels (default: whole frame)")
    ap.add_argument("--background", type=Path, help="photo of the EMPTY tank from the same camera (recommended)")
    ap.add_argument("--max-fish", type=int, default=50, help="how many fish are in the tank")
    ap.add_argument("--min-area", type=int, default=40, help="smallest blob (pixels) that counts as a fish")
    detectors = ap.add_mutually_exclusive_group()
    detectors.add_argument("--yolo", help="trained YOLO weights")
    detectors.add_argument("--aquarium", action="store_true", help="Grounding DINO fish detection")
    detectors.add_argument("--tank-heads", action="store_true", help="Four-fish front view, trained locally")
    detectors.add_argument("--overhead", action="store_true", help="Calibrated fixed top view of tank 1")
    ap.add_argument("--water", default="0,0,1,1", help="normalized left,top,right,bottom for --aquarium")
    ap.add_argument("--upside-down", action="store_true", help="rotate aquarium inference 180 degrees")
    ap.add_argument("--sample-every", type=float, default=5.0, help="seconds between stored positions")
    ap.add_argument("--start", help="ISO UTC time the video starts (files; default: file's modified time)")
    ap.add_argument("--csv", type=Path, help="also write positions here")
    ap.add_argument("--api", help="backend URL, e.g. http://127.0.0.1:8000")
    ap.add_argument("--device-key", default=os.environ.get("DEVICE_API_KEY", "dev-device-key-change-me"))
    ap.add_argument("--preview-port", type=int, help="serve the frames with every detected fish circled, to check detection (e.g. 8082)")
    args = ap.parse_args()
    detector = None
    heads = None
    if args.aquarium or args.tank_heads or args.overhead:
        water = tuple(map(float, args.water.split(",")))
        if len(water) != 4 or not (0 <= water[0] < water[2] <= 1 and 0 <= water[1] < water[3] <= 1):
            ap.error("invalid --water rectangle")
        if args.tank_heads or args.overhead:
            names = {}
            if args.api:
                try:
                    with urllib.request.urlopen(f"{args.api.rstrip('/')}/tanks/{args.tank}/fish", timeout=4) as r:
                        for item in json.load(r)["fish"]:
                            label = item["name"].removeprefix("Fish ")
                            if label.isdigit():
                                names[item["track_key"]] = label
                except (OSError, ValueError, KeyError):
                    print("Using local track IDs until next startup", file=sys.stderr)
            if args.overhead:
                from overhead import OverheadTracker
                heads = OverheadTracker(names=names)
            else:
                from tank_heads import HeadTracker
                heads = HeadTracker(water, names=names)
        else:
            from aquarium_detector import aquarium_detector
            detector = aquarium_detector(water, args.upside_down)
    elif args.yolo:
        detector = yolo_detector(args.yolo)

    preview = None
    if args.preview_port:
        from http.server import ThreadingHTTPServer

        from camera_stream import Latest, make_handler
        preview = Latest()
        server = ThreadingHTTPServer(("127.0.0.1", args.preview_port), make_handler(preview, f"/{args.tank}.mjpg"))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(f"detections: http://127.0.0.1:{args.preview_port}/{args.tank}.mjpg", flush=True)

    live = args.source.isdigit() or "://" in args.source  # camera index, or a stream from camera_stream.py
    cap = cv2.VideoCapture(int(args.source) if args.source.isdigit() else args.source)
    if not cap.isOpened():
        sys.exit(f"cannot open video source {args.source}")
    fps = cap.get(cv2.CAP_PROP_FPS)
    if not 1 <= fps <= 120:  # cameras and streams can report -1 or nonsense
        fps = 25.0
    if live:
        start = datetime.now(timezone.utc)
    elif args.start:
        start = datetime.fromisoformat(args.start.replace("Z", "+00:00")).astimezone(timezone.utc)
    else:
        start = datetime.fromtimestamp(Path(args.source).stat().st_mtime, timezone.utc)
    rx, ry, rw, rh = map(int, args.roi.split(",")) if args.roi else (0, 0, 0, 0)

    def crop(img):
        return img[ry:ry + rh, rx:rx + rw] if args.roi else img

    background = None
    if args.background:
        background = cv2.imdecode(np.fromfile(str(args.background), np.uint8), cv2.IMREAD_COLOR)
        if background is None:
            sys.exit(f"cannot read background image {args.background}")
        background = crop(background)

    tracker = FishTracker(fps, args.max_fish, args.min_area, background,
                          detector=detector)
    writer = None
    if args.csv:
        f = args.csv.open("w", newline="")
        writer = csv.writer(f)
        writer.writerow(["observed_at", "track_key", "x", "y", "size", "color_hex", "camera_view"])
    batch: list[dict] = []
    next_sample = 0.0
    frame_no = 0
    t0 = time.monotonic()
    pending = newest_frames(cap) if (args.aquarium or heads) and live else None
    while True:
        if pending is None:
            ok, frame = cap.read()
            if not ok:
                break
        else:
            frame = pending.get()
        if frame is None:
            break
        frame = crop(frame)
        if background is not None and frame.shape != background.shape:
            sys.exit("background photo must be the same size as the video frames (after --roi)")
        seconds = time.monotonic() - t0 if live else frame_no / fps
        now = datetime.now(timezone.utc) if live else start + timedelta(seconds=seconds)
        frame_no += 1
        if heads:
            shown, seen = heads.update(cv2.flip(frame, -1) if args.upside_down else frame, seconds)
            if preview:
                preview.put(cv2.imencode(".jpg", shown)[1].tobytes())
        else:
            seen = tracker.update(frame)
        if preview and not heads:
            shown = frame.copy()
            for key, p in seen.items():
                c = (int(p["x"] * shown.shape[1]), int(p["y"] * shown.shape[0]))
                cv2.circle(shown, c, max(10, int(p["size"] * shown.shape[1] / 2)), (0, 255, 255), 2)
                cv2.putText(shown, key, (c[0] + 8, c[1] - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 255), 2)
            if args.upside_down:
                shown = cv2.flip(shown, -1)
            preview.put(cv2.imencode(".jpg", shown)[1].tobytes())
        if seconds < next_sample:
            continue
        next_sample += args.sample_every
        for key, p in seen.items():
            x, y = p["x"], p["y"]
            if args.aquarium:
                left, top, right, bottom = water
                x = min(1, max(0, (x - left) / (right - left)))
                y = min(1, max(0, (y - top) / (bottom - top)))
                if args.upside_down:
                    x, y = 1 - x, 1 - y
            row = {"track_key": key, "observed_at": now.isoformat(), "x": x, "y": y,
                   "camera_view": "overhead" if args.overhead else "side",
                   "size": p["size"] or None, "color_hex": p["color"]}
            batch.append(row)
            if writer:
                writer.writerow([row["observed_at"], key, x, y, p["size"], p["color"], row["camera_view"]])
        if args.api and batch and (live or len(batch) >= 500):  # live: the dashboard shows fish within seconds
            if post(args.api, args.device_key, args.tank, batch):
                batch = []
            elif len(batch) > 10000:
                print("Offline position buffer full, dropping oldest samples", file=sys.stderr)
                batch = batch[-10000:]
    if args.api and batch:
        post(args.api, args.device_key, args.tank, batch)
    cap.release()
    print(f"done: {frame_no} frames, {len(heads.tracks if heads else tracker.last)} track IDs")


if __name__ == "__main__":
    main()
