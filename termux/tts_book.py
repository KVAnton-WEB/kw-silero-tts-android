#!/usr/bin/env python3
"""Озвучка текстовых глав книги локальной моделью Silero TTS v5.6 (CPU).

Примеры:
    ./venv/bin/python tts_book.py '/path/001_Глава ПЕРВАЯ.txt' -o ~/audiobook
    ./venv/bin/python tts_book.py '/path/книга' -o ~/audiobook --llm-model qwen3:4b --cast dramatic
    ./venv/bin/python tts_book.py '/path/001.txt' --llm-model qwen3:4b --prompt names --ledger characters.json
    ./venv/bin/python tts_book.py '/path/001.txt' --llm-model qwen3:4b --dry-run   # только разметка

Что исправлено по сравнению с прежней версией:
  * SSML <prosody rate/pitch> не используем: интонацию Silero определяет сам по пунктуации.
    Тон остаётся в разметке и влияет только на паузу после абзаца.
    Базовый темп реализован ресемплингом после синтеза (--narrator-rate/--eugene-rate).
  * Silero молча выбрасывает цифры, поэтому пропадали «22.18» и другие числа.
    Перед синтезом текст нормализуется (tts_prep): числа -> слова, чистка U+00A0,
    КАПС, разных дефисов. Латиница транслитерируется, как раньше.
  * Рассказчик больше не обязан звучать тем же голосом, что мужские реплики:
    --cast dramatic -> aидар (рассказчик), eugene (мужчины), xenia (женщины).
  * Ремарка с именем авторитетна: «хмыкнула Мёрфи» -> Мёрфи, даже если LLM ошибся.
    Пол персонажа хранится в базе (--ledger), неизвестное имя определяется один раз.
  * Пропущенный абзац не переключает голос: при неопределённости (--prompt names)
    остаётся последний говорящий, а не «другой персонаж».
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:
    from tts_prep import normalize as normalize_text
    HAVE_PREP = True
except ImportError:
    HAVE_PREP = False

    def normalize_text(text, spell_latin=False):
        return text


MODEL_PATH = os.path.join(HERE, "v5_6_ru.pt")
SPEAKERS = ["aidar", "baya", "kseniya", "xenia", "eugene"]
SR = 48000
MAX_CHARS = 600
STREAM_MIN_CHARS = 120
STREAM_MAX_CHARS = 450
PAUSE = 0.30           # пауза между фрагментами внутри абзаца, сек
FORMATS = {"opus": "opus", "mp3": "mp3"}

# Тон не определяется моделью: везде нейтральный c; rate/pitch не задаём.
TONE_MAP = {"c": 0.70}

CASTS = {
    "default": {"narrator": "eugene", "male": "eugene", "female": "xenia"},
    "dramatic": {"narrator": "aidar", "male": "eugene", "female": "xenia"},
}

OLLAMA_URL = "http://127.0.0.1:11434"
LLM_BACKEND = "ollama"   # ollama | llama (llama-server, OpenAI API)
LLM_URL = OLLAMA_URL

LLM_SCHEMA = {
    "type": "object",
    "properties": {
        "a": {
            "type": "array",
            "items": {"type": "string"},
        }
    },
    "required": ["a"],
    "additionalProperties": False,
}

LLM_SYSTEM_PROMPT = (
    "Ты размечаешь русскоязычную художественную главу для озвучки двумя голосами: мужским (m) и женским (f).\n"
    "Для каждого пронумерованного абзаца определи v — голос:\n"
    "ГЛАВНОЕ ПРАВИЛО: если абзац НЕ начинается с тире «—», это всегда авторская речь/рассказчик, код n, "
    "даже если абзац начинается с «Я», «Она», «Мёрфи» или содержит реплику в кавычках. "
    "Коды m и f ставь ТОЛЬКО для абзацев, начинающихся с тире «—» (прямая речь).\n"
    "Для абзаца с тире «—» определи пол говорящего:\n"
    "* f — реплика женщины: в абзаце есть ремарка с женской формой глагола (сказала, ответила, спросила, "
    "поинтересовалась, заметила, призналась, хмыкнула, поправила, подтвердила, произнесла, продолжала, воскликнула, "
    "прошептала, крикнула, добавила, отозвалась, обратилась, заявила, объяснила, улыбнулась, проговорила, "
    "протянула, кивнула, буркнула, фыркнула, повторила, усмехнулась, ухмыльнулась, вздохнула) и/или «она», "
    "женское имя (Мёрфи, Элейн);\n"
    "* m — реплика мужчины: в абзаце есть ремарка с мужской формой глагола (сказал, ответил, спросил, признался, "
    "заметил, хмыкнул, поправил, подтвердил, поинтересовался, произнёс, продолжал, воскликнул, прошептал, "
    "крикнул, добавил, отозвался, обратился, заявил, объяснил, улыбнулся, проговорил, протянул, кивнул, буркнул, "
    "фыркнул, повторил, усмехнулся, ухмыльнулся, вздохнул, согласился) и/или «я», «он», мужское имя (Гарри).\n"
    "Если ремарка прямо указывает пол — доверяй ей в первую очередь. ИМЯ ВАЖНЕЕ ФОРМЫ ГЛАГОЛА: "
    "«— А что это? — спросил Мёрфи.» — это реплика женщины (опечатка в форме глагола). "
    "Если ремарки нет, смотри на соседние реплики: кто кому отвечает; обычно реплики чередуются, "
    "но авторские абзацы между ними голос не переключают. "
    "Если в абзаце несколько реплик разных персонажей, выбери говорящего основной части.\n"
    "Тон не определяй — только говорящего.\n"
    "Примеры: «Он вошёл в комнату.» -> n (без тире — всегда n); «— Я ничего не знаю, — сказала она.» -> f; "
    "«— Ты врёшь, — ответил я.» -> m.\n"
    "Ответь строго JSON: {\"a\": [\"1:<v>\", \"2:<v>\", ...]} — ровно по одной строке на каждый абзац, "
    "номера от 1 до {n} по порядку, без пропусков и пояснений."
)

LLM_SYSTEM_PROMPT_NAMES = (
    "Ты размечаешь русскоязычную художественную главу для двухголосой озвучки.\n"
    "Для каждого пронумерованного абзаца определи: это реплика? Если да — КТО говорит.\n"
    "Пол персонажа НЕ определяй: скрипт выбирает голос по полу из своей базы персонажей.\n"
    "Тон НЕ определяй: он всегда нейтральный.\n\n"
    "ФОРМАТ ОТВЕТА: ровно {n} строк, номера 1…{n} по порядку, без пропусков и дублей.\n"
    "{\"a\":[\"1|Мёрфи\",\"2|Гарри\", ...]}\n"
    "- говорящий: N (авторский текст), имя персонажа, либо ? (не уверен).\n\n"
    "ПРАВИЛА\n"
    "R1. Абзац НЕ начинается с «—» -> N. Всегда. Даже если внутри есть «я», «она», имя,\n"
    "    цитата в кавычках или текст записки («прочитал записку: Я так устала бояться…»).\n"
    "R2. Абзац начинается с «—» -> назови персонажа по первому совпадению:\n"
    "    R2a. Ремарка с именем или прозвищем -> это имя («хмыкнула Мёрфи» -> Мёрфи).\n"
    "    R2b. Имя внутри самой реплики (обращение: «Мёрф», «Гарри») -> это АДРЕСАТ, а не говорящий.\n"
    "    R2c. Ремарки нет -> посмотри соседние РЕПЛИКИ (авторские абзацы между ними голос\n"
    "         не переключают): обычно реплики чередуются. Если это тот же человек, что говорил\n"
    "         последним, — назови его же.\n"
    "    R2d. Не уверен -> ? (скрипт оставит последнего говорившего; лучше ?, чем случайное имя).\n"
    "R3. Один абзац с репликами разных людей -> тот, кто говорит основную часть; при равенстве —\n"
    "    тот, у кого есть ремарка; при равенстве — тот, кто говорит последним.\n"
    "R4. Реплики одного человека в одном абзаце -> он.\n\n"
    "СПИСОК ДЕЙСТВУЮЩИХ ЛИЦ (канонические имена; выдавай только эти имена):\n{cast}\n\n"
    "СОСТОЯНИЕ ДИАЛОГА (подсказка, не обязанство):\n{state}\n"
)

FEMALE_VERBS = (
    r"(?:сказала|ответила|спросила|призналась|заметила|хмыкнула|поправила|подтвердила|"
    r"поинтересовалась|произнесла|продолжала|воскликнула|прошептала|крикнула|добавила|"
    r"отозвалась|обратилась|заявила|объяснила|улыбнулась|проговорила|процедила|пропела|"
    r"вздохнула|протянула|кивнула|буркнула|фыркнула|повторила|заключила|перебила|"
    r"переспросила|рявкнула|усмехнулась|ухмыльнулась|поморщилась|сдвинула|"
    r"поняла|согласилась|удивилась|засмеялась|нахмурилась|вздрогнула|"
    r"пожала плечами|покачала головой)"
)
MALE_VERBS = (
    r"(?:сказал|ответил|спросил|признался|заметил|хмыкнул|поправил|подтвердил|"
    r"поинтересовался|произнес|продолжал|воскликнул|прошептал|крикнул|добавил|"
    r"отозвался|обратился|заявил|объяснил|улыбнулся|проговорил|процедил|пропел|"
    r"вздохнул|протянул|кивнул|буркнул|фыркнул|повторил|заключил|перебил|переспросил|"
    r"рявкнул|усмехнулся|ухмыльнулся|пожал плечами|понял|согласился|удивился|"
    r"засмеялся|нахмурился|вздрогнул|покачал головой)"
)
FEMALE_CUE = re.compile(r"\b(?:" + FEMALE_VERBS + r")\b")
MALE_CUE = re.compile(r"\b(?:" + MALE_VERBS + r")\b")
NAME_RE = re.compile(r"\b[А-ЯЁ][а-яё]{2,}(?:[-’'][А-ЯЁа-яё]+)?\b")
PRONOUN_HINT = re.compile(r"\b(она|её|ее|ему|им\b)\b")
NOT_NAMES = {
    "Она", "Он", "Я", "Ты", "Мы", "Вы", "Это", "Этот", "Эта", "Нет", "Да", "Но", "И", "А",
    "Как", "Когда", "Где", "Кто", "Что", "Зачем", "Потом", "Потому", "Если", "Только",
    "Даже", "Впрочем", "Тогда", "Теперь", "Сейчас", "Все", "Всё", "На", "Из", "По",
    "За", "От", "До", "Для", "О", "У", "Не", "Их", "Им", "Мой", "Моя", "Моё", "Твой",
    "Твоя", "Твоё", "Наш", "Наша", "Наше", "Ваш", "Ваша", "Ваше", "Боже", "Господи",
    "Слава", "Боже", "Сердце", "Чёрт", "Черт", "Проклятье", "Дерьмо", "Слушай",
    "Послушай", "Смотри", "Подожди", "Иди", "Идём", "Идем", "Давай", "Знаешь", "Видишь",
}


# ---------------------------------------------------------------- текст


def paragraphs_of(text):
    return [p.strip() for p in re.split(r"\n\s*\n|\n", text) if p.strip()]


def split_sentences(paragraph):
    parts = re.split(r"(?<=[.!?…])\s+", paragraph.strip())
    return [p.strip() for p in parts if p.strip()]


def split_long(sentence, limit=MAX_CHARS):
    if len(sentence) <= limit:
        return [sentence]
    out, start = [], 0
    while start < len(sentence):
        end = min(start + limit, len(sentence))
        if end < len(sentence):
            cut = max(sentence.rfind(" ", start, end), sentence.rfind(",", start, end) + 1)
            if cut > start:
                end = cut
        out.append(sentence[start:end].strip())
        start = end
    return [p for p in out if p]


def split_paragraph_chunks(para, limit=MAX_CHARS):
    sentences = []
    for s in split_sentences(para):
        sentences.extend(split_long(s, limit))
    chunks, cur = [], ""
    for s in sentences:
        if cur and len(cur) + 1 + len(s) > limit:
            chunks.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}".strip()
    if cur:
        chunks.append(cur)
    return chunks


def split_stream_chunks(paragraphs, min_chars=STREAM_MIN_CHARS,
                        max_chars=STREAM_MAX_CHARS,
                        mid_pause=0.25, para_pause=0.35):
    """Готовые абзацы -> чанки для потоковой озвучки.

    Каждый чанк — список частей {"text", "pause"}; пауза пишется после части.
    Чанк не длиннее max_chars, по возможности не короче min_chars; короткими
    остаются только последний чанк и случай, когда следующая часть не влезает.
    """
    if min_chars <= 0 or max_chars < min_chars:
        raise ValueError("нужно 0 < min_chars <= max_chars")
    paras = [p for p in paragraphs if p and p.strip()]
    parts = []
    for pi, para in enumerate(paras):
        sub = split_paragraph_chunks(para, max_chars)
        for ci, text in enumerate(sub):
            if ci < len(sub) - 1:
                pause = mid_pause
            elif pi < len(paras) - 1:
                pause = para_pause
            else:
                pause = 0.0
            parts.append({"text": text, "pause": pause})
    chunks, cur, cur_len = [], [], 0
    for part in parts:
        text = part["text"].strip()
        if not text:
            continue
        add = len(text) + (1 if cur else 0)
        if cur and cur_len + add > max_chars:
            chunks.append(cur)
            cur, cur_len = [], 0
            add = len(text)
        cur.append({"text": text, "pause": part["pause"]})
        cur_len += add
        if cur_len >= min_chars:
            chunks.append(cur)
            cur, cur_len = [], 0
    if cur:
        chunks.append(cur)
    return chunks


LATIN_RULES = [
    ("shch", "щ"), ("sch", "щ"), ("llu", "ллю"), ("sh", "ш"), ("ch", "ч"),
    ("zh", "ж"), ("kh", "х"), ("ts", "ц"), ("ya", "я"), ("yu", "ю"),
    ("yo", "ё"), ("ye", "е"), ("qu", "кв"), ("ph", "ф"), ("th", "т"),
    ("ck", "к"), ("oo", "у"), ("ee", "и"), ("ue", "уэ"), ("ou", "ау"),
]
LATIN_LETTERS = {
    "a": "а", "b": "б", "c": "к", "d": "д", "e": "е", "f": "ф", "g": "г",
    "h": "х", "i": "и", "j": "дж", "k": "к", "l": "л", "m": "м", "n": "н",
    "o": "о", "p": "п", "q": "к", "r": "р", "s": "с", "t": "т", "u": "у",
    "v": "в", "w": "в", "x": "кс", "y": "и", "z": "з",
}


def transliterate_latin(text):
    """Латиница (имена, заклинания) в кириллицу: Silero лучше читает кириллицу."""

    def word(w):
        low = w.lower()
        out, i = "", 0
        while i < len(low):
            for src, dst in LATIN_RULES:
                if low.startswith(src, i):
                    out += dst
                    i += len(src)
                    break
            else:
                out += LATIN_LETTERS.get(low[i], low[i])
                i += 1
        if w.isupper() and len(w) > 1:
            return out.upper()
        return out[:1].upper() + out[1:] if w[:1].isupper() else out

    return re.sub(r"[A-Za-z]+(?:[-'][A-Za-z]+)*",
                  lambda m: "-".join(word(p) for p in m.group(0).split("-")), text)


def prepare_text(text):
    """Числа -> слова, чистка невидимых символов, потом транслитерация латиницы."""
    if HAVE_PREP:
        text = normalize_text(text, spell_latin=False)
    return transliterate_latin(text)


def make_ssml(text):
    """Экранирует текст, ставит паузы после многоточий и тире, оборачивает в <speak>.

    Без <prosody>: тон/темп/интонацию Silero определяет сам.
    """
    s = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    s = re.sub(r"(…|\.\.\.)(?=\s+\S)", r'\1<break time="300ms"/> ', s)
    s = re.sub(r"\s+—\s+(?=\S)", ' — <break time="150ms"/> ', s)
    return f"<speak>{s}</speak>"


def resample_audio(x, factor):
    """factor > 1 -> растянуть (медленнее). Линейная интерполяция: темп падает вместе с тоном."""
    if not factor or abs(factor - 1.0) < 1e-3 or len(x) < 4:
        return x
    n = int(round(len(x) * factor))
    if n < 4:
        return x
    idx = np.linspace(0.0, len(x) - 1.0, n)
    return np.interp(idx, np.arange(len(x)), x).astype(np.float32)


# ---------------------------------------------------------------- ремарки и база персонажей


def tag_signal(para):
    """Говорящий по ремарке после тире: (пол|None, имя|None).

    Реплика делится тире на части; берём первую часть, где есть речь о говорящем
    (глагол речи или «она»/«он»). Имя ищем только внутри этой части, чтобы
    обращение внутри реплики («… Гарри, — хмыкнула Мёрфи») не считалось говорящим.
    """
    for seg in re.split(r"[—–-]", para)[1:]:
        seg = seg.strip()
        if not seg:
            continue
        fv, mv = FEMALE_CUE.search(seg), MALE_CUE.search(seg)
        if fv is None and mv is None:
            if re.search(r"\bона\b", seg) and not re.search(r"\bон\b", seg):
                return "f", None
            if re.search(r"\bон\b", seg) and not re.search(r"\bона\b", seg):
                return "m", None
            continue
        if fv is not None and (mv is None or fv.start() <= mv.start()):
            gender = "f"
        else:
            gender = "m"
        name = None
        nm = NAME_RE.search(seg)
        if nm and nm.group(0) not in NOT_NAMES:
            name = nm.group(0)
        return gender, name
    return None, None


class Ledger:
    """База персонажей: имя -> пол (+ алиасы). Живёт между главами."""

    def __init__(self, path):
        self.path = path
        self.data = {}
        self.dirty = False
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    self.data = json.load(f)
            except Exception as e:  # noqa: BLE001
                print(f"не удалось прочитать базу персонажей {path}: {e}", file=sys.stderr)

    def canonical(self, name):
        if name in self.data:
            return name
        for canon, rec in self.data.items():
            if name in (rec.get("aliases") or []):
                return canon
        return name

    def gender(self, name, hint=None):
        canon = self.canonical(name)
        rec = self.data.get(canon)
        if rec and rec.get("gender") in ("f", "m"):
            return rec["gender"], canon
        if hint in ("f", "m"):
            return hint, canon
        return None, canon

    def remember(self, name, gender):
        canon = self.canonical(name)
        rec = self.data.setdefault(canon, {"gender": gender, "aliases": []})
        if rec.get("gender") != gender:
            rec["gender"] = gender
        self.dirty = True
        return canon

    def save(self):
        if self.path and self.dirty:
            os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=1, sort_keys=True)
            os.replace(tmp, self.path)
            self.dirty = False

    def names(self):
        return sorted(self.data)


# ---------------------------------------------------------------- LLM


def llama_chat(payload, timeout=3600):
    """Ollama-style /api/chat -> OpenAI /v1/chat/completions llama-server."""
    opts = payload.get("options") or {}
    body = {
        "model": payload.get("model") or "local",
        "messages": payload.get("messages") or [],
        "stream": False,
        "temperature": opts.get("temperature", 0),
        "top_p": opts.get("top_p", 0.9),
        "seed": opts.get("seed", 42),
        "max_tokens": opts.get("num_predict", 512),
    }
    if "format" in payload:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "annotation", "strict": True, "schema": payload["format"]},
        }
    if payload.get("think") is False:
        body["chat_template_kwargs"] = {"enable_thinking": False}
    req = urllib.request.Request(
        LLM_URL.rstrip("/") + "/v1/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    msg = (data.get("choices") or [{}])[0].get("message") or {}
    content = msg.get("content") or ""
    usage = data.get("usage") or {}
    timings = data.get("timings") or {}
    prompt_tok = usage.get("prompt_tokens") or timings.get("prompt_n") or 0
    eval_tok = usage.get("completion_tokens") or timings.get("predicted_n") or 0
    prompt_s = (timings.get("prompt_ms") or 0) / 1000.0
    eval_s = (timings.get("predicted_ms") or 0) / 1000.0
    if not prompt_s and timings.get("prompt_per_second"):
        prompt_s = prompt_tok / timings["prompt_per_second"]
    if not eval_s and timings.get("predicted_per_second"):
        eval_s = eval_tok / timings["predicted_per_second"]
    return {
        "message": {"role": "assistant", "content": content},
        "total_duration": int((prompt_s + eval_s) * 1e9),
        "load_duration": 0,
        "prompt_eval_count": prompt_tok,
        "prompt_eval_duration": int(prompt_s * 1e9),
        "eval_count": eval_tok,
        "eval_duration": int(eval_s * 1e9),
    }


def ollama_request(path, payload, timeout=3600):
    if LLM_BACKEND == "llama":
        if path == "/api/show":
            return {"capabilities": ["thinking"]}
        if path == "/api/chat":
            return llama_chat(payload, timeout=timeout)
        raise ValueError(f"unsupported llama path {path}")
    req = urllib.request.Request(
        OLLAMA_URL + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def ollama_supports_thinking(model):
    try:
        info = ollama_request("/api/show", {"model": model}, timeout=30)
        return "thinking" in (info.get("capabilities") or [])
    except Exception:
        return False


def parse_llm_annotation(content, n):
    """Формат {"a": ["1:n", ...]} -> ({(номер): (v, "c")}, пропущенные номера)."""
    data = json.loads(content)
    arr = data.get("a")
    if not isinstance(arr, list):
        raise ValueError("no array 'a'")
    mapping = {}
    for s in arr:
        m = re.match(r"^\s*(\d+)\s*:\s*([nmf])(?:[ctasu])?\s*$", str(s))
        if m:
            mapping[int(m.group(1))] = (m.group(2), "c")
    missing = [i for i in range(1, n + 1) if i not in mapping]
    return mapping, missing


def parse_llm_annotation_names(content, n):
    """Формат {"a": ["1|Мёрфи", ...]} -> ({(номер): (имя, "c")}, пропущенные)."""
    data = json.loads(content)
    arr = data.get("a")
    if not isinstance(arr, list):
        raise ValueError("no array 'a'")
    mapping = {}
    for s in arr:
        m = re.match(r"^\s*(\d+)\s*\|\s*([^|]{1,40}?)(?:\|\s*[ctasu])?\s*$", str(s))
        if m:
            mapping[int(m.group(1))] = (m.group(2).strip(), "c")
    missing = [i for i in range(1, n + 1) if i not in mapping]
    return mapping, missing


def ask_gender(name, model, num_thread=4):
    """Один запрос: имя женское или мужское. Ответ f/m."""
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "Определи пол персонажа по имени. Верни JSON: {\"g\":\"m\"} для мужского имени или {\"g\":\"f\"} для женского."},
            {"role": "user", "content": f"Имя персонажа: {name}"},
        ],
        "stream": False,
        "format": {"type": "object",
                   "properties": {"g": {"type": "string", "enum": ["m", "f"]}},
                   "required": ["g"], "additionalProperties": False},
        "options": {"num_thread": num_thread, "temperature": 0, "num_predict": 24},
        "keep_alive": "10m",
    }
    if ollama_supports_thinking(model):
        payload["think"] = False
    try:
        resp = ollama_request("/api/chat", payload)
        content = resp.get("message", {}).get("content", "").strip()
        try:
            g = json.loads(content).get("g", "").lower()
            if g in ("f", "m"):
                return g
        except Exception:
            pass
        m = re.search(r"[fm]", content.lower())
        return m.group(0) if m else None
    except Exception:
        return None


def make_batches(paragraphs, batch_chars, batch_paras):
    batches, i, n = [], 0, len(paragraphs)
    while i < n:
        j, chars = i, 0
        while j < n and j - i < batch_paras and (j == i or chars + len(paragraphs[j]) <= batch_chars):
            chars += len(paragraphs[j])
            j += 1
        batches.append((i, j))
        i = j
    return batches


def llm_annotate(text, model, mode="classic", ledger=None, num_thread=4, num_ctx=8192,
                 batch_chars=3200, batch_paras=18):
    """Разметка главы: classic -> коды n/m/f, names -> «кто говорит»; тон всегда c."""
    paragraphs = paragraphs_of(text)
    n = len(paragraphs)
    batches = make_batches(paragraphs, batch_chars, batch_paras)
    do_think = ollama_supports_thinking(model)

    speakers, tones = [], []
    last_speaker = None
    info = {
        "llm_wall_s": 0.0, "llm_total_s": 0.0, "llm_load_s": 0.0,
        "prompt_tokens": 0, "prompt_eval_s": 0.0,
        "eval_tokens": 0, "eval_s": 0.0,
        "batches": len(batches), "missing": 0, "failed_batches": 0,
        "mode": mode,
    }
    raws = []
    for (start, end) in batches:
        batch = paragraphs[start:end]
        k = len(batch)
        ctx = paragraphs[max(0, start - 3):start]
        user = ""
        if ctx:
            user += "Контекст (предыдущие абзацы, их размечать не нужно):\n"
            user += "\n".join(f"  {p}" for p in ctx) + "\n\n"
        user += f"Абзацы для разметки (нужно ровно {k} строк, номера 1..{k}):\n"
        user += "\n".join(f"[{j}] {p}" for j, p in enumerate(batch, 1))

        if mode == "names":
            cast = ", ".join(ledger.names()) if ledger else ""
            if not cast:
                cast = "(пока пусто — называй персонажей так, как они названы в тексте)"
            state = f"Последний говоривший: {last_speaker}" if last_speaker else "(пока никто не говорил)"
            system = (LLM_SYSTEM_PROMPT_NAMES.replace("{n}", str(k))
                      .replace("{cast}", cast).replace("{state}", state))
        else:
            system = LLM_SYSTEM_PROMPT.replace("{n}", str(k))
        schema = LLM_SCHEMA

        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            "format": schema,
            "options": {
                "num_thread": num_thread,
                "num_ctx": num_ctx,
                "temperature": 0,
                "top_k": 1,
                "seed": 42,
                "num_predict": max(64, k * 12 + 64),
            },
            "keep_alive": "10m",
        }
        if do_think:
            payload["think"] = False
        resp, content = {}, ""
        t0 = time.perf_counter()
        try:
            resp = ollama_request("/api/chat", payload)
            wall = time.perf_counter() - t0
            content = resp.get("message", {}).get("content", "")
            raws.append(content[:1000])
            if mode == "names":
                mapping, missing = parse_llm_annotation_names(content, k)
            else:
                mapping, missing = parse_llm_annotation(content, k)
        except Exception as e:  # noqa: BLE001
            wall = (time.perf_counter() - t0) if t0 else 0.0
            content = f"ERR {e}"
            raws.append(content)
            mapping, missing = {}, list(range(1, k + 1))
            info["failed_batches"] += 1
        info["missing"] += len(missing)
        ns = 1e9
        info["llm_wall_s"] += wall
        info["llm_total_s"] += resp.get("total_duration", 0) / ns
        info["llm_load_s"] += resp.get("load_duration", 0) / ns
        info["prompt_tokens"] += resp.get("prompt_eval_count", 0)
        info["prompt_eval_s"] += resp.get("prompt_eval_duration", 0) / ns
        info["eval_tokens"] += resp.get("eval_count", 0)
        info["eval_s"] += resp.get("eval_duration", 0) / ns

        for j, para in enumerate(batch, 1):
            if mode == "names":
                spk, _ = mapping.get(j, ("?", "c"))
                if spk in ("N", "n", "?"):
                    spk = "?"
                speakers.append(spk)
                tones.append("c")
                if spk not in ("N", "n", "?"):
                    last_speaker = spk
            else:
                vc, _ = mapping.get(j, ("n", "c"))
                speakers.append(vc)
                tones.append("c")
    info["annotated_ok"] = info["missing"] == 0 and info["failed_batches"] == 0
    for key in ("llm_wall_s", "llm_total_s", "llm_load_s", "prompt_eval_s", "eval_s"):
        info[key] = round(info[key], 2)
    return {
        "speakers": speakers, "t": tones, "paragraphs": n, "info": info,
        "raw": "\n---\n".join(raws)[:4000],
    }


# ---------------------------------------------------------------- сборка фрагментов


def resolve_speakers(paragraphs, annotation, ledger, cast, llm_model=None,
                     num_thread=4, mode="classic"):
    """Для каждого абзаца: голос + тон + имя персонажа.

    Приоритет определения говорящего:
      1. ремарка с именем (часть абзаца после тире, где есть глагол речи);
      2. ответ LLM (имя в режиме names, код f/m в режиме classic);
      3. чередование реплик.

    Имя сильнее формы глагола: «— А что это? — спросил Мёрфи.» -> женская реплика,
    потому что Мёрфи в базе персонажей женская. Пол неизвестного имени определяется
    один раз (запрос к LLM) и запоминается в базе.
    """
    speakers = annotation.get("speakers") or []
    n = len(paragraphs)
    tones = ["c"] * n
    voices, names, stats = [], [], {"tag": 0, "llm": 0, "fallback": 0, "unknown": 0}
    last_gender = None

    def voice_for(gender):
        return cast["female"] if gender == "f" else cast["male"]

    is_dlg = [bool(re.match(r"^[—–-]\s*", p)) for p in paragraphs]
    trusted = []
    for i, para in enumerate(paragraphs):
        tone = tones[i] if i < len(tones) else "c"
        if not is_dlg[i]:
            voices.append(cast["narrator"])
            names.append(None)
            trusted.append(True)
            continue

        tag_gender, tag_name = tag_signal(para)
        raw = speakers[i] if i < len(speakers) else "?"
        if raw in ("f", "m"):
            # код пола, а не имя (в режиме names тоже)
            llm_name, llm_gender = None, raw
        elif mode == "names" and raw not in ("?", "N", "n", ""):
            llm_name, llm_gender = raw, None
        else:
            llm_name, llm_gender = None, None

        # --- 1. ремарка с именем: имя авторитетно ---
        if tag_name:
            known, canon = ledger.gender(tag_name)
            if known is None:
                # имени нет в базе: спросить LLM один раз, иначе — подсказка ремарки
                asked = ask_gender(tag_name, llm_model, num_thread) if llm_model else None
                known = asked or llm_gender or tag_gender
                if known:
                    ledger.remember(tag_name, known)
                    known, canon = ledger.gender(tag_name, known)
            gender = known or tag_gender or "m"
            names.append(canon or tag_name)
            voices.append(voice_for(gender))
            last_gender = gender
            stats["tag"] += 1
            trusted.append(True)
            continue

        # --- 1.5. явная ремарка без имени (форма глагола/местоимение) важнее имени от LLM ---
        if tag_gender and not tag_name:
            name_out = None
            if llm_name:
                known_llm, canon_llm = ledger.gender(llm_name)
                if known_llm is None:
                    canon_llm = ledger.remember(llm_name, tag_gender)
                    known_llm, name_out = tag_gender, canon_llm or llm_name
                elif known_llm == tag_gender:
                    name_out = canon_llm or llm_name
            if name_out is None:
                same_gender = [nm for nm, rec in ledger.data.items()
                               if rec.get("gender") == tag_gender]
                if len(same_gender) == 1:
                    name_out = same_gender[0]
            names.append(name_out)
            voices.append(voice_for(tag_gender))
            last_gender = tag_gender
            stats["tag"] += 1
            trusted.append(True)
            continue

        # --- 2. ответ LLM ---
        if llm_name:
            known, canon = ledger.gender(llm_name)
            if known is None:
                asked = ask_gender(llm_name, llm_model, num_thread) if llm_model else None
                known = asked
                if known:
                    ledger.remember(llm_name, known)
                    known, canon = ledger.gender(llm_name, known)
            if known is None:
                stats["unknown"] += 1
                known = last_gender
            if known is None:
                known = "f"
            names.append(canon or llm_name)
            voices.append(voice_for(known))
            last_gender = known
            stats["llm"] += 1
            trusted.append(False)
            continue

        # --- 3. ремарка без имени, затем LLM, затем чередование ---
        gender = tag_gender or llm_gender
        if gender is None:
            if mode == "names":
                # LLM не уверен -> остаётся последний говорящий (без обмена голосов)
                gender = last_gender
                stats["fallback"] += 1
            else:
                gender = "f" if last_gender != "f" else "m"
                stats["fallback"] += 1
        else:
            stats["tag" if tag_gender else "llm"] += 1
        if gender is None:
            gender = "f"
        names.append(None)
        voices.append(voice_for(gender))
        last_gender = gender
        trusted.append(bool(tag_gender))

    # Пост-обработка: в серии подряд идущих реплик (без авторского абзаца между ними)
    # говорящие чередуются. Явные ремарки — опорные точки, остальные выравниваем по ним.
    if cast["female"] != cast["male"]:
        other = lambda g: "m" if g == "f" else "f"  # noqa: E731

        def gender_from_voice(v):
            return "f" if v == cast["female"] else "m"

        def unique_name(g):
            same = [nm for nm, rec in ledger.data.items() if rec.get("gender") == g]
            return same[0] if len(same) == 1 else None

        i = 0
        while i < n:
            if not is_dlg[i]:
                i += 1
                continue
            j = i
            while j < n and is_dlg[j]:
                j += 1
            run = list(range(i, j))
            gs = [gender_from_voice(voices[k]) for k in run]
            new = list(gs)
            m = len(run)
            for pos in range(m):
                if trusted[run[pos]]:
                    continue
                left = right = None
                for q in range(pos - 1, -1, -1):
                    if trusted[run[q]]:
                        left = (pos - q, new[q])
                        break
                for q in range(pos + 1, m):
                    if trusted[run[q]]:
                        right = (q - pos, new[q])
                        break
                if left and right:
                    lp = left[1] if left[0] % 2 == 0 else other(left[1])
                    rp = right[1] if right[0] % 2 == 0 else other(right[1])
                    if lp == rp:
                        new[pos] = lp
                    else:
                        a = left if left[0] <= right[0] else right
                        new[pos] = a[1] if a[0] % 2 == 0 else other(a[1])
                elif left:
                    new[pos] = left[1] if left[0] % 2 == 0 else other(left[1])
                elif right:
                    new[pos] = right[1] if right[0] % 2 == 0 else other(right[1])
                elif pos == 0:
                    new[pos] = gs[pos]
                else:
                    new[pos] = other(new[pos - 1])
            for pos, k in enumerate(run):
                if new[pos] != gs[pos]:
                    voices[k] = voice_for(new[pos])
                    names[k] = unique_name(new[pos])
            i = j

    return voices, tones, names, stats


def build_items(paragraphs, voices, tones, names, cast, base_rate, narrator_rate=100):
    """Фрагменты для синтеза: (текст, голос, пауза_после, tempo)."""
    items = []
    for pi, para in enumerate(paragraphs):
        voice = voices[pi] if pi < len(voices) else cast["narrator"]
        tone = tones[pi] if pi < len(tones) else "c"
        para_pause = TONE_MAP.get(tone, TONE_MAP["c"])
        if voice == cast["female"]:
            tempo = 100
        elif voice == cast["narrator"] and cast["narrator"] != cast["male"]:
            tempo = narrator_rate
        else:
            tempo = base_rate
        chunks = split_paragraph_chunks(prepare_text(para))
        for ci, chunk in enumerate(chunks):
            if ci < len(chunks) - 1:
                pause = PAUSE
            elif pi < len(paragraphs) - 1:
                pause = para_pause
            else:
                pause = 0.0
            items.append({
                "text": chunk, "voice": voice, "pause": pause,
                "tempo": tempo,
                "speaker": names[pi] if pi < len(names) else None,
                "para": pi + 1, "tone": tone,
            })
    return items


def plan_items(paragraphs, plan, cast):
    """Собирает фрагменты синтеза по готовому plan.json (para/voice/tone/tempo/speaker)."""
    by_para = {}
    for e in plan:
        by_para.setdefault(int(e["para"]), []).append(e)
    items = []
    n = len(paragraphs)
    for pi, para in enumerate(paragraphs, 1):
        entries = by_para.get(pi) or [{}]
        chunks = split_paragraph_chunks(prepare_text(para))
        for ci, chunk in enumerate(chunks):
            e = entries[min(ci, len(entries) - 1)]
            tone = e.get("tone", "c") or "c"
            if ci < len(chunks) - 1:
                pause = PAUSE
            elif pi < n:
                pause = TONE_MAP.get(tone, TONE_MAP["c"])
            else:
                pause = 0.0
            items.append({
                "text": chunk,
                "voice": e.get("voice") or cast["narrator"],
                "pause": pause,
                "tempo": int(e.get("tempo", 100) or 100),
                "speaker": e.get("speaker"),
                "para": pi,
                "tone": tone,
            })
    return items


def dialogue_items(text, cast, base_rate, narrator_rate=100):
    """Разметка без LLM: ремарка -> чередование."""
    paragraphs = paragraphs_of(text)
    voices, tones, names = [], [], []
    last_gender = None
    for para in paragraphs:
        is_dlg = bool(re.match(r"^[—–-]\s*", para))
        if not is_dlg:
            voices.append(cast["narrator"])
            tones.append("c")
            names.append(None)
            continue
        gender, tag_name = tag_signal(para)
        if gender is None:
            gender = "f" if last_gender != "f" else "m"
        last_gender = gender
        voices.append(cast["female"] if gender == "f" else cast["male"])
        tones.append("c")
        names.append(tag_name)
    return build_items(paragraphs, voices, tones, names, cast, base_rate, narrator_rate)


# ---------------------------------------------------------------- синтез


def write_silence(wav, seconds):
    if seconds > 0:
        wav.writeframes(np.zeros(int(SR * seconds), dtype="<i2").tobytes())


def synthesize_file(model, out_path, fmt, items):
    if not items:
        print(f"пропуск (пустой файл): {out_path}", file=sys.stderr)
        return None

    voices = {}
    for it in items:
        voices[it["voice"]] = voices.get(it["voice"], 0) + 1

    tmp_dir = tempfile.mkdtemp(prefix="silero_")
    wav_path = os.path.join(tmp_dir, "raw.wav")
    ext = ".tmp." + fmt
    tmp_out = out_path + ext
    try:
        t_synth0 = time.perf_counter()
        with wave.open(wav_path, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(SR)
            for it in items:
                if not re.sub(r"[*\-~_=.\s]", "", it["text"]):
                    write_silence(wav, 1.2)  # сценарный разделитель (***): только пауза
                    continue
                ssml = make_ssml(it["text"])
                audio = model.apply_tts(ssml_text=ssml, speaker=it["voice"], sample_rate=SR)
                arr = audio.clamp(-1, 1).squeeze().cpu().numpy().astype(np.float32)
                tempo = it.get("tempo") or 100
                if tempo != 100:
                    arr = resample_audio(arr, 100.0 / tempo)
                pcm = (arr * 32767).astype("<i2")
                wav.writeframes(pcm.tobytes())
                write_silence(wav, it["pause"])
        t_synth = time.perf_counter() - t_synth0
        with wave.open(wav_path, "rb") as w:
            audio_seconds = w.getnframes() / w.getframerate()

        t_enc0 = time.perf_counter()
        if fmt == "opus":
            codec = ["-c:a", "libopus", "-b:a", "48k", "-vbr", "on"]
        else:
            codec = ["-ar", "44100", "-c:a", "libmp3lame", "-b:a", "160k"]
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", wav_path, "-ac", "1"] + codec + [tmp_out]
        subprocess.run(cmd, check=True)
        os.replace(tmp_out, out_path)
        t_enc = time.perf_counter() - t_enc0
        return {
            "synth_s": round(t_synth, 2),
            "encode_s": round(t_enc, 2),
            "tts_total_s": round(t_synth + t_enc, 2),
            "audio_s": round(audio_seconds, 2),
            "segments": len(items),
            "voices": voices,
        }
    finally:
        if os.path.exists(tmp_out):
            os.remove(tmp_out)
        if os.path.exists(wav_path):
            os.remove(wav_path)
        os.rmdir(tmp_dir)


# ---------------------------------------------------------------- main


def load_model():
    import torch  # noqa: PLC0415
    model = torch.package.PackageImporter(MODEL_PATH).load_pickle("tts_models", "model")
    model.to(torch.device("cpu"))
    torch.set_num_threads(4)
    return model


def main():
    ap = argparse.ArgumentParser(description="Озвучка глав книги Silero TTS v5.6")
    ap.add_argument("input", help="txt-файл главы или папка с главами")
    ap.add_argument("-o", "--out-dir", default="audiobook", help="папка для результата")
    ap.add_argument("-f", "--format", choices=FORMATS, default="opus", help="формат (по умолчанию opus)")
    ap.add_argument("-s", "--speaker", choices=SPEAKERS, default="xenia", help="голос (одиночное чтение)")
    ap.add_argument("--dialogues", action="store_true",
                    help="размечать реплики и озвучивать диалоги разными голосами (без LLM)")
    ap.add_argument("--cast", choices=sorted(CASTS), default="dramatic",
                    help="подборка голосов: dramatic = рассказчик/мужчины/женщины разными голосами")
    ap.add_argument("--narrator", choices=SPEAKERS, default=None, help="голос автора (перекрывает --cast)")
    ap.add_argument("--female-voice", choices=SPEAKERS, default=None, help="женский голос")
    ap.add_argument("--male-voice", choices=SPEAKERS, default=None, help="мужской голос")
    ap.add_argument("--eugene-rate", "--base-rate", dest="base_rate", type=int, default=100,
                    metavar="50..150",
                    help="базовый темп мужского голоса в %% (реализуется ресемплингом)")
    ap.add_argument("--narrator-rate", type=int, default=100, metavar="50..150",
                    help="темп рассказчика в %% (по умолчанию 100 = обычный, без замедления)")
    ap.add_argument("--only", default="", help="подстрока имени файла (например, 001)")
    ap.add_argument("--force", action="store_true", help="перезаписывать существующие файлы")
    ap.add_argument("--llm-model", default="", help="модель LLM для разметки, например qwen3:4b")
    ap.add_argument("--llm-backend", choices=("ollama", "llama"), default="ollama",
                    help="ollama или llama (llama-server OpenAI-совместимый API)")
    ap.add_argument("--llm-url", default="",
                    help="URL llama-server при --llm-backend llama, например http://127.0.0.1:18080")
    ap.add_argument("--prompt", choices=("classic", "names"), default="names",
                    help="classic: коды n/m/f + тон; names: «кто говорит» + тон (устойчивее к обмену голосов)")
    ap.add_argument("--ledger", default="", help="база персонажей (JSON): {\"Мёрфи\": {\"gender\": \"f\"}}")
    ap.add_argument("--annotations-file", default="",
                    help="готовая разметка: {\"a\":[\"1:nc\",...]} или {\"v\":[...],\"t\":[...]}")
    ap.add_argument("--plan-file", default="",
                    help="готовый plan.json (para/voice/tone/tempo/speaker) — синтез строго по нему")
    ap.add_argument("--tag", default="", help="суффикс в имени выходного файла (например, m3.1xh)")
    ap.add_argument("--llm-threads", type=int, default=4, help="потоков CPU для LLM (по умолчанию 4)")
    ap.add_argument("--llm-ctx", type=int, default=8192, help="контекст LLM (по умолчанию 8192)")
    ap.add_argument("--refresh-llm", action="store_true", help="перезапустить разметку LLM даже при наличии кэша")
    ap.add_argument("--dry-run", action="store_true", help="только разметка и план, без синтеза")
    ap.add_argument("--annotations-dir", default=os.path.join(HERE, "annotations"))
    ap.add_argument("--benchmark-file", default=os.path.join(HERE, "benchmarks.jsonl"))
    args = ap.parse_args()

    global LLM_BACKEND, LLM_URL
    LLM_BACKEND = args.llm_backend
    if args.llm_url:
        LLM_URL = args.llm_url.rstrip("/")

    cast = dict(CASTS[args.cast])
    for key, flag in (("narrator", "narrator"), ("female", "female_voice"), ("male", "male_voice")):
        val = getattr(args, flag)
        if val:
            cast[key] = val

    inp = os.path.abspath(os.path.expanduser(args.input))
    out_dir = os.path.abspath(os.path.expanduser(args.out_dir))
    os.makedirs(out_dir, exist_ok=True)

    if os.path.isdir(inp):
        files = sorted(os.path.join(inp, n)
                       for n in os.listdir(inp)
                       if n.lower().endswith(".txt") and args.only in n)
    else:
        files = [inp]
    if not files:
        sys.exit("Нет подходящих txt-файлов")

    ledger = Ledger(os.path.abspath(os.path.expanduser(args.ledger)) if args.ledger else None)

    print(
        f"Модель: v5_6_ru, формат: {args.format}, "
        f"голоса: рассказчик={cast['narrator']}, мужской={cast['male']}, женский={cast['female']}, "
        f"темп рассказчика={args.narrator_rate}%, мужской={args.base_rate}%",
        flush=True,
    )
    if not HAVE_PREP:
        print("ВНИМАНИЕ: tts_prep.py не найден рядом со скриптом — числа останутся без нормализации "
              "и Silero их не прочитает", file=sys.stderr)

    model = None

    tag_source = args.tag or args.llm_model or (args.prompt if args.llm_model else "")
    if not tag_source and args.plan_file and files:
        pbase = os.path.basename(os.path.expanduser(args.plan_file))
        fbase = os.path.splitext(os.path.basename(files[0]))[0]
        if pbase.endswith(".plan.json"):
            stem = pbase[:-len(".plan.json")]
            if stem.startswith(fbase + "."):
                tag_source = stem[len(fbase) + 1:]
    model_tag = re.sub(r"[^A-Za-z0-9._-]+", "-", tag_source) if tag_source else ""

    for idx, src in enumerate(files, 1):
        base = os.path.splitext(os.path.basename(src))[0]
        out_base = f"{base}.{model_tag}" if model_tag else base
        out_path = os.path.join(out_dir, f"{out_base}.{FORMATS[args.format]}")
        if os.path.exists(out_path) and not args.force:
            print(f"[{idx}/{len(files)}] пропуск (уже есть): {os.path.basename(out_path)}", flush=True)
            continue
        with open(src, encoding="utf-8") as f:
            raw_text = f.read()
        paras = paragraphs_of(raw_text)
        n = len(paras)
        print(f"[{idx}/{len(files)}] {os.path.basename(src)} ({len(raw_text)} симв., {n} абз.)", flush=True)
        t0 = time.perf_counter()

        annotation, llm_info, annotation_mode = None, None, args.prompt
        items = None
        if args.plan_file:
            plan_path = os.path.abspath(os.path.expanduser(args.plan_file))
            with open(plan_path, encoding="utf-8") as f:
                plan_data = json.load(f)
            if not isinstance(plan_data, list):
                sys.exit(f"Ожидался JSON-список plan в {plan_path}")
            items = plan_items(paras, plan_data, cast)
            print(f"  план из файла: {os.path.basename(plan_path)} "
                  f"({len(plan_data)} записей -> {len(items)} фрагментов)", flush=True)
        elif args.annotations_file:
            annotation_mode = "classic"
            ann_path = os.path.abspath(os.path.expanduser(args.annotations_file))
            with open(ann_path, encoding="utf-8") as f:
                ext = json.load(f)
            if isinstance(ext, dict) and "a" in ext:
                mapping, missing = parse_llm_annotation(json.dumps(ext, ensure_ascii=False), n)
                vs, ts = [], []
                for i in range(1, n + 1):
                    vc, tc = mapping.get(i, ("n", "c"))
                    if not re.match(r"^[—–-]\s*", paras[i - 1]):
                        vc = "n"
                    vs.append(vc)
                    ts.append(tc)
                annotation = {"speakers": vs, "t": ts}
                print(f"  разметка из файла: {os.path.basename(ann_path)} "
                      f"(абзацев {n}, пропущено {len(missing)})", flush=True)
            elif isinstance(ext, dict) and "v" in ext and "t" in ext:
                annotation = {"speakers": list(ext["v"]), "t": list(ext["t"])}
                print(f"  разметка из файла: {os.path.basename(ann_path)}", flush=True)
            else:
                sys.exit(f"Неизвестный формат разметки в {ann_path}")
        elif args.llm_model:
            ann_dir = os.path.join(args.annotations_dir, model_tag)
            ann_path = os.path.join(ann_dir, base + ".json")
            saved = None
            if os.path.exists(ann_path) and not args.refresh_llm:
                with open(ann_path, encoding="utf-8") as f:
                    saved = json.load(f)
                cached_info = saved.get("info") or {}
                if not cached_info.get("annotated_ok", True):
                    print("  кэш разметки неполный, переразмечаю", flush=True)
                    saved = None
            if saved is not None:
                annotation = {"speakers": saved.get("speakers") or saved.get("v"),
                              "t": saved.get("t")}
                llm_info = saved.get("info") or {}
                llm_info["cached"] = True
                print("  разметка LLM: из кэша", flush=True)
            else:
                print(f"  разметка LLM ({args.llm_model}, промпт {args.prompt})...", flush=True)
                ann = llm_annotate(raw_text, args.llm_model, mode=args.prompt, ledger=ledger,
                                   num_thread=args.llm_threads, num_ctx=args.llm_ctx)
                annotation = {"speakers": ann["speakers"], "t": ann["t"]}
                llm_info = ann["info"]
                if llm_info["annotated_ok"]:
                    os.makedirs(ann_dir, exist_ok=True)
                    with open(ann_path, "w", encoding="utf-8") as f:
                        json.dump(ann, f, ensure_ascii=False, indent=1)
                else:
                    print("  разметка неполная, в кэш не сохраняю", flush=True)
                print(
                    f"  разметка LLM: {llm_info['llm_wall_s']:.1f}s "
                    f"(prompt {llm_info['prompt_tokens']} tok/{llm_info['prompt_eval_s']:.1f}s, "
                    f"gen {llm_info['eval_tokens']} tok/{llm_info['eval_s']:.1f}s, "
                    f"load {llm_info['llm_load_s']:.1f}s, ok={llm_info['annotated_ok']})",
                    flush=True,
                )

        if items is not None:
            pass
        elif annotation is not None:
            voices, tones, names, stats = resolve_speakers(
                paras, annotation, ledger or Ledger(""), cast,
                llm_model=args.llm_model if annotation_mode == "names" else None,
                num_thread=args.llm_threads, mode=annotation_mode)
            print(f"  голоса: ремарка={stats['tag']}, LLM={stats['llm']}, "
                  f"очередь={stats['fallback']}, неизвестных имён={stats['unknown']}", flush=True)
            if ledger:
                ledger.save()
            items = build_items(paras, voices, tones, names, cast, args.base_rate, args.narrator_rate)
        elif args.dialogues:
            items = dialogue_items(raw_text, cast, args.base_rate, args.narrator_rate)
        else:
            items = build_items(paras, [args.speaker] * n, ["c"] * n, [None] * n, cast, 0, args.narrator_rate)

        if args.dry_run:
            plan = [{"para": it["para"], "voice": it["voice"], "tone": it["tone"],
                     "tempo": it["tempo"], "speaker": it["speaker"],
                     "text": it["text"][:120]} for it in items]
            out_json = os.path.join(out_dir, f"{out_base}.plan.json")
            with open(out_json, "w", encoding="utf-8") as f:
                json.dump(plan, f, ensure_ascii=False, indent=1)
            print(f"  план озвучки: {out_json} ({len(items)} фрагментов)", flush=True)
            continue

        if model is None:
            model = load_model()
        tts_info = synthesize_file(model, out_path, args.format, items)
        total_s = time.perf_counter() - t0
        if tts_info:
            print(
                f"  озвучка: {tts_info['tts_total_s']:.1f}s "
                f"(синтез {tts_info['synth_s']:.1f}s + кодирование {tts_info['encode_s']:.1f}s), "
                f"аудио {tts_info['audio_s']:.0f}s, голоса {tts_info['voices']}",
                flush=True,
            )
        print(f"  готово за {total_s:.1f}s", flush=True)
        if args.llm_model and tts_info and llm_info:
            rec = {
                "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                "model": args.llm_model,
                "prompt": args.prompt,
                "engine": args.llm_backend,
                "chapter": os.path.basename(src),
                "llm": llm_info,
                "tts": tts_info,
                "total_s": round(total_s, 2),
                "out_path": out_path,
            }
            with open(args.benchmark_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
