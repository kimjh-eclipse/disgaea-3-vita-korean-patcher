"""Review localized dialogue with the speakers and line limits in talk.dat."""

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from assemble_dialogue import clean, fit
from localize import GAME, HANGUL, ROOT, member, normalize, parse_talk, read_archive, talk_pages
from translate import FORMAT


BASE_HASH = '462c364300ca2e0d4823aeb6644a02b245d01c14127852c0826576c12c85016d'
SPEAKER_CHANGE = re.compile(rb'\x07[\x00-\x06][\x00-\x10]\x05(..)', re.DOTALL)
SPEAKER_VOICE = {
    10: '마오', 20: '아르마스', 30: '라즈베릴', 40: '참플', 50: '사파이어',
    60: '아우룸', 70: '아우룸', 80: '빅스타', 90: '살바토레', 100: '쿄코', 110: '아스카',
    120: '츄이', 130: '촐로', 140: '츄로', 150: '이사장', 360: '아르마스',
    520: '제프리', 740: '루틸', 750: '스텔라', 2070: '프리니',
}
ENDING = r'(?=[.!?…~♪”\'"\)](?:\s|$|[.!?…~♪”\'"\)])|$)'
CASUAL = {
    '하겠습니다': '하겠어', '겠습니다': '겠어', '할 겁니다': '할 거야',
    '있습니다': '있어', '없습니다': '없어', '않습니다': '않아', '했습니다': '했어',
    '합니다': '해', '입니다': '이야', '아닙니다': '아니야', '됩니다': '돼',
    '됐습니다': '됐어', '있나요': '있어', '없나요': '없어',
    '한가요': '한 거야', '하세요': '해', '보세요': '봐', '군요': '군',
}
PRINNY = {
    '하겠습니다': '하겠슴다', '겠습니다': '겠슴다', '겠습니까': '겠슴까', '합니다': '함다',
    '입니까': '임까', '입니다': '임다', '있습니다': '있슴다', '없습니다': '없슴다',
    '않습니다': '않슴다', '됩니다': '됨다', '했습니다': '했슴다',
    '아닙니다': '아님다', '있습니까': '있슴까', '없습니까': '없슴까',
    '주십시오': '주십쇼', '하십시오': '하십쇼', '주세요': '주십쇼', '보세요': '보십쇼',
    '해요': '함다', '있어요': '있슴다', '없어요': '없슴다', '돼요': '됨다',
}


def terminal_rules(rules):
    tokens = sorted(rules, key=len, reverse=True)
    return re.compile('(' + '|'.join(map(re.escape, tokens)) + ')' + ENDING), rules


CASUAL_END = terminal_rules(CASUAL)
PRINNY_END = terminal_rules(PRINNY)
TERM_RANGES = (
    (r'\bNetherworld\b|魔界', r'하더월드|네더월드|저저세계|지하세계|악마의 세계|악마 세계', '마계'),
    (r'\bHuman World\b|人間界', r'인간세계|인간 세계', '인간계'),
    (r'\bEvil Academy\b|邪悪学園', r'악의\s*아카데미|악마\s*아카데미|사악한\s*아카데미|에빌\s*아카데미|이빌\s*아카데미|악의 학원', '사악학원'),
    (r'\bOverlord\b|魔王', r'대군주|오버로드|수장왕', '마왕'),
    (r'\bDean\b|理事長', r'학장|교장', '이사장'),
    (r'\bItem World\b|アイテム界', r'아이템\s*세계|물체 세계|항목 세계|물건의 세계', '아이템계'),
    (r'\bClass World\b|キャラ界', r'클래스 월드|클래스 세계|학급 세계', '캐릭터계'),
    (r'\b(?:Dimension|Dimensional) Gate\b', r'차원 게이트|차원의 게이트|차원문', '차원의 문'),
    (r'\b(?:delinquents?|delinquency)\b|不良', r'범죄자|비행 청소년|비행 학생|불량 학생', '불량학생'),
    (r'\bhonor students?\b|優等生', r'명예\s*학생|영예\s*학생|귀족\s*학생', '우등생'),
    (r'\bGeo[- ]?Blocks?\b', r'지오\s+블록|지오블록들', '지오블록'),
    (r'\bGeo[- ]?Panels?\b', r'지오판들?|지오\s+패널|지오패널들', '지오패널'),
    (r'\bBonus Gauge\b', r'보너스 매출|보너스 계량기|보너스 측정기', '보너스 게이지'),
    (r'\b(?:Evility|Evilities)\b', r'에빌리티|에빌리티스|이빌리티|비비티', '마빌리티'),
    (r'\bMagichange\b', r'마지스카이즈|마지체인즈|매직체인지|마기체인지|매직 체인지', '마체인지'),
    (r'\bVato Bros\b', r'바토 브라더스|바토 브라|왓토 형제|바토 브로스|바토 브러더스', '바토 형제'),
    (r'\bRaspberyl\b', r'라즈버릴|라스베릴|라스베리(?![아-힣])', '라즈베릴'),
    (r'\b(?:Almaz|Almas)\b', r'알마즈|알마스', '아르마스'),
    (r'\bAurum\b', r'아우럼|오륨|아룸', '아우룸'),
    (r'\bSalvatore\b', r'살바토로|살바도르|살바톨', '살바토레'),
    (r'\bGeoffrey\b', r'제프레이|제오프리|조프리|제프러리', '제프리'),
    (r'\bChewie\b', r'츄위|추이|체위', '츄이'),
    (r'\bCholo\b', r'촐로우|초로|첼로', '촐로'),
    (r'\bChurro\b', r'체로|츄로우', '츄로'),
    (r'\bFreshman Leader\b', r'신생 리더|신입생 리더|신입생 지도자', '신입생 대표'),
    (r'\bSpecial Moves?\b', r'특수 동작|특수 움직임|특수 움직임들', '특수기'),
    (r'\b(?:EQ|Evil Quotient)\b', r'1\.8\s*백만\s*(?:EQ)?|1\.8\s*만\s*EQ', '악마 지수 180만'),
    (r'\bSeat Changes?\b', r'석 변경|좌석 변경|좌석 변화', '자리 바꾸기'),
    (r'\bTeam Attacks?\b', r'팀 공격|팀어택|팀 어택', '연계 공격'),
    (r'\bHomeroom\b', r'호메로룸|호머룸', '홈룸'),
    (r'\bClass Reps?\b', r'교실 대표|클래스 대표|학급 대표', '반 대표'),
)
PARTICLE = r'(?:(으로|이랑|은|는|이|가|을|를|과|와|로|랑)(?![가-힣]))?'
TERMS = [(re.compile(source, re.I), re.compile('(?:' + old + ')' + PARTICLE), new)
         for source, old, new in TERM_RANGES]
PAIR = {particle: pair for pair in ('은 는', '이 가', '을 를', '과 와', '이랑 랑', '으로 로')
        for particle in pair.split()}
DEFERENCE = re.compile(r'\b(?:sir|madam|my lady|princess|your highness|teacher|sensei|mr|mrs|ms)\b', re.I)
MECHANICAL = (
    ('할 수 있는지 알아보기 위해', '가능한지 보려고'), ('것을 알 수 있습니다', '걸 알 수 있습니다'),
    ('할 수 있을 것입니다', '할 수 있습니다'), ('할 수 있었습니다', '할 수 있었어요'),
    ('하지 않을 수 없습니다', '할 수밖에 없습니다'), ('내가 생각하기에', '내 생각엔'),
    ('나의 생각으로는', '내 생각엔'), ('나는 생각한다', '내 생각이야'),
    ('그것이 바로', '그게 바로'), ('이것이 바로', '이게 바로'), ('그것은 바로', '그건 바로'),
    ('이것은 바로', '이건 바로'), ('무슨 말인지 알겠습니다', '무슨 뜻인지 알겠습니다'),
    ('감사드립니다.', '감사합니다.'), ('에게로 돌아가', '에게 돌아가'),
    ('내게로 와', '내게 와'), ('나의 경우에는', '나라면'), ('당신의 경우에는', '그쪽이라면'),
    ('이 곳', '이곳'), ('저 곳', '저곳'), ('그 곳', '그곳'), ('갈수 없', '갈 수 없'),
    ('할수 있', '할 수 있'), ('볼수 있', '볼 수 있'), ('될수 있', '될 수 있'),
)


def speakers(archive):
    table = read_archive(archive)
    talk = member(archive, table, 'talk.dat')
    base, offsets = parse_talk(talk)
    output = {}
    for record, (start, end) in enumerate(zip(offsets, offsets[1:])):
        data = talk[base + start:base + end]
        cursor = 0
        speaker = ''
        for page, group in enumerate(talk_pages(data)):
            matches = SPEAKER_CHANGE.findall(data[cursor:group[0][0]])
            if matches:
                speaker = SPEAKER_VOICE.get(int.from_bytes(matches[-1], 'little'), '')
            output[f'{record}:{page}'] = speaker
            cursor = group[-1][1]
    return output


def final_consonant(character):
    return (ord(character) - ord('가')) % 28 if HANGUL.fullmatch(character) else 0


def casual_ending(match):
    if match[1] in {'입니다', '입니까'} and match.start() > 0:
        return '이야' if final_consonant(match.string[match.start() - 1]) else '야'
    return CASUAL[match[1]]


def clean_segment(text, source, role):
    for old, new in MECHANICAL:
        text = text.replace(old, new)
    for source_term, pattern, new in TERMS:
        if source_term.search(source):
            consonant = final_consonant(new[-1])

            def inflect(match):
                if not match[1]:
                    return new
                particle = PAIR[match[1]].split()
                return new + particle[int(not consonant or (particle[1] == '로' and consonant == 8))]

            text = pattern.sub(inflect, text)
    text = re.sub(r' +([,?!…])', r'\1', text)
    text = text.replace('[ ', '[').replace(' ]', ']').replace('( ', '(').replace(' )', ')')
    if role == '프리니':
        text = text.replace('말임다입니다', '말임다').replace('입니다, 말임다', '임다')
        text = re.sub(r'(?<![가-힣])(?:도드|두드)(?![가-힣])', '말임다', text)
        if re.search(r'\b(?:Young Master|Master Mao|Master)\b', source, re.I):
            text = re.sub(r'젊은 마스터|젊은 주인님|젊은 주님|마스터 마오|마스터|주인님', '도련님', text)
        pattern, rules = PRINNY_END
        text = pattern.sub(lambda match: rules[match[1]], text)
    if role in {'마오', '라즈베릴', '츄이', '촐로', '츄로'} and not DEFERENCE.search(source):
        text = re.sub(r'(?<![가-힣])저는 ', '난 ', text)
        text = re.sub(r'(?<![가-힣])제가 ', '내가 ', text)
        text = re.sub(r'(?<![가-힣])제 ', '내 ', text)
        text = re.sub(r'(?<![가-힣])제게 ', '내게 ', text)
        if role in {'마오', '츄이', '촐로', '츄로'}:
            text = re.sub(r'(?<![가-힣])당신(?:이|은|의|을|에게)?(?![가-힣])',
                          lambda m: {'당신': '너', '당신이': '네가', '당신은': '넌', '당신의': '네',
                                     '당신을': '널', '당신에게': '네게'}[m[0]], text)
        pattern, _ = CASUAL_END
        text = pattern.sub(casual_ending, text)
        text = re.sub(r'(?<![가-힣])좋아요(?=[,.!?…])', '좋아', text)
    if role == '제프리' and 'young master' in source.casefold():
        text = re.sub(r'젊은 마스터|젊은 주인님|젊은 주님|마스터|주인님', '도련님', text)
        if re.fullmatch(r'Did you call for me, Young Master\?', source, re.I):
            text = '부르셨습니까, 도련님?'
    if role in {'아스카', '쿄코'} and 'my lady' in source.casefold():
        text = re.sub(r'우리 여인|우리 숙녀|나의 부인|여주님|공주님', '아가씨', text)
    return text


def review(audit, start, manual, output, report):
    original = GAME.read_bytes()
    packed = start.read_bytes()
    if hashlib.sha256(packed).hexdigest() != BASE_HASH:
        raise ValueError('Expected the 0.1.7 preview input')
    speaker_index = speakers(original)
    data = json.loads(audit.read_text(encoding='utf-8'))['dialogue']
    hand = json.loads(manual.read_text(encoding='utf-8'))
    protected = {key for file in (ROOT / 'talk-ko.json', ROOT / 'talk-repair-ko.json')
                 for key in json.loads(file.read_text(encoding='utf-8'))}
    changes, counts, failed, samples = {}, Counter(), [], []
    for row in data:
        key = row['id']
        role = speaker_index[key]
        source = ' '.join(row['source'].split('\n'))
        old = ' '.join(row['target'].split())
        if key in hand:
            new = hand[key]
            kind = 'scene'
        elif row['state'] == '한글 적용' and key not in protected:
            new = ''.join(part if i % 2 else clean_segment(part, source, role)
                          for i, part in enumerate(FORMAT.split(old)))
            kind = 'corpus'
        else:
            continue
        if ' '.join(new.split()) == old:
            continue
        lines = fit([new], row['lines'])
        if (not lines or not HANGUL.search(new) or not clean(new)
                or FORMAT.findall(' '.join(lines)) != FORMAT.findall(source)):
            failed.append({'id': key, 'speaker': role, 'source': row['source'], 'proposed': new,
                           'lines': row['lines'], 'group': kind})
            continue
        after = ' '.join(normalize(' '.join(lines)).split())
        if after == old:
            continue
        counts[kind] += 1
        changes[key] = lines
        samples.append({'id': key, 'speaker': role, 'group': kind, 'before': old, 'after': after})
    missing = hand.keys() - speaker_index.keys()
    if missing:
        raise ValueError(f'Unknown dialogue page IDs: {sorted(missing)}')
    result = {'checked': len(data), 'identified': sum(bool(speaker_index[row['id']]) for row in data),
              'changes': dict(counts), 'rejected': failed, 'revisions': samples}
    report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    if any(entry['group'] == 'scene' for entry in failed):
        raise ValueError(f'Manual pages did not fit: {[entry["id"] for entry in failed if entry["group"] == "scene"]}')
    output.write_text(json.dumps(changes, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'{len(data)} checked, {dict(counts)} changes, {len(failed)} candidates kept at their previous text')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--audit', type=Path, default=ROOT / 'audit-0.1.7.local.json')
    parser.add_argument('--start', type=Path, default=ROOT / 'START.complete-review.local.dat')
    parser.add_argument('--manual', type=Path, default=ROOT / 'story-review-ko.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'talk-polished.local.json')
    parser.add_argument('--report', type=Path, default=ROOT / 'dialogue-review-0.1.8.local.json')
    args = parser.parse_args()
    review(args.audit, args.start, args.manual, args.output, args.report)
