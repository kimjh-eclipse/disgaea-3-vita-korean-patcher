"""Generate resumable Korean drafts with the local NLLB model."""

import argparse
import json
import re
from pathlib import Path

import ctranslate2
import sentencepiece

from localize import HANGUL, LETTER, ROOT

FORMAT = re.compile(
    r"(%(?:%|[-+#0.*0-9]*[diuoxXfFeEgGaAcspn])|%|\\[nrt]|[\r\n\t]|"
    r"<[^>]*>|\{[^}]*\}|[○●△□×χφ㌔㍉бъэы☆★※]+)"
)
DOOD = re.compile(r"\s*,?\s*\bdood\b(?=[.!?]*\s*$)", re.I)
GLOSSARY = {
    "Evility": "마빌리티",
    "Evilities": "마빌리티",
    "Netherworld": "마계",
    "Item World": "아이템계",
    "Class World": "캐릭터계",
    "Classroom": "교실",
    "Humanoid": "인간형",
    "Raspberyl": "라즈베릴",
    "Almaz": "아르마스",
    "Mao": "마오",
    "Mr. Champloo": "참플 선생님",
    "Sapphire": "사파이어",
    "Asuka": "아스카",
    "Kyoko": "쿄코",
    "Geoffrey": "제프리",
    "Prinny": "프리니",
    "Freshman": "신입생",
    "Delinquent": "불량학생",
    "Honor Student": "우등생",
    "Overlord": "마왕",
    "Skill": "기술",
    "Leader": "리더",
    "Equipment": "장비",
    "Save Data": "저장 데이터",
    "Item Bag": "아이템 가방",
    "Warehouse": "창고",
    "Help": "도움말",
    "Status": "상태",
    "Cancel": "취소",
    "Settings": "설정",
    "Save": "저장",
    "Load": "불러오기",
    "Continue": "이어하기",
    "Game Over": "게임 오버",
    "Start": "시작",
    "Move": "이동",
    "Attack": "공격",
    "Defend": "방어",
    "End Turn": "턴 종료",
    "Turn End": "턴 종료",
    "Execute": "실행",
    "Yes": "예",
    "No": "아니요",
    "On": "켜기",
    "Off": "끄기",
    "New Game": "새 게임",
}
EXACT = {key.casefold(): value for key, value in GLOSSARY.items()}
POST_EDIT = (
    ("아이템 세계", "아이템계"),
    ("항목 세계", "아이템계"),
    ("클래스 세계", "캐릭터계"),
    ("귀족 학생", "우등생"),
    ("불량 학생", "불량학생"),
    ("프린니", "프리니"),
    ("라스베릴", "라즈베릴"),
    ("라즈버릴", "라즈베릴"),
    ("알마즈", "아르마스"),
    ("황천세계", "마계"),
    ("저저세계", "마계"),
    ("마오쩌둥", "마오"),
)


def source_parts(text):
    return FORMAT.split(DOOD.sub("", text))


def read_jsonl(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def translate(catalog, cache_path, model_path, threads):
    model = ctranslate2.Translator(str(model_path), device="cpu", compute_type="int8",
                                 inter_threads=1, intra_threads=threads)
    tokenizer = sentencepiece.SentencePieceProcessor(
        model_proto=(model_path / "sentencepiece.bpe.model").read_bytes()
    )
    rows = read_jsonl(catalog)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cached = {row["text"] for row in read_jsonl(cache_path)}
    unique = dict.fromkeys(
        part.strip() for row in rows for part in source_parts(row["text"])[::2]
        if LETTER.search(part)
    )
    pending = [text for text in unique if text not in cached]
    print(f"{len(cached)} cached; {len(pending)} pending", flush=True)
    with cache_path.open("a", encoding="utf-8") as handle:
        for offset in range(0, len(pending), 96):
            group = pending[offset:offset + 96]
            query = [text for text in group if text.casefold() not in EXACT]
            translations = {text: EXACT[text.casefold()] for text in group if text not in query}
            tokens = [["eng_Latn", *tokenizer.encode(text, out_type=str), "</s>"] for text in query]
            if tokens:
                output = model.translate_batch(
                    tokens, target_prefix=[["kor_Hang"]] * len(tokens), beam_size=1,
                    max_batch_size=96, max_input_length=220, max_decoding_length=160,
                )
                for source, translated in zip(query, output):
                    raw = translated.hypotheses[0]
                    korean = tokenizer.decode([token for token in raw if token not in ("kor_Hang", "</s>")])
                    korean = re.sub(r"\s+", " ", korean).strip()
                    for old, new in POST_EDIT:
                        korean = korean.replace(old, new)
                    if HANGUL.search(korean) and not FORMAT.search(korean):
                        translations[source] = korean
            for source in group:
                handle.write(json.dumps({"text": source, "ko": translations.get(source, source)},
                                        ensure_ascii=False) + "\n")
            handle.flush()
            done = min(offset + len(group), len(pending))
            print(f"{done}/{len(pending)}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=ROOT / "catalog.local.jsonl")
    parser.add_argument("--cache", type=Path, default=ROOT / "mt.local.jsonl")
    parser.add_argument("--model", type=Path, default=ROOT.parent / "work_marz" / "mt_model")
    parser.add_argument("--threads", type=int, default=8)
    args = parser.parse_args()
    translate(args.catalog, args.cache, args.model, args.threads)


if __name__ == "__main__":
    main()
