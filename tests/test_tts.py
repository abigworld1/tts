from pathlib import Path
import tempfile
import unittest

from slidecast.errors import SlidecastError
from slidecast.tts import (
    piper_length_scale_for_speed,
    resolve_piper_config,
    resolve_piper_model,
    say_words_per_minute,
    validate_speech_speed,
)


class PiperDiscoveryTest(unittest.TestCase):
    def test_resolve_explicit_model_relative_to_presentation_dir(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            presentation = Path(temp_dir) / "deck"
            model_dir = presentation / "models"
            model_dir.mkdir(parents=True)
            model = model_dir / "voice.onnx"
            model.write_bytes(b"")

            resolved = resolve_piper_model(presentation, Path("models/voice.onnx"))

        self.assertEqual(resolved, model.resolve())

    def test_resolve_config_next_to_model(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            presentation = Path(temp_dir)
            model = presentation / "voice.onnx"
            config = presentation / "voice.onnx.json"
            model.write_bytes(b"")
            config.write_text("{}", encoding="utf-8")

            resolved = resolve_piper_config(presentation, model, None)

        self.assertEqual(resolved.resolve(), config.resolve())

    def test_piper_speed_mapping(self) -> None:
        self.assertAlmostEqual(piper_length_scale_for_speed(1.0), 1.0)
        self.assertAlmostEqual(piper_length_scale_for_speed(0.9), 1.0 / 0.9)
        self.assertAlmostEqual(piper_length_scale_for_speed(1.25), 0.8)

    def test_say_speed_mapping(self) -> None:
        self.assertEqual(say_words_per_minute(1.0), 175)
        self.assertEqual(say_words_per_minute(0.9), 158)

    def test_rejects_extreme_speed(self) -> None:
        with self.assertRaises(SlidecastError):
            validate_speech_speed(0.49)
        with self.assertRaises(SlidecastError):
            validate_speech_speed(1.51)


if __name__ == "__main__":
    unittest.main()
