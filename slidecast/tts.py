from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import shutil
import subprocess

from .errors import SlidecastError
from .media import normalize_audio, probe_duration, write_silence


DEFAULT_PIPER_MODEL_DIRS = (
    Path("models"),
    Path("models/piper"),
)
DEFAULT_SPEECH_SPEED = 0.70


@dataclass(frozen=True)
class TTSResult:
    path: Path
    duration: float


class TTSEngine:
    name = "base"
    speed = DEFAULT_SPEECH_SPEED

    def synthesize(self, text: str, output_wav: Path) -> TTSResult:
        raise NotImplementedError


class DummyTTS(TTSEngine):
    name = "dummy"

    def __init__(
        self,
        *,
        ffprobe: str,
        words_per_minute: int = 165,
        fixed_seconds_per_chunk: float | None = None,
        min_duration: float = 0.35,
        speed: float = DEFAULT_SPEECH_SPEED,
    ) -> None:
        self.ffprobe = ffprobe
        self.speed = validate_speech_speed(speed)
        self.words_per_minute = words_per_minute
        self.fixed_seconds_per_chunk = fixed_seconds_per_chunk
        self.min_duration = min_duration

    def synthesize(self, text: str, output_wav: Path) -> TTSResult:
        if self.fixed_seconds_per_chunk is not None:
            duration = self.fixed_seconds_per_chunk
        else:
            word_count = max(1, len(text.split()))
            effective_wpm = self.words_per_minute * self.speed
            duration = max(self.min_duration, word_count / effective_wpm * 60.0)
        write_silence(output_wav, duration)
        return TTSResult(output_wav, probe_duration(output_wav, self.ffprobe))


class SayTTS(TTSEngine):
    name = "say"

    def __init__(
        self,
        *,
        ffmpeg: str,
        ffprobe: str,
        voice: str | None = "Samantha",
        speed: float = DEFAULT_SPEECH_SPEED,
    ) -> None:
        self.ffmpeg = ffmpeg
        self.ffprobe = ffprobe
        self.voice = voice
        self.speed = validate_speech_speed(speed)
        if not shutil.which("say"):
            raise SlidecastError("The macOS 'say' command is not available.")

    def synthesize(self, text: str, output_wav: Path) -> TTSResult:
        output_wav.parent.mkdir(parents=True, exist_ok=True)
        temp_aiff = output_wav.with_suffix(".aiff")
        command = ["say"]
        if self.voice:
            command.extend(["-v", self.voice])
        command.extend(["-r", str(say_words_per_minute(self.speed))])
        command.extend(["-o", str(temp_aiff), text])

        completed = subprocess.run(
            command,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if completed.returncode != 0:
            raise SlidecastError(f"say failed for {output_wav}:\n{completed.stderr.strip()}")

        normalize_audio(temp_aiff, output_wav, self.ffmpeg)
        temp_aiff.unlink(missing_ok=True)
        return TTSResult(output_wav, probe_duration(output_wav, self.ffprobe))


class PiperTTS(TTSEngine):
    name = "piper"

    def __init__(
        self,
        *,
        ffmpeg: str,
        ffprobe: str,
        model: Path,
        config: Path | None = None,
        executable: str = "piper",
        speed: float = DEFAULT_SPEECH_SPEED,
    ) -> None:
        self.ffmpeg = ffmpeg
        self.ffprobe = ffprobe
        self.model = model.expanduser().resolve()
        self.config = config.expanduser().resolve() if config else None
        self.executable = executable
        self.speed = validate_speech_speed(speed)

        if not shutil.which(executable):
            raise SlidecastError(
                f"Piper executable not found: {executable}\n"
                "Install the optional Piper dependency with: uv run --extra piper slidecast piper-info"
            )
        if not self.model.exists():
            raise SlidecastError(f"Piper model not found: {self.model}")
        if self.config and not self.config.exists():
            raise SlidecastError(f"Piper config not found: {self.config}")

    def synthesize(self, text: str, output_wav: Path) -> TTSResult:
        output_wav.parent.mkdir(parents=True, exist_ok=True)
        raw_wav = output_wav.with_name(f"{output_wav.stem}.raw.wav")
        command = [
            self.executable,
            "--model",
            str(self.model),
            "--output_file",
            str(raw_wav),
            "--length-scale",
            f"{piper_length_scale_for_speed(self.speed):.3f}",
        ]
        if self.config:
            command.extend(["--config", str(self.config)])

        completed = subprocess.run(
            command,
            input=text,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if completed.returncode != 0:
            raise SlidecastError(f"piper failed for {output_wav}:\n{completed.stderr.strip()}")
        if not raw_wav.exists():
            raise SlidecastError(f"piper did not create an audio file: {raw_wav}")

        normalize_audio(raw_wav, output_wav, self.ffmpeg)
        raw_wav.unlink(missing_ok=True)
        return TTSResult(output_wav, probe_duration(output_wav, self.ffprobe))


def resolve_piper_model(presentation_dir: Path, model: Path | None) -> Path | None:
    if model is not None:
        return _resolve_user_path(presentation_dir, model)

    candidates = find_piper_models(presentation_dir)
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        rendered = "\n".join(f"  - {candidate}" for candidate in candidates)
        raise SlidecastError(
            "Multiple Piper models were found. Pass the intended one with --piper-model.\n"
            + rendered
        )
    return None


def resolve_piper_config(presentation_dir: Path, model: Path, config: Path | None) -> Path | None:
    if config is not None:
        resolved = _resolve_user_path(presentation_dir, config)
        if not resolved.exists():
            raise SlidecastError(f"Piper config not found: {resolved}")
        return resolved

    inferred = model.with_suffix(".onnx.json")
    if inferred.exists():
        return inferred
    return None


def find_piper_models(presentation_dir: Path) -> list[Path]:
    search_dirs = [
        *(Path.cwd() / path for path in DEFAULT_PIPER_MODEL_DIRS),
        presentation_dir / "models",
        presentation_dir / "models" / "piper",
        presentation_dir,
    ]

    seen: set[Path] = set()
    models: list[Path] = []
    for directory in search_dirs:
        if not directory.exists() or not directory.is_dir():
            continue
        for candidate in sorted(directory.glob("*.onnx")):
            resolved = candidate.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            models.append(resolved)
    return models


def _resolve_user_path(presentation_dir: Path, path: Path) -> Path:
    candidate = path.expanduser()
    if not candidate.is_absolute():
        presentation_relative = presentation_dir / candidate
        candidate = presentation_relative if presentation_relative.exists() else candidate
    return candidate.resolve()


def create_tts_engine(
    name: str,
    *,
    ffmpeg: str,
    ffprobe: str,
    say_voice: str | None,
    piper_model: Path | None,
    piper_config: Path | None,
    piper_bin: str,
    dummy_wpm: int,
    dummy_seconds_per_chunk: float | None,
    speed: float,
) -> TTSEngine:
    speed = validate_speech_speed(speed)
    if name == "auto":
        if piper_model is not None and shutil.which(piper_bin):
            name = "piper"
        elif shutil.which("say"):
            name = "say"
        else:
            name = "dummy"

    if name == "dummy":
        return DummyTTS(
            ffprobe=ffprobe,
            words_per_minute=dummy_wpm,
            fixed_seconds_per_chunk=dummy_seconds_per_chunk,
            speed=speed,
        )
    if name == "say":
        return SayTTS(ffmpeg=ffmpeg, ffprobe=ffprobe, voice=say_voice, speed=speed)
    if name == "piper":
        if piper_model is None:
            raise SlidecastError(
                "--tts piper requires a Piper .onnx model. "
                "Pass --piper-model or put exactly one .onnx file under models/."
            )
        return PiperTTS(
            ffmpeg=ffmpeg,
            ffprobe=ffprobe,
            model=piper_model,
            config=piper_config,
            executable=piper_bin,
            speed=speed,
        )

    raise SlidecastError(f"Unknown TTS engine: {name}")


def validate_speech_speed(speed: float) -> float:
    if speed < 0.50 or speed > 1.50:
        raise SlidecastError("--speed must be between 0.50 and 1.50.")
    return speed


def piper_length_scale_for_speed(speed: float) -> float:
    return 1.0 / validate_speech_speed(speed)


def say_words_per_minute(speed: float, base_wpm: int = 175) -> int:
    return max(80, round(base_wpm * validate_speech_speed(speed)))
