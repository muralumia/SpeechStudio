import json
import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ROOT = Path(__file__).resolve().parents[1]
FORMATS = {
    "mp4": "mov",
    "mov": "mov",
    "m4a": "mov",
    "mkv": "matroska",
    "webm": "matroska",
    "avi": "avi",
    "mp3": "mp3",
    "wav": "wav",
    "flac": "flac",
    "ogg": "ogg",
}
ACTIVE = ("validating", "extracting", "transcribing", "postprocessing")
TERMINAL = ("completed", "failed", "cancelled", "interrupted")
Language = Literal["auto", "ru", "en", "de", "fr", "es", "it", "uk", "pl", "zh", "ja", "pt"]


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    data: Path = ROOT / "data"
    llama: str = str(
        ROOT / "tools" / "llama" / ("llama-completion.exe" if os.name == "nt" else "llama-completion")
    )
    note_models: dict[Literal["9B", "4B"], Path] = {
        key: Path(f"models/Qwen3.5-{key}-Q4_K_M.gguf") for key in ("9B", "4B")
    }
    note_default: Literal["9B", "4B"] = "9B"
    whisper: str = "whisper-cli"
    model: Path = ROOT / "models/ggml-large-v3-turbo-q5_0.bin"
    backend: Literal["vulkan", "cpu"] = "vulkan"
    gpu: int = Field(0, ge=0, le=63)
    threads: int = Field(4, ge=1, le=64)
    parallel: int = Field(1, ge=1, le=4)
    cpu_fallback: bool = False
    upload_mib: int = Field(1024, ge=1, le=8192)
    reserve_mib: int = Field(1024, ge=1, le=65536)
    max_seconds: int = Field(7200, ge=1, le=43200)
    timeout_seconds: int = Field(14400, ge=10, le=86400)
    retention_days: int = Field(30, ge=1, le=3650)
    max_jobs: int = Field(200, ge=1, le=2000)


def settings():
    path = Path(os.getenv("STUDIO_CONFIG", ROOT / "config.json"))
    s = Settings.model_validate_json(path.read_text("utf-8-sig")) if path.exists() else Settings()
    return s.model_copy(
        update={
            "llama": str(ROOT / s.llama) if len(Path(s.llama).parts) > 1 else s.llama,
            "note_models": {k: (ROOT / v).resolve() for k, v in s.note_models.items()},
            "data": (ROOT / s.data).resolve(),
            "model": (ROOT / s.model).resolve(),
        }
    )


def write_defaults():
    path = ROOT / "config.json"
    if not path.exists():
        data = Settings().model_dump(mode="json")
        data.update(
            llama=str(Path(data["llama"]).relative_to(ROOT)),
            data="data",
            model="models/ggml-large-v3-turbo-q5_0.bin",
        )
        path.write_text(json.dumps(data, indent=2), "utf-8")
