"""Fish-specific proposals for a fixed front-glass camera."""
from pathlib import Path

import cv2
import numpy as np


def select_fish(boxes, scores, rivals, shape, water, upside_down):
    h, w = shape[:2]
    left, top, right, bottom = water
    candidates, confidence = [], []
    for (x, y, bw, bh), score, other in zip(boxes, scores, rivals):
        if score < .42 or score < other + .10:
            continue
        if upside_down:
            x, y = 1 - x, 1 - y
        if not (left < x < right and top < y < bottom):
            continue
        if not .002 < bw * bh < .42 or max(bw, bh) > .90:
            continue
        x1, y1 = max(left, x - bw/2), max(top, y - bh/2)
        x2, y2 = min(right, x + bw/2), min(bottom, y + bh/2)
        if (x2-x1)*(y2-y1) < .65*bw*bh:
            continue
        candidates.append([x1*w, y1*h, (x2-x1)*w, (y2-y1)*h])
        confidence.append(float(score))
    keep = list(cv2.dnn.NMSBoxes(candidates, confidence, .4, .4))
    xyxy = np.asarray(candidates, np.float32).reshape(-1, 4)[keep]
    xyxy[:, 2:] += xyxy[:, :2]
    return xyxy, np.asarray(confidence, np.float32)[keep]


def aquarium_detector(water, upside_down=False):
    import sys
    if sys.platform == "win32":
        # Nested lazy imports in Transformers can exhaust Windows' small main stack.
        import threading
        from concurrent.futures import ThreadPoolExecutor
        previous = threading.stack_size(16 * 1024 * 1024)
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(_load, water, upside_down).result()
        finally:
            threading.stack_size(previous)
    return _load(water, upside_down)


def _load(water, upside_down):
    import torch
    from transformers import AutoModelForZeroShotObjectDetection, AutoProcessor

    local = Path(__file__).parent / "models" / "grounding-dino-tiny"
    source = local if local.is_dir() else "IDEA-Research/grounding-dino-tiny"
    processor = AutoProcessor.from_pretrained(source)
    model = AutoModelForZeroShotObjectDetection.from_pretrained(
        source, use_safetensors=True).to("cuda" if torch.cuda.is_available() else "cpu").eval()
    prompt = "orange fish. grey fish. bubbles. aquarium equipment."
    if model.device.type == "cuda":
        torch.set_num_threads(min(2, torch.get_num_threads()))
    tokens = processor.tokenizer(prompt, return_special_tokens_mask=True)
    words = [i for i, (token, special) in enumerate(zip(tokens.input_ids, tokens.special_tokens_mask))
             if not special and token != processor.tokenizer.convert_tokens_to_ids(".")]

    @torch.inference_mode()
    def detect(frame):
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        if upside_down:
            rgb = cv2.flip(rgb, -1)
        inputs = processor(images=rgb, text=prompt, return_tensors="pt",
                           size={"shortest_edge": 448, "longest_edge": 704}).to(model.device)
        result = model(**inputs)
        scores = result.logits[0, :, words].sigmoid().cpu().numpy()
        # Require a fish token, not just a match on the colour of an object.
        return select_fish(result.pred_boxes[0].cpu().numpy(), scores[:, [1, 3]].max(axis=1),
                           scores[:, 4:].max(axis=1), frame.shape, water, upside_down)

    detect.activation = .41
    return detect
