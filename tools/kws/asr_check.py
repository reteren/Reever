"""Проверка клипов большой моделью (Parakeet v3, sherpa-onnx): слышно ли в них wake-слово.

Используется как фильтр синтеза и клонированных голосов: в корпус идёт только то, где
модель распознала «river» (или его запись), а слово найдено по меткам времени.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import numpy as np
import sherpa_onnx

MODELS = Path(os.environ.get("LOCALAPPDATA", "")) / "com.troid.reever" / "models"
# Что из этого скачала программа: старый пакет int8 или свой int4.
PACKS = [MODELS / "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8", MODELS / "reever-parakeet-v3-int4-accurate"]
WAKE_RE = re.compile(r"^(river|rivers|reever|riva|rivver|ривер|ривьер|ревер|рівер|ривър)$", re.IGNORECASE)


def recognizer() -> sherpa_onnx.OfflineRecognizer:
    pack = next((p for p in PACKS if (p / "tokens.txt").is_file()), None)
    if pack is None:
        raise SystemExit(f"нет Parakeet v3 в {MODELS}: скачайте модель в программе")
    suffix = ".int8.onnx" if (pack / "encoder.int8.onnx").is_file() else ".onnx"
    return sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=str(pack / f"encoder{suffix}"), decoder=str(pack / f"decoder{suffix}"),
        joiner=str(pack / f"joiner{suffix}"), tokens=str(pack / "tokens.txt"),
        model_type="nemo_transducer", num_threads=4)


def words(rec: sherpa_onnx.OfflineRecognizer, audio: np.ndarray, rate: int = 16_000) -> list[tuple[str, float, float]]:
    """Слова с началом и концом (с): токены BPE склеиваются по «▁»."""
    stream = rec.create_stream()
    padded = np.concatenate([np.zeros(int(0.3 * rate), np.float32), audio.astype(np.float32), np.zeros(int(0.5 * rate), np.float32)])
    stream.accept_waveform(rate, padded)
    rec.decode_stream(stream)
    result = stream.result
    out: list[list] = []
    for i, (token, start) in enumerate(zip(result.tokens, result.timestamps)):
        if token.startswith(("▁", " ")) or not out:
            out.append([token.lstrip("▁ "), start - 0.3, start - 0.3])
        else:
            out[-1][0] += token
        nxt = result.timestamps[i + 1] if i + 1 < len(result.timestamps) else start + 0.12
        out[-1][2] = min(nxt, start + 0.4) - 0.3
    return [(re.sub(r"[^\w]", "", w), s, e) for w, s, e in out]


def find_wake(rec, audio: np.ndarray, rate: int = 16_000) -> tuple[float, float] | None:
    for word, start, end in words(rec, audio, rate):
        if WAKE_RE.match(word):
            return start, end
    return None
