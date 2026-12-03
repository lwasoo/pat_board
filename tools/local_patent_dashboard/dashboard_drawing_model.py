"""Offline CPU drawing-label detection; load the ONNX sessions on first use."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import re

_MODEL_WORKER = ThreadPoolExecutor(max_workers=1,thread_name_prefix='drawing-ocr')


@lru_cache(maxsize=1)
def drawing_engine():
    from rapidocr_onnxruntime import RapidOCR
    return RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1, use_cls=False)


def _drawing_text(image):
    rows, _ = drawing_engine()(image, use_cls=False)
    return rows or []


def drawing_text(image):
    # RapidOCR updates dimensions on the shared engine. A single worker also
    # lets Python drain native inference before exiting the HTTP service.
    return _MODEL_WORKER.submit(_drawing_text,image).result()


def neural_labels(pix):
    labels = []
    for quad, raw, score in drawing_text(pix.tobytes('png')):
        text = raw.strip(' ()（）.,:;')
        if not re.fullmatch(r'\d{1,5}[a-zA-Z]?', text):
            continue
        xs, ys = zip(*quad)
        x, y = min(xs)/pix.width, min(ys)/pix.height
        if .1 < y < .95:
            labels.append({'text': text, 'source': 'ppocr', 'confidence': round(100*score, 1),
                           'box': [x, y, max(xs)/pix.width-x, max(ys)/pix.height-y]})
    return labels
