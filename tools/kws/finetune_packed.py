"""Дообучение упакованного детектора (RKW3: три сети в одной, два выхода) без старых данных.

Начало — веса, которые пишет `OUT=start.bin wake_pack_probe`. Прежний корпус не нужен: он
остаётся в весах, а чтобы не забылся, исходная сеть работает учителем. Кадр, где учитель
согласен с разметкой (или разметки нет), держит ответ учителя; где ошибается — учит
разметка. Так новые отрицательные примеры (живой разговор RuDevices, шум и музыка MUSAN)
исправляют ошибки и не трогают остальное.

Форма сети и счёт в программе не меняются. Блоки, которых у первых двух сетей не было
(нулевые после упаковки), получают сдвиг по времени и нулевую pointwise-свёртку: ответ
сети прежний, но обучению есть куда расти.

Данные: --wake (clips.jsonl от gen_zonos.py и globe_river.py), data/fleurs, rudevices.py,
musan_cache.py, --confusable (clips.jsonl созвучных слов). Дикторы и файлы делятся на обучение и проверку
по имени. После обрыва — тот же запуск: продолжит с последнего сохранения.

    .venv\\Scripts\\python finetune_packed.py --init data/packed.bin --output data/packed-ft.bin \\
        --wake data/zonos/clips.jsonl --wake data/globe/clips.jsonl
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import random
import struct
import threading
import time
import zlib
from pathlib import Path

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

import musan_cache
import rudevices
from train_multilang import (HOP, MELS, RATE, WIN, Augment, LogMel, globe_rows, level, load_fleurs, read_wav_i16,
                             resample)

SEG = 3.0
TOTAL = int(SEG * RATE)
FRAMES = (TOTAL - WIN) // HOP + 1
# Пороги программы: wake.rs (THRESHOLD, ENSEMBLE_VERIFY_THRESHOLD, VERIFY_LOOKBACK).
FIRE, STRONG, CHECK, LOOKBACK = 0.9, 0.95, 0.03, 20


# ── Сеть ────────────────────────────────────────────────────────────────

class PackedTcn(nn.Module):
    """kws.rs TcnModel: нормализации уже вшиты в свёртки, каналы смешиваются только в группе."""

    def __init__(self, path: Path):
        super().__init__()
        raw = path.read_bytes()
        if raw[:4] != b"RKW3":
            raise SystemExit(f"{path}: нужны веса RKW3 (OUT=… wake_pack_probe)")
        mels, self.channels, self.kernel, count = struct.unpack_from("<4I", raw, 4)
        self.dilations = struct.unpack_from(f"<{count}I", raw, 20)
        at = 20 + 4 * count
        groups, = struct.unpack_from("<I", raw, at)
        self.groups = struct.unpack_from(f"<{groups}I", raw, at + 4)
        heads, = struct.unpack_from("<I", raw, at + 4 + 4 * groups)
        self.header = raw[:at + 8 + 4 * groups]
        if mels != MELS or heads != 2:
            raise SystemExit(f"{path}: ждали {MELS} мел и две головы")
        rest = torch.from_numpy(np.frombuffer(raw, "<f4", offset=len(self.header)).copy())
        at = 0

        def take(*shape: int) -> nn.Parameter:
            nonlocal at
            n = int(np.prod(shape))
            at += n
            return nn.Parameter(rest[at - n:at].reshape(shape).clone())

        c = self.channels
        # Порядок файла: pre, блоки (depth, bias, point по группам, bias), головы.
        order = [take(c, MELS), take(c)]
        for _ in self.dilations:
            order += [take(c, self.kernel), take(c), take(sum(g * g for g in self.groups)), take(c)]
        for _ in range(heads):
            order += [take(c), take(1)]
        if at != len(rest):
            raise SystemExit(f"{path}: лишние веса")
        self.weights = nn.ParameterList(order)

    def features(self, feats: torch.Tensor) -> torch.Tensor:  # [N, MELS, T] -> [N, каналы, T] перед головами
        w = self.weights
        x = F.relu(F.conv1d(feats, w[0][:, :, None], w[1]))
        for i, dilation in enumerate(self.dilations):
            depth, depth_bias, point, point_bias = w[2 + 4 * i:6 + 4 * i]
            y = F.relu(F.conv1d(F.pad(x, ((self.kernel - 1) * dilation, 0)), depth[:, None], depth_bias,
                                dilation=dilation, groups=self.channels))
            mixed, start, taken = [], 0, 0
            for size in self.groups:
                mixed.append(F.conv1d(y[:, start:start + size], point[taken:taken + size * size].view(size, size, 1)))
                start, taken = start + size, taken + size * size
            x = F.relu(x + torch.cat(mixed, 1) + point_bias[None, :, None])
        return x

    def forward(self, feats: torch.Tensor) -> torch.Tensor:  # [N, MELS, T] -> [N, 2, T] логиты
        x, w = self.features(feats), self.weights
        return torch.stack([torch.einsum("nct,c->nt", x, w[k]) + w[k + 1] for k in (-4, -2)], 1)

    def wake_empty_blocks(self) -> int:
        """Нулевые каналы блоков: глубинная свёртка становится сдвигом по времени. Pointwise
        остаётся нулём, поэтому ответ сети не меняется, но градиент до неё доходит."""
        woken = 0
        with torch.no_grad():
            for i in range(len(self.dilations)):
                depth, depth_bias = self.weights[2 + 4 * i], self.weights[3 + 4 * i]
                empty = (depth.abs().sum(1) + depth_bias.abs()) == 0
                for channel in empty.nonzero().flatten().tolist():
                    depth[channel, channel % self.kernel] = 1.0
                    woken += 1
        return woken

    def to_bytes(self) -> bytes:
        return self.header + b"".join(p.detach().cpu().numpy().astype("<f4").tobytes() for p in self.weights)


# ── Данные ──────────────────────────────────────────────────────────────

def held_out(name: str, share: int = 15) -> bool:
    return zlib.crc32(name.encode()) % 100 < share


def f32(clip: np.ndarray) -> np.ndarray:
    return clip.astype(np.float32) / 32768.0


class Data:
    def __init__(self, args):
        self.wake, self.wake_test = [], []
        for path in args.wake:
            for row in globe_rows(path):
                (self.wake_test if held_out(row["voice"]) else self.wake).append((row, read_wav_i16(Path(row["file"]))))
        self.globe_share = args.globe_share
        self.wake_globe = [x for x in self.wake if x[0]["lang"].startswith("globe")]
        self.wake_other = [x for x in self.wake if not x[0]["lang"].startswith("globe")]
        self.confusable, self.confusable_test = [], []
        for path in args.confusable:
            for line in path.read_text(encoding="utf-8").splitlines():
                item = json.loads(line)
                if item.get("file"):
                    pool = self.confusable_test if held_out("globe:" + item["speaker"]) else self.confusable
                    pool.append(read_wav_i16(path.parent / item["file"]))
        self.speech, self.speech_test = load_fleurs(args.fleurs, 1000, 60, 11)
        self.talk, self.talk_test = rudevices.load()
        self.musan = musan_cache.load()
        # Места, где сеть ошиблась (mine): заполняются по ходу обучения.
        self.hard: list[np.ndarray] = []

    def piece(self, rng: random.Random, pool: list[np.ndarray], samples: int) -> np.ndarray:
        clip = rng.choice(pool)
        start = rng.randrange(0, max(1, len(clip) - samples))
        return f32(clip[start:start + samples])

    def chatter(self, rng: random.Random) -> list[np.ndarray]:
        """Живой разговор вдвое чаще чтения вслух: на нём и ошибается детектор."""
        return self.talk if rng.random() < 0.67 else self.speech

    def background(self, rng: random.Random) -> np.ndarray:
        """Шум или музыка на весь пример: короткие звуки повторяются."""
        clip = self.piece(rng, self.musan["music" if rng.random() < 0.5 else "noise"], TOTAL)
        return np.resize(clip, TOTAL) if len(clip) else np.zeros(TOTAL, np.float32)

    def positive(self, rng: random.Random) -> tuple[np.ndarray, int, int]:
        # Английские «river» — середина беглой фразы: когда их больше половины, сеть чаще
        # ошибается на пении и английской речи и хуже слышит русское слово в музыке.
        english = self.wake_globe and (not self.wake_other or rng.random() < self.globe_share)
        row, clip = rng.choice(self.wake_globe if english else self.wake_other)
        factor = rng.uniform(0.9, 1.1)
        clip = level(resample(f32(clip), factor))
        start, end = (int(row[k] * RATE / factor) for k in ("wake_start", "wake_end"))
        # Слово кончается в [1,0 с; SEG − 0,5 с]; до клипа — тишина или чужая речь.
        lead = int(rng.uniform(1.0, SEG - 0.5) * RATE) - end
        if lead >= 0:
            before = np.zeros(lead, np.float32)
            if rng.random() < 0.4:
                gap = int(rng.uniform(0.05, 0.6) * RATE)
                talk = level(self.piece(rng, self.chatter(rng), max(1, lead - gap)))[:max(0, lead - gap)]
                before[:len(talk)] = talk
            audio = np.concatenate([before, clip])
        else:
            audio = clip[-lead:]
        return audio, start + lead, end + lead

    def negative(self, rng: random.Random) -> np.ndarray:
        pick = rng.random()
        if self.hard and pick < 0.3:
            return level(f32(rng.choice(self.hard)))
        if self.confusable and pick < 0.45:
            clip = level(resample(f32(rng.choice(self.confusable)), rng.uniform(0.9, 1.1)))
            return np.concatenate([np.zeros(int(rng.uniform(0.1, 1.2) * RATE), np.float32), clip])
        if pick < 0.8:
            # Реплики короткие: несколько подряд, с паузами, как в разговоре.
            parts, length = [], 0
            while length < TOTAL:
                clip = level(self.piece(rng, self.chatter(rng), TOTAL))
                parts += [clip, np.zeros(int(rng.uniform(0.0, 0.5) * RATE), np.float32)]
                length += len(clip) + len(parts[-1])
            audio = np.concatenate(parts)
            start = rng.randrange(0, len(audio) - TOTAL + 1)
            return audio[start:start + TOTAL]
        return level(self.piece(rng, self.musan[rng.choices(musan_cache.KINDS, (4, 4, 2))[0]], TOTAL))

    def example(self, rng: random.Random, positive: bool) -> tuple[np.ndarray, int, int]:
        start = end = -1
        if positive:
            audio, start, end = self.positive(rng)
        else:
            audio = self.negative(rng)
        audio = np.concatenate([audio[:TOTAL], np.zeros(max(0, TOTAL - len(audio)), np.float32)])
        if rng.random() < 0.5:
            noise = self.background(rng)
            loud = lambda x: float(np.sqrt(np.mean(x * x))) + 1e-5
            audio = audio + noise * loud(audio) / loud(noise) / 10 ** (rng.uniform(3, 30) / 20)
        return audio.astype(np.float32), start, end

    def batch(self, seed: int, size: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        rng = random.Random(seed)
        audio = np.zeros((size, TOTAL), np.float32)
        target, mask = np.zeros((size, FRAMES), np.float32), np.ones((size, FRAMES), np.float32)
        for i in range(size):
            audio[i], start, end = self.example(rng, positive=i % 2 == 0)
            if end >= 0:
                s, e = ((x - WIN // 2) // HOP for x in (start, end))
                mask[i, max(0, s):max(0, e - 4)] = 0
                target[i, max(0, e - 4):max(0, e + 18)] = 1
                mask[i, max(0, e + 18):max(0, e + 60)] = 0
        return audio, target, mask


def batches(data: Data, first: int, last: int, size: int, seed: int):
    """Пакеты готовит отдельный поток. Пакет зависит только от номера шага, поэтому после
    обрыва обучение продолжается теми же примерами."""
    ready: queue.Queue = queue.Queue(6)

    def work() -> None:
        try:
            for step in range(first, last + 1):
                ready.put((step, *data.batch(seed * 1_000_003 + step, size)))
            ready.put(None)
        except BaseException as error:  # noqa: BLE001 — ошибка потока должна остановить обучение
            ready.put(error)

    threading.Thread(target=work, daemon=True).start()
    while (item := ready.get()) is not None:
        if isinstance(item, BaseException):
            raise item
        yield item


# ── Замер ───────────────────────────────────────────────────────────────

def score(model: PackedTcn, mel: LogMel, clip: np.ndarray, device: torch.device) -> np.ndarray:
    """Вероятности обоих выходов по кадрам; длинный звук — минутами с запасом контекста."""
    out, warm = [], 2 * RATE
    with torch.no_grad():
        for start in range(0, max(1, len(clip) - WIN), 60 * RATE):
            skip = min(start, warm)
            audio = torch.from_numpy(f32(clip[start - skip:start + 60 * RATE + WIN - HOP])).to(device)
            if len(audio) >= WIN:
                out.append(torch.sigmoid(model(mel(audio[None])))[0, :, skip // HOP:].cpu().numpy())
    return np.concatenate(out, 1) if out else np.zeros((2, 0), np.float32)


def fires(scores: np.ndarray) -> list[int]:
    """Правило wake.rs без паузы, громкости и VAD: они от сети не зависят."""
    first, second = scores
    out, run, quiet = [], 0, 1000
    for i, p in enumerate(first):
        run = run + 1 if p >= FIRE else 0
        quiet = quiet + 1
        if (run >= 3 or (run >= 2 and p >= STRONG)) and quiet > 80:
            if second[max(0, i - LOOKBACK):i + LOOKBACK].max() >= CHECK:
                out.append(i)
                quiet = 0
    return out


def streams(clips: list[np.ndarray], count: int = 50) -> list[np.ndarray]:
    """Короткие реплики — потоком с паузами: детектор слышит разговор, а не отдельные файлы."""
    gap = np.zeros(RATE // 2, "<i2")
    return [np.concatenate([x for c in clips[i:i + count] for x in (c, gap)]) for i in range(0, len(clips), count)]


def mix(clip: np.ndarray, noise: np.ndarray, snr: float) -> np.ndarray:
    a, b = f32(clip), f32(np.resize(noise, len(clip)))
    loud = lambda x: float(np.sqrt(np.mean(x * x))) + 1e-6
    both = a + b * loud(a) / loud(b) / 10 ** (snr / 20)
    return (both / max(1.0, float(np.abs(both).max())) * 32767).astype("<i2")


def evaluate(model: PackedTcn, mel: LogMel, data: Data, device: torch.device) -> dict:
    """Отложенные дикторы и файлы. Слово найдено — срабатывание от его начала до +0,6 с."""
    model.eval()
    rng = random.Random(7)
    tests = {kind: [read_wav_i16(p) for p in sorted((musan_cache.SOURCE / "test" / kind).glob("*.wav"))]
             for kind in musan_cache.KINDS}
    report: dict = {}
    for name, noise, snr in (("тихо", None, 0), ("музыка 10 дБ", "music", 10), ("шум 5 дБ", "noise", 5)):
        hit: dict[str, list[int]] = {}
        for row, clip in data.wake_test:
            pad = np.zeros(RATE, "<i2")
            audio = np.concatenate([pad, clip, pad])
            if noise:
                source = rng.choice(tests[noise])
                at = rng.randrange(0, max(1, len(source) - len(audio)))
                audio = mix(audio, source[at:at + len(audio)], snr)
            s, e = (int((1 + row[k]) * RATE / HOP) for k in ("wake_start", "wake_end"))
            found = any(s <= f <= e + 60 for f in fires(score(model, mel, audio, device)))
            hit.setdefault(row["lang"].split("-")[0], []).append(found)
        report[name] = {lang: f"{sum(v)}/{len(v)}" for lang, v in sorted(hit.items())}
    if data.confusable_test:
        wrong = sum(bool(fires(score(model, mel, np.concatenate([np.zeros(RATE, "<i2"), c, np.zeros(RATE, "<i2")]), device)))
                    for c in data.confusable_test)
        report["созвучные, ложных"] = f"{wrong}/{len(data.confusable_test)}"
    for name, clips in (("разговор RuDevices", streams(data.talk_test)), ("речь FLEURS", data.speech_test), *((f"MUSAN {k}", v) for k, v in tests.items())):
        hours = sum(map(len, clips)) / RATE / 3600
        report[name + ", ложных"] = f"{sum(len(fires(score(model, mel, c, device))) for c in clips)} за {hours:.1f} ч"
    model.train()
    return report


def mine(model: PackedTcn, mel: LogMel, data: Data, device: torch.device, low: float = 0.5) -> list[np.ndarray]:
    """Куски, кончающиеся там, где первая голова поднялась выше `low` на заведомо чужом звуке.
    Речь MUSAN без расшифровки: в ней может прозвучать настоящее «river», её не берём."""
    model.eval()
    hard = []
    for clips in (data.musan["noise"], data.musan["music"], data.speech, streams(data.talk), data.confusable):
        for clip in clips:
            first, last = score(model, mel, clip, device)[0], -1000
            for frame in np.flatnonzero(first >= low):
                if frame - last > 100:
                    end = min(len(clip), int(frame) * HOP + WIN + int(0.4 * RATE))
                    piece = np.asarray(clip[max(0, end - TOTAL):end])
                    hard.append(np.concatenate([np.zeros(TOTAL - len(piece), "<i2"), piece]))
                    last = frame
    model.train()
    return hard


# ── Обучение ────────────────────────────────────────────────────────────

def save(path: Path, write) -> None:
    """Сначала рядом и на диск, потом на место: обрыв не портит прежний файл."""
    part = path.with_name(path.name + ".part")
    with part.open("wb") as f:
        write(f)
        f.flush()
        os.fsync(f.fileno())
    part.replace(path)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--init", type=Path, required=True, help="упакованные веса RKW3, они же учитель")
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--wake", type=Path, action="append", default=[])
    p.add_argument("--confusable", type=Path, action="append", default=[])
    p.add_argument("--fleurs", type=Path, default=Path("data/fleurs"))
    p.add_argument("--steps", type=int, default=6000)
    p.add_argument("--batch", type=int, default=192)
    p.add_argument("--lr", type=float, default=1e-4)
    p.add_argument("--globe-share", type=float, default=0.25, help="доля живых английских «river» среди «ривер»")
    p.add_argument("--keep", type=float, default=0.5, help="вес ответа учителя: больше — меньше забывания и новизны")
    p.add_argument("--mine-every", type=int, default=1500)
    p.add_argument("--seed", type=int, default=11)
    p.add_argument("--eval-only", action="store_true", help="только замер весов --init")
    args = p.parse_args()

    torch.manual_seed(args.seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    data = Data(args)
    print(f"«ривер»: обучение {len(data.wake)}, проверка {len(data.wake_test)}; созвучных {len(data.confusable)}"
          f" и {len(data.confusable_test)}; речь {len(data.speech)} и {len(data.speech_test)} фраз", flush=True)
    mel, augment = LogMel().to(device), Augment(extra=True).to(device)
    teacher = PackedTcn(args.init).to(device).eval().requires_grad_(False)
    if args.eval_only:
        print(json.dumps(evaluate(teacher, mel, data, device), ensure_ascii=False, indent=1))
        return
    model = PackedTcn(args.init).to(device)
    print(f"пустых каналов в блоках занято: {model.wake_empty_blocks()}")
    average = {k: v.detach().clone() for k, v in model.state_dict().items()}
    optim = torch.optim.Adam(model.parameters(), lr=args.lr)
    sched = torch.optim.lr_scheduler.OneCycleLR(optim, max_lr=args.lr, total_steps=args.steps + 1, pct_start=0.1)
    ckpt, same, first = args.output.with_suffix(".ckpt"), json.loads(json.dumps(vars(args), default=str)), 1
    if ckpt.is_file():
        state = torch.load(ckpt, map_location=device, weights_only=False)
        if state["args"] != same:
            raise SystemExit(f"{ckpt} от другого обучения: удалите его или смените --output")
        model.load_state_dict(state["model"]); optim.load_state_dict(state["optim"]); sched.load_state_dict(state["sched"])
        average, first = state["average"], state["step"] + 1
        print(f"продолжение с шага {first}", flush=True)
    data.hard = mine(model, mel, data, device)
    print(f"мест, где сеть ошибается на чужом звуке: {len(data.hard)}", flush=True)

    started = time.time()
    for step, audio, target, mask in batches(data, first, args.steps, args.batch, args.seed):
        audio, target, mask = (torch.from_numpy(x).to(device, non_blocking=True) for x in (audio, target, mask))
        with torch.no_grad():
            feats = mel(augment(audio, background=audio[1::2]))
            old = teacher(feats).clamp(-12, 12)
            goal = target[:, None]
            # Учитель прав (или кадр без разметки) — держим его ответ.
            right = ((old > 0) == (goal > 0.5)) | (mask[:, None] == 0)
        new = model(feats)
        label = F.binary_cross_entropy_with_logits(new, goal.expand_as(new), reduction="none",
                                                   pos_weight=torch.tensor(4.0, device=device)) * mask[:, None]
        hold = F.smooth_l1_loss(new.clamp(-12, 12), old, reduction="none") * right
        loss = label.sum() / mask.sum() / 2 + args.keep * hold.sum() / right.sum().clamp_min(1)
        optim.zero_grad()
        loss.backward()
        nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        optim.step()
        sched.step()
        with torch.no_grad():
            decay = min(0.999, step / (step + 20))
            for k, v in model.state_dict().items():
                average[k].lerp_(v, 1 - decay)
        if step % 100 == 0:
            print(f"шаг {step}/{args.steps} разметка {label.sum().item() / mask.sum().item() / 2:.4f}"
                  f" учитель {hold.sum().item() / max(1, right.sum().item()):.4f} {time.time() - started:.0f} с", flush=True)
        if step % args.mine_every == 0 and step < args.steps:
            data.hard = (data.hard + mine(model, mel, data, device))[-20000:]
            print(f"шаг {step}: трудных мест {len(data.hard)}", flush=True)
        if step % 500 == 0 and step < args.steps:
            save(ckpt, lambda f: torch.save({"args": same, "step": step, "model": model.state_dict(), "average": average,
                                             "optim": optim.state_dict(), "sched": sched.state_dict()}, f))
    model.load_state_dict(average)
    save(args.output, lambda f: f.write(model.to_bytes()))
    ckpt.unlink(missing_ok=True)
    print(f"веса: {args.output}")
    for name, net in (("было", teacher), ("стало", model)):
        print(name, json.dumps(evaluate(net, mel, data, device), ensure_ascii=False, indent=1), flush=True)


if __name__ == "__main__":
    main()
