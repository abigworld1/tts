from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sys
import urllib.request

from .errors import SlidecastError


PIPER_VOICES_BASE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main"


@dataclass(frozen=True)
class PiperVoice:
    name: str
    model_path: str
    config_path: str


KNOWN_PIPER_VOICES: dict[str, PiperVoice] = {
    "en_US-lessac-medium": PiperVoice(
        name="en_US-lessac-medium",
        model_path="en/en_US/lessac/medium/en_US-lessac-medium.onnx",
        config_path="en/en_US/lessac/medium/en_US-lessac-medium.onnx.json",
    ),
}


def download_piper_voice(voice_name: str, output_dir: Path, *, force: bool = False) -> tuple[Path, Path]:
    try:
        voice = KNOWN_PIPER_VOICES[voice_name]
    except KeyError as exc:
        choices = ", ".join(sorted(KNOWN_PIPER_VOICES))
        raise SlidecastError(f"Unknown Piper voice: {voice_name}. Known voices: {choices}") from exc

    output_dir = output_dir.expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    model_destination = output_dir / Path(voice.model_path).name
    config_destination = output_dir / Path(voice.config_path).name

    _download_file(f"{PIPER_VOICES_BASE_URL}/{voice.model_path}", model_destination, force=force)
    _download_file(f"{PIPER_VOICES_BASE_URL}/{voice.config_path}", config_destination, force=force)

    return model_destination, config_destination


def _download_file(url: str, destination: Path, *, force: bool) -> None:
    if destination.exists() and not force:
        print(f"Exists: {destination}")
        return

    partial = destination.with_name(f"{destination.name}.partial")
    print(f"Downloading: {destination.name}")
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            total = int(response.headers.get("Content-Length", "0") or "0")
            downloaded = 0
            with partial.open("wb") as handle:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    handle.write(chunk)
                    downloaded += len(chunk)
                    _print_progress(downloaded, total)
    except OSError as exc:
        partial.unlink(missing_ok=True)
        raise SlidecastError(f"Failed to download {url}: {exc}") from exc

    if total:
        print()
    partial.replace(destination)


def _print_progress(downloaded: int, total: int) -> None:
    if not total:
        return
    percent = downloaded / total * 100
    sys.stdout.write(f"\r  {downloaded / 1024 / 1024:.1f}/{total / 1024 / 1024:.1f} MiB ({percent:.1f}%)")
    sys.stdout.flush()
