"""O que todas as partes da aba Funcionários usam: o erro que vai para a tela, a trava das gravações e textos de data e mês."""

from __future__ import annotations

import re
import threading
from datetime import date, datetime

from .. import contexto as ctx
from .. import cost_center
from ..caixa.servico import MESES
from ..planilha import RegistroNaoEncontrado
from . import labor_rules as rules
from .models import DEFAULT_CENTER, SERVICE_CENTER
from .payslip_reader import plain

lock = threading.RLock()  # dois cliques em "Guardar" não viram dois holerites, nem dois cadastros da mesma pessoa


class EmployeeError(ValueError):
    """Não deu para fazer o que a tela pediu. ``extra`` vai junto na resposta (ex.: as linhas com problema)."""

    def __init__(self, status: int, codigo: str, mensagem: str, **extra):
        super().__init__(mensagem)
        self.status, self.codigo, self.extra = status, codigo, extra


def rows(sheet: str) -> list[dict]:
    return ctx.funcionarios.listar(sheet)


def get(id_: int | None, sheet: str) -> dict:
    names = {"funcionarios": "Funcionário não encontrado.", "holerites": "Holerite não encontrado.", "ferias": "Férias não encontradas.",
             "vales": "Vale não encontrado."}
    try:
        return ctx.funcionarios.obter(id_, sheet)
    except RegistroNaoEncontrado:
        raise EmployeeError(404, "nao_encontrado", f"{names[sheet]} Atualize a página.") from None


def write(operations: list[dict], user: str) -> list[dict]:
    """Grava tudo de uma vez e devolve os registros. ``operations``: ``[(tipo, aba, id, dados), ...]`` já como dicionários."""
    results = ctx.funcionarios.aplicar_lote([{**operation, "usuario": user} for operation in operations])
    if not all(result["ok"] for result in results):
        raise EmployeeError(409, "mudou", "Alguém mudou estes dados agora há pouco. Atualize a página e tente de novo.")
    return [result["registro"] for result in results]


def add(sheet: str, data: dict) -> dict:
    return {"tipo": "adicionar", "aba": sheet, "dados": data}


def change(sheet: str, id_: int, data: dict) -> dict:
    return {"tipo": "atualizar", "aba": sheet, "id": id_, "dados": data}


def remove(sheet: str, id_: int) -> dict:
    return {"tipo": "excluir", "aba": sheet, "id": id_}


def text(value, limit: int = 120) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def as_day(value) -> date | None:
    """A data de um campo do banco (que pode vir com hora) ou da tela (AAAA-MM-DD)."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date) or value in (None, ""):
        return value or None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def valid_month(value) -> str:
    """"AAAA-MM" conferido, ou "" se não for um mês."""
    value = str(value or "").strip()
    return value if re.fullmatch(r"(?:19|20)\d{2}-(?:0[1-9]|1[0-2])", value) else ""


def month_name(month: str) -> str:
    """"2026-11" vira "novembro de 2026"."""
    return f"{MESES[int(month[5:7]) - 1]} de {month[:4]}" if valid_month(month) else ""


def period_name(period: str) -> str:
    """O período da Prestação de Serviço: "2026-11" (de 21/10 a 20/11) vira "outubro/novembro de 2026"."""
    first, last = rules.period_bounds(period)
    start = MESES[first.month - 1] + (f" de {first.year}" if first.year < last.year else "")
    return f"{start}/{month_name(period)}"


def number(value: float, places: int = 4) -> str:
    """2.5 vira "2,5" e 2.1875 vira "2,1875": as casas que tem, para a conta fechar na calculadora."""
    return f"{value:.{places}f}".rstrip("0").rstrip(".").replace(".", ",")


def hours_text(minutes: float) -> str:
    """As horas em número, como na planilha da empresa: 90 minutos são "1,5"."""
    return number(minutes / 60, 2)


def center(value=None) -> str:
    """O centro de custo da pessoa: um só, já cadastrado. Vazio = o de Pessoal (é criado, se ainda não existe)."""
    name = text(value, cost_center.MAX_NAME + 40)
    if cost_center.is_marker(name):
        raise EmployeeError(422, "centro_invalido", cost_center.NOT_CHOSEN)
    if cost_center.split_parts(name):
        raise EmployeeError(422, "centro_invalido", "Escolha um centro de custo só para o funcionário, sem dividir o valor.")
    existing = {c["nome"].lower(): c["nome"] for c in ctx.planilha.listar_centros()}
    if name:
        if name.lower() not in existing:
            raise EmployeeError(422, "centro_invalido", f'O centro de custo "{name}" não está cadastrado.')
        return existing[name.lower()]
    if DEFAULT_CENTER.lower() not in existing:
        ctx.planilha.salvar_centro(DEFAULT_CENTER, "Salários, benefícios e encargos", True)
        return DEFAULT_CENTER
    return existing[DEFAULT_CENTER.lower()]


def service_center() -> str:
    """O centro de custo da Prestação de Serviço: o dos últimos lançamentos (que acompanha a troca de nome em Gastos) ou o padrão."""
    existing = {plain(c["nome"]): c["nome"] for c in ctx.planilha.listar_centros()}
    used = next((h["centro_custo"] for h in reversed(rows("horas")) if h["centro_custo"]), "")
    default = plain(SERVICE_CENTER)
    return next((existing[name] for name in (plain(used), default, f"{default}s") if name in existing), SERVICE_CENTER)
