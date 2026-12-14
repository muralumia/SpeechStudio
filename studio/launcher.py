"""Start Menu entry point. No remote URLs, shell commands or model downloads."""

import ctypes
import http.client
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import webbrowser

ROOT = Path(__file__).resolve().parent.parent
HOST = "127.0.0.1"
PORT = 8765
REQUIRED = {"ffmpeg", "ffprobe", "worker", "model", "whisper"}
NAMES = {
    "ffmpeg": "FFmpeg",
    "ffprobe": "FFprobe",
    "worker": "обработчик",
    "model": "модель Whisper",
    "whisper": "whisper-cli",
}
REPAIR = "Проверьте установку в этой папке и инструкцию docs/1.7.0.md."


class LaunchError(Exception):
    pass


def _can_bind(port):
    # A Windows loopback connect can time out even on an unused port.
    # Never enable address reuse or hold the probe while the child starts.
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if os.name == "nt":
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind((HOST, port))
        return True
    except OSError:
        return False


def readiness(port, *, starting=False):
    """Probe availability before launch. Once spawned, only poll the child over HTTP."""
    if not starting and _can_bind(port):
        return None
    conn = http.client.HTTPConnection(HOST, port, timeout=1.5)
    try:
        try:
            conn.connect()
        except (ConnectionRefusedError, TimeoutError):
            if starting:
                return None
            raise
        conn.request("GET", "/api/v1/ready")
        resp = conn.getresponse()
        if resp.status in (200, 503) and resp.getheader("X-SpeechStudio") == "local":
            checks = json.loads(resp.read(4096))
            if (
                isinstance(checks, dict)
                and REQUIRED <= checks.keys()
                and all(type(checks[k]) is bool for k in REQUIRED)
            ):
                missing = sorted(k for k in REQUIRED if not checks[k])
                if (resp.status == 200) == (not missing):
                    return missing
    except (OSError, ValueError, http.client.HTTPException):
        pass
    finally:
        conn.close()
    raise LaunchError(
        f"Порт {port} занят или сервер не ответил. Закройте другую копию SpeechStudio или освободите порт."
    )


def vulkan_devices(lines):
    devices = {}
    index = None
    for line in lines:
        gpu = re.match(r"^\s*GPU\s*(\d+)\s*:", line, re.I)
        if gpu:
            index = int(gpu[1])
        name = re.match(r"^\s*deviceName\s*=\s*(.+?)\s*$", line)
        if index is not None and name:
            devices[index] = name[1]
    return devices


def validate(report):
    if not report["model_present"]:
        raise LaunchError("Модель Whisper отсутствует. Проверьте путь model в config.json.")
    for key in ("ffmpeg", "ffprobe", "whisper"):
        if not report[key] or report[key]["exit"]:
            raise LaunchError(f"Не запускается {NAMES[key]}. " + REPAIR)
    if report["missing_cli_flags"]:
        raise LaunchError("Версия whisper-cli несовместима. " + REPAIR)
    if report["requested_backend"] != "vulkan":
        return
    vk = report["vulkan_inventory"]
    if not vk or vk["exit"]:
        raise LaunchError(
            "Vulkan недоступен. Проверьте драйвер видеокарты и vulkaninfo из Vulkan SDK. Перезапустите Windows после установки."
        )
    devices = vulkan_devices(vk["output"])
    selected = report["gpu_index"]
    if selected not in devices:
        raise LaunchError(f"В Vulkan нет GPU {selected}. Проверьте драйвер и номер gpu в config.json.")
    radeon = [n for n, name in devices.items() if re.search(r"RX\s*6650\s*XT\b", name, re.I)]
    if radeon and selected not in radeon:
        return (
            f"Выбран {devices[selected]}. Для Radeon RX 6650 XT номер gpu в config.json — {radeon[0]}. "
            "Запуск продолжится с выбранным устройством. Настройки не изменены."
        )
    if not radeon and "radeon" in devices[selected].lower():
        return (
            f"Vulkan видит {devices[selected]}, но не RX 6650 XT. Проверьте драйвер, если ожидали эту карту. "
            "Запуск продолжится с выбранным устройством."
        )
    return None


def preflight():
    from .__main__ import diagnostics, setup_path
    from .config import settings

    setup_path()
    warning = validate(diagnostics(settings()))
    if warning:
        message(warning, False)
    if not (ROOT / "static/index.html").is_file():
        raise LaunchError("Нет файлов интерфейса. Распакуйте ZIP целиком.")


def spawn(port):
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        exe = exe.with_name("python.exe")
    return subprocess.Popen(
        [str(exe), "-E", "-s", "-m", "studio", "start", "--port", str(port)],
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def ensure(port, timeout):
    missing = readiness(port)
    proc = None
    if missing is None:
        preflight()
        missing = readiness(port)
        if missing is None:
            proc = spawn(port)
    deadline = time.monotonic() + timeout
    while missing != []:
        if proc and proc.poll() is not None:
            raise LaunchError(
                "Сервер завершил работу при запуске. Проверьте путь data, права записи и другие запущенные копии."
            )
        if time.monotonic() >= deadline:
            names = ", ".join(NAMES[k] for k in missing) if missing else "сервер"
            raise LaunchError(
                f"Не готово за {timeout} с — {names}. Повторите запуск. Если ошибка повторится, выберите «Остановить SpeechStudio»."
            )
        time.sleep(0.25)
        missing = readiness(port, starting=proc is not None)
    return proc


def launch(port=PORT, timeout=60, open_browser=webbrowser.open):
    import portalocker

    runtime = ROOT / ".runtime"
    runtime.mkdir(exist_ok=True)
    try:
        with portalocker.Lock(runtime / "launcher.lock", mode="a", timeout=135):
            proc = ensure(port, timeout)
    except portalocker.exceptions.LockException as exc:
        raise LaunchError("Другая попытка запуска ещё не завершилась. Подождите минуту.") from exc
    url = f"http://{HOST}:{port}/"
    if not open_browser(url):
        raise LaunchError(f"Студия готова. Откройте {url} в браузере.")
    return proc


def message(text, error=True):
    if os.name == "nt":
        ctypes.windll.user32.MessageBoxW(None, text, "SpeechStudio", 16 if error else 64)
    else:
        print(text, file=sys.stderr)


def main():
    try:
        if sys.argv[1:] == ["stop"]:
            from .__main__ import stop_service
            from .config import settings

            stop_service(settings())
            message("SpeechStudio остановлена.", False)
        else:
            launch()
        return 0
    except LaunchError as exc:
        message(str(exc))
    except ImportError:
        message("Не хватает библиотек Python. " + REPAIR)
    except (ValueError, UnicodeError):
        message("Не удалось прочитать настройки. Проверьте формат config.json.")
    except PermissionError:
        message("Нет доступа к папке программы или данных. Проверьте права на запись.")
    except Exception:
        message("Не удалось выполнить команду SpeechStudio. " + REPAIR)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
