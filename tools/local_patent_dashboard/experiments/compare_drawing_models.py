"""CPU-only raster benchmark on two supplied patent pages. See VISION_TRIAL.md."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import sys
import time

import pymupdf
from PIL import Image, ImageDraw, ImageFont
from rapidocr_onnxruntime import RapidOCR

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
from dashboard_documents import add_ocr_labels, render_for_ocr

# Manually transcribed from these pages rendered at 1.8x, before inference.
# Each occurrence counts separately. Figure numbers and page headers are excluded.
PAGES = [
    ('US10211630', 3, (1102, 1426), [
        ('110',385,241), ('102',291,260), ('104',237,534), ('106',323,735),
        ('111',441,728), ('108',671,735), ('112',782,742), ('120',222,792),
        ('122',303,868), ('124',287,932), ('126',349,932), ('128',356,1112),
        ('130',521,1115), ('132',663,1170), ('134',354,1222),
    ]),
    ('CN119853429A', 20, (1071, 1516), [
        ('1a',210,126), ('202',325,208), ('20',292,234), ('10',274,287),
        ('102',338,329), ('201',835,233), ('202',855,288), ('101',448,467),
        ('131',611,600), ('132',432,787), ('133',467,827), ('134',635,786),
        ('1a',294,983), ('101',568,956), ('10',270,1045), ('20',256,1084),
        ('131',330,1148), ('131',414,1250), ('131',611,1270), ('131',666,1238),
    ]),
]


def neural_labels(engine, pix):
    rows, _ = engine(pix.tobytes('png'), use_cls=False)
    labels = []
    for quad, raw, score in rows or []:
        text = raw.strip(' ()（）.,:;')
        if not re.fullmatch(r'\d{1,5}[a-zA-Z]?', text):
            continue
        xs, ys = zip(*quad)
        x, y = min(xs)/pix.width, min(ys)/pix.height
        if .1 < y < .95:
            labels.append({'text': text, 'box': [x, y, max(xs)/pix.width-x, max(ys)/pix.height-y]})
    return labels


def evaluate(labels, truth, size):
    # Exact text and center within 1.5% of page width and 1% of height.
    # Resolve competing predictions one-to-one, closest pair first.
    pairs = []
    for i, (text, x, y) in enumerate(truth):
        for j, label in enumerate(labels):
            if text != label['text']:
                continue
            bx, by, bw, bh = label['box']
            dx = (bx+bw/2-x/size[0])/.015
            dy = (by+bh/2-y/size[1])/.01
            if abs(dx) <= 1 and abs(dy) <= 1:
                pairs.append((math.hypot(dx, dy), i, j))
    hits, used = set(), set()
    for _, i, j in sorted(pairs):
        if i not in hits and j not in used:
            hits.add(i)
            used.add(j)
    return hits, used


def record(folder, name, method, pix, labels, truth, size, seconds):
    hits, used = evaluate(labels, truth or [], size)
    image = Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
    draw = ImageDraw.Draw(image)
    for j, label in enumerate(labels):
        x, y, w, h = label['box']
        rect = (x*pix.width, y*pix.height, (x+w)*pix.width, (y+h)*pix.height)
        color = 'green' if j in used else 'red'
        if truth is None:
            color = 'blue'
            draw.text((rect[0], max(0, rect[1]-20)), label['text'], fill=color,
                      font=ImageFont.load_default(size=18), stroke_width=1, stroke_fill='white')
        draw.rectangle(rect, outline=color, width=3)
    for i, (_, x, y) in enumerate(truth or []):
        if i not in hits:
            cx, cy = x*pix.width/size[0], y*pix.height/size[1]
            draw.ellipse((cx-14, cy-14, cx+14, cy+14), outline='orange', width=3)
    image.save(folder/f'{name}-{method}.png')
    if truth is None:
        return {'candidates': len(labels), 'seconds': round(seconds, 2), 'labels': labels}
    return {'hits': len(hits), 'total': len(truth), 'extra': len(labels)-len(used),
            'seconds': round(seconds, 2), 'missing': [t for i,t in enumerate(truth) if i not in hits],
            'labels': labels}


def suffix_control():
    """A generated control, separate from all real-page metrics."""
    image = Image.new('RGB', (960, 620), 'white')
    draw = ImageDraw.Draw(image)
    truth = []
    for row, font_size in enumerate((16, 24)):
        font = ImageFont.load_default(size=font_size)
        for col, text in enumerate(('116B', '118A', '118B', '122A', '122B', '120A', '120B', '102B')):
            x, y = 105 + (col % 4)*224, 102 + row*240 + (col//4)*110
            draw.text((x, y), text, font=font, fill='black')
            left, top, right, bottom = draw.textbbox((x, y), text, font=font)
            # Alternate separated leaders and leaders touching the glyph edge.
            gap = 0 if col%2 else 5
            draw.line([(right+gap, (top+bottom)//2), (right+28, bottom+20),
                       (right+36, bottom+20)], fill='black', width=2)
            truth.append((text, (left+right)/2, (top+bottom)/2))
    pix = pymupdf.Pixmap(pymupdf.csRGB, image.width, image.height, image.tobytes(), False)
    return pix, truth, image.size


def compare_page(engine, folder, key, pix, truth, size):
    results = {}
    for method in ('Tesseract', 'PP-OCRv4'):
        start = time.perf_counter()
        if method == 'Tesseract':
            labels = []
            add_ocr_labels(pix, labels)
        else:
            labels = neural_labels(engine, pix)
        stats = record(folder, key, method, pix, labels, truth, size, time.perf_counter()-start)
        results[method] = stats
        print(key, method, {k:v for k,v in stats.items() if k != 'labels'}, flush=True)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pdf-dir', type=Path, default=APP/'tests/fixtures/patents')
    parser.add_argument('--pdf', type=Path, help='Compare candidates on a local PDF instead of the benchmark')
    parser.add_argument('--page', type=int, help='One-based PDF page number for --pdf')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if (args.pdf is None) != (args.page is None):
        parser.error('--pdf and --page must be used together')
    args.output.mkdir(parents=True, exist_ok=True)
    os.environ['OMP_THREAD_LIMIT'] = '1'
    start = time.perf_counter()
    engine = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1, use_cls=False)
    results = {'model_load_seconds': round(time.perf_counter()-start, 2), 'pages': {}}
    if args.pdf:
        with pymupdf.open(args.pdf) as pdf:
            if not 1 <= args.page <= len(pdf):
                parser.error(f'page must be between 1 and {len(pdf)}')
            pix = render_for_ocr(pdf[args.page-1])
        key = f'{args.pdf.stem}-p{args.page}'
        results['pages'][key] = compare_page(engine, args.output, key, pix, None, (pix.width, pix.height))
    else:
        for patent, page, size, truth in PAGES:
            with pymupdf.open(args.pdf_dir/f'{patent}.pdf') as pdf:
                pix = render_for_ocr(pdf[page-1])
            key = f'{patent}-p{page}'
            results['pages'][key] = compare_page(engine, args.output, key, pix, truth, size)
        pix, truth, size = suffix_control()
        results['synthetic_suffix_control'] = compare_page(engine, args.output, 'synthetic-suffix', pix, truth, size)
    (args.output/'results.json').write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
