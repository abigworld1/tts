from __future__ import annotations

import argparse
from pathlib import Path
import sys

from . import __version__
from .errors import SlidecastError
from .media import discover_toolchain, resolve_slide_pdf
from .notes import parse_notes
from .piper import KNOWN_PIPER_VOICES, download_piper_voice
from .pipeline import BuildOptions, build_slidecast
from .tts import (
    DEFAULT_SPEECH_SPEED,
    create_tts_engine,
    find_piper_models,
    resolve_piper_config,
    resolve_piper_model,
)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "build":
            return build_command(args)
        if args.command == "inspect":
            return inspect_command(args)
        if args.command == "piper-info":
            return piper_info_command(args)
        if args.command == "piper-download":
            return piper_download_command(args)
    except SlidecastError as exc:
        print(f"slidecast: {exc}", file=sys.stderr)
        return 2

    parser.print_help()
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="slidecast",
        description="Build narrated slide videos from PDF/PPTX slides and note.txt.",
    )
    parser.add_argument("--version", action="version", version=f"slidecast {__version__}")
    subparsers = parser.add_subparsers(dest="command")

    build = subparsers.add_parser("build", help="build a narrated slide video")
    add_common_input_args(build)
    build.add_argument("--output", type=Path, help="output MP4 path")
    build.add_argument("--build-dir", type=Path, help="build artifact directory")
    build.add_argument("--resolution", default="1920x1080", help="output resolution, e.g. 1920x1080")
    build.add_argument("--fps", type=int, default=30, help="output video frame rate")
    build.add_argument("--dpi", type=int, default=192, help="PDF render DPI")
    build.add_argument("--max-chars", type=int, default=220, help="split a single long sentence above this many characters")
    build.add_argument("--chunk-pause", type=float, default=0.12, help="silence between chunks in seconds")
    build.add_argument("--slide-gap", type=float, default=0.35, help="silence after each slide in seconds")
    build.add_argument("--no-burn-subtitles", action="store_true", help="write subtitle files but do not burn them into the MP4")
    build.add_argument("--keep-intermediate-video", action="store_true", help="keep the MP4 before subtitle burn-in")
    build.add_argument("--quiet", action="store_true", help="hide progress output")
    add_tts_args(build)

    inspect_parser = subparsers.add_parser("inspect", help="inspect slide/note inputs")
    add_common_input_args(inspect_parser)

    piper_info = subparsers.add_parser("piper-info", help="show Piper executable and model discovery status")
    piper_info.add_argument("presentation_dir", type=Path, nargs="?", default=Path("."), help="optional presentation directory")

    piper_download = subparsers.add_parser("piper-download", help="download a known Piper voice model")
    piper_download.add_argument(
        "voice",
        nargs="?",
        default="en_US-lessac-medium",
        choices=sorted(KNOWN_PIPER_VOICES),
        help="voice model to download",
    )
    piper_download.add_argument("--output-dir", type=Path, default=Path("models"), help="model output directory")
    piper_download.add_argument("--force", action="store_true", help="overwrite existing model files")

    return parser


def add_common_input_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("presentation_dir", type=Path, help="directory such as presentations/icaps2026workshop")
    parser.add_argument("--slides", type=Path, help="explicit PDF or PPTX slide file")
    parser.add_argument("--notes", type=Path, default=Path("note.txt"), help="speaker notes path, default: note.txt")


def add_tts_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--tts",
        choices=("auto", "piper", "say", "dummy"),
        default="auto",
        help="TTS engine. auto uses Piper when a model is found and piper is available, otherwise say if available.",
    )
    parser.add_argument("--say-voice", default="Samantha", help="macOS say voice; use empty string for system default")
    parser.add_argument("--piper-bin", default="piper", help="piper executable")
    parser.add_argument("--piper-model", type=Path, help="local Piper .onnx model path; auto-detected from models/ when omitted")
    parser.add_argument("--piper-config", type=Path, help="optional Piper JSON config path; defaults to MODEL.onnx.json")
    parser.add_argument(
        "--speed",
        type=float,
        default=DEFAULT_SPEECH_SPEED,
        help=f"speech speed multiplier; lower is slower, default: {DEFAULT_SPEECH_SPEED:.2f}",
    )
    parser.add_argument("--dummy-wpm", type=int, default=165, help="dummy TTS duration estimate in words per minute")
    parser.add_argument(
        "--dummy-seconds-per-chunk",
        type=float,
        help="fixed dummy audio duration per subtitle chunk, useful for smoke tests",
    )


def build_command(args: argparse.Namespace) -> int:
    presentation_dir = args.presentation_dir.expanduser().resolve()
    build_dir = (args.build_dir or presentation_dir / "build").expanduser().resolve()
    output = (args.output or build_dir / f"{presentation_dir.name}.mp4").expanduser().resolve()

    toolchain = discover_toolchain()
    piper_model = resolve_piper_model(presentation_dir, args.piper_model)
    piper_config = (
        resolve_piper_config(presentation_dir, piper_model, args.piper_config)
        if piper_model is not None
        else None
    )
    say_voice = args.say_voice if args.say_voice != "" else None
    tts = create_tts_engine(
        args.tts,
        ffmpeg=toolchain.ffmpeg,
        ffprobe=toolchain.ffprobe,
        say_voice=say_voice,
        piper_model=piper_model,
        piper_config=piper_config,
        piper_bin=args.piper_bin,
        dummy_wpm=args.dummy_wpm,
        dummy_seconds_per_chunk=args.dummy_seconds_per_chunk,
        speed=args.speed,
    )

    result = build_slidecast(
        BuildOptions(
            presentation_dir=presentation_dir,
            build_dir=build_dir,
            output=output,
            slides=args.slides,
            notes=args.notes,
            resolution=args.resolution,
            fps=args.fps,
            dpi=args.dpi,
            max_chars=args.max_chars,
            chunk_pause=args.chunk_pause,
            slide_gap=args.slide_gap,
            burn_subtitles=not args.no_burn_subtitles,
            keep_intermediate_video=args.keep_intermediate_video,
            progress=not args.quiet,
        ),
        toolchain,
        tts,
    )

    print(f"Built {result.output}")
    print(f"Slides: {result.slide_count}")
    print(f"Duration: {result.duration:.1f}s")
    print(f"TTS: {result.tts_engine}")
    print(f"Timeline: {result.timeline}")
    print(f"Subtitles: {result.subtitles_srt}, {result.subtitles_ass}")
    return 0


def inspect_command(args: argparse.Namespace) -> int:
    presentation_dir = args.presentation_dir.expanduser().resolve()
    if not presentation_dir.exists() or not presentation_dir.is_dir():
        raise SlidecastError(f"Presentation directory not found: {presentation_dir}")

    build_dir = presentation_dir / "build"
    notes_path = args.notes if args.notes.is_absolute() else presentation_dir / args.notes
    notes = parse_notes(notes_path)
    pdf = resolve_slide_pdf(presentation_dir, build_dir, args.slides)

    print(f"Presentation: {presentation_dir}")
    print(f"Slides: {pdf}")
    print(f"Notes: {notes_path}")
    print(f"Note sections: {len(notes)}")
    print(f"First slide note: {notes[0].text[:120]}")
    return 0


def piper_info_command(args: argparse.Namespace) -> int:
    import shutil

    presentation_dir = args.presentation_dir.expanduser().resolve()
    piper_path = shutil.which("piper")
    models = find_piper_models(presentation_dir)

    print(f"Piper executable: {piper_path or 'not found'}")
    print(f"Presentation: {presentation_dir}")
    if models:
        print("Piper models:")
        for model in models:
            config = model.with_suffix(".onnx.json")
            suffix = " + config" if config.exists() else " (missing .onnx.json)"
            print(f"  - {model}{suffix}")
    else:
        print("Piper models: none found")
        print("Search locations: models/, models/piper/, <presentation>/models/, <presentation>/models/piper/")
    return 0


def piper_download_command(args: argparse.Namespace) -> int:
    model, config = download_piper_voice(args.voice, args.output_dir, force=args.force)
    print(f"Model: {model}")
    print(f"Config: {config}")
    print("Next: uv run --extra piper slidecast build presentations/icaps2026workshop")
    return 0
