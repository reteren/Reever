"""Живая русская речь с обычных микрофонов — отрицательные примеры детектора.

SOVA Dataset, RuDevices (CC BY 4.0, github.com/sovaai/sova-dataset): 101 ч разговорной речи с
расшифровкой. Ложные срабатывания в жизни даёт именно она («да-да-да», «или», «что это»), а
не чтение вслух и не шум. Архив несжатый, поэтому хватает его начала. Записи со словом,
похожим на «ривер», не берутся.

    .venv\\Scripts\\python rudevices.py fetch 3     # первые 3 ГБ, ~27 ч
    .venv\\Scripts\\python rudevices.py cache       # data/cache/rudevices.i16 и .json
"""

from __future__ import annotations

import io
import json
import sys
import tarfile
import urllib.parse
import urllib.request
import wave
import zlib
from pathlib import Path

import numpy as np

import fetch_parts
from musan_cache import DATA, RATE, Chain

FOLDER = "https://disk.yandex.ru/d/jz3k7pnzTpnTgw"
PARTS = DATA / "rudevices" / "parts"
CACHE = DATA / "cache" / "rudevices"
# Шире, чем WAKE_LIKE: расшифровка чужая, «ривера» и «ревер» тоже выкидываются.
WAKE_LIKE = ("ривер", "ревер", "river", "ривьер", "рівер")
TEST_SHARE = 15


def fetch(gigabytes: float) -> None:
    query = urllib.parse.urlencode({"public_key": FOLDER, "path": "/RuDevices.tar"})
    with urllib.request.urlopen(f"https://cloud-api.yandex.net/v1/disk/public/resources/download?{query}", timeout=60) as reply:
        url = json.load(reply)["href"]
    fetch_parts.fetch(url, PARTS, int(gigabytes * 1e9))


def cache() -> None:
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    parts = sorted(p for p in PARTS.glob("[0-9][0-9][0-9]") if p.with_name(p.name + ".ok").is_file())
    sounds: dict[str, tuple[int, int]] = {}
    texts: dict[str, str] = {}
    offset = 0
    with CACHE.with_suffix(".i16").open("wb") as out:
        try:
            with tarfile.open(fileobj=io.BufferedReader(Chain(parts), 1 << 20), mode="r|") as tar:
                for item in tar:
                    name = Path(item.name)
                    if not item.isfile() or name.name.startswith("._") or name.suffix not in (".wav", ".txt"):
                        continue
                    data = tar.extractfile(item).read()
                    key = str(name.with_suffix(""))
                    if name.suffix == ".txt":
                        texts[key] = data.decode("utf-8", "replace").strip()
                        continue
                    with wave.open(io.BytesIO(data)) as wav:
                        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (RATE, 1, 2):
                            continue
                        pcm = wav.readframes(wav.getnframes())
                    out.write(pcm)
                    sounds[key] = (offset, len(pcm) // 2)
                    offset += len(pcm) // 2
        except (tarfile.ReadError, EOFError):
            pass  # архив скачан не целиком: последний файл оборван
    spans: dict[str, list] = {"train": [], "test": []}
    dropped = 0
    for key, span in sounds.items():
        text = texts.get(key, "").lower()
        if not text or any(word in text for word in WAKE_LIKE):
            dropped += 1
            continue
        spans["test" if zlib.crc32(key.encode()) % 100 < TEST_SHARE else "train"].append(span)
    CACHE.with_suffix(".json").write_text(json.dumps(spans), encoding="utf-8")
    for part, items in spans.items():
        print(f"{part}: {len(items)} записей, {sum(n for _, n in items) / RATE / 3600:.1f} ч")
    print(f"без расшифровки или со словом, похожим на «ривер»: {dropped}")


def load() -> tuple[list[np.ndarray], list[np.ndarray]]:
    spans = json.loads(CACHE.with_suffix(".json").read_text(encoding="utf-8"))
    data = np.memmap(CACHE.with_suffix(".i16"), dtype="<i2", mode="r")
    return tuple([data[o:o + n] for o, n in spans[part]] for part in ("train", "test"))


if __name__ == "__main__":
    fetch(float(sys.argv[2])) if sys.argv[1] == "fetch" else cache()
