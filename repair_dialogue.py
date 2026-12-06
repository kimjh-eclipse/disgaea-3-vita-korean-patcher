"""Generate replacement drafts for missing dialogue and corrupt draft segments."""

import argparse
import json
import re
from pathlib import Path

import ctranslate2
import sentencepiece

from build_patch import dialogue_lines, translated
from localize import HANGUL, ROOT
from translate import EXACT, FORMAT, POST_EDIT, read_jsonl, source_parts


JAPANESE = re.compile(r"[\u3041-\u3096\u30a1-\u30fa\u4e00-\u9fff]")
BROKEN = re.compile(r"[⁇�]")


def text_candidates(model, tokenizer, texts, language):
    tokens = [[language, *tokenizer.encode(text, out_type=str), "</s>"] for text in texts]
    results = model.translate_batch(
        tokens, target_prefix=[["kor_Hang"]] * len(tokens), beam_size=4,
        num_hypotheses=4, disable_unk=True, max_decoding_length=160,
    )
    for result in results:
        candidates = []
        for hypothesis in result.hypotheses:
            text = tokenizer.decode([token for token in hypothesis if token != "kor_Hang"])
            text = re.sub(r"\s+", " ", text).strip()
            for old, new in POST_EDIT:
                text = text.replace(old, new)
            if HANGUL.search(text) and not (BROKEN.search(text) or FORMAT.search(text)):
                if text not in candidates:
                    candidates.append(text)
        yield candidates


def repair(audit, output, model_path, threads):
    cache = {row["text"]: row["ko"] for row in read_jsonl(ROOT / "mt.local.jsonl")}
    requests = {"eng_Latn": {}, "jpn_Jpan": {}}
    for row in json.loads(audit.read_text(encoding="utf-8"))["dialogue"]:
        text = " ".join(row["source"].split("\n"))
        primary = translated(text, cache)
        if row["state"] == "일본어·한자 원문":
            language = "jpn_Jpan"
        elif row["state"] == "영문 미적용" or {"깨진 문자", "일본어·한자 혼용 후보"}.intersection(row["flags"]):
            if primary and not BROKEN.search(primary) and dialogue_lines(primary, row["lines"]):
                continue
            language = "eng_Latn"
        else:
            continue
        for part in source_parts(text)[::2]:
            part = part.strip()
            if not part or part.casefold() in EXACT:
                continue
            detected = "jpn_Jpan" if JAPANESE.search(part) else language
            budget = row["lines"] * 23
            requests[detected][part] = min(budget, requests[detected].get(part, budget))
    done = {(row["language"], row["text"]) for row in read_jsonl(output)}
    tokenizer = sentencepiece.SentencePieceProcessor(model_proto=(model_path / "sentencepiece.bpe.model").read_bytes())
    model = ctranslate2.Translator(str(model_path), device="cpu", compute_type="int8", intra_threads=threads)
    with output.open("a", encoding="utf-8") as handle:
        for language, sources in requests.items():
            pending = [source for source in sources if (language, source) not in done]
            print(f"{language}: {len(pending)} pending of {len(sources)}", flush=True)
            for start in range(0, len(pending), 32):
                group = pending[start:start + 32]
                for source, choices in zip(group, text_candidates(model, tokenizer, group, language), strict=True):
                    handle.write(json.dumps(dict(language=language, text=source, choices=choices), ensure_ascii=False) + "\n")
                handle.flush()
                print(f"{language}: {start + len(group)}/{len(pending)}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", type=Path, default=ROOT / "audit-0.1.5.local" / "audit.json")
    parser.add_argument("--output", type=Path, default=ROOT / "mt.repair.local.jsonl")
    parser.add_argument("--model", type=Path, default=ROOT / "nllb-ko.local.model")
    parser.add_argument("--threads", type=int, default=8)
    options = parser.parse_args()
    repair(options.audit, options.output, options.model, options.threads)
