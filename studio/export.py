import html
import io
import json

from docx import Document

MIME = {
    "txt": "text/plain",
    "srt": "application/x-subrip",
    "vtt": "text/vtt",
    "md": "text/markdown",
    "json": "application/json",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def stamp(ms, separator="."):
    sec, ms = divmod(ms, 1000)
    minutes, sec = divmod(sec, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{sec:02}{separator}{ms:03}"


def export(result, fmt, times):
    segs = result["segments"]
    if fmt == "json":
        data = dict(result)
        if not times:
            data["segments"] = [{"text": s["text"]} for s in segs]
        return json.dumps(data, ensure_ascii=False, indent=2).encode()
    lines = []
    doc = Document() if fmt == "docx" else None
    for i, s in enumerate(segs, 1):
        body = s["text"]
        if fmt in ("vtt", "srt"):
            sep = "," if fmt == "srt" else "."
            content = " ".join(body.splitlines())
            if fmt == "vtt":
                content = html.escape(content)
            lines.extend(
                [str(i), f"{stamp(s['start_ms'], sep)} --> {stamp(s['end_ms'], sep)}", content, ""]
            )
        else:
            line = (f"[{stamp(s['start_ms'])}] " if times else "") + body
            if doc is not None:
                doc.add_paragraph(line)
            else:
                lines.append(line)
    if doc is not None:
        dest = io.BytesIO()
        doc.save(dest)
        return dest.getvalue()
    prefix = "WEBVTT\n\n" if fmt == "vtt" else ""
    return (prefix + ("\n\n" if fmt == "md" else "\n").join(lines) + "\n").encode()
