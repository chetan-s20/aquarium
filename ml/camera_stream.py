"""Share one tank camera: a live view for the dashboard and a feed for the fish scripts.

    python ml/camera_stream.py --source 1 --tank tank-1          # http://127.0.0.1:8081/tank-1.mjpg
    python ml/fish_activity.py --source http://127.0.0.1:8081/tank-1.mjpg --tank tank-1 --api http://127.0.0.1:8000
    python ml/track_fish.py --source http://127.0.0.1:8081/tank-1.mjpg --tank tank-1 --max-fish 6 --api http://127.0.0.1:8000

Windows lets only one program use a camera, so this script owns it and serves the frames as MJPEG:
browsers show it in a plain <img>, and OpenCV reads it like a camera. Each viewer gets the newest
frame and skips the ones it is too slow for, so a slow phone never holds up the trackers. If the
camera is busy (another app has it) or unplugged, it keeps retrying. The stream has no login:
keep the default --host 127.0.0.1 unless the farm network is trusted.
"""
import argparse
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2


class Latest:
    """The newest JPEG frame, shared by the camera thread and every viewer."""

    def __init__(self):
        self.jpeg = b""
        self.seq = 0
        self.cond = threading.Condition()

    def put(self, jpeg: bytes) -> None:
        with self.cond:
            self.jpeg, self.seq = jpeg, self.seq + 1
            self.cond.notify_all()

    def after(self, seq: int, timeout: float | None = None) -> tuple[int, bytes] | None:
        """The first frame newer than `seq`, waiting for it; None if none came within `timeout`."""
        with self.cond:
            if not self.cond.wait_for(lambda: self.seq > seq, timeout):
                return None
            return self.seq, self.jpeg


CAMERA_BACKENDS = {"auto": cv2.CAP_ANY, "dshow": cv2.CAP_DSHOW, "msmf": cv2.CAP_MSMF}


def probe_cameras(backend: int) -> None:
    """Preview each camera that delivers frames, using the same backend as streaming."""
    print("Close other camera apps. In each preview, press N for the next camera or Q to quit.", flush=True)
    found = False
    for index in range(10):
        print(f"Checking camera index {index}...", flush=True)
        cap = cv2.VideoCapture(index, backend)
        try:
            if not cap.isOpened():
                continue
            ok, frame = cap.read()
            if not ok:
                continue
            found = True
            title = f"Camera {index} ({cap.getBackendName()}) - N: next, Q: quit"
            try:
                while ok:
                    cv2.imshow(title, frame)
                    key = cv2.waitKey(30) & 0xFF
                    if key in (27, ord("q"), ord("Q")):
                        return
                    if key in (ord("n"), ord("N")) or cv2.getWindowProperty(title, cv2.WND_PROP_VISIBLE) < 1:
                        break
                    ok, frame = cap.read()
            finally:
                cv2.destroyAllWindows()
        finally:
            cap.release()
    if not found:
        print("No camera delivered frames for indexes 0 through 9 with this backend.", flush=True)


def capture(source: str, latest: Latest, quality: int = 90, *, backend: int = cv2.CAP_ANY) -> None:
    while True:
        cap = cv2.VideoCapture(int(source), backend) if source.isdigit() else cv2.VideoCapture(source)
        if cap.isOpened():
            print(f"Opened camera source {source} with {cap.getBackendName()}", flush=True)
        misses = 0
        while cap.isOpened() and misses < 50:
            ok, frame = cap.read()
            if not ok:
                misses += 1
                continue
            misses = 0
            ok, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
            if ok:
                latest.put(jpeg.tobytes())
        cap.release()
        print(f"camera {source} gives no frames (another app may be using it); retrying in 5 s", flush=True)
        time.sleep(5)


def make_handler(latest: Latest, path: str):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.split("?")[0] != path:
                self.send_error(404)
                return
            got = latest.after(0, timeout=5)
            if got is None:  # the dashboard shows "camera off" and tries again later
                self.send_error(503, "camera gives no frames")
                return
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                while True:
                    seq, jpeg = got
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n%b\r\n"
                                     % (len(jpeg), jpeg))
                    got = latest.after(seq)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass  # the viewer went away

        def log_message(self, *args):  # one line per viewer request would flood the console
            pass

    return Handler


def main() -> None:
    ap = argparse.ArgumentParser(description="Serve one tank camera as an MJPEG stream")
    ap.add_argument("--source", help="camera index like 1, or a video file")
    ap.add_argument("--tank", help="tank id; the stream is /<tank>.mjpg")
    ap.add_argument("--host", default="127.0.0.1", help="0.0.0.0 lets phones on the network watch (no login)")
    ap.add_argument("--port", type=int, default=8081)
    ap.add_argument("--backend", choices=CAMERA_BACKENDS, default="auto", help="OpenCV camera backend")
    ap.add_argument("--probe", action="store_true", help="Preview the camera indexes without starting a stream")
    args = ap.parse_args()
    backend = CAMERA_BACKENDS[args.backend]
    if args.probe:
        probe_cameras(backend)
        return
    if args.source is None or args.tank is None:
        ap.error("--source and --tank are required to stream")

    latest = Latest()
    threading.Thread(target=capture, args=(args.source, latest), kwargs={"backend": backend}, daemon=True).start()
    server = ThreadingHTTPServer((args.host, args.port), make_handler(latest, f"/{args.tank}.mjpg"))
    print(f"live view: http://{args.host}:{args.port}/{args.tank}.mjpg", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
