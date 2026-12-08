import glob
import os
import re
import shutil
import subprocess
from collections import deque

from .job import terminate_process
from .settings import SETTINGS, save_settings

NOWIN = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0


_FF = None


def registry_path_dirs():
    """Свежий PATH из реестра (процесс мог стартовать до установки ffmpeg)."""
    dirs = []
    try:
        import winreg
        for hive, sub in ((winreg.HKEY_CURRENT_USER, "Environment"),
                          (winreg.HKEY_LOCAL_MACHINE,
                           r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
            try:
                with winreg.OpenKey(hive, sub) as k:
                    val, _ = winreg.QueryValueEx(k, "Path")
                    dirs += [os.path.expandvars(x) for x in val.split(";") if x]
            except OSError:
                pass
    except ImportError:
        pass
    return dirs


def find_ffmpeg():
    global _FF
    if _FF and os.path.isfile(_FF):
        return _FF
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cands = [SETTINGS.get("ffmpeg"), os.path.join(here, "media", exe),
             os.path.join(here, exe), shutil.which("ffmpeg")]
    cands += [os.path.join(d, exe) for d in registry_path_dirs()]
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "")
        home = os.path.expanduser("~")
        cands.append(os.path.join(local, "Microsoft", "WinGet", "Links", exe))
        cands += glob.glob(os.path.join(local, "Microsoft", "WinGet", "Packages", "*FFmpeg*", "**", "bin", exe),
                           recursive=True)
        cands += [r"C:\ffmpeg\bin\ffmpeg.exe", r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
                  os.path.join(home, "scoop", "shims", exe), r"C:\ProgramData\chocolatey\bin\ffmpeg.exe"]
    for c in cands:
        if c and os.path.isfile(c):
            _FF = c
            return c
    try:
        import imageio_ffmpeg
        _FF = imageio_ffmpeg.get_ffmpeg_exe()
        return _FF
    except Exception:
        return None


def ensure_ffmpeg(select_executable=None):
    if find_ffmpeg():
        return True
    if select_executable is None:
        return False
    path = select_executable()
    if not path or not os.path.isfile(path):
        return False
    SETTINGS["ffmpeg"] = os.fspath(path)
    save_settings()
    return bool(find_ffmpeg())


def _secs(m):
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


_PROBE = {}


def probe(path):
    """Длительность, размер кадра и fps через ffmpeg -i."""
    if path in _PROBE:
        return _PROBE[path]
    info = {}
    ff = find_ffmpeg()
    if ff:
        try:
            r = subprocess.run([ff, "-hide_banner", "-nostdin", "-i", path], stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True,
                               encoding="utf-8", errors="replace", creationflags=NOWIN, timeout=30)
            out = r.stdout
            info["audio"] = bool(re.search(r"Stream #[^\n]*?Audio:", out))
            info["video"] = any("Video:" in line and "attached pic" not in line
                                for line in out.splitlines() if "Stream #" in line)
            m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", out)
            info["dur"] = _secs(m) if m else 0
            v = re.search(r"Video:[^\n]*", out)
            if v:
                line = v.group(0)
                d = re.search(r"[\s,](\d{2,5})x(\d{2,5})(?=[\s,\[])", line)
                if d:
                    info["w"], info["h"] = int(d.group(1)), int(d.group(2))
                f = re.search(r"([\d.]+) fps", line)
                info["fps"] = float(f.group(1)) if f else 30
        except Exception:
            pass
    if info:
        _PROBE[path] = info
    return info


def run_ffmpeg(args, dst, job, progress, dur=None):
    if job.stop:
        return
    tail = deque(maxlen=3)
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          stdin=subprocess.DEVNULL, text=True, encoding="utf-8",
                          errors="replace", creationflags=NOWIN) as proc:
        job.proc = proc
        try:
            if job.stop:
                terminate_process(proc)
            for line in proc.stdout:
                tail.append(line.strip())
                if dur is None:
                    match = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", line)
                    if match:
                        dur = _secs(match) or None
                match = re.search(r"time=(\d+):(\d+):([\d.]+)", line)
                if match and dur and not job.stop:
                    progress(min(_secs(match) / dur, 1.0))
            code = proc.wait()
        except BaseException:
            if proc.poll() is None:
                proc.kill()
            raise
        finally:
            job.proc = None
    if job.stop:
        try:
            os.remove(dst)
        except FileNotFoundError:
            pass
    elif code != 0:
        raise RuntimeError(" | ".join(tail) or f"FFmpeg exited with code {code}")
