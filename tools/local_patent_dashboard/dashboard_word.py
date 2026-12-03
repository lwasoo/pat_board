"""Read local Word text and embedded raster figures."""
from bisect import bisect_left
from dataclasses import dataclass
import difflib
import posixpath
import re
import struct
import zipfile
from xml.etree import ElementTree as ET

from third_party.word_ole.olefile import OleFileIO

MAX_TEXT = 2_000_000
MAX_PART = 20_000_000
MAX_MEDIA = 64_000_000
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
R = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
A = '{http://schemas.openxmlformats.org/drawingml/2006/main}'
V = '{urn:schemas-microsoft-com:vml}'
MC = '{http://schemas.openxmlformats.org/markup-compatibility/2006}'
PNG = b'\x89PNG\r\n\x1a\n'


@dataclass(frozen=True)
class WordParagraph:
    text: str
    number: str = ''
    images: tuple = ()


def legacy_pictures(doc, table, data):
    """Resolve inline picture positions through CHPX and their PICF records."""
    start, length = struct.unpack_from('<II', doc, 0x9a + 8*12)
    index = table[start:start+length]
    count = (len(index)-4)//8
    result = {}
    if count < 1 or 8*count+4 != length:
        return result
    for j in range(count):
        page = struct.unpack_from('<I', index, 4*(count+1)+4*j)[0] & 0x3fffff
        fkp = doc[512*page:512*(page+1)]
        if len(fkp) != 512 or fkp[-1] > 101:
            continue
        runs = fkp[-1]
        for i in range(runs):
            start_fc = struct.unpack_from('<I', fkp, 4*i)[0]
            offset = 2*fkp[4*(runs+1)+i]
            if not offset or offset >= 511 or doc[start_fc:start_fc+1] != b'\x01':
                continue
            properties = fkp[offset+1:min(offset+1+fkp[offset], 511)]
            # sprmCPicLocation has a four-byte offset into the Data stream.
            for operand in re.finditer(rb'\x03\x6a(.{4})', properties, re.S):
                location = int.from_bytes(operand[1], 'little')
                if location+6 > len(data):
                    continue
                size, header = struct.unpack_from('<IH', data, location)
                if header != 68 or size <= header or location+size > len(data):
                    continue
                picture = raster_from_picf(data[location+header:location+size])
                if picture:
                    result[start_fc] = picture
                    break
    return result


def raster_from_picf(record):
    # The raster data is inside an OfficeArt blip. Trim the following records.
    start = record.find(PNG)
    if start >= 0:
        pos = start + len(PNG)
        while pos+12 <= len(record):
            count, tag = struct.unpack_from('>I4s', record, pos)
            pos += count+12
            if tag == b'IEND' and count == 0 and pos <= len(record):
                return 'image/png', record[start:pos]
    start = record.find(b'\xff\xd8\xff')
    if start >= 0:
        end = record.rfind(b'\xff\xd9', start+3)
        if end >= 0:
            return 'image/jpeg', record[start:end+2]
    return None


def legacy_story(path, include_media=False):
    # MS-DOC FibRgFcLcb97.fcClx is entry 33. The piece table maps logical
    # character positions to compressed or UTF-16 text in WordDocument.
    with OleFileIO(str(path)) as ole:
        doc = ole.openstream('WordDocument').read()
        flags = struct.unpack_from('<H', doc, 10)[0]
        if flags & 0x8100:
            raise ValueError('请先解除 Word 密码保护。')
        table = ole.openstream('1Table' if flags & 0x0200 else '0Table').read()
        pictures = {}
        if include_media and ole.exists('Data') and ole.get_size('Data') <= MAX_MEDIA:
            pictures = legacy_pictures(doc, table, ole.openstream('Data').read())
    picture_offsets = sorted(pictures)
    main_size = struct.unpack_from('<I', doc, 76)[0]
    start, length = struct.unpack_from('<II', doc, 0x1a2)
    clx = table[start:start+length]
    pos = 0
    while clx[pos:pos+1] == b'\x01':
        pos += 3 + struct.unpack_from('<H', clx, pos+1)[0]
    if clx[pos:pos+1] != b'\x02' or main_size > MAX_TEXT:
        raise ValueError('无法读取本 Word 正文，请另存为 DOCX。')
    length = struct.unpack_from('<I', clx, pos+1)[0]
    pieces = clx[pos+5:pos+5+length]
    count = (length-4)//12
    if length != len(pieces) or length != 12*count+4 or count < 1:
        raise ValueError('Word 分段表损坏。')
    text, media = [], []
    for i in range(count):
        begin, end = struct.unpack_from('<II', pieces, 4*i)
        if begin >= main_size:
            break
        size = min(main_size, end)-begin
        offset = struct.unpack_from('<I', pieces, 4*(count+1)+8*i+2)[0]
        compressed = bool(offset & 0x40000000)
        offset &= 0x3fffffff
        if compressed:
            offset //= 2
        width = 1 if compressed else 2
        codec = 'cp1252' if compressed else 'utf-16le'
        limit = offset+size*width
        if size < 0 or limit > len(doc):
            raise ValueError('Word 正文位置无效。')
        first = bisect_left(picture_offsets, offset)
        last = bisect_left(picture_offsets, limit)
        for location in picture_offsets[first:last]:
            if (location-offset) % width or doc[location:location+width] != b'\x01\x00'[:width]:
                continue
            text.append(doc[offset:location].decode(codec, errors='replace'))
            text.append(f'\x02{len(media)}\x03')
            media.append(pictures[location])
            offset = location+width
        text.append(doc[offset:limit].decode(codec, errors='replace'))
    return ''.join(text), media


def legacy_text(path):
    return legacy_story(path)[0]


def clean_line(text):
    return re.sub(r'[\x00-\x08\x0e-\x1f]', '', text).strip()


def legacy_paragraphs(path, include_media):
    text, media = legacy_story(path, include_media)
    text = re.sub(r'\x13[^\x13-\x15]*(?:\x14([^\x13-\x15]*))?\x15',
                  lambda m: m[1] or '', text)
    result = []
    for line in re.split(r'[\r\n\x07\x0b\x0c]+', text):
        marks = re.findall(r'\x02(\d+)\x03', line) if include_media else []
        if marks:
            line = re.sub(r'\x02\d+\x03', '', line)
        result.append(WordParagraph(clean_line(line), images=tuple(map(int, marks))))
    return result, media


def xml_part(archive, name, optional=False):
    try:
        entry = archive.getinfo(name)
    except KeyError:
        if optional:
            return ET.Element('empty')
        raise
    if entry.file_size > MAX_PART:
        raise ValueError('Word 正文或编号过大。')
    return ET.fromstring(archive.read(entry))


def number_value(parent, name, default=''):
    node = parent.find(name)
    return node.get(W+'val', default) if node is not None else default


class WordNumbering:
    def __init__(self, archive):
        root = xml_part(archive, 'word/numbering.xml', optional=True)
        self.abstracts = {n.get(W+'abstractNumId'): n for n in root.findall(W+'abstractNum')}
        self.lists = {n.get(W+'numId'): n for n in root.findall(W+'num')}
        styles = xml_part(archive, 'word/styles.xml', optional=True)
        self.styles = {s.get(W+'styleId'): s for s in styles.findall(W+'style')}
        self.counters = {}

    def label(self, paragraph):
        direct = paragraph.find(W+'pPr/'+W+'numPr')
        inherited = None
        style = self.styles.get(number_value(paragraph, W+'pPr/'+W+'pStyle'))
        visited = set()
        while style is not None and style not in visited:
            visited.add(style)
            inherited = style.find(W+'pPr/'+W+'numPr')
            if inherited is not None:
                break
            style = self.styles.get(number_value(style, W+'basedOn'))
        if direct is None and inherited is None:
            return ''
        inherited = inherited if inherited is not None else ET.Element('empty')
        direct = direct if direct is not None else ET.Element('empty')
        num = number_value(direct, W+'numId', number_value(inherited, W+'numId'))
        level = number_value(direct, W+'ilvl', number_value(inherited, W+'ilvl', '0'))
        instance = self.lists.get(num)
        if instance is None or num == '0' or level not in '012345678' or len(level) != 1:
            return ''
        abstract = self.abstracts.get(number_value(instance, W+'abstractNumId'))
        if abstract is None:
            return ''
        override = instance.find(f"{W}lvlOverride[@{W}ilvl='{level}']")
        definition = override.find(W+'lvl') if override is not None else None
        if definition is None:
            definition = abstract.find(f"{W}lvl[@{W}ilvl='{level}']")
        if definition is None:
            return ''
        format_node = next(definition.iter(W+'numFmt'), None)
        fmt = format_node.get(W+'val', 'decimal') if format_node is not None else 'decimal'
        pattern = number_value(definition, W+'lvlText')
        if fmt not in ('decimal', 'decimalZero', 'custom') or not re.search(r'%[1-9]', pattern):
            return ''
        start = number_value(definition, W+'start', '1')
        if override is not None:
            start = number_value(override, W+'startOverride', start)
        if not re.fullmatch(r'\d{1,8}', start):
            return ''
        index = int(level)
        counters = self.counters.setdefault(num, {})
        counters[index] = counters.get(index, int(start)-1)+1
        for key in tuple(counters):
            if key > index:
                del counters[key]
        custom = format_node.get(W+'format', '') if format_node is not None else ''
        padding = re.match(r'^(0{1,7})(?:0$|1(?:,|$))', custom)
        width = 2 if fmt == 'decimalZero' else len(padding[1])+1 if padding else 0
        return re.sub(r'%([1-9])', lambda m: str(counters.get(int(m[1])-1, 1)).zfill(width), pattern)


def docx_paragraphs(path, include_media):
    raster = {'.png':'image/png', '.jpg':'image/jpeg', '.jpeg':'image/jpeg',
              '.gif':'image/gif', '.bmp':'image/bmp', '.webp':'image/webp'}
    with zipfile.ZipFile(path) as archive:
        body = xml_part(archive, 'word/document.xml').find(W+'body')
        if body is None:
            raise ValueError('文档缺少正文。')
        numbering = WordNumbering(archive) if include_media else None
        relationships = xml_part(archive, 'word/_rels/document.xml.rels', optional=True) if include_media else ()
        targets = {}
        for rel in relationships:
            if rel.get('TargetMode') == 'External' or not rel.get('Type', '').endswith('/image'):
                continue
            dest = rel.get('Target', '')
            part = posixpath.normpath(dest[1:] if dest.startswith('/') else 'word/'+dest)
            if part.startswith('word/media/'):
                targets[rel.get('Id')] = part
        result, media, image_ids, media_size = [], [], {}, 0
        for paragraph in body.iter(W+'p'):
            text, images = [], []
            for element in visible_runs(paragraph):
                if element.tag == W+'t':
                    text.append(element.text or '')
                elif element.tag == W+'tab':
                    text.append(' ')
                elif element.tag == W+'br':
                    text.append('\n')
                elif element.tag in (A+'blip', V+'imagedata'):
                    part = targets.get(element.get(R+'embed') or element.get(R+'id'))
                    if part is None:
                        continue
                    mime = raster.get(posixpath.splitext(part)[1].lower())
                    if mime is None:
                        continue
                    if part not in image_ids:
                        entry = archive.getinfo(part)
                        media_size += entry.file_size
                        if entry.file_size > MAX_PART or media_size > MAX_MEDIA:
                            raise ValueError('Word 附图过大。')
                        image_ids[part] = len(media)
                        media.append((mime, archive.read(entry)))
                    images.append(image_ids[part])
            result.append(WordParagraph(clean_line(''.join(text)),
                                        numbering.label(paragraph) if numbering else '',
                                        tuple(dict.fromkeys(images))))
    return result, media


def visible_runs(element):
    if element.tag in (W+'del', W+'moveFrom'):
        return
    if element.tag == MC+'AlternateContent':
        choice = element.find(MC+'Choice')
        element = choice if choice is not None else element.find(MC+'Fallback')
        if element is None:
            return
    yield element
    for child in element:
        if child.tag != W+'p':
            yield from visible_runs(child)


def read_word(path, include_media=False):
    try:
        if path.suffix.lower() == '.docx':
            result, media = docx_paragraphs(path, include_media)
        elif path.suffix.lower() == '.doc':
            result, media = legacy_paragraphs(path, include_media)
        else:
            raise ValueError('请选择 DOC 或 DOCX 文件。')
        if sum(len(line.text) for line in result) > MAX_TEXT:
            raise ValueError('Word 正文过大。')
        return result, media
    except (OSError, KeyError, IndexError, struct.error, zipfile.BadZipFile, ET.ParseError) as exc:
        raise ValueError('无法解析此 Word，请用 Word 或 WPS 另存为 DOCX 后上传。') from exc


def paragraphs(path):
    return [line.text for line in read_word(path)[0] if line.text]


TOKEN = re.compile(r'[A-Za-z0-9]+|\s+|.')


def changes(before, after):
    """Compare paragraphs first; refine corresponding edits into word/character runs."""
    rows = []
    for op,a,b,c,d in difflib.SequenceMatcher(None,before,after).get_opcodes():
        if op=='equal':
            continue
        for i in range(max(b-a,d-c)):
            old = before[a+i] if a+i<b else ''
            new = after[c+i] if c+i<d else ''
            left,right = TOKEN.findall(old),TOKEN.findall(new)
            parts=[]
            for tag,x,y,u,v in difflib.SequenceMatcher(None,left,right).get_opcodes():
                if tag in ('delete','replace'):
                    parts.append(['del',''.join(left[x:y])])
                if tag in ('insert','replace','equal'):
                    parts.append(['same' if tag=='equal' else 'ins',''.join(right[u:v])])
            rows.append({'before':a+i+1 if old else None,'after':c+i+1 if new else None,'parts':parts})
    return rows
