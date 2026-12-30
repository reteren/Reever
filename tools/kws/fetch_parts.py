"""Большой файл частями по 256 МБ: часть считается готовой (<номер>.ok) только после записи
на диск, повторный запуск докачивает остальное. Читать части подряд — musan_cache.Chain.

    .venv\\Scripts\\python fetch_parts.py https://openslr.elda.org/resources/17/musan.tar.gz data/musan/parts
"""

from __future__ import annotations

import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

STEP = 256 * 1024 * 1024


def fetch(url: str, out: Path, limit: int | None = None, threads: int = 3) -> None:
    """`limit` — сколько байт от начала файла нужно (None — весь)."""
    with urllib.request.urlopen(urllib.request.Request(url, headers={"Range": "bytes=0-0"}), timeout=60) as reply:
        if reply.status != 206:
            raise SystemExit("сервер не отдаёт файл частями")
        size = int(reply.headers["Content-Range"].rsplit("/", 1)[1])
    size = min(size, limit or size)
    out.mkdir(parents=True, exist_ok=True)
    started = time.time()

    def get(i: int) -> bool:
        part, done = out / f"{i:03}", out / f"{i:03}.ok"
        first, last = i * STEP, min(size, (i + 1) * STEP) - 1
        if done.is_file():
            return True
        for _ in range(8):
            try:
                request = urllib.request.Request(url, headers={"Range": f"bytes={first}-{last}"})
                with urllib.request.urlopen(request, timeout=60) as reply, part.open("wb") as f:
                    if reply.status != 206:
                        raise OSError(f"ответ {reply.status}")
                    while chunk := reply.read(1 << 20):
                        f.write(chunk)
                    f.flush()
                    os.fsync(f.fileno())
                if part.stat().st_size == last - first + 1:
                    with done.open("wb") as f:
                        os.fsync(f.fileno())
                    print(f"часть {i} готова, {time.time() - started:.0f} с", flush=True)
                    return True
            except OSError as error:
                print(f"часть {i}: {error}", flush=True)
            time.sleep(5)
        return False

    count = (size + STEP - 1) // STEP
    with ThreadPoolExecutor(threads) as pool:
        if not all(list(pool.map(get, range(count)))):
            raise SystemExit("не все части скачаны, запустите ещё раз")
    print(f"готово: {count} частей, {size / 1e9:.1f} ГБ")


if __name__ == "__main__":
    fetch(sys.argv[1], Path(sys.argv[2]), int(float(sys.argv[3]) * 1e9) if len(sys.argv) > 3 else None)
