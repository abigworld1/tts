from pathlib import Path
import tempfile
import unittest

from slidecast.notes import parse_notes, split_text_for_tts


class NotesTest(unittest.TestCase):
    def test_parse_notes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "note.txt"
            path.write_text(
                "Slide 1\nHello world.This is fixed.\n\nSlide 2\nSecond slide.\n",
                encoding="utf-8",
            )
            notes = parse_notes(path)
        self.assertEqual([note.number for note in notes], [1, 2])
        self.assertEqual(notes[0].text, "Hello world. This is fixed.")

    def test_split_text_for_tts(self) -> None:
        chunks = split_text_for_tts(
            "First sentence. Second sentence is a little longer. Third sentence.",
            max_chars=220,
        )
        self.assertEqual(chunks, ["First sentence.", "Second sentence is a little longer.", "Third sentence."])

    def test_split_text_keeps_question_labels_with_sentence(self) -> None:
        chunks = split_text_for_tts(
            "Q1. How should Havens be chosen in practice? A simple choice is initial positions.",
            max_chars=220,
        )
        self.assertEqual(
            chunks,
            ["Q1. How should Havens be chosen in practice?", "A simple choice is initial positions."],
        )


if __name__ == "__main__":
    unittest.main()
