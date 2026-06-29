from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import sys

from .errors import SlidecastError
from .media import (
    Toolchain,
    concat_wavs,
    ensure_clean_directory,
    ffmpeg_filter_path,
    parse_resolution,
    probe_duration,
    render_pdf_pages,
    resolve_slide_pdf,
    run_command,
    write_silence,
)
from .notes import parse_notes, split_text_for_tts
from .subtitles import SubtitleCue, write_ass, write_srt
from .tts import TTSEngine


@dataclass(frozen=True)
class BuildOptions:
    presentation_dir: Path
    build_dir: Path
    output: Path
    slides: Path | None
    notes: Path
    resolution: str
    fps: int
    dpi: int
    max_chars: int
    chunk_pause: float
    slide_gap: float
    burn_subtitles: bool
    keep_intermediate_video: bool
    progress: bool


@dataclass(frozen=True)
class BuildResult:
    output: Path
    timeline: Path
    subtitles_ass: Path
    subtitles_srt: Path
    slide_count: int
    duration: float
    tts_engine: str


def build_slidecast(options: BuildOptions, toolchain: Toolchain, tts: TTSEngine) -> BuildResult:
    presentation_dir = options.presentation_dir.expanduser().resolve()
    if not presentation_dir.exists() or not presentation_dir.is_dir():
        raise SlidecastError(f"Presentation directory not found: {presentation_dir}")

    build_dir = options.build_dir.expanduser().resolve()
    build_dir.mkdir(parents=True, exist_ok=True)

    progress = Progress(enabled=options.progress)
    progress.write(f"[1/7] Reading inputs from {presentation_dir}")
    speed = getattr(tts, "speed", None)
    speed_suffix = f" (speed {speed:.2f}x)" if isinstance(speed, float) else ""
    progress.write(f"      TTS: {tts.name}{speed_suffix}")
    progress.write(f"      Output: {options.output.expanduser().resolve()}")

    notes_path = options.notes
    if not notes_path.is_absolute():
        notes_path = presentation_dir / notes_path
    notes = parse_notes(notes_path)
    progress.write(f"      Notes: {len(notes)} slide section(s) from {notes_path}")

    pdf = resolve_slide_pdf(presentation_dir, build_dir, options.slides)
    progress.write(f"[2/7] Rendering slide PDF: {pdf}")
    slide_images = render_pdf_pages(pdf, build_dir / "slides", toolchain.gs, options.dpi)
    if len(slide_images) != len(notes):
        raise SlidecastError(
            f"Slide/note count mismatch: rendered {len(slide_images)} PDF page(s), "
            f"but found {len(notes)} note section(s)."
        )
    progress.write(f"      Rendered {len(slide_images)} slide image(s) at {options.dpi} DPI")

    width, height = parse_resolution(options.resolution)
    progress.write(f"[3/7] Preparing build directories in {build_dir}")

    audio_dir = build_dir / "audio"
    segment_dir = build_dir / "segments"
    ensure_clean_directory(audio_dir, ("*.wav", "*.aiff"))
    ensure_clean_directory(audio_dir / "chunks", ("*.wav", "*.aiff"))
    ensure_clean_directory(segment_dir, ("*.mp4", "*.txt"))

    cues: list[SubtitleCue] = []
    timeline: list[dict[str, object]] = []
    segment_paths: list[Path] = []
    absolute_time = 0.0
    cue_index = 1

    progress.write(f"[4/7] Synthesizing narration and rendering {len(notes)} slide video segment(s)")
    for slide_index, (note, image) in enumerate(zip(notes, slide_images, strict=True), start=1):
        slide_audio_inputs: list[Path] = []
        chunk_records: list[dict[str, object]] = []
        slide_start = absolute_time
        chunks = split_text_for_tts(note.text, options.max_chars)
        progress.write(
            f"      Slide {slide_index}/{len(notes)}: {len(chunks)} TTS chunk(s), "
            f"{len(note.text)} note character(s)"
        )

        for chunk_index, chunk_text in enumerate(chunks, start=1):
            chunk_path = audio_dir / "chunks" / f"slide{note.number:03d}_chunk{chunk_index:03d}.wav"
            progress.write(
                f"        TTS chunk {chunk_index}/{len(chunks)} "
                f"({len(chunk_text)} char)"
            )
            result = tts.synthesize(chunk_text, chunk_path)
            cue_start = absolute_time
            cue_end = absolute_time + result.duration
            cues.append(
                SubtitleCue(
                    index=cue_index,
                    slide=note.number,
                    start=cue_start,
                    end=cue_end,
                    text=chunk_text,
                )
            )
            cue_index += 1
            slide_audio_inputs.append(result.path)
            chunk_records.append(
                {
                    "text": chunk_text,
                    "audio": str(result.path.relative_to(build_dir)),
                    "start": round(cue_start, 3),
                    "end": round(cue_end, 3),
                    "duration": round(result.duration, 3),
                }
            )
            absolute_time = cue_end

            if options.chunk_pause > 0 and chunk_index < len(chunks):
                pause_path = audio_dir / "chunks" / f"slide{note.number:03d}_pause{chunk_index:03d}.wav"
                write_silence(pause_path, options.chunk_pause)
                slide_audio_inputs.append(pause_path)
                absolute_time += options.chunk_pause

        if options.slide_gap > 0:
            gap_path = audio_dir / "chunks" / f"slide{note.number:03d}_gap.wav"
            write_silence(gap_path, options.slide_gap)
            slide_audio_inputs.append(gap_path)
            absolute_time += options.slide_gap

        slide_audio = audio_dir / f"slide{note.number:03d}.wav"
        concat_wavs(slide_audio_inputs, slide_audio)
        slide_duration = probe_duration(slide_audio, toolchain.ffprobe)
        slide_end = slide_start + slide_duration
        absolute_time = slide_end

        segment = segment_dir / f"slide{note.number:03d}.mp4"
        progress.write(f"        Rendering video segment ({slide_duration:.1f}s)")
        render_video_segment(
            image=image,
            audio=slide_audio,
            output=segment,
            duration=slide_duration,
            width=width,
            height=height,
            fps=options.fps,
            ffmpeg=toolchain.ffmpeg,
        )
        segment_paths.append(segment)
        progress.write(
            f"      Done slide {slide_index}/{len(notes)} "
            f"({slide_duration:.1f}s audio, total {absolute_time:.1f}s)"
        )
        timeline.append(
            {
                "slide": note.number,
                "image": str(image.relative_to(build_dir)),
                "audio": str(slide_audio.relative_to(build_dir)),
                "start": round(slide_start, 3),
                "end": round(slide_end, 3),
                "duration": round(slide_duration, 3),
                "chunks": chunk_records,
            }
        )

    progress.write("[5/7] Writing subtitles and timeline")
    subtitles_ass = build_dir / "subtitles.ass"
    subtitles_srt = build_dir / "subtitles.srt"
    write_ass(cues, subtitles_ass, width=width, height=height)
    write_srt(cues, subtitles_srt)

    timeline_path = build_dir / "timeline.json"
    timeline_payload = {
        "presentation": str(presentation_dir),
        "slides": str(pdf),
        "notes": str(notes_path),
        "tts_engine": tts.name,
        "resolution": options.resolution,
        "fps": options.fps,
        "duration": round(absolute_time, 3),
        "timeline": timeline,
    }
    timeline_path.write_text(json.dumps(timeline_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    base_video = build_dir / "video_without_subtitles.mp4"
    progress.write(f"[6/7] Concatenating {len(segment_paths)} video segment(s)")
    concat_videos(segment_paths, base_video, build_dir, toolchain.ffmpeg)

    output = options.output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    if options.burn_subtitles:
        progress.write("[7/7] Burning subtitles into final MP4")
        burn_ass_subtitles(base_video, subtitles_ass, output, build_dir, toolchain.ffmpeg)
    else:
        progress.write("[7/7] Writing final MP4 without burned subtitles")
        if output.exists():
            output.unlink()
        base_video.replace(output)

    if options.burn_subtitles and not options.keep_intermediate_video:
        base_video.unlink(missing_ok=True)

    progress.write(f"      Done: {output}")

    return BuildResult(
        output=output,
        timeline=timeline_path,
        subtitles_ass=subtitles_ass,
        subtitles_srt=subtitles_srt,
        slide_count=len(notes),
        duration=absolute_time,
        tts_engine=tts.name,
    )


@dataclass(frozen=True)
class Progress:
    enabled: bool

    def write(self, message: str) -> None:
        if self.enabled:
            print(message, file=sys.stderr, flush=True)


def render_video_segment(
    *,
    image: Path,
    audio: Path,
    output: Path,
    duration: float,
    width: int,
    height: int,
    fps: int,
    ffmpeg: str,
) -> None:
    vf = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=white,"
        "format=yuv420p"
    )
    run_command(
        [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-loop",
            "1",
            "-framerate",
            str(fps),
            "-i",
            str(image),
            "-i",
            str(audio),
            "-t",
            f"{duration:.3f}",
            "-vf",
            vf,
            "-r",
            str(fps),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-movflags",
            "+faststart",
            str(output),
        ]
    )


def concat_videos(inputs: list[Path], output: Path, build_dir: Path, ffmpeg: str) -> None:
    concat_file = build_dir / "segments.txt"
    lines = [_concat_demuxer_line(path) for path in inputs]
    concat_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    run_command(
        [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_file),
            "-c",
            "copy",
            str(output),
        ]
    )


def _concat_demuxer_line(path: Path) -> str:
    escaped = path.as_posix().replace("'", "'\\''")
    return f"file '{escaped}'"


def burn_ass_subtitles(
    input_video: Path,
    subtitles_ass: Path,
    output: Path,
    build_dir: Path,
    ffmpeg: str,
) -> None:
    relative_ass = subtitles_ass.relative_to(build_dir)
    run_command(
        [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-i",
            str(input_video),
            "-vf",
            f"ass={ffmpeg_filter_path(relative_ass)}",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            str(output),
        ],
        cwd=build_dir,
    )
