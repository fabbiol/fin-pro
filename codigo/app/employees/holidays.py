"""Os feriados da cidade e do estado: o calendário que já vem no sistema ou, depois que alguém muda na tela, o da empresa.

Ficam em ``dados/feriados.json``, que entra no backup. Os nacionais não se guardam: ``labor_rules`` calcula.
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import date

from .. import config
from . import labor_rules as rules
from .base import EmployeeError, lock, text
from .payslip_reader import plain

log = logging.getLogger("leitor_boletos.funcionarios")

PATH = config.DADOS_DIR / "feriados.json"
MOVABLE = {"Carnaval": "pascoa-47", "Corpus Christi": "pascoa+60"}  # mudam todo ano, com a Páscoa
RE_WHEN = re.compile(r"(?:20\d\d-)?(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])")
MAX = 60


def load() -> None:
    """Ao abrir o sistema: passam a valer os feriados guardados. Sem o arquivo, continuam os que já vêm no sistema."""
    try:
        stored = json.loads(PATH.read_text(encoding="utf-8"))
        rules.city_holidays = tuple((item["nome"], item["quando"]) for item in stored["feriados"])
    except FileNotFoundError:
        rules.city_holidays = rules.CITY_HOLIDAYS
    except (OSError, ValueError, KeyError, TypeError):
        log.exception("Não consegui ler os feriados guardados: valem os que já vêm no sistema")
        rules.city_holidays = rules.CITY_HOLIDAYS


def of_year(year: int) -> dict:
    """Os feriados do ano para a tela, em ordem, e a lista dos que são da cidade (com ou sem dia nesse ano)."""
    national = rules.national_holidays(year)
    days = {**{day: {"data": day, "nome": name, "da_cidade": True} for name, when in rules.city_holidays
               if (day := rules.holiday_date(when, year)) and day not in national},
            **{day: {"data": day, "nome": name, "da_cidade": False} for day, name in national.items()}}
    return {"ano": year, "feriados": [days[day] for day in sorted(days)],
            "da_cidade": [{"nome": name, "quando": when} for name, when in rules.city_holidays],
            "moveis": [{"nome": name, "quando": when, "data": rules.holiday_date(when, year)} for name, when in MOVABLE.items()]}


def save(items: list[dict]) -> None:
    """Troca a lista de feriados da cidade pela que veio da tela. ``items``: ``[{nome, quando}, ...]``."""
    chosen, seen = [], set()
    for item in items:
        name, when = text(item.get("nome"), 60), str(item.get("quando") or "").strip()
        if len(name) < 3:
            raise EmployeeError(422, "nome_obrigatorio", "Informe o nome do feriado.")
        if when not in MOVABLE.values():
            try:
                date.fromisoformat(when if len(when) == 10 else f"2028-{when}")  # 2028 é bissexto: 29/02 é um dia que existe
                valid = bool(RE_WHEN.fullmatch(when))
            except ValueError:
                valid = False
            if not valid:
                raise EmployeeError(422, "data_invalida", f"Confira o dia do feriado “{name}”.")
        if when in seen:
            raise EmployeeError(409, "repetido", f"Já há outro feriado no mesmo dia de “{name}”.")
        seen.add(when)
        chosen.append({"nome": name, "quando": when})
    if len(chosen) > MAX:
        raise EmployeeError(422, "feriados_demais", f"São no máximo {MAX} feriados.")
    chosen.sort(key=lambda item: (rules.holiday_date(item["quando"], date.today().year) or date.max, plain(item["nome"])))
    with lock:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        temporary = PATH.with_suffix(".tmp")
        temporary.write_text(json.dumps({"feriados": chosen}, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(temporary, PATH)
        load()
