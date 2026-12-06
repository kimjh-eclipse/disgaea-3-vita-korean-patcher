"""Compare the USA localization with the original files without modifying either."""

import argparse
import hashlib
import json
import re
import struct
from collections import Counter
from pathlib import Path

from build_patch import FORMAT, collect, dialogue_lines, encode_text, read_jsonl, source_parts, translated
from localize import GAME, HANGUL, ROOT, decode_lzs, member, normalize, parse_talk, read_archive, read_game, talk_pages


LETTERS = re.compile(r"[A-Za-z]+(?:[’'-][A-Za-z]+)*")
CJK = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")
PLACEHOLDERS = re.compile(r"[⁇�]")
STATS = set("HP SP ATK DEF INT RES HIT SPD EXP HL LV LVL KO EQ CRT MOV MV JMP POP RQ DLC NPC OK".split())
STORY_ATLASES = {
    "anm0102.dat": "본편 도입 내레이션 33줄",
    "anm0101.dat": "본편 도입 만화 말풍선·효과음",
    "anm0202.dat": "제2화 내레이션",
    "anm0302.dat": "제3화 내레이션",
    "anm0402.dat": "제4화 내레이션",
    "anm0502.dat": "제5화 내레이션",
    "anm0602.dat": "제6화 내레이션",
    "anm0802.dat": "후반부 내레이션",
    "anm0902.dat": "후반부 내레이션",
    "anm1002.dat": "결말 내레이션",
    "anm1100.dat": "결말 내레이션·크레딧",
    "anm1300.dat": "외전 내레이션",
    "anm1301.dat": "외전 자막과 연출",
    "anm1401.dat": "외전 내레이션",
    "anm1801.dat": "추가 시나리오 내레이션",
    "anm1812.dat": "추가 시나리오 내레이션",
    "anm1821.dat": "추가 시나리오 내레이션",
    "anm1822.dat": "추가 시나리오 내레이션",
    "anm1841.dat": "추가 시나리오 내레이션",
    "anm1851.dat": "추가 시나리오 내레이션",
    "anm1861.dat": "추가 시나리오 내레이션",
}


def read_text(data):
    return normalize(data.split(b"\0", 1)[0].decode("utf-8", errors="replace"))


def english_words(text):
    return [
        word for word in LETTERS.findall(FORMAT.sub(" ", text))
        if len(word) >= 2 and word not in STATS
    ]


def flags_for(source, target, translated_to_korean, width_budget=None):
    flags = []
    words = english_words(target)
    if translated_to_korean and words:
        flags.append("영문 혼용 후보")
    if PLACEHOLDERS.search(target):
        flags.append("깨진 문자")
    if translated_to_korean and CJK.search(target):
        flags.append("일본어·한자 혼용 후보")
    if translated_to_korean and width_budget is not None and len(target) > width_budget:
        flags.append("너비 점검 후보")
    if FORMAT.findall(source) != FORMAT.findall(target):
        flags.append("서식 기호 차이")
    return flags


def item_rows(source, target, decode_back, candidates, mapping):
    count, duplicate = struct.unpack_from("<II", source)
    stride, remainder = divmod(len(source) - 8, count)
    if duplicate != count or remainder or len(target) != len(source) or target[:8] != source[:8]:
        raise ValueError("Item table layout changed unexpectedly")
    result = []
    for index in range(count):
        base = 8 + index * stride
        for label, offset, limit, width in (("이름", 0, 90, 8), ("설명", 90, stride, 35)):
            src_bytes = source[base + offset:base + limit].split(b"\0", 1)[0]
            dst_bytes = target[base + offset:base + limit].split(b"\0", 1)[0]
            src = read_text(src_bytes)
            dst = read_text(dst_bytes).translate(decode_back)
            applied = src_bytes != dst_bytes and bool(HANGUL.search(dst))
            flags = flags_for(src, dst, applied, width)
            candidate = candidates.get((index, offset))
            if src_bytes == dst_bytes and src == "EX-10" and label == "이름":
                state = "원문 명칭 유지"
            elif applied:
                state = "한글 적용"
            elif not src:
                state = "원문 공란"
            else:
                state = "영문 미적용"
                if candidate and len(encode_text(candidate, mapping)) > len(src_bytes):
                    flags.append("번역이 현재 쓰기 길이 초과")
                elif candidate:
                    flags.append("초안 있음·적용 조건 점검")
                else:
                    flags.append("적용할 초안 없음")
            result.append({
                "id": f"mitem:{index}:{offset}", "group": label, "state": state,
                "source": src, "target": dst, "flags": flags, "words": english_words(dst),
                "width": len(dst), "bytes": len(dst_bytes), "original_bytes": len(src_bytes),
            })
    return result


def without_text(record, groups):
    segments = []
    previous = 0
    for page in groups:
        for start, end, _ in page:
            segments.append(record[previous:start])
            previous = end
    segments.append(record[previous:])
    return segments


def dialogue_rows(source, target, decode_back, preview, full):
    base, old_offsets = parse_talk(source)
    new_base, new_offsets = parse_talk(target)
    if base != new_base or len(old_offsets) != len(new_offsets):
        raise ValueError("Dialogue record count changed unexpectedly")
    result = []
    shape_errors = []
    for index in range(len(old_offsets) - 1):
        src_record = source[base + old_offsets[index]:base + old_offsets[index + 1]]
        dst_record = target[base + new_offsets[index]:base + new_offsets[index + 1]]
        original = list(talk_pages(src_record))
        current = list(talk_pages(dst_record))
        if [len(p) for p in original] != [len(p) for p in current] or without_text(src_record, original) != without_text(dst_record, current):
            shape_errors.append(index)
            continue
        for page, (old_page, new_page) in enumerate(zip(original, current, strict=True)):
            src_lines = [text for _, _, text in old_page]
            dst_lines = [text.translate(decode_back) for _, _, text in new_page]
            src = " ".join(src_lines)
            dst = " ".join(dst_lines)
            old_bytes = [src_record[i:j] for i, j, _ in old_page]
            new_bytes = [dst_record[i:j] for i, j, _ in new_page]
            applied = old_bytes != new_bytes and HANGUL.search(dst)
            english = bool(english_words(src)) or bool(re.search(r"\b[IA]\b", FORMAT.sub(" ", src)))
            has_latin = bool(LETTERS.search(FORMAT.sub(" ", src)))
            flags = flags_for(src, dst, applied)
            if applied:
                state = "한글 적용"
                if max(map(len, dst_lines), default=0) > 23:
                    flags.append("대사창 너비 초과")
            elif english:
                state = "영문 미적용"
                draft = translated(src, preview)
                if draft and dialogue_lines(draft, len(src_lines)) is None:
                    flags.append("초안이 줄 제한 초과")
                elif draft:
                    flags.append("적용 조건 점검")
                elif any(part.strip() in preview for i, part in enumerate(source_parts(src)) if i % 2 == 0):
                    flags.append("초안 형식 또는 언어 점검")
                else:
                    flags.append("배포용 초안 없음")
                full_draft = translated(src, full)
                if full_draft:
                    flags.append("별도 번역 초안 있음")
                    if dialogue_lines(full_draft, len(src_lines)) is None:
                        flags.append("별도 초안 줄 제한 초과")
                    if PLACEHOLDERS.search(full_draft):
                        flags.append("별도 초안에 깨진 문자")
            elif CJK.search(src):
                state = "일본어·한자 원문"
                if dst != src:
                    flags.append("원문 한자 글꼴 충돌 후보")
            elif has_latin:
                state = "짧은 영문·약어"
            else:
                state = "기호·숫자"
            result.append({
                "id": f"{index}:{page}", "group": "텍스트 대사", "state": state,
                "source": "\n".join(src_lines), "target": "\n".join(dst_lines),
                "flags": flags, "words": english_words(dst),
                "width": max(map(len, dst_lines), default=0), "lines": len(src_lines),
            })
    return result, len(old_offsets) - 1, shape_errors


def graphic_rows(source, target):
    old_table = read_archive(source)
    new_table = read_archive(target)
    if old_table != new_table:
        raise ValueError("Animation archive layout changed unexpectedly")
    entries = []
    for name, description in STORY_ATLASES.items():
        changed = member(source, old_table, name) != member(target, new_table, name)
        entries.append({
            "id": name, "group": "이미지 자막", "source": description,
            "target": "한글 그래픽 리소스 반영" if changed else "원본 그래픽 사용",
            "state": "그래픽 수정" if changed else "그래픽 원문",
            "flags": [] if changed else ["이미지 별도 번역 필요"], "words": [],
        })
    return entries, len(old_table)


def summary(rows):
    return {
        "total": len(rows),
        "states": dict(Counter(row["state"] for row in rows)),
        "flags": dict(Counter(flag for row in rows for flag in row["flags"])),
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--patched-start", type=Path, required=True)
    cli.add_argument("--patched-animation", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    original, orig_table, orig_db, orig_db_table = read_game(GAME)
    current = args.patched_start.read_bytes()
    expected = "3e64efc27a22d577c48dbf2ef4a21bf8e6324c758c685927c94835c38c18b69a"
    if hashlib.sha256(current).hexdigest() != expected:
        raise ValueError("Expected the verified 0.1.5 START.dat build")
    current_table = read_archive(current)
    current_db = decode_lzs(member(current, current_table, "database.lzs"))
    current_db_table = read_archive(current_db)
    mapping = json.loads((ROOT / "font-map.json").read_text(encoding="utf-8"))
    reverse = str.maketrans({glyph: ko for ko, (glyph, index) in mapping.items()})
    preview_path = ROOT / "mt.preview.local.jsonl"
    _, _, drafts = collect(ROOT / "catalog.local.jsonl", preview_path, ROOT / "catalog.db.local.jsonl",
                           ROOT / "mt.db.preview.local.jsonl", "full")
    items = item_rows(member(orig_db, orig_db_table, "mitem.dat"),
                      member(current_db, current_db_table, "mitem.dat"), reverse, drafts["mitem.dat"], mapping)
    preview = {row["text"]: row["ko"] for row in read_jsonl(preview_path)}
    full = {row["text"]: row["ko"] for row in read_jsonl(ROOT / "mt.local.jsonl")}
    dialogs, records, errors = dialogue_rows(member(original, orig_table, "talk.dat"),
                                             member(current, current_table, "talk.dat"), reverse, preview, full)
    animations = args.patched_animation.read_bytes()
    if hashlib.sha256(animations).hexdigest() != "b2a57405f5d8e7a4f213f912ad8605afc8ba0bf45f659b50fdc4529e1e014d69":
        raise ValueError("Expected the verified 0.1.5 ANM.dat build")
    graphics, members = graphic_rows(GAME.with_name("ANM.dat").read_bytes(), animations)
    if errors:
        raise ValueError(f"Could not align original dialogue records {errors}")
    stats = {
        "version": "0.1.5",
        "item_names": summary([row for row in items if row["group"] == "이름"]),
        "item_descriptions": summary([row for row in items if row["group"] == "설명"]),
        "dialogue": summary(dialogs), "dialogue_records": records,
        "graphics": summary(graphics), "animation_members": members,
    }
    audit = {"summary": stats, "items": items, "dialogue": dialogs, "graphics": graphics}
    args.output.write_text(json.dumps(audit, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
