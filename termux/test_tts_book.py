import unittest

import tts_book


class ParserTest(unittest.TestCase):
    def test_parse_classic(self):
        mapping, missing = tts_book.parse_llm_annotation(
            '{"a": ["1:f", "2:mc"]}', 3
        )
        self.assertEqual(mapping, {1: ("f", "c"), 2: ("m", "c")})
        self.assertEqual(missing, [3])

    def test_parse_names(self):
        mapping, missing = tts_book.parse_llm_annotation_names(
            '{"a": ["1|Мёрфи", "2|N|c"]}', 2
        )
        self.assertEqual(mapping, {1: ("Мёрфи", "c"), 2: ("N", "c")})
        self.assertEqual(missing, [])

    def test_tag_signal_ascii_dash(self):
        self.assertEqual(tts_book.tag_signal("- Привет, - сказала она."), ("f", None))


class StreamChunksTest(unittest.TestCase):
    def test_chunks_respect_max_and_keep_text(self):
        paras = [
            "Короткое предложение. Ещё одно предложение.",
            "Третье предложение в другом абзаце.",
        ]
        chunks = tts_book.split_stream_chunks(
            paras, min_chars=30, max_chars=60, mid_pause=0.25, para_pause=0.35
        )
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            total = sum(len(p["text"]) for p in chunk) + len(chunk) - 1
            self.assertLessEqual(total, 60)
        joined = " ".join(p["text"] for c in chunks for p in c)
        self.assertEqual(
            joined,
            "Короткое предложение. Ещё одно предложение. "
            "Третье предложение в другом абзаце.",
        )
        parts = [p for c in chunks for p in c]
        self.assertEqual(parts[-1]["pause"], 0.0)
        self.assertIn(0.35, [p["pause"] for p in parts])

    def test_long_sentence_split_to_max(self):
        text = " ".join(["слово"] * 40)
        chunks = tts_book.split_stream_chunks(
            [text], min_chars=20, max_chars=50
        )
        for chunk in chunks:
            total = sum(len(p["text"]) for p in chunk) + len(chunk) - 1
            self.assertLessEqual(total, 50)
        self.assertEqual(
            " ".join(p["text"] for c in chunks for p in c), text
        )

    def test_short_paragraphs_are_joined_with_paragraph_pauses(self):
        chunks = tts_book.split_stream_chunks(
            ["Раз.", "Два.", "Три."],
            min_chars=10, max_chars=50, para_pause=0.35,
        )
        self.assertEqual(len(chunks), 1)
        self.assertEqual([p["text"] for p in chunks[0]], ["Раз.", "Два.", "Три."])
        self.assertEqual([p["pause"] for p in chunks[0]], [0.35, 0.35, 0.0])

    def test_empty_paragraphs_return_no_chunks(self):
        self.assertEqual(tts_book.split_stream_chunks(["", "   "]), [])


if __name__ == "__main__":
    unittest.main()