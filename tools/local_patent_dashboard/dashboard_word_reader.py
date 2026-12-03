"""Patent sections and figure links derived from a single local Word manuscript."""
from functools import lru_cache
import re
import subprocess
import threading
import unicodedata

from dashboard_documents import ocr_command, run_tesseract
from dashboard_patent_text import CLAIM_HEADING, parse_claims, part_references
from dashboard_word import read_word

CHAPTER = re.compile(r'^(?:技术领域|背景技术|发明内容|实用新型内容|附图说明|具体实施方式|'
                     r'CROSS-REFERENCE TO RELATED APPLICATIONS?|FIELD(?: OF THE INVENTION)?|'
                     r'TECHNICAL FIELD|BACKGROUND(?: OF THE INVENTION)?|SUMMARY(?: OF THE INVENTION)?|'
                     r'BRIEF DESCRIPTION OF (?:THE )?DRAWINGS|DETAILED DESCRIPTION(?: OF .+)?)$', re.I)
CLAIMS = re.compile(r'^(?:权\s*利\s*要\s*求\s*书?|claims?)\s*[:：]?$', re.I)
ABSTRACT = re.compile(r'^(?:说明书摘要|摘要(?:附图)?|abstract(?: of the disclosure)?)\s*[:：]?$', re.I)
DRAWINGS = re.compile(r'^(?:说明书附图|附图|(?:patent )?drawings)\s*[:：]?$', re.I)
FIG = re.compile(r'(?:图\s*|\bfig(?:ure)?\.?\s*)([0-9]{1,3}[A-Z]?)(?![A-Za-z0-9])', re.I)
CLAIM = re.compile(r'^(\d{1,3})\s*[、.．)）]\s*(?!\d)(\S.*)', re.S)
NUMBER = re.compile(r'^\s*([\[【]\s*\d+\s*[\]】])\s*')
PART = re.compile(r'(?<![A-Za-z0-9.])\d{1,5}[A-Z]?(?![A-Za-z0-9]|\.\d)', re.I)
ENGINE_SLOTS = threading.BoundedSemaphore(2)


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


def paragraph(i, text, label, figure_keys, parts):
    figures = list(FIG.finditer(text))
    links = [(m.start(),m.end(),'figure',m[1].upper()) for m in figures if m[1].upper() in figure_keys]
    mentions = list(dict.fromkeys(m[1].upper() for m in figures))
    for first, last in zip(figures, figures[1:]):
        if re.fullmatch(r'\s*(?:至|到|through|to|[-–—])\s*', text[first.end():last.start()], re.I):
            ordered = sorted(figure_keys, key=lambda k:(int(re.match(r'\d+',k)[0]),k))
            if first[1].upper() in ordered and last[1].upper() in ordered:
                start, end = (ordered.index(m[1].upper()) for m in (first,last))
                mentions.extend(k for k in ordered[start:end+1] if k not in mentions)
    for m in PART.finditer(text):
        key = m[0].upper()
        prefix = text[max(0,m.start()-16):m.start()]
        if (key in parts and not any(f.start() <= m.start() < f.end() for f in figures)
                and not re.search(r'权利要求\s*$|\bclaims?\s*$',prefix,re.I)
                and not re.match(r'\s*(?:[%％]|°|MHz\b|kHz\b|mV\b|V\b|mA\b|mm\b)',text[m.end():],re.I)):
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


@lru_cache(maxsize=4)
def read_version(path, modified, changed, size):
    rows, media = read_word(path, include_media=True)
    claim_rows, description, figures = split_sections(rows)
    claims = grouped_claims(claim_rows)
    parts = {r['number'].upper() for r in part_references(
        [{'text':t} for group in claims for _,_,t in group['paragraphs']],
        '\n'.join(r.text for _,r in description))}
    keys = {f['key'] for f in figures if f['images'] and f['key'][0].isdigit()}
    spec = []
    for i,row in description:
        label, text = row.number, row.text
        if (m := NUMBER.match(text)):
            label, text = m[1], text[m.end():]
        spec.append(paragraph(i,text,label,keys,parts))
    for group in claims:
        group['paragraphs'] = [paragraph(i,t,'',keys,parts) for i,_,t in group['paragraphs']]
    return {'claims':claims,'description':spec,'figures':figures}, media


def word_reader(path):
    stat = path.stat()
    return read_version(path, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)


@lru_cache(maxsize=256)
def recognize_labels(command, image):
    with ENGINE_SLOTS:
        result = run_tesseract([*command, 'stdin', 'stdout', '-l', 'eng', '--psm', '11',
                                '-c', 'tessedit_char_whitelist=0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz',
                                'tsv'], input=image, capture_output=True, timeout=15,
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
        if (level == '5' and width and height and float(confidence) >= 20
                and re.fullmatch(r'\d{1,5}[A-Z]?',text)):
            labels.append({'key':text,'x':int(x)/width,'y':int(y)/height,
                           'w':int(w)/width,'h':int(h)/height})
    return labels


def image_labels(image):
    command = tuple(ocr_command(('eng',)))
    if not command:
        return {'labels':[], 'notice':'本机未配置 Tesseract，仍可按附图编号与正文互跳。'}
    try:
        return {'labels':recognize_labels(command,image), 'notice':''}
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return {'labels':[], 'notice':str(exc)}
