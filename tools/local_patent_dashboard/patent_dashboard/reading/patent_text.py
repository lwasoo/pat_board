"""Recognize claim headings, dependencies and component references in Word text."""
import re


US_NUMBER = re.compile(r"\bUS\s*0?\d[\d\s,]*\s*[AB]\s*\d?\b", re.I)
CN_NUMBER = re.compile(r"\bCN\s*\d{7,12}\s*[A-Z]\d?\b", re.I)
CLAIM_HEADING = re.compile(r"^(?:(?:what\s+is|the\s+invention)\s+claimed\s+is|we\s+claim|i\s+claim)\s*[:.]?\s*$", re.I)


def clean_text(text):
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if US_NUMBER.fullmatch(line) or CN_NUMBER.fullmatch(line):
            continue
        compact = re.sub(r"\s+", "", line)
        if re.fullmatch(r"(?:CN\d+[A-Z]\d?)?(?:权利要求书|说明书|说明书附图)\d+/\d+页", compact):
            continue
        if re.fullmatch(r"\d{1,4}", line):
            continue  # folios / OCR duplicates, not numbered claims (which have punctuation)
        line = re.sub(r"(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])", "", line)
        line = re.sub(r"\s+([,;:!?])", r"\1", line)
        line = re.sub(r"([（(])\s*(\d{1,5}[a-zA-Z]?)\s*([)）])", r"\1\2\3", line)
        lines.append(line)
    return "\n".join(lines)


# Publication text may declare several canceled numbers in one heading.
_CANCEL_WORD = r"cancell?ed"
_CANCEL_STATUS = re.compile(rf"(?:\(\s*{_CANCEL_WORD}\s*\)|{_CANCEL_WORD})\.?", re.I)
_CANCEL_HEADING = re.compile(
    rf"(?<![\w.\-])(?P<first>\d{{1,3}})(?:\s*\.?\s*[-‐‑–—−]\s*(?P<last>\d{{1,3}}))?"
    rf"\s*[.．、]?\s*(?P<status>{_CANCEL_STATUS.pattern})(?=\s*(?:$|\d{{1,3}}\b))", re.I | re.M)
_CLAIM_HEADING = re.compile(
    r"(?:^[ \t]*|(?<!\bFIG\.)(?<!\bNO\.)(?<=[.。])[ \t]+)"
    r"(?P<number>\d{1,3})\s*[.．、]\s*(?=[^\d\s])", re.M | re.I)
_CLAIM_START = re.compile(rf"^{_CANCEL_HEADING.pattern}|{_CLAIM_HEADING.pattern}", re.M | re.I)


def parse_claims(text):
    # The entire status declaration is one heading, even in flattened HTML.
    text = _CANCEL_HEADING.sub(r"\n\g<0>\n", clean_text(text))
    starts = []
    expected = None
    for match in _CLAIM_START.finditer(text):
        status = match["status"]
        first = int(match["first"] or match["number"])
        last = int(match["last"] or first)
        if (expected is None or first == expected) and first <= last:
            starts.append((match, first, last, status))
            expected = last + 1
    claims = []
    for index, (match, number, last, status) in enumerate(starts):
        if status:
            claims.extend({"number": n, "text": status, "kind": "canceled", "dependencies": []}
                          for n in range(number, last + 1))
            continue
        body = text[match.end():starts[index+1][0].start() if index+1 < len(starts) else len(text)].strip()
        body = re.sub(r"(?<=[A-Za-z])-\s*\n\s*(?=[a-z])", "-", body)
        body = re.sub(r"\s*\n\s*", " ", body)
        body = re.sub(r"(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])", "", body)
        body = re.sub(r"(?:\s*\*){3,}\s*$", "", body).strip()
        lead = body[:300]
        reference = re.search(r"权利要求\s*([\d\s、,，及或至到\-—～~]+)|\bclaims?\s+(\d+(?:\s*(?:,|and|or|to|through|[-–])\s*\d+)*)", lead, re.I)
        dependencies = []
        if reference:
            numbers = reference[1] or reference[2]
            for first, last in re.findall(r"(\d+)\s*(?:至|到|[-—～~–]|to|through)\s*(\d+)", numbers, re.I):
                dependencies.extend(range(int(first), min(int(last), int(first)+100)+1))
            dependencies.extend(int(n) for n in re.findall(r"\d+", numbers))
        dependent = bool(reference) or bool(re.search(r"(?:根据|按照|如|引用).*?权利要求|\b(?:preceding|previous)\s+claims?\b", lead, re.I))
        claims.append({"number":number, "text":body, "kind":"dependent" if dependent else "independent",
                       "dependencies":sorted({n for n in dependencies if 0<n<number})})
    return claims


_NUMBER_WORD = r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand)"
_UNIT_AFTER_NUMBER = re.compile(r"\s*(?:[%°]|(?:degrees?|volts?|kilovolts?|kV|MW|kilowatts?|megawatts?|percent)\b)", re.I)
_SPELLED_QUANTITY = re.compile(rf"{_NUMBER_WORD}(?:[ -]+(?:and[ -]+)?{_NUMBER_WORD})*", re.I)


def part_references(claims, description):
    refs = {}
    text = '\n'.join(c['text'] for c in claims)+'\n'+description
    def add(name, number):
        name = name.strip(' ,.;:，。；：')
        if _SPELLED_QUANTITY.fullmatch(name):
            return
        if len(name)>1:
            refs.setdefault(number, {'number':number,'name':name,'matches':[]})
    # Parenthesized component numerals, including the synthetic and CN styles.
    for m in re.finditer(r'([\u3400-\u9fffA-Za-z][\u3400-\u9fffA-Za-z\s-]{0,70})[（(]\s*(\d{1,5}[a-zA-Z]?)\s*[)）]', text):
        name = re.split(r'[，。；：、\n]|包括|具有|所述|其中|以及|和|与|设有|设置有|\b(?:the|a|an|and|of|to)\b', m[1], flags=re.I)[-1]
        if not _UNIT_AFTER_NUMBER.match(text, m.end()):
            add(name, m[2])
    # Native CN publications often omit parentheses: 第一基板10, 磁性组件200.
    for m in re.finditer(r'([\u3400-\u9fff]{2,20})(\d{1,5}[A-Za-z]?)', text):
        name = re.split(r'所述|包括|其中|以及|对应的|设置在|相邻的|参照|和|与|的', m[1])[-1]
        if not name.endswith(('图','要求','段','年','月','日')) and not re.match(r'\s*(?:％|%|度|伏|毫|页)', text[m.end():]):
            add(name, m[2])
    # US descriptions use phrases such as "transformer 104", without brackets.
    for m in re.finditer(r'\b((?:[A-Za-z][A-Za-z-]*\s+){1,7})(\d{2,4}[A-Za-z]?)\b', text):
        phrase = re.split(r'\b(?:the|a|an|and|or|of|to|in|from|with|by|as|for|that|each|such)\b', m[1], flags=re.I)[-1].strip()
        if not phrase or re.search(r'\b(?:FIG|FIGS|Figure|claim|claims|page|Sheet|between|above|below|than|about|at|over|under|year)\.?$', phrase, re.I):
            continue
        if _UNIT_AFTER_NUMBER.match(text, m.end()):
            continue
        add(phrase, m[2])
    return list(refs.values())
