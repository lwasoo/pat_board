"""Offline CPU drawing-label detection; load the ONNX sessions on first use."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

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
