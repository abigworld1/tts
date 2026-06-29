from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import shutil
import subprocess
import wave

from .errors import SlidecastError


@dataclass(frozen=True)
class Toolchain:
    ffmpeg: str
    ffprobe: str
    gs: str
    soffice: str | None


def discover_toolchain() -> Toolchain:
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    gs = shutil.which("gs")
    soffice = shutil.which("soffice")

    missing = []
    if not ffmpeg:
        missing.append("ffmpeg")
    if not ffprobe:
        missing.append("ffprobe")
    if not gs:
        missing.append("gs")
    if missing:
        raise SlidecastError(
            "Missing required external tool(s): "
            + ", ".join(missing)
            + ". Install ffmpeg and Ghostscript first."
        )

    return Toolchain(ffmpeg=ffmpeg, ffprobe=ffprobe, gs=gs, soffice=soffice)


def run_command(command: list[str], *, cwd: Path | None = None) -> None:
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
    except FileNotFoundError as exc:
        raise SlidecastError(f"Command not found: {command[0]}") from exc

    if completed.returncode != 0:
        rendered = " ".join(command)
        details = (completed.stderr or completed.stdout).strip()
        raise SlidecastError(f"Command failed ({completed.returncode}): {rendered}\n{details}")


def probe_duration(path: Path, ffprobe: str) -> float:
    completed = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if completed.returncode != 0:
        raise SlidecastError(f"Could not read media duration: {path}\n{completed.stderr.strip()}")
    try:
        duration = float(completed.stdout.strip())
    except ValueError as exc:
        raise SlidecastError(f"Invalid duration reported for {path}: {completed.stdout!r}") from exc
    if duration <= 0:
        raise SlidecastError(f"Media duration must be positive: {path}")
    return duration


def normalize_audio(input_path: Path, output_path: Path, ffmpeg: str) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    run_command(
        [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-i",
            str(input_path),
            "-ar",
            "24000",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(output_path),
        ]
    )


def write_silence(path: Path, duration: float, sample_rate: int = 24000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame_count = max(1, int(round(duration * sample_rate)))
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(b"\x00\x00" * frame_count)


def concat_wavs(inputs: list[Path], output: Path) -> None:
    if not inputs:
        raise SlidecastError("No audio files to concatenate.")

    output.parent.mkdir(parents=True, exist_ok=True)
    audio_format = None
    with wave.open(str(output), "wb") as out_handle:
        for index, input_path in enumerate(inputs):
            with wave.open(str(input_path), "rb") as in_handle:
                current_format = (
                    in_handle.getnchannels(),
                    in_handle.getsampwidth(),
                    in_handle.getframerate(),
                    in_handle.getcomptype(),
                    in_handle.getcompname(),
                )
                if index == 0:
                    audio_format = current_format
                    out_handle.setnchannels(in_handle.getnchannels())
                    out_handle.setsampwidth(in_handle.getsampwidth())
                    out_handle.setframerate(in_handle.getframerate())
                    out_handle.setcomptype(in_handle.getcomptype(), in_handle.getcompname())
                elif current_format != audio_format:
                    raise SlidecastError(f"Audio parameters do not match for {input_path}")
                out_handle.writeframes(in_handle.readframes(in_handle.getnframes()))


def ensure_clean_directory(path: Path, patterns: tuple[str, ...]) -> None:
    path.mkdir(parents=True, exist_ok=True)
    for pattern in patterns:
        for child in path.glob(pattern):
            if child.is_file() or child.is_symlink():
                child.unlink()


def resolve_slide_pdf(presentation_dir: Path, build_dir: Path, explicit_slides: Path | None) -> Path:
    if explicit_slides is not None:
        slide_path = explicit_slides.expanduser()
        if not slide_path.is_absolute():
            presentation_relative = presentation_dir / slide_path
            slide_path = presentation_relative if presentation_relative.exists() else slide_path
        slide_path = slide_path.resolve()
        if not slide_path.exists():
            raise SlidecastError(f"Slide file not found: {slide_path}")
        if slide_path.suffix.lower() == ".pdf":
            return slide_path
        if slide_path.suffix.lower() == ".pptx":
            return convert_pptx_to_pdf(slide_path, build_dir)
        raise SlidecastError(f"Unsupported slide file type: {slide_path}")

    pdfs = sorted(presentation_dir.glob("*.pdf"))
    if len(pdfs) == 1:
        return pdfs[0].resolve()
    if len(pdfs) > 1:
        raise SlidecastError(
            "Multiple PDF files found. Pass the intended slide file with --slides."
        )

    pptx_files = sorted(presentation_dir.glob("*.pptx"))
    if len(pptx_files) == 1:
        return convert_pptx_to_pdf(pptx_files[0], build_dir)
    if len(pptx_files) > 1:
        raise SlidecastError(
            "Multiple PPTX files found and no PDF exists. Pass the intended file with --slides."
        )

    raise SlidecastError(f"No PDF or PPTX slide file found in {presentation_dir}")


def convert_pptx_to_pdf(pptx: Path, build_dir: Path) -> Path:
    soffice = shutil.which("soffice")
    if not soffice:
        raise SlidecastError("PPTX conversion requires LibreOffice's 'soffice' command.")

    pdf_dir = build_dir / "converted"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    expected_pdf = pdf_dir / f"{pptx.stem}.pdf"
    if expected_pdf.exists():
        expected_pdf.unlink()

    run_command(
        [
            soffice,
            "--headless",
            "--convert-to",
            "pdf",
            "--outdir",
            str(pdf_dir),
            str(pptx),
        ]
    )

    if not expected_pdf.exists():
        candidates = sorted(pdf_dir.glob("*.pdf"))
        if len(candidates) == 1:
            return candidates[0].resolve()
        raise SlidecastError(f"LibreOffice did not produce the expected PDF: {expected_pdf}")
    return expected_pdf.resolve()


def render_pdf_pages(pdf: Path, slides_dir: Path, gs: str, dpi: int) -> list[Path]:
    ensure_clean_directory(slides_dir, ("slide-*.png",))
    output_pattern = slides_dir / "slide-%03d.png"
    run_command(
        [
            gs,
            "-dSAFER",
            "-dBATCH",
            "-dNOPAUSE",
            "-dTextAlphaBits=4",
            "-dGraphicsAlphaBits=4",
            "-sDEVICE=png16m",
            f"-r{dpi}",
            f"-sOutputFile={output_pattern}",
            str(pdf),
        ]
    )
    pages = sorted(slides_dir.glob("slide-*.png"))
    if not pages:
        raise SlidecastError(f"Ghostscript did not render any pages from {pdf}")
    return pages


def parse_resolution(value: str) -> tuple[int, int]:
    try:
        width_text, height_text = value.lower().split("x", 1)
        width = int(width_text)
        height = int(height_text)
    except ValueError as exc:
        raise SlidecastError(f"Invalid resolution '{value}'. Expected WIDTHxHEIGHT.") from exc
    if width < 320 or height < 240:
        raise SlidecastError("Resolution is too small. Use at least 320x240.")
    return width, height


def ffmpeg_filter_path(path: Path) -> str:
    text = str(path)
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace(",", "\\,")
    )
