"""Select clean Korean drafts which fit the original number of lines."""

import argparse
import json
import re
from pathlib import Path

from build_patch import dialogue_lines
from localize import HANGUL, ROOT
from repair_dialogue import BROKEN, JAPANESE
from translate import EXACT, FORMAT, read_jsonl, source_parts


SHORTEN = (
    ('어떻게 된 거예요?', '어떻게 된 거죠?'), ('할 수 있습니다', '할 수 있어요'),
    ('할 것입니다', '할 거예요'), ('할 것 입니다', '할 거예요'),
    ('것이 아닙니다', '게 아니에요'), ('것입니다', '거예요'),
    ('그렇기 때문에', '그래서'), ('이것은', '이건'), ('그것은', '그건'),
    ('그것을', '그걸'), ('그것이', '그게'), ('무엇을', '뭘'),
    ('이렇게 하면', '이러면'), ('그렇게 하면', '그러면'),
    ('하고 있는', '하는'), ('것을', '걸'), ('것은', '건'), ('것이', '게'),
)

DISPLAY_TERMS = {
    'Diez Gentlemen': '십인 신사', 'Diez Gentleman': '십인 신사',
    'Vato Bros': '바토 형제', 'X-Dimension': '엑스 차원', 'Dimension Gate': '차원의 문',
    'Mr. Gency': '비상 탈출구', 'Mana Potions': '마나 물약', 'ABC Gum': '씹다 뱉은 껌',
    'Allez Cuisine': '요리 대결 시작', 'End Turn': '턴 종료', 'View Angle': '시점',
    'Charred Newts': '까맣게 구운 영원', 'Charred Newt': '까맣게 구운 영원',
    'KO\'ed': '전투 불능', 'Null Block': '무효화 블록', 'GeoBlock': '지오블록',
    'Construction Permit': '건축 허가증', 'Enemydar': '적 탐지기', 'Magichange': '마체인지',
    'Evilities': '마빌리티', 'Evility': '마빌리티', 'Weaselkreutz': '비즐크로이츠',
    'Zenisky': '제니스키', 'Aptitude': '장비 적성', 'Homeroom': '홈룸',
    'SlayStation': '슬레이스테이션', 'Nekomata': '네코마타', 'Eryngi': '새송이버섯',
    'Yakitori': '닭꼬치', 'Aurum': '아우룸', 'Zetta': '제타', 'Veldime': '벨다임',
    'Revya': '레바', 'Zommie': '좀미', 'Disgaea': '디스가이아', 'Mana': '마나',
    'PA': '방송', 'PTA': '학부모회', 'PE': '체육', 'BBQ': '바비큐',
    'Staves': '지팡이', 'Glasses': '안경', 'Shoes': '신발', 'Swords': '검',
    'Spear': '창', 'Bow': '활', 'stat': '능력치', 'field trip': '현장 학습',
    'dood': '말임다', 'sigh': '하아', 'sob': '흑', 'Hmph': '흥', 'Huh': '응',
    'Tsk': '쯧', 'Gii': '기이', 'Hahaha': '하하하', 'Hehehe': '헤헤헤',
    'Tee hee': '히히', 'ahem': '크흠', 'gasp': '헉', 'huff': '헉헉', 'Kiss': '쪽',
    'Scribble': '끄적', 'Hya': '하앗', 'URAAHH': '으랴앗', 'Blehh': '웩',
    'kostum': '의상', 'stuffed': '봉제', 'dripping': '흘러내려요',
    'vórtex': '소용돌이', 'ultra': '최고급', 'diaper': '기저귀', 'stalking': '스토킹',
    'elegantly': '우아하게', 'wannabe': '지망생', 'bastard': '이 자식', 'tehee': '히히',
}
DISPLAY_TERM = re.compile(
    r'(?<![A-Za-z])(' + '|'.join(re.escape(term) for term in sorted(DISPLAY_TERMS, key=len, reverse=True))
    + r')(?![A-Za-z])', re.IGNORECASE,
)
DISPLAY_LOOKUP = {term.casefold(): ko for term, ko in DISPLAY_TERMS.items()}


def clean(text):
    plain = FORMAT.sub('', text)
    return not BROKEN.search(plain) and not JAPANESE.search(plain)


def candidates(source, cached, alternatives):
    output = ['']
    for index, part in enumerate(source_parts(source)):
        stripped = part.strip()
        if index % 2 or not stripped:
            output = [prefix + part for prefix in output]
            continue
        choices = list(dict.fromkeys([EXACT.get(stripped.casefold(), cached.get(stripped, stripped)),
                                     *alternatives.get(stripped, [])]))
        choices = [text for text in choices if clean(text)]
        if not choices:
            return []
        left = part[:len(part) - len(part.lstrip())]
        right = part[len(part.rstrip()):]
        expanded = [prefix + left + text + right for prefix in output for text in choices]
        output = list(dict.fromkeys(expanded[:32] + sorted(expanded, key=len)[:32]))
    return [text for text in output if HANGUL.search(text) and FORMAT.findall(text) == FORMAT.findall(source)]


def strict_wrap(text, count):
    """Use the same full-width cell budget while retaining indivisible game tokens."""
    current = ''
    lines = []
    for index, part in enumerate(FORMAT.split(text.replace('...', '…'))):
        for token in ([part] if index % 2 else list(part)):
            if len(token) > 23:
                return None
            if len(current) + len(token) > 23:
                lines.append(current.rstrip())
                current = ''
            if current or not token.isspace():
                current += token
    if current:
        lines.append(current.rstrip())
    return lines + ['\u3000'] * (count - len(lines)) if 0 < len(lines) <= count else None


def fit(choices, count):
    for text in choices:
        lines = dialogue_lines(text, count)
        if lines:
            return lines
    for text in sorted(choices, key=len):
        for old, new in SHORTEN:
            text = text.replace(old, new)
        lines = dialogue_lines(text, count) or strict_wrap(text, count)
        if lines:
            return lines
    return None


def assemble(audit, output, unresolved_path, manual_path):
    cached = {row['text']: row['ko'] for row in read_jsonl(ROOT / 'mt.local.jsonl')}
    alternatives = {row['text']: row['choices'] for row in read_jsonl(ROOT / 'mt.repair.local.jsonl')}
    manual = json.loads(manual_path.read_text(encoding='utf-8')) if manual_path.exists() else {}
    rows = json.loads(audit.read_text(encoding='utf-8'))['dialogue']
    result, unresolved = {}, []
    for row in rows:
        key = row['id']
        source = ' '.join(row['source'].split('\n'))
        if key in manual:
            choices = [manual[key]]
        elif row['state'] in {'영문 미적용', '일본어·한자 원문'} or not clean(row['target']):
            choices = candidates(source, cached, alternatives)
        else:
            choices = []
        lines = fit(choices, row['lines'])
        if key not in manual and (lines or row['state'] == '한글 적용'):
            current = ' '.join((' '.join(lines) if lines else row['target']).split())
            edited = ''.join(
                part if index % 2 else DISPLAY_TERM.sub(lambda match: DISPLAY_LOOKUP[match[0].casefold()], part)
                for index, part in enumerate(FORMAT.split(current))
            )
            if edited != current and FORMAT.findall(edited) == FORMAT.findall(source):
                lines = fit([edited], row['lines']) or lines
        if not lines and key not in manual and row['state'] not in {'영문 미적용', '일본어·한자 원문'} and clean(row['target']):
            continue
        if not lines or FORMAT.findall(' '.join(lines)) != FORMAT.findall(source):
            unresolved.append({'id': key, 'lines': row['lines'], 'source': row['source'],
                               'choices': choices[:4], 'state': row['state']})
        else:
            result[key] = lines
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    unresolved_path.write_text(json.dumps(unresolved, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'{len(result)} replacement dialogue pages; {len(unresolved)} unresolved')


if __name__ == '__main__':
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument('--audit', type=Path, default=ROOT / 'audit-0.1.5.local' / 'audit.json')
    arg.add_argument('--output', type=Path, default=ROOT / 'talk-mass-ko.local.json')
    arg.add_argument('--unresolved', type=Path, default=ROOT / 'talk-unresolved.local.json')
    arg.add_argument('--manual', type=Path, default=ROOT / 'talk-repair-ko.json')
    options = arg.parse_args()
    assemble(options.audit, options.output, options.unresolved, options.manual)
