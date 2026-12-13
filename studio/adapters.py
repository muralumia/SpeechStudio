import contextlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave

import psutil

from .config import FORMATS, ROOT


class Failure(Exception):
    """Only stable, public error codes cross the service boundary."""


class Cancelled(Exception):
    pass


class Interrupted(Exception):
    pass


class Progress:
    """Estimate remaining inference time only after two distinct measured advances."""

    def __init__(self, report):
        self.report = report
        self.first = None
        self.previous = 0

    def update(self, percent, now):
        if percent <= self.previous or percent > 100:
            return
        self.previous = percent
        eta = None
        if self.first is None:
            self.first = (percent, now)
        else:
            change = percent - self.first[0]
            elapsed = now - self.first[1]
            if change >= 10 and elapsed >= 5 and percent < 100:
                eta = round(elapsed * (100 - percent) / change)
        self.report(percent, eta, None)


def run_tool(argv, folder, check, timeout, env=None, require_gpu=False, progress=None):
    started = time.monotonic()
    peak = 0
    # Output is bounded and private. No transcript or subprocess log enters service logs.
    stderr_path = folder / "native.err"
    with (
        tempfile.TemporaryFile(dir=folder) as out,
        stderr_path.open("w+b") as err,
        stderr_path.open("rb") as reader,
    ):
        tail = b""
        proc = subprocess.Popen(
            [sys.executable, str(ROOT / "studio/guard.py"), *map(str, argv)],
            stdin=subprocess.PIPE,
            stdout=out,
            stderr=err,
            env=env,
        )
        try:
            owner = psutil.Process(proc.pid)
            while proc.poll() is None:
                check()
                if time.monotonic() - started > timeout:
                    raise Failure("timeout")
                if os.fstat(out.fileno()).st_size + os.fstat(err.fileno()).st_size > 8_388_608:
                    raise Failure("tool_output_limit")
                chunk = reader.read(65536)
                if chunk:
                    recent = tail + chunk
                    if require_gpu and (
                        b"whisper_backend_init_gpu: no GPU found" in recent
                        or b"failed to initialize Vulkan" in recent
                    ):
                        raise Failure("vulkan_unavailable")
                    if progress:
                        for match in re.finditer(rb"progress =\s*(\d{1,3})%", recent):
                            progress.update(int(match[1]), time.monotonic())
                    tail = recent[-128:]
                with contextlib.suppress(psutil.NoSuchProcess, psutil.AccessDenied):
                    for child in owner.children():
                        peak = max(peak, child.memory_info().rss)
                time.sleep(0.15)
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                # The watchdog normally kills its direct native child on EOF.
                for child in psutil.Process(proc.pid).children():
                    with contextlib.suppress(psutil.NoSuchProcess):
                        child.kill()
                proc.kill()
                proc.wait()
        out.seek(0)
        err.seek(0)
        return (
            proc.returncode,
            out.read(8_388_608),
            err.read(8_388_608).decode("utf-8", "replace"),
            peak,
            time.monotonic() - started,
        )


def media_options(name):
    return [
        "-v",
        "error",
        "-protocol_whitelist",
        "file",
        "-format_whitelist",
        FORMATS[name.rsplit(".", 1)[1].lower()],
    ]


def probe(s, job, path, folder, check):
    code, raw, _, _, _ = run_tool(
        [
            "ffprobe",
            *media_options(job["name"]),
            "-show_entries",
            "format=format_name,duration:stream=index,codec_type,codec_name,duration",
            "-of",
            "json",
            path,
        ],
        folder,
        check,
        45,
    )
    if code:
        raise Failure("probe_unavailable" if code == 126 else "invalid_media")
    try:
        info = json.loads(raw)
        tracks = [x for x in info["streams"] if x["codec_type"] == "audio"]
        if job["track"] >= len(tracks):
            raise Failure("audio_track_missing")
        track = tracks[job["track"]]
        duration = float(track.get("duration") or info["format"].get("duration"))
        container_seconds = float(info["format"].get("duration") or duration)
        if not math.isfinite(container_seconds) or not 0 < container_seconds <= s.max_seconds:
            raise Failure("duration_limit")
        if not math.isfinite(duration) or not 0 < duration <= s.max_seconds:
            raise Failure("duration_limit")
        return duration, int(track["index"])
    except (ValueError, KeyError, TypeError) as exc:
        raise Failure("duration_unknown") from exc


def extract(s, job, path, folder, index, check):
    wav = folder / "audio.wav"
    code, *_ = run_tool(
        [
            "ffmpeg",
            "-nostdin",
            "-xerror",
            *media_options(job["name"]),
            "-threads",
            "1",
            "-i",
            path,
            "-map",
            f"0:{index}",
            "-vn",
            "-sn",
            "-dn",
            "-map_metadata",
            "-1",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            "-t",
            str(s.max_seconds + 1),
            "-f",
            "wav",
            wav,
        ],
        folder,
        check,
        s.timeout_seconds,
    )
    if code:
        raise Failure("ffmpeg_unavailable" if code == 126 else "extraction_failed")
    with wave.open(str(wav)) as audio:
        seconds = audio.getnframes() / 16000
        if (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) != (
            16000,
            1,
            2,
        ) or not 0 < seconds <= s.max_seconds:
            raise Failure("decoded_duration_limit")
    return wav, seconds


def parse_result(raw, seconds):
    try:
        data = json.loads(raw)
        segments = []
        last = 0
        for seg in data["transcription"]:
            start, end = seg["offsets"]["from"], seg["offsets"]["to"]
            if type(start) is not int or type(end) is not int or start < last or end < start:
                raise ValueError("offsets")
            # Whisper can round trailing offsets beyond the last physical audio sample.
            end = min(end, round(seconds * 1000))
            start = min(start, end)
            text = seg["text"].strip()
            if text:
                segments.append({"start_ms": start, "end_ms": end, "text": text})
            last = start
        return {"language": data["result"]["language"], "segments": segments}
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise Failure("invalid_engine_result") from exc


class WhisperCLI:
    def transcribe(self, s, wav, folder, lang, seconds, check, report):
        binary = shutil.which(s.whisper)
        if not binary or not s.model.is_file():
            raise Failure("engine_or_model_missing")
        modes = [s.backend]
        if s.backend == "vulkan" and s.cpu_fallback:
            modes.append("cpu")
        reason = None
        for mode in modes:
            try:
                return self._attempt(s, binary, wav, folder, lang, seconds, check, mode, reason, report)
            except Failure as exc:
                if mode == modes[-1] or str(exc) not in (
                    "vulkan_unavailable",
                    "vulkan_failed",
                    "out_of_memory",
                ):
                    raise
                reason = str(exc)
                report(None, None, reason)
        raise Failure("engine_failed")

    def _attempt(self, s, binary, wav, folder, lang, seconds, check, mode, reason, report):
        base = folder / ("output-" + mode)
        output = base.with_suffix(".json")
        args = [
            binary,
            "-m",
            s.model,
            "-f",
            wav,
            "-l",
            lang,
            "-t",
            str(s.threads),
            "-pp",
            "-oj",
            "-of",
            base,
        ]
        env = os.environ.copy()
        if mode == "cpu":
            args.append("-ng")
        else:
            env["GGML_VK_VISIBLE_DEVICES"] = str(s.gpu)
        code, _, log, peak, elapsed = run_tool(
            args, folder, check, s.timeout_seconds, env, mode == "vulkan", Progress(report)
        )
        low = log.lower()
        if any(
            term in low
            for term in (
                "out of memory",
                "out_of_device_memory",
                "outofdevicememory",
                "failed to allocate",
                "bad_alloc",
            )
        ):
            raise Failure("out_of_memory")
        if mode == "vulkan" and ("no gpu found" in low or "invalid device index" in low):
            raise Failure("vulkan_unavailable")
        if code or not output.is_file() or output.stat().st_size > 16_777_216:
            raise Failure("vulkan_failed" if mode == "vulkan" else "engine_failed")
        result = parse_result(output.read_bytes(), seconds)
        backend = "CPU"
        if mode == "vulkan":
            selected = re.search(r"whisper_backend_init_gpu: using (Vulkan\d+) backend", log)
            buffer = re.search(r"whisper_model_load:\s+Vulkan\d+ total size =\s*([\d.]+)", log)
            if not selected or not buffer or float(buffer[1]) <= 0 or "failed to initialize" in low:
                raise Failure("vulkan_unavailable")
            backend = selected[1]
        result.update(
            backend=backend,
            requested_backend=s.backend,
            gpu_index=s.gpu if mode == "vulkan" else None,
            fallback_reason=reason,
            engine_seconds=round(elapsed, 3),
            rtf=round(elapsed / seconds, 4),
            sampled_peak_rss_mib=round(peak / 1048576, 1) if peak else None,
            model=s.model.name,
            threads=s.threads,
            engine="whisper.cpp CLI",
            duration_seconds=seconds,
        )
        return result
