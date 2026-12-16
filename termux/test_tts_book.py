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


if __name__ == "__main__":
    unittest.main()