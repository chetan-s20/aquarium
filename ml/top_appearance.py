"""Small supervised appearance model for the fixed overhead aquarium."""
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
MODEL = ROOT / "models" / "top_appearance.npz"
BASELINE = ROOT / "assets" / "top_appearance.npz"


def features(view, center, axis):
    """Aligned body patch: coarse shape, flank contrast and scale texture."""
    axis = np.asarray(axis, dtype=np.float32)
    normal = np.array([-axis[1], axis[0]])
    along, across = np.meshgrid(np.linspace(-25, 25, 25), np.linspace(-13, 13, 13))
    x = (center[0] + along*axis[0] + across*normal[0]).astype(np.float32)
    y = (center[1] + along*axis[1] + across*normal[1]).astype(np.float32)
    patch = cv2.remap(view, x, y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY).astype(np.float32)
    gray = (gray-gray.mean()) / max(8., float(gray.std()))
    # Both directions describe the same fish.
    gray = (gray + gray[::-1, ::-1])*.5
    texture = np.abs(cv2.Laplacian(gray, cv2.CV_32F))
    shape = cv2.resize(gray, (7, 5), interpolation=cv2.INTER_AREA).ravel()
    detail = cv2.resize(texture, (7, 5), interpolation=cv2.INTER_AREA).ravel()
    return np.concatenate((shape, detail)).astype(np.float32)


class Appearance:
    def __init__(self, path=None):
        path = path or (MODEL if MODEL.exists() else BASELINE)
        with np.load(path, allow_pickle=False) as bundle:
            self.mean = bundle["mean"]
            self.scale = bundle["scale"]
            self.weights = bundle["weights"]
            self.bias = float(bundle["bias"])

    def score(self, feature):
        z = np.dot((feature-self.mean)/self.scale, self.weights)+self.bias
        return float(1/(1+np.exp(-np.clip(z,-30,30))))
