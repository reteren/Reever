"""Сценарии для examples/reaction_probe.rs: через сколько Reever отвечает на «ривер напиши».

    python scripts/gen-reaction.py <папка>

Речь — голос Windows (Microsoft Irina), куски склеены с известными паузами, поэтому точно
известно, когда договорена команда. Пишет <сценарий>.wav (16 кГц mono) и manifest.json:
`command_end_ms` — конец команды, `text_ms` — отрезки диктуемого текста. Громкость и фон — как
у живого микрофона на расстоянии: слово −37 дБ, фон −66 дБ.

Только стандартная библиотека; нужна Windows с русским голосом.
"""
import array
import json
import math
import pathlib
import random
import subprocess
import sys
import wave

SR = 16000
WORD_DB, FLOOR_DB = -37, -66
PARTS = {
    "cmd": "Ривер, напиши.",
    "river": "Ривер.",
    "type": "Напиши.",
    "before": "Ну вот.",
    "text1": "Смотри, сейчас нужно проверить, как быстро появляется текст, когда я диктую длинное сообщение без пауз.",
    "text2": "Буду дома в семь часов, купи, пожалуйста, молока и хлеба.",
    "text3": "Босс прыгает и по полу пускает такую волну, а тебе надо подпрыгнуть, это логичнее, потому что сейчас атака идёт вверх и от неё непонятно как уклоняться.",
    "text4": "Надо сделать так, чтобы это выглядело как настоящая жидкость, а не как просто модель, которая уходит под землю, и чтобы оно не пропадало слишком резко.",
    "open": "Ривер, открой калькулятор.",
    "talk": "Вчера он сказал ривер, а потом ушёл домой и больше ничего не говорил.",
}

out = pathlib.Path(sys.argv[1])
(out / "parts").mkdir(parents=True, exist_ok=True)
rnd = random.Random(7)


def speak():
    lines = [
        "Add-Type -AssemblyName System.Speech",
        "$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, 'Sixteen', 'Mono')",
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer",
        "$s.SelectVoice('Microsoft Irina Desktop')",
        "$s.Rate = 2",
    ]
    for name, text in PARTS.items():
        lines += [f"$s.SetOutputToWaveFile('{out / 'parts' / (name + '.wav')}', $f)", f"$s.Speak('{text}')"]
    lines.append("$s.Dispose()")
    script = out / "make.ps1"
    script.write_text("\n".join(lines), encoding="utf-8-sig")
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)], check=True)


def level(frame):
    return 10 * math.log10(max(sum(x * x for x in frame) / len(frame), 1e-12))


def load(name):
    """Кусок без тишины по краям, самое громкое место — `WORD_DB`."""
    with wave.open(str(out / "parts" / (name + ".wav"))) as w:
        pcm = array.array("h", w.readframes(w.getnframes()))
    audio = [x / 32768 for x in pcm]
    levels = [level(audio[i:i + 160]) for i in range(0, len(audio) - 160, 160)]
    top = max(levels)
    loud = [i for i, v in enumerate(levels) if v > top - 35]
    gain = 10 ** ((WORD_DB - top) / 20)
    return [x * gain for x in audio[loud[0] * 160:(loud[-1] + 1) * 160]]


def breath(ms, db=-47):
    """Вдох или шорох: шум заданной громкости."""
    amplitude = 10 ** (db / 20)
    return [rnd.gauss(0, amplitude) for _ in range(ms * 16)]


def build(name, items, tail_ms):
    """`items`: имя куска речи, пауза в мс или готовый звук."""
    audio, command_end, spans = [0.0] * (SR * 3 // 2), None, []
    for item in items:
        if isinstance(item, int):
            audio += [0.0] * (item * 16)
        elif isinstance(item, list):
            audio += item
        else:
            start = len(audio) / 16
            audio += parts[item]
            end = len(audio) / 16
            if item in ("cmd", "type", "open", "talk") and command_end is None:
                command_end = end
            if item.startswith("text"):
                spans.append([start, end])
    audio += [0.0] * (tail_ms * 16)
    floor = 10 ** (FLOOR_DB / 20)
    pcm = array.array("h", (max(-32768, min(32767, round((x + rnd.gauss(0, floor)) * 32768))) for x in audio))
    with wave.open(str(out / (name + ".wav")), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    return {"file": name + ".wav", "command_end_ms": command_end, "text_ms": spans}


speak()
parts = {name: load(name) for name in PARTS}
long_text = ["text1", 250, "text3", 250, "text4", 250, "text2"]
manifest = [
    # команда и тишина: ждут ответа, прежде чем диктовать
    build("a_wait", ["cmd"], 4500),
    build("b_breath_wait", [breath(250), 60, "cmd"], 4500),
    # детектор отвергает слово: перед ним не было паузы
    build("c_after_speech_wait", ["before", 120, "cmd"], 4500),
    # текст сразу за командой
    build("d_one_breath", ["cmd", 120, "text1"], 4500),
    build("e_breath_one_breath", [breath(250), 60, "cmd", 120, "text1", 250, "text3"], 4500),
    build("f_split", ["river", 900, "type"], 4500),
    # команду повторили, не дождавшись ответа
    build("g_repeat", [breath(250), 60, "cmd", 900, "cmd", 120, "text2"], 4500),
    build("h_repeat_split", [breath(250), 60, "cmd", 900, "river", 700, "type", 120, "text2"], 4500),
    # минута диктовки почти без пауз
    build("i_long", ["cmd", 900] + long_text + [300] + long_text, 5000),
    # обычная команда — для сравнения
    build("j_open", ["open"], 3000),
    build("k_breath_open", [breath(250), 60, "open"], 3000),
    build("l_after_speech_text", ["before", 120, "cmd", 120, "text2"], 4500),
    # повтор разорван: «ривер» кончает первую фразу, «напиши» начинает следующую
    build("m_repeat_torn", ["before", 120, "cmd", 300, "river", 1000, "type", 120, "text2"], 4500),
    # шорох не даёт фразе закончиться
    build("n_noise_after", ["before", 120, "cmd", 60, breath(1500, -44)], 4500),
    # «ривер» в разговоре: ответа быть не должно
    build("o_talk", ["talk"], 3000),
]
(out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
for case in manifest:
    print(case["file"], round(case["command_end_ms"]), case["text_ms"])
