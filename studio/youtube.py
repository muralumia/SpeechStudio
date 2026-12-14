"""Private, isolated helper. Receives only a validated YouTube ID and numeric limits."""

import contextlib
import os
import re
import shutil
import sys
import threading
from pathlib import Path
from urllib.parse import urlsplit

import psutil

# Never forward third-party exceptions, URLs or query strings to the UI.
ERRORS = {
    2: "youtube_network",
    3: "youtube_access",
    4: "video_format",
    5: "duration_limit",
    6: "upload_limit",
    7: "disk_reserve",
    8: "video_tools",
    9: "youtube_failed",
    10: "youtube_audio",
}


class Rejected(Exception):
    pass


def options(cap):
    import yt_dlp

    deno = Path(sys.executable).with_name("deno.exe" if os.name == "nt" else "deno")
    if not deno.is_file():
        raise Rejected(8)
    # CLI parser handles runtime configuration and disables plugin discovery
    # before YoutubeDL is constructed. Never load a user config or cookies.
    opts = yt_dlp.parse_options(
        [
            "--ignore-config",
            "--no-plugin-dirs",
            "--no-remote-components",
            "--no-js-runtimes",
            "--js-runtimes",
            f"deno:{deno}",
            "--compat-options",
            "no-certifi",
            "--no-cache-dir",
            "--no-playlist",
            "--use-extractors",
            "youtube",
            "--no-check-formats",
            "--no-progress",
            "--quiet",
            "--socket-timeout",
            "12",
            "--retries",
            "1",
            "--extractor-retries",
            "1",
            "--no-simulate",
            "--fixup",
            "never",
            "--max-filesize",
            str(cap),
        ]
    ).ydl_opts
    opts["format"] = "bestvideo+bestaudio/best"
    return opts


def select(info, video, seconds, cap, height, *, audio_only=False):
    if (
        not info
        or info.get("_type", "video") != "video"
        or info.get("id") != video
        or info.get("extractor_key") != "Youtube"
        or info.get("availability") != "public"
        or info.get("live_status") != "not_live"
        or info.get("is_live")
        or info.get("has_drm")
        or info.get("age_limit", 0) >= 18
    ):
        raise Rejected(3)
    if not 0 < (info.get("duration") or 0) <= seconds:
        raise Rejected(5)
    streams = []
    for f in info["formats"]:
        url = urlsplit(f.get("url", ""))
        if (
            f.get("protocol") == "https"
            and url.scheme == "https"
            and re.fullmatch(r"[a-z0-9.-]+\.googlevideo\.com", url.netloc)
            and not f.get("has_drm")
            and not f.get("fragments")
        ):
            streams.append(f)

    def aac(f):
        return (f.get("acodec") or "").startswith("mp4a")

    audio = [
        f
        for f in streams
        if f["ext"] == "m4a"
        and aac(f)
        and f.get("vcodec") == "none"
        and (f.get("audio_channels") or 2) <= 2
    ]
    if audio_only:
        # Use the normal YouTube order within a language, prefer original audio.
        separate = [
            f
            for f in streams
            if f.get("vcodec") == "none"
            and (
                (f.get("ext") == "m4a" and aac(f))
                or (f.get("ext") == "webm" and f.get("acodec") in {"opus", "vorbis"})
            )
        ]
        # Never switch to a whole video on a size error or a denied audio request.
        choices = separate or [
            f
            for f in streams
            if f.get("ext") == "mp4"
            and aac(f)
            and f.get("vcodec") not in (None, "none")
            and f.get("height")
        ]
        if not choices:
            raise Rejected(10)
        fits = [f for f in choices if (f.get("filesize") or 0) <= cap]
        if not fits:
            raise Rejected(6)
        if not separate:
            return [min(fits, key=lambda f: f["height"])]

        def priority(f):
            return (
                f.get("language_preference") or 0,
                bool(info.get("language") and f.get("language") == info["language"]),
                f.get("ext") == "m4a",
                (f.get("audio_channels") or 2) <= 2,
            )

        return [max(reversed(fits), key=priority)]

    videos = [
        f
        for f in streams
        if f["ext"] == "mp4"
        and (f.get("vcodec") or "").startswith("avc1")
        and 0 < (f.get("height") or 0) <= height
    ]
    too_large = False
    for f in reversed(videos):
        if aac(f):
            pair = [f]
        elif f.get("acodec") == "none" and audio:
            pair = [f, audio[-1]]
        else:
            continue
        if sum(x.get("filesize") or 0 for x in pair) <= cap:
            return pair
        too_large = True
    raise Rejected(6 if too_large else 4)


def download(video, seconds, cap, reserve, height, folder=Path("."), *, audio_only=False):
    import yt_dlp
    import yt_dlp_ejs  # noqa: F401
    from yt_dlp.downloader.http import HttpFD

    used = 0

    def progress(item):
        received = item.get("downloaded_bytes") or 0
        if used + max(received, item.get("total_bytes") or 0) > cap:
            raise Rejected(6)
        if shutil.disk_usage(folder).free < reserve:
            raise Rejected(7)

    opts = options(cap)
    if audio_only:
        opts["format"] = "bestaudio/best"
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(
            "https://www.youtube.com/watch?v=" + video, download=False, ie_key="Youtube"
        )
        tracks = select(info, video, seconds, cap, height, audio_only=audio_only)
        if audio_only and tracks[0].get("vcodec") != "none":
            (folder / "muxed").touch()
        (folder / "receiving").touch()
        for i, track in enumerate(tracks):
            # Force the built-in HTTPS downloader. FFmpeg only sees local files.
            suffix = "webm" if audio_only and track["ext"] == "webm" else "mp4"
            out = folder / f"track{i}.{suffix}"
            fd = HttpFD(ydl, {**ydl.params, "max_filesize": cap - used, "http_chunk_size": 8388608})
            fd.add_progress_hook(progress)
            ok, _ = fd.download(str(out), track.copy())
            if not ok or not out.is_file() or not out.stat().st_size:
                raise Rejected(2)
            used += out.stat().st_size
            if used > cap:
                raise Rejected(6)


def classify(message):
    msg = message.lower()
    if any(
        k in msg
        for k in (
            "403",
            "429",
            "sign in",
            "unavailable",
            "private",
            "members-only",
            "login",
            "restricted",
            "drm",
        )
    ):
        return 3
    if any(
        k in msg
        for k in (
            "network",
            "timeout",
            "timed out",
            "resolve",
            "ssl",
            "connection",
            "transport",
            "http error",
        )
    ):
        return 2
    if "format" in msg:
        return 4
    return 9


def watch():
    # stdin closes on cancellation, service exit or a supervisor crash.
    try:
        os.read(sys.stdin.fileno(), 1)
    finally:
        with contextlib.suppress(psutil.Error):
            for child in psutil.Process().children(recursive=True):
                with contextlib.suppress(psutil.Error):
                    child.kill()
        os._exit(1)


def main():
    threading.Thread(target=watch, daemon=True).start()
    video = sys.argv[1]
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
        return 3
    try:
        download(video, *map(int, sys.argv[2:6]), audio_only=sys.argv[6:] == ["audio"])
        return 0
    except ImportError:
        return 8
    except Rejected as exc:
        return exc.args[0]
    except Exception as exc:
        return classify(str(exc))


if __name__ == "__main__":
    sys.exit(main())
