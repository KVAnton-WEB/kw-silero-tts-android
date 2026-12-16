import unittest

import tts_prep


class NormalizeTest(unittest.TestCase):
    def test_percent_plural(self):
        self.assertEqual(tts_prep.normalize("1%"), "один процент")
        self.assertEqual(tts_prep.normalize("2%"), "два процента")
        self.assertEqual(tts_prep.normalize("5%"), "пять процентов")

    def test_minute_feminine(self):
        self.assertEqual(tts_prep.normalize("12:01"), "двенадцать часов одна минута")

    def test_decimals_and_units(self):
        self.assertEqual(tts_prep.normalize("3.5"), "три целых пять десятых")
        self.assertEqual(tts_prep.normalize("3,14"), "три целых четырнадцать сотых")
        self.assertEqual(tts_prep.normalize("0,5 см"), "ноль целых пять десятых см")

    def test_ordinals(self):
        self.assertEqual(tts_prep.normalize("0-й"), "нулевой")
        self.assertEqual(tts_prep.normalize("22-й"), "двадцать второй")
        self.assertEqual(tts_prep.normalize("110-й"), "сто десятый")

    def test_large_numbers(self):
        self.assertEqual(tts_prep.normalize("1000000"), "один миллион")
        self.assertEqual(
            tts_prep.normalize("12345678"),
            "двенадцать миллионов триста сорок пять тысяч шестьсот семьдесят восемь",
        )

    def test_roman_only_in_context(self):
        self.assertEqual(tts_prep.normalize("CD-плеер"), "CD-плеер")
        self.assertEqual(tts_prep.normalize("MIDI-файл"), "MIDI-файл")
        self.assertEqual(tts_prep.normalize("MIX"), "MIX")
        self.assertEqual(tts_prep.normalize("глава IV"), "глава четыре")


if __name__ == "__main__":
    unittest.main()