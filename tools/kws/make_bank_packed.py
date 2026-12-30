"""Банк для подстройки под голос (voice_adapt.rs) к сети с двумя головами (RKW3).

Как make_bank.py, но веса берутся прямо из .bin: у дообученной сети (finetune_packed.py) нет
.pt. Кроме чтения FLEURS и шума в банк идёт живой разговор SOVA RuDevices (CC BY 4.0) — на нём
детектор и ошибается в жизни. Половина банка — его самые опасные места: по кадру с реплики, где
первая голова ближе всего к срабатыванию. На случайных кадрах прибавку ложных не видно: опасных
среди них почти нет. Только обучающая часть: отложенные записи в банк не попадают. Каналов
вчетверо больше, чем у сетей RKW2, поэтому кадров меньше.

    .venv\\Scripts\\python make_bank_packed.py ../../src-tauri/resources/wake/river-ru-en-one.bin
"""

from __future__ import annotations

import argparse
import random
import struct
from pathlib import Path

import numpy as np
import torch

import rudevices
from finetune_packed import PackedTcn
from make_bank import FLEURS, fnv1a
from train_multilang import HOP, RATE, Augment, LogMel, level, load_fleurs


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("bin", type=Path, help="веса программы; банк ляжет рядом: <имя>.bank")
    p.add_argument("--clips", type=int, default=300, help="фраз чтения и столько же разговора")
    p.add_argument("--noise", type=int, default=200)
    p.add_argument("--per-clip", type=int, default=3, help="кадров с каждого примера")
    p.add_argument("--hard", type=int, default=4200, help="опасных кадров разговора")
    p.add_argument("--hard-hours", type=float, default=16, help="в скольких часах их искать")
    args = p.parse_args()

    model, mel, aug = PackedTcn(args.bin).eval(), LogMel(), Augment(True)
    torch.manual_seed(5)
    np.random.seed(5)
    rng = random.Random(3)

    def feats(audio: np.ndarray) -> np.ndarray:
        with torch.no_grad():
            f = model.features(mel(torch.from_numpy(audio.astype(np.float32))[None]))[0].T.numpy()
        return f[rng.sample(range(len(f)), min(args.per_clip, len(f)))]

    def distorted(audio: np.ndarray) -> np.ndarray:
        with torch.no_grad():
            return aug(torch.from_numpy(audio)[None])[0].numpy()

    frames = []
    # Те же аргументы, что у обучения: отложенные фразы — в тесте, а не здесь.
    reading, _ = load_fleurs(FLEURS, 1000, 60, 11)
    talk = [clip for clip in rudevices.load()[0] if len(clip) >= RATE]
    for pool in (reading, talk):
        for clip in rng.sample(pool, args.clips):
            audio = level(clip[:6 * RATE])
            frames += [feats(audio), feats(distorted(audio))]
    for _ in range(args.noise):
        frames.append(feats(distorted(np.random.randn(2 * RATE).astype(np.float32) * 0.01)))

    # Реплики подряд с паузами, как в жизни: сеть помнит полторы секунды до кадра.
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model, mel = model.to(device), mel.to(device)
    rng.shuffle(talk)
    hard, seconds, batch, gap = [], 0.0, [], np.zeros(RATE // 2, "<i2")
    for clip in talk:
        if seconds >= args.hard_hours * 3600:
            break
        batch.append(clip)
        seconds += len(clip) / RATE
        if sum(map(len, batch)) < 60 * RATE:
            continue
        with torch.no_grad():
            audio = torch.from_numpy(np.concatenate([x for c in batch for x in (c, gap)]).astype(np.float32) / 32768.0)
            f = model.features(mel(audio[None].to(device)))[0]
            logits = model.weights[-4] @ f + model.weights[-3]
        start = 0
        for c in batch:
            a, b = start // HOP, min((start + len(c) + len(gap)) // HOP, f.shape[1])
            start += len(c) + len(gap)
            if b > a:
                at = a + int(logits[a:b].argmax())
                hard.append((float(logits[at]), f[:, at].cpu().numpy()))
        batch = []
    hard.sort(key=lambda x: -x[0])
    print(f"опасные: из {len(hard)} реплик ({seconds / 3600:.1f} ч), логиты {hard[0][0]:.1f} … {hard[args.hard - 1][0]:.1f}")
    frames.append(np.stack([f for _, f in hard[:args.hard]]))

    bank = np.concatenate(frames)
    scale = np.maximum(bank.max(axis=0), 1e-6) / 255.0
    quantized = np.clip(np.round(bank / scale), 0, 255).astype(np.uint8)
    out = args.bin.with_suffix(".bank")
    with out.open("wb") as f:
        f.write(b"RKB1")
        f.write(struct.pack("<IIQ", bank.shape[1], bank.shape[0], fnv1a(args.bin.read_bytes())))
        f.write(scale.astype("<f4").tobytes())
        f.write(quantized.tobytes())
    print(f"{out}: {bank.shape[0]} кадров × {bank.shape[1]}, {out.stat().st_size // 1024} КБ")


if __name__ == "__main__":
    main()
