"""Русские «Ривер, …» голосами дикторов FLEURS: ZONOS3-Mini (веса Apache-2.0).

Одно слово модель часто не заканчивает — дописывает хвост, поэтому синтезируется фраза, а
границы слова берутся по меткам Parakeet (asr_check.py). Где модель слово не расслышала
(«Тривер», «Бривер»), клип не берётся. Формат data/zonos/clips.jsonl — как у
globe_river.py, для --real-wake. С --confusable — то же для созвучных и частых в разговоре
слов (data/zonos/confusable.jsonl): отрицательные примеры, клип с «ривер» не берётся.

Диктор — эмбеддинг одного клипа FLEURS (5–15 с). Меток дикторов в FLEURS нет: один человек
может попасть под разными номерами.

После обрыва продолжает с места: готовые клипы записаны в clips.jsonl.

    uv pip install --python .venv/Scripts/python.exe soundfile soxr accelerate ^
        "transformers @ git+https://github.com/huggingface/transformers"
    .venv\\Scripts\\python gen_zonos.py --lang ru_ru --phrases 3
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import random
import sys
import time
from pathlib import Path

import numpy as np
import soundfile
import soxr
import torch

import asr_check

MODEL = "Zyphra/ZONOS3-Mini"
RATE = 16_000
DATA = Path(__file__).resolve().parent / "data"
OUT = DATA / "zonos"
PHRASES = [
    "Ривер, открой браузер.", "Ривер, найди рецепт борща.", "Ривер, сделай громче.",
    "Ривер, включи музыку.", "Ривер, который час?", "Ривер, запусти игру.",
    "Ривер, напиши сообщение.", "Ривер, закрой вкладку.", "Ривер, следующий трек.",
    "Ривер, поставь на паузу.", "Ривер, покажи погоду.", "Ривер, поставь таймер.",
    "Ривер, выключи звук.", "Ривер, открой папку загрузки.", "Ривер, переведи текст.",
]
# На чём детектор срабатывает в живом разговоре: «р», «и-е», «да-да», короткие отклики.
CONFUSABLE = [
    "Привет, как дела?", "Реверс не включается.", "Драйвер опять слетел.", "Сервер упал, подожди.",
    "Ревёт как медведь.", "Рейвер пришёл на концерт.", "Рёбер у него двенадцать.", "Ливер я не ем.",
    "Рики, иди сюда.", "Да-да-да, конечно.", "Или вот так.", "Или один, или два.", "Что это такое?",
    "Не уверен, что это работает.", "Верно, так и есть.", "Ребята, вы где?", "Рубеж мы уже прошли.",
    "Север далеко отсюда.", "Рывок был сильный.", "Реви не реви, а делать надо.", "Клевер зацвёл.",
    "Рэпер выпустил альбом.", "Ровер едет по Марсу.", "Триггер сработал рано.", "Универ сегодня закрыт.",
    "Ривьера летом прекрасна.", "Вера, ты слышишь?", "Веер лежит на столе.", "Ревизор приехал утром.",
    "Дверь закрой, пожалуйста.", "И вер тоже нет.", "Рулит он неплохо.", "Угу, ага, понял.", "Ой, всё, хватит.",
    "Три вертолёта в небе.", "Перевер, то есть переверни.", "Зверь убежал в лес.", "Резерв ещё остался.",
]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--lang", default="ru_ru", help="папка FLEURS с образцами голоса")
    p.add_argument("--phrases", type=int, default=3, help="фраз на голос")
    p.add_argument("--voices", type=int, default=0, help="сколько голосов, 0 — все")
    p.add_argument("--seed", type=int, default=5)
    p.add_argument("--confusable", action="store_true", help="созвучные фразы вместо «Ривер, …»")
    args = p.parse_args()

    from transformers import AutoProcessor, Zonos3MiniForConditionalGeneration
    from transformers.audio_utils import load_audio

    source = DATA / "fleurs" / args.lang
    rows = [r for r in csv.reader(open(source / "dev.tsv", encoding="utf-8"), delimiter="\t", quoting=csv.QUOTE_NONE)
            if 5 * RATE <= int(r[-2]) <= 15 * RATE and (source / "dev" / r[1]).is_file()]
    rng = random.Random(args.seed)
    rng.shuffle(rows)
    rows = rows[:args.voices or None]

    clips = OUT / "clips"
    clips.mkdir(parents=True, exist_ok=True)
    phrases = CONFUSABLE if args.confusable else PHRASES
    prefix = "c" if args.confusable else ""
    log = OUT / ("confusable.jsonl" if args.confusable else "clips.jsonl")
    done = {json.loads(line)["key"] for line in log.read_text(encoding="utf-8").splitlines() if line.strip()} if log.is_file() else set()

    device = "cuda" if torch.cuda.is_available() else "cpu"
    processor = AutoProcessor.from_pretrained(MODEL)
    model = Zonos3MiniForConditionalGeneration.from_pretrained(
        MODEL, dtype=torch.float16 if device == "cuda" else None).to(device).eval()
    rate = processor.feature_extractor.sampling_rate
    rec = asr_check.recognizer()

    kept = missed = 0
    started = time.time()
    with log.open("a", encoding="utf-8") as manifest:
        for n, row in enumerate(rows):
            stem = Path(row[1]).stem
            # Фразы голоса не зависят от того, что уже сделано: повтор даёт те же клипы.
            pick = random.Random(f"{args.seed}-{stem}").sample(range(len(phrases)), args.phrases)
            todo = [k for k in pick if f"{args.lang}|{stem}|{k}" not in done]
            if not todo:
                continue
            voice = load_audio(str(source / "dev" / row[1]), sampling_rate=rate)
            feats = processor.feature_extractor(voice, sampling_rate=rate, return_tensors="pt").to(device)
            with torch.no_grad():
                embedding = model.get_speaker_embeddings(
                    feats.input_features.to(model.dtype), feats.input_features_mask).speaker_embeddings
            for k in todo:
                chat = [{"role": "user", "content": [{"type": "audio"}, {"type": "text", "text": phrases[k]}]}]
                torch.manual_seed(1000 * n + k)
                inputs = processor.apply_chat_template(
                    chat, tokenize=True, return_dict=True,
                    processor_kwargs={"language": "ru", "speaker_embeddings": embedding, "text_normalization": False},
                ).to(device)
                with torch.no_grad():
                    result = model.generate(**inputs, return_dict_in_generate=True, max_new_tokens=400)
                part = clips / f"{prefix}part.wav"
                processor.save_audio(processor.decode(result.audio_sequences, result.sequences), str(part))
                audio, source_rate = soundfile.read(str(part), dtype="float32", always_2d=True)
                audio = soxr.resample(audio.mean(axis=1), source_rate, RATE).astype(np.float32)
                words = asr_check.words(rec, audio)
                record = {"key": f"{args.lang}|{stem}|{k}", "speaker": f"zonos-{stem}", "gender": row[-1].lower(),
                          "lang": "zonos-ru", "text": phrases[k], "file": None}
                # Только первое слово: «на риверфори…» и повторы — брак синтеза.
                heard = [bool(asr_check.WAKE_RE.match(w[0])) for w in words]
                if words and (not any(heard) if args.confusable else heard[0]):
                    name = f"{prefix}{stem}-{k}.wav"
                    soundfile.write(str(clips / name), np.clip(audio, -1, 1), RATE, subtype="PCM_16")
                    record.update(file=f"clips/{name}", wake_start=round(max(0.0, words[0][1]), 3), wake_end=round(words[0][2], 3))
                    kept += 1
                else:
                    record["heard"] = " ".join(w[0] for w in words)
                    missed += 1
                manifest.write(json.dumps(record, ensure_ascii=False) + "\n")
                manifest.flush()
                os.fsync(manifest.fileno())
            if n % 10 == 9:
                print(f"{n + 1}/{len(rows)} голосов: взято {kept}, брак {missed}, {time.time() - started:.0f} с", flush=True)
    print(f"готово: взято {kept}, брак {missed}, {time.time() - started:.0f} с")


if __name__ == "__main__":
    sys.exit(main())
