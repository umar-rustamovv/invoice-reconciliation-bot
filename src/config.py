"""Настройки из .env проекта. Логин 1С можно не копировать: ONEC_ENV_FILE указывает
на .env проекта «Хафталик отчет», откуда он берётся, если здесь пусто."""
from __future__ import annotations

import os
import re
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
SUPPLIERS_FILE = ROOT / "suppliers.txt"


def env(*names: str, default: str = "") -> str:
    """Первое непустое значение: .env проекта, затем ONEC_ENV_FILE (только логин и адрес 1С)."""
    own = dotenv_values(ROOT / ".env")
    sources = [own]
    shared = (own.get("ONEC_ENV_FILE") or "").strip()
    if shared and all(n.lower().startswith(("onec_odata", "1c_")) for n in names):
        if not os.path.isfile(shared):
            raise RuntimeError(f"ONEC_ENV_FILE: нет файла {shared}")
        sources.append(dotenv_values(shared))
    for source in sources:
        for name in names:
            value = (source.get(name) or "").strip().strip("'\"")
            if value:
                return value
    return default


def ids(name: str) -> set[str]:
    return {x for x in re.split(r"[,\s]+", env(name)) if x}


def supplier_aliases() -> dict[str, str]:
    """suppliers.txt: «ИНН из счёта-фактуры = название контрагента в 1С»."""
    if not SUPPLIERS_FILE.exists():
        return {}
    out = {}
    for line in SUPPLIERS_FILE.read_text(encoding="utf-8-sig").splitlines():
        inn, sep, name = line.split("#", 1)[0].partition("=")
        if sep and inn.strip() and name.strip():
            out[inn.strip()] = name.strip()
    return out
