"""Read main-story Word text locally, preserving paragraph order for review."""
import difflib
import re
import struct
import zipfile
from xml.etree import ElementTree as ET

from third_party.word_ole.olefile import OleFileIO

MAX_TEXT = 2_000_000
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def legacy_text(path):
    # MS-DOC FibRgFcLcb97.fcClx is entry 33. The piece table maps logical
    # character positions to compressed or UTF-16 text in WordDocument.
    with OleFileIO(str(path)) as ole:
        doc = ole.openstream('WordDocument').read()
        flags = struct.unpack_from('<H', doc, 10)[0]
        if flags & 0x8100:
            raise ValueError('请先解除 Word 密码保护。')
        table = ole.openstream('1Table' if flags & 0x0200 else '0Table').read()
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
    text = []
    for i in range(count):
        begin, end = struct.unpack_from('<II', pieces, 4*i)
        if begin >= main_size:
            break
        size = min(main_size,end)-begin
        offset = struct.unpack_from('<I', pieces, 4*(count+1)+8*i+2)[0]
        compressed = bool(offset & 0x40000000)
        offset &= 0x3fffffff
        if compressed:
            offset //= 2
        width = 1 if compressed else 2
        if size < 0 or offset+size*width > len(doc):
            raise ValueError('Word 正文位置无效。')
        text.append(doc[offset:offset+size*width].decode('cp1252' if compressed else 'utf-16le',errors='replace'))
    return ''.join(text)


def paragraphs(path):
    try:
        if path.suffix.lower()=='.docx':
            with zipfile.ZipFile(path) as archive:
                if archive.getinfo('word/document.xml').file_size > 20_000_000:
                    raise ValueError('Word 正文过大。')
                body = ET.fromstring(archive.read('word/document.xml')).find(W+'body')
            if body is None:
                raise ValueError('文档缺少正文。')
            lines = [''.join(n.text or '' if n.tag==W+'t' else ' ' for n in p.iter() if n.tag in (W+'t',W+'tab',W+'br')) for p in body.iter(W+'p')]
        elif path.suffix.lower()=='.doc':
            text = re.sub(r'\x13[^\x13-\x15]*(?:\x14([^\x13-\x15]*))?\x15',lambda m:m[1] or '',legacy_text(path))
            lines = re.split(r'[\r\n\x07\x0b\x0c]+',text)
        else:
            raise ValueError('请选择 DOC 或 DOCX 文件。')
        result = [re.sub(r'[\x00-\x08\x0e-\x1f]','',line).strip() for line in lines]
        if sum(map(len,result)) > MAX_TEXT:
            raise ValueError('Word 正文过大。')
        return [line for line in result if line]
    except (OSError, KeyError, IndexError, struct.error, zipfile.BadZipFile, ET.ParseError) as exc:
        raise ValueError('无法解析此 Word，请用 Word 或 WPS 另存为 DOCX 后上传。') from exc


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
