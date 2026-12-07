"""Patent sections and figure links derived from a single local Word manuscript."""
import hashlib
from collections import OrderedDict
from io import BytesIO
import os
import re
import struct
import subprocess
import threading
import unicodedata

from patent_dashboard.reading.ocr import ocr_command, run_tesseract
from patent_dashboard.reading.drawing_model import drawing_text
from patent_dashboard.reading.patent_text import CLAIM_HEADING, parse_claims, part_references
from patent_dashboard.reading.word import read_word

CHAPTER = re.compile(r'^(?:技术领域|背景技术|发明内容|实用新型内容|附图说明|具体实施方式|'
                     r'CROSS-REFERENCE TO RELATED APPLICATIONS?|FIELD(?: OF THE INVENTION)?|'
                     r'TECHNICAL FIELD|BACKGROUND(?: OF THE INVENTION)?|SUMMARY(?: OF THE INVENTION)?|'
                     r'BRIEF DESCRIPTION OF (?:THE )?DRAWINGS|DETAILED DESCRIPTION(?: OF .+)?)$', re.I)
CLAIMS = re.compile(r'^(?:权\s*利\s*要\s*求\s*书?|claims?)\s*[:：]?$', re.I)
ABSTRACT = re.compile(r'^(?:说明书摘要|摘要(?:附图)?|abstract(?: of the disclosure)?)\s*[:：]?$', re.I)
DRAWINGS = re.compile(r'^(?:说明书附图|附图|(?:patent )?drawings)\s*[:：]?$', re.I)
FIG_PREFIX = r'(?:图\s*|\bfig(?:ure)?s?\.?\s*)'
FIG = re.compile(FIG_PREFIX + r'([0-9]{1,3}[A-Z]?)(?![A-Za-z0-9])', re.I)
FIG_CONTINUATION = re.compile(
    r'\s*(?P<separator>through\b|to\b|and\b|or\b|至|到|及|与|和|、|[,，/–—-])\s*'
    rf'(?P<mention>(?:{FIG_PREFIX})?(?P<number>[0-9]{{1,3}}[A-Z]?|[A-Z]))(?![A-Za-z0-9])', re.I)
FIG_RANGE = re.compile(r'(?:至|到|through|to|[-–—])', re.I)
CLAIM = re.compile(r'^(\d{1,3})\s*[、.．)）]\s*(?!\d)(\S.*)', re.S)
NUMBER = re.compile(r'^\s*([\[【]\s*\d+\s*[\]】])\s*')
COMPONENT_CODE = r'(?:[A-Z]{1,3}\d{1,4}[A-Z]?|[CIV](?:IN|OUT|REF|CC|DD)|CO)'
PART_KEY = re.compile(rf'(?:\d{{1,5}}[A-Z]?|{COMPONENT_CODE})', re.I)
PART = re.compile(rf'(?<![A-Za-z0-9.]){PART_KEY.pattern}(?![A-Za-z0-9]|\.\d)', re.I)
NON_COMPONENT = re.compile(r'权利要求\s*$|(?:\b(?:claims?|embodiments?|pages?|sheets?)\s*)$', re.I)
UNIT = re.compile(r'\s*(?:[%％°]|[mk]?(?:Hz|V|A|Ω)\b|mm\b|年|月|日)', re.I)
ENGINE_SLOTS = threading.BoundedSemaphore(2)
DOCUMENT_CACHE = OrderedDict()
DOCUMENT_LOCK = threading.Lock()
DOCUMENT_CACHE_BYTES = 96 * 1024 * 1024
LABEL_CACHE = OrderedDict()
LABEL_LOCK = threading.Lock()


def drawing_sheets(rows):
    captions = [(i, FIG.fullmatch(r.text)) for i, r in enumerate(rows) if FIG.fullmatch(r.text)]
    heading = next((i for i, r in enumerate(rows) if DRAWINGS.fullmatch(r.text)), None)
    if not captions:
        start = heading if heading is not None else len(rows)
        figures = [{'key':f'asset-{i}', 'label':f'附图 {n}', 'images':r.images}
                   for n, (i, r) in enumerate(((i, r) for i, r in enumerate(rows) if r.images), 1)]
        return start, figures
    first = captions[0][0]
    start = heading if heading is not None and heading < first else first
    if start == first:
        while start and not rows[start-1].text:
            start -= 1
    # A drawing section typically uses either preceding or following captions
    # throughout. The first caption's leading images identify that order.
    before = any(r.images for r in rows[start:first+1])
    figures = []
    for n, (i, match) in enumerate(captions):
        left = (captions[n-1][0]+1 if n else start) if before else i
        right = i+1 if before else (captions[n+1][0] if n+1 < len(captions) else len(rows))
        images = tuple(dict.fromkeys(asset for row in rows[left:right] for asset in row.images))
        figures.append({'key':match[1].upper(), 'label':rows[i].text, 'images':images})
    return start, figures


def split_sections(rows):
    drawing_start, figures = drawing_sheets(rows)
    source = [(i,r) for i,r in enumerate(rows[:drawing_start]) if r.text]
    heading = next((n for n, (_,r) in enumerate(source) if CLAIMS.fullmatch(r.text) or
                    CLAIM_HEADING.fullmatch(r.text)), None)
    if heading is None:
        # Older CN Word templates may place the claims heading in a page header.
        implicit = next((n for n, (_,r) in enumerate(source)
                         if re.match(r'^1\s*[、.．]\s*(?:一种|一项)', r.text)
                         and any(CHAPTER.fullmatch(p.text) for _,p in source[n+1:])), None)
        claim_start = implicit if implicit is not None else len(source)
    else:
        claim_start = heading+1
    claim_end = next((n for n in range(claim_start,len(source))
                      if CHAPTER.fullmatch(source[n][1].text) or ABSTRACT.fullmatch(source[n][1].text) or
                      re.fullmatch(r'说\s*明\s*书',source[n][1].text)), len(source))
    # CN titles immediately before 技术领域 are part of the specification.
    if (claim_end > claim_start and claim_end < len(source) and source[claim_end][1].text == '技术领域'
            and re.fullmatch(r'一种[^。；，]{2,90}', source[claim_end-1][1].text)):
        claim_end -= 1
    earlier = source[:heading] if heading is not None else source[:claim_start] if claim_start == len(source) else []
    later = source[claim_end:] if claim_end < len(source) and not ABSTRACT.fullmatch(source[claim_end][1].text) else []
    return source[claim_start:claim_end], earlier+later, figures


def grouped_claims(rows):
    groups = []
    for i, row in rows:
        match = CLAIM.match(row.text)
        if match is None and row.number and not NUMBER.match(row.number):
            match = CLAIM.match(f'{row.number} {row.text}')
        if match:
            number = int(match[1])
            if not groups or number > groups[-1]['number']:
                groups.append({'number':number, 'paragraphs':[(i, row, match[2])]})
                continue
        if groups:
            groups[-1]['paragraphs'].append((i, row, row.text))
    for group in groups:
        text = '\n'.join(t for _,_,t in group['paragraphs'])
        info = parse_claims(f"{group['number']}. {text}")
        group.update(kind=info[0]['kind'] if info else 'independent',
                     dependencies=info[0]['dependencies'] if info else [])
        if re.match(r'^\(?\s*(?:cancelled|canceled|withdrawn|删除|取消)\s*\)?\s*[。.]?$', text, re.I):
            group['kind'] = 'canceled'
    return groups


def figure_references(text, keys):
    """Recognize explicit captions and abbreviations such as FIGS. 2A to 2C."""
    spans, mentions, end = [], [], 0
    for head in FIG.finditer(text):
        if head.start() < end:
            continue
        first = head[1].upper()
        mentions.append(first)
        spans.append((head.start(),head.end(),first))
        end, current = head.end(), first
        while match := FIG_CONTINUATION.match(text, end):
            number = match['number'].upper()
            if number.isalpha():
                number = re.match(r'\d+', current)[0]+number
            if number not in keys:
                break
            spans.append((match.start('mention'),match.end(),number))
            if FIG_RANGE.fullmatch(match['separator']) and current in keys:
                start, finish = sorted((keys.index(current),keys.index(number)))
                mentions.extend(keys[start:finish+1])
            else:
                mentions.append(number)
            end, current = match.end(), number
    return spans, list(dict.fromkeys(mentions))


def paragraph(i, text, label, figure_keys, image_keys, parts):
    figures, mentions = figure_references(text, figure_keys)
    links = [(start,end,'figure',key) for start,end,key in figures if key in image_keys]
    for m in PART.finditer(text):
        key = m[0].upper()
        prefix = text[max(0,m.start()-24):m.start()]
        if any(start <= m.start() < end for start,end,_ in figures) or NON_COMPONENT.search(prefix):
            continue
        if UNIT.match(text[m.end():]):
            continue
        if key in parts or key[0].isalpha():
            links.append((m.start(),m.end(),'part',key))
    segments, pos = [], 0
    for start,end,kind,key in sorted(links):
        if pos < start:
            segments.append([text[pos:start]])
        segments.append([text[start:end],kind,key])
        pos = end
    if pos < len(text):
        segments.append([text[pos:]])
    return {'id':i,'label':label,'segments':segments,'figures':mentions}


def media_dimensions(mime, data):
    # These Word rasters expose size in their headers. Sizing the HTML image
    # before it loads keeps scroll offsets stable when jumping many figures.
    if mime == 'image/png' and len(data) >= 24 and data[12:16] == b'IHDR':
        return struct.unpack_from('>II', data, 16)
    if mime == 'image/gif' and len(data) >= 10 and data.startswith(b'GIF'):
        return struct.unpack_from('<HH', data, 6)
    if mime == 'image/bmp' and len(data) >= 26 and data.startswith(b'BM'):
        width, height = struct.unpack_from('<ii', data, 18)
        return width, abs(height)
    return None


def read_version(path):
    rows, media = read_word(path, include_media=True)
    claim_rows, description, figures = split_sections(rows)
    claims = grouped_claims(claim_rows)
    parts = {r['number'].upper() for r in part_references(
        [{'text':t} for group in claims for _,_,t in group['paragraphs']],
        '\n'.join(r.text for _,r in description))}
    keys = list(dict.fromkeys(f['key'] for f in figures if f['key'][0].isdigit()))
    image_keys = {f['key'] for f in figures if f['images']}
    dimensions = [media_dimensions(mime, raw) for mime,raw in media]
    spec = []
    for i,row in description:
        label, text = row.number, row.text
        if (m := NUMBER.match(text)):
            label, text = m[1], text[m.end():]
        spec.append(paragraph(i,text,label,keys,image_keys,parts))
    for group in claims:
        group['paragraphs'] = [paragraph(i,t,'',keys,image_keys,parts) for i,_,t in group['paragraphs']]
    return {'claims':claims,'description':spec,'figures':figures,'imageSizes':dimensions}, media


def word_reader(path):
    stat = path.stat()
    key = path, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size
    with DOCUMENT_LOCK:
        if key in DOCUMENT_CACHE:
            DOCUMENT_CACHE.move_to_end(key)
            return DOCUMENT_CACHE[key][0]
        result = read_version(path)
        weight = max(stat.st_size, sum(len(image) for _, image in result[1]))
        if weight <= DOCUMENT_CACHE_BYTES:
            DOCUMENT_CACHE[key] = result, weight
            while len(DOCUMENT_CACHE) > 4 or sum(size for _, size in DOCUMENT_CACHE.values()) > DOCUMENT_CACHE_BYTES:
                DOCUMENT_CACHE.popitem(last=False)
        return result


def tesseract_labels(command, image, mode):
    env = os.environ.copy()
    env.setdefault('OMP_THREAD_LIMIT','1')
    with ENGINE_SLOTS:
        result = run_tesseract([*command, 'stdin', 'stdout', '-l', 'eng', '--psm', str(mode),
                                '-c', 'tessedit_char_whitelist=0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz',
                                'tsv'], input=image, capture_output=True, timeout=15, env=env,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        raise ValueError('本机附图标号识别失败，请检查 Tesseract 及英文模型。')
    labels, width, height = [], 0, 0
    for line in result.stdout.decode('utf-8', errors='replace').splitlines()[1:]:
        fields = line.split('\t')
        if len(fields) != 12:
            continue
        level, x, y, w, h, confidence, raw = fields[0], *fields[6:]
        if level == '1':
            width, height = int(w), int(h)
        text = unicodedata.normalize('NFKC',raw).upper()
        if level != '5' or not width or not height or not PART_KEY.fullmatch(text) or float(confidence) < 40:
            continue
        w,h = int(w),int(h)
        if not w or not h or (len(text)==1 and not 0.15 <= w/h <= 1):
            continue
        labels.append({'key':text,'x':int(x)/width,'y':int(y)/height,
                       'w':w/width,'h':h/height,'confidence':float(confidence)})
    return labels


def overlaps(a,b):
    w = min(a['x']+a['w'], b['x']+b['w']) - max(a['x'],b['x'])
    h = min(a['y']+a['h'], b['y']+b['h']) - max(a['y'],b['y'])
    return w > 0 and h > 0 and w*h >= 0.6*min(a['w']*a['h'],b['w']*b['h'])


def recognize_labels(command, image):
    sparse = tesseract_labels(command,image,11)
    block = tesseract_labels(command,image,6)
    # A compact sequence of labels next to circuit traces can be skipped by
    # sparse segmentation. Keep one box per reading so the reader can match it
    # against the actual manuscript text.
    labels = []
    for label in sorted(sparse+block,key=lambda l:l['confidence'],reverse=True):
        if not any(label['key'] == b['key'] and overlaps(label,b) for b in labels):
            labels.append(label)
    return labels


def word_model_labels(image):
    from PIL import Image

    with Image.open(BytesIO(image)) as original:
        width, height = original.size
    labels = []
    for quad, text, score in drawing_text(image):
        key = unicodedata.normalize('NFKC',text).strip(' ()（）.,:;').upper()
        if score < .7 or not PART_KEY.fullmatch(key):
            continue
        xs,ys = zip(*quad)
        x0,x1 = max(0,min(xs)), min(width,max(xs))
        y0,y1 = max(0,min(ys)), min(height,max(ys))
        if x1 > x0 and y1 > y0:
            labels.append({'key':key,'x':float(x0/width),'y':float(y0/height),
                           'w':float((x1-x0)/width),'h':float((y1-y0)/height),
                           'confidence':round(100*score,1)})
    return sorted(labels,key=lambda label:label['confidence'],reverse=True)


def cached_labels(key, recognize, *args):
    with LABEL_LOCK:
        if key in LABEL_CACHE:
            LABEL_CACHE.move_to_end(key)
            return LABEL_CACHE[key]
    result = recognize(*args)
    # Keep only coordinates and recognized strings. Images belong to the Word cache.
    with LABEL_LOCK:
        LABEL_CACHE[key] = result
        LABEL_CACHE.move_to_end(key)
        if len(LABEL_CACHE) > 384:
            LABEL_CACHE.popitem(last=False)
    return result


def image_labels(image, version=None):
    version = version or hashlib.sha256(image).hexdigest()
    notice = ''
    try:
        primary = cached_labels(("model", version), word_model_labels, image)
    except Exception:
        # A source install can still use its existing local Tesseract engine.
        primary = []
        notice = '本机 PP-OCRv4 模型未能运行。'
    command = tuple(ocr_command())
    if not command:
        return {'labels':primary,'notice':notice}
    try:
        secondary = cached_labels(("tesseract", command, version), recognize_labels, command, image)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return {'labels':primary,'notice':notice and str(exc)}
    # Prefer the learned detector at the same location, while keeping alternate
    # readings for the manuscript matcher and Tesseract-only candidates.
    labels = primary+[label for label in secondary
                      if not any(other['key']==label['key'] and overlaps(label,other) for other in primary)]
    return {'labels':labels,'notice':''}
