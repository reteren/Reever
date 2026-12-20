"""Проверка установщика поверх другой версии — без окон и без настоящего Reever.

    python tools/test_installer_update.py            # старая версия — шаблон из HEAD
    python tools/test_installer_update.py --old 1.0.0

Собираются два установщика: «старый» — из src-tauri/windows указанной ревизии git, «новый» — из
рабочей копии. Продукт в обоих переименован (ReeverUpdTest, свой издатель и exe, без моделей
и без сжатия): реестр, папки и запущенный Reever пользователя не затрагиваются. Затем:

1. старый ставится тихо (/S /NS) во временную папку;
2. запускается «программа» (копия PING.EXE под именем exe) — она держит свой файл;
3. новый ставится поверх тихо (/S /NS) и проверяется: программа закрыта, деинсталлятор
   старой версии отработал (его ключ реестра пересоздан — пробное значение пропало), версия
   в реестре новая, папка та же;
4. тестовая установка удаляется.

Страницы (обновление, «Готово») так не проверить — их смотреть глазами. Работа — в
src-tauri/target/installer-update-test.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tarfile
import io
import time
import winreg
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src-tauri"
WORK = SRC / "target" / "installer-update-test"
INST = WORK / "inst"
PRODUCT = "ReeverUpdTest"
PUBLISHER = "ReeverUpdTestPub"
BIN = "reeverupdtest"
UNINSTKEY = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{PRODUCT}"
PRODUCTKEY = rf"Software\{PUBLISHER}\{PRODUCT}"

# Без __pycache__ в tools/.
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "tools"))
from build_installer import find_makensis  # noqa: E402


def windows_dir(kind: str, ref: str) -> Path:
    out = WORK / f"{kind}_windows"
    if out.exists():
        shutil.rmtree(out)
    if kind == "new":
        shutil.copytree(SRC / "windows", out)
        return out
    data = subprocess.run(["git", "-C", str(ROOT), "archive", ref, "src-tauri/windows"],
                          check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        for m in tar.getmembers():
            if m.isfile():
                dst = out / Path(m.name).relative_to("src-tauri/windows")
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(tar.extractfile(m).read())
    return out


def test_script(win: Path) -> Path:
    text = (win / "installer.nsi").read_bytes().decode("utf-8-sig")
    swaps = {
        "${SRC}\\windows\\": "${TWIN}\\",
        '!define PRODUCTNAME "Reever"': f'!define PRODUCTNAME "{PRODUCT}"',
        '!define MANUFACTURER "46psy4"': f'!define MANUFACTURER "{PUBLISHER}"',
        '!define MAINBINARYNAME "reever"': f'!define MAINBINARYNAME "{BIN}"',
        '!define BUNDLEID "com.troid.reever"': '!define BUNDLEID "com.troid.reever-updtest"',
        '!if "lzma" == "none"': '!if "none" == "none"',
    }
    for old, new in swaps.items():
        if old not in text:
            sys.exit(f"installer.nsi changed: '{old}' not found, update this test")
        text = text.replace(old, new)
    # Без моделей: проверяется порядок установки, а не веса.
    text = "\n".join(l for l in text.split("\n") if 'File /a "/oname=resources\\model\\' not in l)
    out = win / "test.nsi"
    out.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
    return out


def build(ref: str) -> None:
    dummy = WORK / f"{BIN}.exe"
    shutil.copy2(r"C:\Windows\System32\PING.EXE", dummy)
    for kind, ver in (("old", "9.0.0"), ("new", "9.0.1")):
        win = windows_dir(kind, ref)
        out = WORK / f"{kind}.exe"
        cmd = [str(find_makensis()), "/V2", "/INPUTCHARSET", "UTF8", f"/DSRC={SRC}", f"/DTWIN={win}",
               f"/DVERSION={ver}", f"/DVERSIONWITHBUILD={ver}.0", f"/DMAINBINARYSRCPATH={dummy}",
               f"/DOUTFILE={out}", "/DESTIMATEDSIZE=1000", str(test_script(win))]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        warnings = [l for l in r.stdout.splitlines() if re.search(r"warning", l, re.I)]
        print(f"{kind}: makensis exit {r.returncode}, warnings {len(warnings)}")
        for l in warnings[:20]:
            print("   ", l)
        if r.returncode:
            sys.exit(r.stdout[-3000:])


def reg(path: str, name: str):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def running() -> bool:
    out = subprocess.run(["tasklist", "/NH", "/FI", f"IMAGENAME eq {BIN}.exe"],
                         capture_output=True, text=True).stdout
    return BIN in out


def cleanup() -> None:
    if (INST / "uninstall.exe").exists():
        subprocess.run([str(INST / "uninstall.exe"), "/S", f"_?={INST}"])
    subprocess.run(["taskkill", "/F", "/IM", f"{BIN}.exe"], capture_output=True)
    for key in (UNINSTKEY, PRODUCTKEY, rf"Software\{PUBLISHER}"):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
        except OSError:
            pass
    shutil.rmtree(INST, ignore_errors=True)


def run() -> bool:
    results: list[bool] = []

    def check(label: str, ok: bool) -> None:
        print(("OK    " if ok else "FAIL  ") + label)
        results.append(ok)

    cleanup()
    r = subprocess.run([str(WORK / "old.exe"), "/S", "/NS", f"/D={INST}"])
    check(f"old version installed (exit {r.returncode})", r.returncode == 0 and (INST / f"{BIN}.exe").exists())
    check("old version in the registry", reg(UNINSTKEY, "DisplayVersion") == "9.0.0")
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTKEY, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, "ReeverProbe", 0, winreg.REG_SZ, "old")
    app = subprocess.Popen([str(INST / f"{BIN}.exe"), "-n", "120", "127.0.0.1"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1)
    check("program running before the update", running())

    started = time.time()
    r = subprocess.run([str(WORK / "new.exe"), "/S", "/NS"])
    check(f"new version installed over it (exit {r.returncode}, {time.time() - started:.1f} s)", r.returncode == 0)
    check("new version in the registry", reg(UNINSTKEY, "DisplayVersion") == "9.0.1")
    check("old uninstaller ran", reg(UNINSTKEY, "ReeverProbe") is None)
    check("same folder", reg(PRODUCTKEY, "") == str(INST))
    check("program closed", not running() and app.poll() is not None)
    check("program and uninstaller in place", (INST / f"{BIN}.exe").exists() and (INST / "uninstall.exe").exists())
    cleanup()
    check("test install removed", reg(UNINSTKEY, "DisplayVersion") is None and not INST.exists())
    return all(results)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--old", default="HEAD", help="git-ревизия старого установщика")
    args = ap.parse_args()
    WORK.mkdir(parents=True, exist_ok=True)
    build(args.old)
    ok = run()
    print("ALL OK" if ok else "SOME CHECKS FAILED")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
