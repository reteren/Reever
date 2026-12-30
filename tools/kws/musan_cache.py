"""MUSAN (шум, музыка, речь; CC BY 4.0, openslr.org/17) → отрицательные примеры детектора.

Архив (11 ГБ) не распаковывается: читается потоком, целым файлом или частями
data/musan/parts/000, 001, … Обучение — одним файлом int16 с разметкой
(data/cache/musan-train.i16 и .json), отложенная часть — обычными WAV в
data/musan/test/<вид>/, чтобы её слышал и детектор на Rust (wake_pack_probe).
Отложенность зависит только от имени файла: повторный запуск делит так же.

    .venv\\Scripts\\python musan_cache.py
"""

from __future__ import annotations

import io
import json
import tarfile
import wave
import zlib
from pathlib import Path

import numpy as np

RATE = 16_000
DATA = Path(__file__).resolve().parent / "data"
SOURCE = DATA / "musan"
CACHE = DATA / "cache" / "musan-train"
KINDS = ("noise", "music", "speech")
# Часов на вид: шум берётся весь (~6 ч), музыки и речи хватает части.
TRAIN_HOURS = {"noise": 99.0, "music": 14.0, "speech": 12.0}
TEST_HOURS = {"noise": 99.0, "music": 4.0, "speech": 3.0}
TEST_SHARE = 20  # процентов файлов


class Chain(io.RawIOBase):
    """Части архива подряд, как один файл."""

    def __init__(self, paths: list[Path]):
        self.paths, self.current = list(paths), None

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        while True:
            if self.current is None:
                if not self.paths:
                    return 0
                self.current = self.paths.pop(0).open("rb")
            got = self.current.readinto(buffer)
            if got:
                return got
            self.current.close()
            self.current = None


def source() -> list[Path]:
    parts = sorted(p for p in (SOURCE / "parts").glob("[0-9][0-9][0-9]") if p.with_name(p.name + ".ok").is_file())
    return parts or [SOURCE / "musan.tar.gz"]


def held_out(name: str) -> bool:
    return zlib.crc32(name.encode()) % 100 < TEST_SHARE


def main() -> None:
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    hours = {(kind, test): 0.0 for kind in KINDS for test in (False, True)}
    spans: dict[str, list] = {kind: [] for kind in KINDS}
    offset = 0
    raw = CACHE.with_suffix(".i16")
    stream = io.BufferedReader(Chain(source()), 1 << 20)
    with raw.open("wb") as out, tarfile.open(fileobj=stream, mode="r|gz") as tar:
        for item in tar:
            kind = item.name.split("/")[1] if item.name.count("/") > 1 else ""
            if kind not in KINDS or not item.name.endswith(".wav"):
                continue
            name = Path(item.name).name
            test = held_out(name)
            if hours[kind, test] >= (TEST_HOURS if test else TRAIN_HOURS)[kind]:
                continue
            data = tar.extractfile(item).read()
            with wave.open(io.BytesIO(data)) as wav:
                if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (RATE, 1, 2):
                    raise SystemExit(f"{item.name}: ждали 16 кГц моно 16 бит")
                pcm = wav.readframes(wav.getnframes())
            hours[kind, test] += len(pcm) / 2 / RATE / 3600
            if test:
                path = SOURCE / "test" / kind / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            else:
                out.write(pcm)
                spans[kind].append((offset, len(pcm) // 2))
                offset += len(pcm) // 2
    CACHE.with_suffix(".json").write_text(json.dumps(spans), encoding="utf-8")
    for kind in KINDS:
        print(f"{kind}: обучение {hours[kind, False]:.1f} ч, отложено {hours[kind, True]:.1f} ч")


def load() -> dict[str, list[np.ndarray]]:
    spans = json.loads(CACHE.with_suffix(".json").read_text(encoding="utf-8"))
    data = np.memmap(CACHE.with_suffix(".i16"), dtype="<i2", mode="r")
    return {kind: [data[o:o + n] for o, n in items] for kind, items in spans.items()}


if __name__ == "__main__":
    main()
