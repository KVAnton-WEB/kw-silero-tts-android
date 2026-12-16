"""Подготовка текста для Silero v5 (TTS): чистка символов, нормализация чисел, SSML.

Зачем нужен слой перед синтезом:
  1) Silero не читает "22.18" — числа с точкой/двоеточием не в его внутреннем лексиконе,
     цифры молча выпадают из озвучки. Лечится нормализацией ДО синтеза.
  2) В исходнике 79 неразрывных пробелов (U+00A0): они склеивают слова для токенизатора
     TTS. Плюс разные виды дефиса и КАПС (Silero читает "ИСХОД" странно).
  3) Тон абзаца -> только <break> в конце абзаца; rate/pitch не используем.

SSML v5: корневой <speak>, <break time="0.7s"/>, <p>, <s>.
<phoneme> и <audio> в v5 НЕ поддерживаются.
"""

import re
import unicodedata
import warnings

_LATIN_SPECIAL = {"ß": "ss", "ø": "o", "Ø": "O", "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE"}
_CYR_EQUIV = {"a": "а", "e": "е", "i": "и", "o": "о", "u": "у", "y": "ы",
              "c": "с", "p": "р", "x": "х", "k": "к", "m": "м", "t": "т"}


def _strip_latin_accents(text):
    """Латинская диакритика: «стóит» -> «стоит», «café» -> «cafe» (для latin_to_cyrillic)."""
    out = []
    for i, ch in enumerate(text):
        if ord(ch) > 127 and ch.isalpha():
            if ch in _LATIN_SPECIAL:
                out.append(_LATIN_SPECIAL[ch])
                continue
            try:
                name = unicodedata.name(ch)
            except ValueError:
                name = ""
            if name.startswith("LATIN"):
                base = "".join(c for c in unicodedata.normalize("NFKD", ch)
                               if not unicodedata.combining(c))
                if base and base.isascii():
                    near_cyr = ((i > 0 and "\u0400" <= text[i - 1] <= "\u04ff")
                                or (i + 1 < len(text) and "\u0400" <= text[i + 1] <= "\u04ff"))
                    if near_cyr and base in _CYR_EQUIV:
                        out.append(_CYR_EQUIV[base])
                    else:
                        out.append(base)
                    continue
        out.append(ch)
    return "".join(out)


_RN = None
_RN_TRIED = False


def _rn_normalize(text):
    """Опционально: ru-normalizr (MIT) до нашей чистки; если пакета нет — как было."""
    global _RN, _RN_TRIED
    if not _RN_TRIED:
        _RN_TRIED = True
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                warnings.simplefilter("ignore", DeprecationWarning)
                from ru_normalizr import Normalizer, NormalizeOptions
                _RN = Normalizer(NormalizeOptions.tts())
                _RN.normalize("1")
        except Exception:
            _RN = None
    if _RN is None or not text.strip():
        return text
    try:
        return _RN.normalize(text)
    except Exception:
        return text


_ONES = {
    0: "ноль", 1: "один", 2: "два", 3: "три", 4: "четыре", 5: "пять", 6: "шесть",
    7: "семь", 8: "восемь", 9: "девять", 10: "десять", 11: "одиннадцать",
    12: "двенадцать", 13: "тринадцать", 14: "четырнадцать", 15: "пятнадцать",
    16: "шестнадцать", 17: "семнадцать", 18: "восемнадцать", 19: "девятнадцать",
    20: "двадцать", 30: "тридцать", 40: "сорок", 50: "пятьдесят", 60: "шестьдесят",
    70: "семьдесят", 80: "восемьдесят", 90: "девяносто",
}
_TEENS = {10: "десять", 11: "одиннадцать", 12: "двенадцать", 13: "тринадцать",
          14: "четырнадцать", 15: "пятнадцать", 16: "шестнадцать", 17: "семнадцать",
          18: "восемнадцать", 19: "девятнадцать"}
_HUN = {100: "сто", 200: "двести", 300: "триста", 400: "четыреста", 500: "пятьсот",
        600: "шестьсот", 700: "семьсот", 800: "восемьсот", 900: "девятьсот"}
_FEM = {"один": "одна", "два": "две"}
_ORD_M = {1: "первый", 2: "второй", 3: "третий", 4: "четвёртый", 5: "пятый",
           6: "шестой", 7: "седьмой", 8: "восьмой", 9: "девятый", 10: "десятый",
           11: "одиннадцатый", 12: "двенадцатый", 13: "тринадцатый", 14: "четырнадцатый",
           15: "пятнадцатый", 16: "шестнадцатый", 17: "семнадцатый", 18: "восемнадцатый",
           19: "девятнадцатый"}
_ORD_F = {1: "первая", 2: "вторая", 3: "третья", 4: "четвёртая", 5: "пятая", 6: "шестая",
           7: "седьмая", 8: "восьмая", 9: "девятая", 10: "десятая", 11: "одиннадцатая",
           12: "двенадцатая", 13: "тринадцатая", 14: "четырнадцатая", 15: "пятнадцатая",
           16: "шестнадцатая", 17: "семнадцатая", 18: "восемнадцатая", 19: "девятнадцатая"}
_ORD_TENS = {20: "двадцатый", 30: "тридцатый", 40: "сороковой", 50: "пятидесятый",
             60: "шестидесятый", 70: "семидесятый", 80: "восьмидесятый", 90: "девяностый"}
_ORD_HUN = {100: "сотый", 200: "двухсотый", 300: "трёхсотый", 400: "четырёхсотый",
            500: "пятисотый", 600: "шестисотый", 700: "семисотый", 800: "восьмисотый",
            900: "девятисотый"}
_LETTER = {"A": "эй", "B": "би", "C": "си", "D": "ди", "E": "и", "F": "эф", "G": "джи",
           "H": "эйч", "I": "ай", "J": "джей", "K": "кей", "L": "эл", "M": "эм", "N": "эн",
           "O": "оу", "P": "пи", "Q": "кью", "R": "ар", "S": "эс", "T": "ти", "U": "ю",
           "V": "ви", "W": "дабл ю", "X": "икс", "Y": "вай", "Z": "зет"}
_CYR = {"А": "а", "Б": "бэ", "В": "вэ", "Г": "гэ", "Д": "дэ", "Е": "э", "Ж": "жэ",
        "З": "зэ", "И": "и", "Й": "и краткое", "К": "кэ", "Л": "эл", "М": "эм",
        "Н": "эн", "О": "о", "П": "пэ", "Р": "эр", "С": "эс", "Т": "тэ", "У": "у",
        "Ф": "эф", "Х": "ха", "Ц": "цэ", "Ч": "чэ", "Ш": "ша", "Щ": "ща",
        "Ъ": "твёрдый знак", "Ы": "ы", "Ь": "мягкий знак", "Э": "э", "Ю": "ю", "Я": "я"}


def plural(n, one, few, many):
    n = abs(n) % 100
    if 11 <= n <= 14:
        return many
    n %= 10
    if n == 1:
        return one
    if 2 <= n <= 4:
        return few
    return many


def int_words(n, feminine=False):
    """Число прописью. feminine=True -> "одна", "две" (для "целая"/"тысяча")."""
    if n < 0:
        return "минус " + int_words(-n, feminine)
    if n in _ONES:
        w = _ONES[n]
        return _FEM.get(w, w) if feminine else w
    if n in _TEENS:
        return _TEENS[n]
    if n < 100:
        last = _ONES[n % 10]
        if feminine and last in _FEM:
            last = _FEM[last]
        return _ONES[n - n % 10] + " " + last
    if n < 1000:
        h, rest = divmod(n, 100)
        out = _HUN[h * 100] if h * 100 in _HUN else _ONES[h] + " " + _HUN[h * 100]
        return out + (" " + int_words(rest, feminine) if rest else "")
    if n < 1000000:
        th, rest = divmod(n, 1000)
        out = int_words(th, feminine=True) + " " + plural(th, "тысяча", "тысячи", "тысяч")
        return out + (" " + int_words(rest, feminine) if rest else "")
    return str(n)


def ord_words(n, feminine=False):
    """Порядковое: 22 -> "двадцать второй", 122 -> "сто двадцать второй"."""
    if n < 20:
        return (_ORD_F if feminine else _ORD_M)[n]
    if n < 100:
        t = (n // 10) * 10
        rest = n % 10
        head = _ORD_TENS[t]
        return head + (" " + (_ORD_F if feminine else _ORD_M)[rest] if rest else "")
    h = (n // 100) * 100
    rest = n % 100
    head = _ORD_HUN[h]
    return head + (" " + ord_words(rest, feminine) if rest else "")


_BIBLE = sorted(set(
    ("Исход Левит Числа Второзаконие Светитель Иисус Навина Судьи Руфь Самуил Царств "
     "Паралипоменон Ездра Неемия Есфирь Иов Псалом Притчи Екклесиес Соломона Исаия "
     "Иеремия Иезекииль Даниил Осий Аввакум Софония Агай Захария Малахия Матфей Марк Лука "
     "Иоанн Деяния Римлян Корринфянам Галатам Ефесянам Филиппинцам Колоссаям "
     "Фессалоникийцам Тимофею Титу Филимону Евреям Иакова Петра Иуда Откровение "
     "Апокалипсис").split()), key=len, reverse=True)

_BIBLE_RE = re.compile(r"\b(" + "|".join(_BIBLE) + r")\s+(\d{1,3})[.:](\d{1,3})\b", re.IGNORECASE)
_TIME_RE = re.compile(r"(?<![\w.])(\d{1,2}):(\d{2})(?![\w.])")
_PCT_RE = re.compile(r"(?<![\w.])(\d+)\s?%")
_MONEY_RE = re.compile(r"(?<![\w.])(\d+(?:\s\d{3})*)\s?(руб(?:\.|л(?:ей|я|ь))?|₽|р\.)")
_UNIT_DEC_RE = re.compile(r"(?<![\w.])(\d+)[.,](\d{1,3})\s?(см|мм|км|кг|г|л|мл|тыс|шт)")
_DEC_RE = re.compile(r"(?<![\w.])(\d+)[.,](\d+)(?![\w.])")
_ORD_RE = re.compile(r"(\d{1,3})-(\w{1,3})\b")
_NUM_SIGN_RE = re.compile(r"№\s?(\d+)")
_INT_RE = re.compile(r"(?<![\w.,])(\d{1,7})(?:\s?(\d{3}))?(?![\w.,])")
_ROMAN_RE = re.compile(r"(?<![\w])([IVXLCDM]{1,7})(?![\w])")
_ALNUM_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z]{1,4})(\d{1,3})(?![A-Za-z0-9])")
_LATIN_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z]{2,4})(?![A-Za-z0-9])")
_DIGIT = {"0": "ноль", "1": "один", "2": "два", "3": "три", "4": "четыре",
          "5": "пять", "6": "шесть", "7": "семь", "8": "восемь", "9": "девять"}
_CAPS_RE = re.compile(r"\b[А-ЯЁ]{2,}\b")

_CLEAN = {"\u00ad": "", "\u00a0": " ", "\u2007": " ", "\u202f": " ", "\u2009": " ",
          "\u200b": "", "\u2060": "", "\u2026": "...",
          "\u2010": "-", "\u2011": "-", "\u2043": "-", "\u2212": "-"}


def _normalize_chunk(text, spell_latin=False):
    for bad, good in _CLEAN.items():
        text = text.replace(bad, good)
    text = re.sub(r"[ \t]{2,}", " ", text)

    # КАПС: длинные -> обычный регистр ("ИСХОД" -> "Исход"), короткие -> по буквам ("ОСР" -> "О С Р")
    def caps(m):
        w = m.group(0)
        if len(w) <= 3:
            return " ".join(_CYR.get(c, c) for c in w)
        return w.capitalize()
    text = _CAPS_RE.sub(caps, text)

    def bible(m):
        return "%s, %s, %s" % (m.group(1), int_words(int(m.group(2))), int_words(int(m.group(3))))
    text = _BIBLE_RE.sub(bible, text)

    def time(m):
        h, mi = int(m.group(1)), int(m.group(2))
        return ("%s %s %s %s" % (int_words(h), plural(h, "час", "часа", "часов"),
                                  int_words(mi), plural(mi, "минута", "минуты", "минут")))
    text = _TIME_RE.sub(time, text)

    text = _PCT_RE.sub(lambda m: int_words(int(m.group(1))) + " процентов", text)

    def money(m):
        n = int(re.sub(r"\s", "", m.group(1)))
        return int_words(n) + " " + plural(n, "рубль", "рубля", "рублей")
    text = _MONEY_RE.sub(money, text)

    def unitdec(m):
        whole, frac, u = int(m.group(1)), m.group(2), m.group(3)
        if len(frac) == 2:
            return ("%s %s %s сотых %s" % (int_words(whole, feminine=True),
                                           plural(whole, "целая", "целых", "целых"),
                                           int_words(int(frac)), u))
        return "%s целых %s тысячных %s" % (int_words(whole), int_words(int(frac)), u)
    text = _UNIT_DEC_RE.sub(unitdec, text)

    text = _NUM_SIGN_RE.sub(lambda m: "номер " + int_words(int(m.group(1))), text)

    def ordn(m):
        n, ending = int(m.group(1)), m.group(2).lower()
        if ending in ("ый", "ой", "ий", "й", "ем", "ом", "го"):
            return ord_words(n)
        if ending in ("ая", "яя", "ья"):
            return ord_words(n, feminine=True)
        return m.group(0)
    text = _ORD_RE.sub(ordn, text)

    def dec(m):
        whole, frac = int(m.group(1)), m.group(2)
        return ("%s %s %s сотых" % (int_words(whole, feminine=True),
                                    plural(whole, "целая", "целых", "целых"),
                                    int_words(int(frac))))
    text = _DEC_RE.sub(dec, text)

    def integer(m):
        if m.group(2):
            return int_words(int(m.group(1) + m.group(2)))
        return int_words(int(m.group(1)))
    text = _INT_RE.sub(integer, text)

    def roman(m):
        vals = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
        total, prev = 0, 0
        for ch in reversed(m.group(1)):
            v = vals.get(ch, 0)
            total += -v if v < prev else v
            prev = max(prev, v)
        return int_words(total)
    text = _ROMAN_RE.sub(roman, text)

    def alnum(m):
        letters, digits = m.group(1), m.group(2)
        out = [" ".join(_LETTER.get(c, c.lower()) for c in letters)]
        out.append(" ".join(_DIGIT[d] for d in digits))
        return " ".join(out)
    text = _ALNUM_RE.sub(alnum, text)

    if spell_latin:
        def latin(m):
            return " ".join(_LETTER.get(c, c.lower()) for c in m.group(1))
        text = _LATIN_RE.sub(latin, text)

    text = re.sub(r"(?<=[а-яё])(?=-)(?=[а-яё])", " ", text)
    return text


def normalize(text, spell_latin=False):
    """Чистка символов + нормализация чисел. SSML-теги не трогаются.

    spell_latin=False (по умолчанию) — чистую латиницу оставить как есть: её обычно
    транслитерируют отдельным шагом. Смешанные токены вида "MP3" читаются всегда.
    """
    parts = re.split(r"(<[^>]+>)", text)
    return "".join(
        p if p.startswith("<") else _normalize_chunk(_rn_normalize(_strip_latin_accents(p)), spell_latin)
        for p in parts)


# ---------- SSML (Silero v5) ----------

# тон -> пауза в конце абзаца (rate/pitch не задаём).
TONE_PAUSE = {
    "c": 0.7,
    "t": 0.8,
    "a": 0.45,
    "s": 0.9,
    "u": 0.5,
}


def speak(text, tone="c", pause=None):
    """Один абзац -> готовый SSML для Silero v5 (корневой <speak> обязателен)."""
    p = TONE_PAUSE.get(tone, TONE_PAUSE["c"])
    if pause is not None:
        p = pause
    body = normalize(text)
    return '<speak>%s<break time="%ss"/></speak>' % (body, p)


def speak_chapter(paragraphs, tones):
    """Глава целиком: один <speak>, абзацы разделены <p> (пауза x-strong)."""
    if len(paragraphs) != len(tones):
        raise ValueError("paragraphs и tones разной длины")
    parts = [normalize(text) for text in paragraphs]
    return "<speak>%s</speak>" % "<p>".join(parts)
