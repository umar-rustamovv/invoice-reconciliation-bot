"""Сравнение названий: в счёте-фактуре и в 1С один товар пишут по-разному.

«72440 СМАРТФОН REDMI Note 15 Pro 5G EU 8GB+512GB Black» = «Смартфон Xiaomi Redmi Note 15 Pro 5G 8/512GB Black (Черный)»,
а «50PRM2020 WEBOS USV» и «55PRM2020USV» — разные. Решают цифры модели и памяти, потом цвет.
"""
from __future__ import annotations

import re
from functools import lru_cache

_LOOKALIKE = str.maketrans("асеорхкмтвну", "aceopxkmtbhy")        # «С71» кириллицей = «C71»
_NOISE = re.compile(r"\bsm\s*-?\s*[a-z]\d[a-z0-9/]*"                             # артикул Samsung: в 1С его нет
                    r"|\b\d{8,}\b"                                   # штрихкод
                    r"|\b[45]g\b|\b\d+k\b|\b\d+\s*(?:hz|гц|кг|kg|л|l|мм|mm|w|вт|bt|шт)\b")
# Объём, вес, мощность пишут не везде, поэтому сравниваем, только если они есть в обоих названиях.
_UNITS = {"л": "л|l", "кг": "кг|kg", "Вт": "вт|bt|w", "Гц": "гц|hz"}
_UNITS = {k: re.compile(rf"(\d+(?:[.,]\d+)?)\s*(?:{v})\b") for k, v in _UNITS.items()}
_COLORS = {"black": "black|midnight|graphite|черн|чёрн|qora", "white": "white|бел|oq", "gray": "gr[ae]y|graphite|titan|сер(?!ебр)|kulrang",
           "silver": "silver|серебр|kumush", "gold": "gold|золот|oltin", "blue": "blue|navy|indigo|glacier|син|голуб|ko.k",
           "green": "green|mint|pistachio|зел[её]н|фисташ|yashil", "purple": "purple|violet|lavender|фиолет|сирен|binafsha",
           "pink": "pink|blush|rose|розов|pushti", "red": "red(?!mi)|burgundy|красн|бордов|qizil", "orange": "orange|оранж",
           "teal": "teal|cyan|бирюз|голуб", "brown": "brown|коричн", "yellow": "yellow|ж[её]лт|sariq", "beige": "beige|cream|беж|кремов"}
_COLORS = {k: re.compile(rf"(?<![a-zа-яё])(?:{v})") for k, v in _COLORS.items()}


@lru_cache(4096)
def _clean(name: str) -> str:
    s = name.lower().replace("ё", "е")
    # Кириллические двойники латиницы меняем только в словах с цифрами или латиницей: «С71», «машинa».
    s = re.sub(r"[a-zа-я0-9]+", lambda m: m[0].translate(_LOOKALIKE) if re.search(r"[a-z0-9]", m[0]) else m[0], s)
    return _NOISE.sub(" ", s)


def _codes(text: str) -> set[str]:
    """Цифры модели и памяти: «Galaxy A57 8/256GB» → a57, 8, 256; «55PRM2020USV» → 55, 2020."""
    return {(m[1] or "") + m[2] for m in re.finditer(r"(?:(?<![a-z])([a-z]{1,2}))?(\d+)", text)}


def _has(code: str, text: str, codes: set[str]) -> bool:
    return code in codes or (code[0].isalpha() and bool(re.search(re.escape(code) + r"(?!\d)", re.sub(r"[^a-zа-я0-9]", "", text))))


def _colors(name: str) -> set[str]:
    return {k for k, rx in _COLORS.items() if rx.search(name.lower().replace("ё", "е"))}


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-zа-я]{2,}|\d+", text))


@lru_cache(16384)
def similarity(a: str, b: str) -> float:
    """0…1: доля слов более короткого названия, которые есть в другом."""
    x, y = _words(_clean(a)), _words(_clean(b))
    return len(x & y) / min(len(x), len(y)) if x and y else 0.0


@lru_cache(16384)
def conflict(invoice: str, onec: str, color: bool = True) -> str:
    """Почему это, похоже, разные товары; пусто — противоречий нет."""
    a, b = _clean(invoice), _clean(re.sub(r"\([^)]*\)", " ", onec))
    ca, cb = _codes(a), _codes(b)
    extra_1c = {c for c in cb if not _has(c, a, ca)}
    extra_inv = {c for c in ca if not _has(c, b, cb)}
    if extra_1c and (extra_inv or not ca):
        return "modeli"
    if ca & cb and _variant(a) != _variant(b):
        return "modeli"
    for rx in _UNITS.values():
        x, y = set(rx.findall(invoice.lower())), set(rx.findall(onec.lower()))
        if x and y and not x & y:
            return "modeli"
    if color:
        x, y = _colors(invoice), _colors(onec)
        if x and y and not x & y:
            return "rangi"
    # Общих цифр нет — должны совпасть хотя бы слова.
    if not (ca and cb) and similarity(a, b) < 0.4:
        return "nomi"
    return ""


_VARIANTS = {"ultra", "fe", "pro", "max", "plus", "lite", "mini", "air"}


def _variant(text: str) -> set[str]:
    """Pro, Max, Ultra…: «Note 15 Pro+» и «Note 15 Pro» — разные модели с одинаковыми цифрами."""
    return _VARIANTS & set(re.findall(r"[a-z]+", re.sub(r"(?<=[a-z0-9])\+(?!\d)", " plus ", text)))


_LEGAL = re.compile(r"\b(?:mchj|ooo|ооо|llc|fc|xk|qk|aj|ao|ао|ип|чп|yatt|ltd|ok|ук|сп|мчж|ск)\b|mas.uliyati|cheklangan|jamiyati?")
_TRANSLIT = {**dict(zip("абвгдезийклмнопрстуфхыэ", "abvgdeziyklmnoprstufxie")), "ж": "j", "ц": "ts", "ч": "ch", "ш": "sh",
             "щ": "sh", "ъ": "", "ь": "", "ю": "yu", "я": "ya", "қ": "q", "ғ": "g", "ҳ": "h", "ў": "o"}


def same_company(a: str, b: str) -> bool:
    """«"MI TIMES TECHNOLOGY" MCHJ» и «Mi times» — один поставщик."""
    def words(s):
        s = _LEGAL.sub(" ", s.lower().replace("ё", "е"))
        return set(re.findall(r"[a-z0-9]{2,}", "".join(_TRANSLIT.get(c, c) for c in s)))
    x, y = words(a), words(b)
    return bool(x and y) and len(x & y) / min(len(x), len(y)) > 0.6
