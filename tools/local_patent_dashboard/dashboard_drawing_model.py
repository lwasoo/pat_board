"""Offline CPU drawing-label detection; load the ONNX sessions on first use."""
from functools import lru_cache
import re


@lru_cache(maxsize=1)
def drawing_engine():
    from rapidocr_onnxruntime import RapidOCR
    return RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1, use_cls=False)


def neural_labels(pix):
    engine = drawing_engine()
    rows, _ = engine(pix.tobytes('png'), use_cls=False)
    labels = []
    for quad, raw, score in rows or []:
        text = raw.strip(' ()（）.,:;')
        if not re.fullmatch(r'\d{1,5}[a-zA-Z]?', text):
            continue
        xs, ys = zip(*quad)
        x, y = min(xs)/pix.width, min(ys)/pix.height
        if .1 < y < .95:
            labels.append({'text': text, 'source': 'ppocr', 'confidence': round(100*score, 1),
                           'box': [x, y, max(xs)/pix.width-x, max(ys)/pix.height-y]})
    return labels
