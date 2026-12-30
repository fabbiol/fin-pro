"""Vales e empréstimos: o que a empresa adiantou a cada pessoa, em quantas parcelas volta e se o holerite descontou.

* O vale é lançado à mão, com o dia em que o dinheiro foi entregue. O adiantamento que tem recibo da contabilidade fica em Holerites
  e entra na mesma conta.
* O desconto é procurado nos itens do holerite do mês ("VALE", "ADIANTAMENTO SALARIAL", "EMPRESTIMO"). O que não veio num mês pode
  vir nos seguintes, e o que a pessoa devolveu de outro jeito é dado como quitado.
* Em Gastos, o vale conta no dia em que foi entregue, somado e sem nomes. Se já está em Pagamentos Pix ou no Caixa, só conta lá.
"""

from __future__ import annotations

import re
from datetime import date

from ..caixa.servico import moeda
from . import labor_rules as rules
from . import payments, payslips, registry
from .base import EmployeeError, add, as_day, change, get, lock, remove, rows, service_center, text, valid_month, write
from .models import ADVANCE, PAYMENT, TERMINATION, THIRTEENTH
from .payslip_reader import plain

SHEET = "vales"
MAX_VALUE, MAX_PARTS = 1_000_000, 60
CENTS = 0.05  # a contabilidade pode arredondar as parcelas de outro jeito
RECENT = 2  # meses para trás em que um desconto sem vale lançado ainda é mostrado
RE_LOAN = re.compile(r"\b(?:vales?|emprest\w*)\b")
RE_ADVANCE = re.compile(rf"{RE_LOAN.pattern}|\b(?:adiant\w*|adto|adt)\b")
# vale-transporte e outros benefícios, o 13º, as férias e o empréstimo do banco (consignado) não são dívida com a empresa
RE_OTHER = re.compile(r"\b(?:vt|transp\w*|refei\w*|aliment\w*|cultura|combust\w*|gas|13\w*|decimo|natal|ferias|consig\w*|trabalhador)\b")
# A situação de uma parcela. UNREAD: o holerite do mês chegou, mas os itens dele não foram lidos
TAKEN, WAITING, MISSED, PART, UNREAD = "Descontado", "A descontar", "Não descontado", "Descontou só parte", "Conferir no holerite"
CLOSED = "Quitado"


# --------------------------------------------------------------------------- a conta de uma pessoa


def is_advance(description: str, kind: str = PAYMENT) -> bool:
    """Se este item do holerite é o desconto de um vale, adiantamento ou empréstimo da empresa."""
    name, wanted = plain(description), RE_LOAN if kind == THIRTEENTH else RE_ADVANCE  # no 13º, o adiantamento é a 1ª parcela dele
    return bool(wanted.search(name)) and not RE_OTHER.search(name)


def _debts(advance: dict) -> list[dict]:
    """As parcelas de um vale: ``[{"mes": "2026-12", "valor": 333.33, "falta": 333.33, "em": [], ...}, ...]``. Os centavos vão na última."""
    parts, first = int(advance["parcelas"] or 1), date.fromisoformat(f"{advance['primeiro_mes']}-01")
    each = rules.cut(advance["valor"] / parts)
    values = [each] * (parts - 1) + [rules.money(advance["valor"] - each * (parts - 1))]
    return [{"vale": advance, "numero": n + 1, "mes": f"{rules.add_months(first, n):%Y-%m}", "valor": value, "falta": value, "em": []}
            for n, value in enumerate(values)]


def _pays(payslip: dict, advance: dict) -> bool:
    """Se um desconto deste holerite pode ser deste vale: não é de antes dele, nem de depois de quitado."""
    closed, month = as_day(advance["quitado_em"]), payslip["competencia"]
    if closed and month >= f"{closed:%Y-%m}" and (as_day(payslip.get("data_lancamento")) or date.today()) > closed:
        return False
    return month >= min(advance["primeiro_mes"], f"{as_day(advance['data']):%Y-%m}")


def _account(advances: list[dict], slips: list[dict]) -> tuple[list[dict], dict[str, float]]:
    """As parcelas de uma pessoa, com o que já foi descontado, e o que os holerites descontaram além delas: ``{"2026-12": 50.0}``."""
    debts = sorted((debt for advance in advances for debt in _debts(advance)), key=lambda d: (d["mes"], as_day(d["vale"]["data"]), d["numero"]))
    last = max((p["competencia"] for p in slips if p["tipo"] == TERMINATION), default="")
    for debt in debts:
        debt["mes"] = min(debt["mes"], last or debt["mes"])  # na rescisão, tudo o que falta é acertado

    def take(debt: dict, value: float, month: str) -> float:
        """Abate a parcela e devolve o que sobrou do desconto."""
        left = rules.money(max(0.0, debt["falta"] - value))
        rest = rules.money(max(0.0, value - debt["falta"]))
        debt.update(falta=left if left > CENTS else 0.0, em=[*debt["em"], month])
        return rest

    extra: dict[str, float] = {}
    for payslip in sorted(slips, key=lambda p: p["competencia"]):
        month = payslip["competencia"]
        # o desconto do mês paga primeiro a parcela dele, depois o que ficou para trás e, por fim, as próximas
        mine = sorted((d for d in debts if _pays(payslip, d["vale"])), key=lambda d: (d["mes"] != month, d["mes"] > month))
        left = 0.0
        for value in (i["desconto"] for i in payslip["itens"] if i.get("desconto") and is_advance(i["descricao"], payslip["tipo"])):
            exact = next((d for d in mine if d["falta"] and abs(d["falta"] - value) <= CENTS), None)
            left += take(exact, value, month) if exact else value
        for debt in mine:
            if left > CENTS and debt["falta"]:
                left = take(debt, left, month)
        if left >= 1:
            extra[month] = rules.money(extra.get(month, 0) + left)
    return debts, extra


def _situation(debt: dict, monthly: dict[str, bool]) -> str:
    """``monthly``: os meses em que a pessoa tem o holerite de pagamento (ou a rescisão) e se os itens dele foram lidos."""
    if not debt["falta"]:
        return TAKEN
    if as_day(debt["vale"]["quitado_em"]):
        return CLOSED
    month = min((m for m in monthly if m >= debt["mes"]), default=None)
    if month is None:
        return WAITING
    return UNREAD if not monthly[month] else PART if debt["falta"] < debt["valor"] else MISSED


def _with_items(payslip: dict) -> dict:
    return {**payslip, "itens": payslips.items_from_text(payslip["itens"]) if isinstance(payslip["itens"], str) else payslip["itens"] or []}


def _from_payslip(payslip: dict) -> dict:
    """O adiantamento que tem recibo da contabilidade, como se fosse um vale de uma parcela no mesmo mês."""
    return {"id": None, "holerite_id": payslip["id"], "funcionario_id": payslip["funcionario_id"], "funcionario": payslip["funcionario"],
            "data": as_day(payslip["data_pagamento"]) or rules.month_bounds(payslip["competencia"])[1], "observacoes": payslip["observacoes"],
            "valor": payslip["valor"] or 0, "parcelas": 1, "primeiro_mes": payslip["competencia"], "quitado_em": None}


def _accounts(employee_id: int | None = None, draft: dict | None = None) -> dict[int, tuple[list[dict], dict[str, float], dict[str, bool]]]:
    """A conta de cada pessoa: ``{funcionario_id: (parcelas, descontos a mais por mês, meses com holerite)}``.

    ``draft``: um holerite que ainda vai ser guardado e já conta, no lugar do que estiver guardado no mesmo mês."""
    advances: dict[int, list[dict]] = {}
    slips: dict[int, list[dict]] = {}
    for advance in rows(SHEET):
        advances.setdefault(advance["funcionario_id"], []).append({**advance, "holerite_id": None})
    for payslip in rows(payslips.SHEET):
        if not payslip["competencia"] or draft and payslips.key(payslip) == payslips.key(draft):
            continue
        if payslip["tipo"] == ADVANCE:
            advances.setdefault(payslip["funcionario_id"], []).append(_from_payslip(payslip))
        else:
            slips.setdefault(payslip["funcionario_id"], []).append(_with_items(payslip))
    if draft:
        slips.setdefault(draft["funcionario_id"], []).append(draft)
    people = {employee_id} if employee_id else advances.keys() | slips.keys()
    return {id_: (*_account(advances.get(id_, []), slips.get(id_, [])),
                  {p["competencia"]: bool(p["itens"]) for p in slips.get(id_, []) if p["tipo"] in (PAYMENT, TERMINATION)}) for id_ in people}


# --------------------------------------------------------------------------- lista


def elsewhere() -> dict[int, dict]:
    """Os vales que já estão em Pagamentos Pix ou no Caixa: ``{id do vale: lançamento}``. A mesma pessoa, o mesmo valor e datas próximas."""
    services, by_value = service_center().lower(), {}
    for entry in payments.entries() if rows(SHEET) else ():
        if entry["centro_custo"].lower() != services:
            by_value.setdefault(round(entry["valor"] * 100), []).append(entry)
    found = {}
    for advance in rows(SHEET):
        same = by_value.get(round(advance["valor"] * 100), [])
        near = [e for e in same if abs((e["data"] - as_day(advance["data"])).days) <= 5 and payments.is_about(advance["funcionario"], e)]
        if near:
            found[advance["id"]] = min(near, key=lambda e: abs((e["data"] - as_day(advance["data"])).days))
            same.remove(found[advance["id"]])  # cada lançamento explica um vale só
    return found


def _public(advance: dict, debts: list[dict], monthly: dict[str, bool], place: dict | None) -> dict:
    parts = [{"numero": d["numero"], "mes": d["mes"], "valor": d["valor"], "falta": d["falta"], "em": d["em"], "situacao": _situation(d, monthly)}
             for d in debts]
    states, closed = {part["situacao"] for part in parts}, as_day(advance["quitado_em"])
    left = 0.0 if closed else rules.money(sum(d["falta"] for d in debts))
    keys = ("id", "holerite_id", "funcionario_id", "funcionario", "valor", "primeiro_mes", "observacoes")
    return {**{key: advance[key] for key in keys}, "data": as_day(advance["data"]), "quitado_em": closed, "parcelas": len(parts),
            "ja_lancado": bool(advance.get("ja_lancado")), "pago_em": place and {"onde": place["onde"], "data": place["data"]},
            "descontos": parts, "falta": left,
            "situacao": CLOSED if not left else next((state for state in (MISSED, PART, UNREAD) if state in states), WAITING)}


def listing(employee_id: int | None = None) -> dict:
    """Os vales, do mais novo para o mais antigo, e os descontos dos últimos meses que não são de nenhum vale lançado."""
    places, advances, unknown = elsewhere(), [], []
    recent = f"{rules.add_months(date.today().replace(day=1), -RECENT):%Y-%m}"
    people, accounts = registry.by_id(), _accounts(employee_id)
    for id_, (debts, extra, monthly) in accounts.items():
        of_advance: dict[int, list[dict]] = {}
        for debt in debts:
            of_advance.setdefault(id(debt["vale"]), []).append(debt)
        advances += [_public(parts[0]["vale"], sorted(parts, key=lambda d: d["numero"]), monthly, places.get(parts[0]["vale"]["id"]))
                     for parts in of_advance.values()]
        unknown += [{"funcionario_id": id_, "funcionario": people[id_]["nome"], "mes": month, "valor": value}
                    for month, value in extra.items() if month >= recent and id_ in people]
    return {"vales": sorted(advances, key=lambda a: (a["data"], a["id"] or 0), reverse=True),
            "sem_vale": sorted(unknown, key=lambda u: (u["mes"], plain(u["funcionario"]))),
            "falta": rules.money(sum(a["falta"] for a in advances)),
            # com o holerite do mês já guardado, o primeiro desconto de um vale novo é no mês seguinte
            "ultimo_holerite": {id_: max(monthly) for id_, (_, _, monthly) in accounts.items() if monthly}}


def next_payroll(advances: list[dict]) -> dict | None:
    """O que a contabilidade precisa descontar na próxima folha: as parcelas do mês e o que ficou para trás. ``advances``: os vales de
    ``listing``. Quem não tem holerite (diarista, prestador) fica de fora: o desconto dele é combinado à parte."""
    people = registry.by_id()
    parts = [{**part, "vale": a} for a in advances if registry.has(people.get(a["funcionario_id"], {}), PAYMENT) for part in a["descontos"]]
    month = min((p["mes"] for p in parts if p["situacao"] == WAITING), default="")
    late = [p for p in parts if p["situacao"] in (MISSED, PART)]
    items = [{"funcionario_id": p["vale"]["funcionario_id"], "funcionario": p["vale"]["funcionario"], "data": p["vale"]["data"],
              "numero": p["numero"], "parcelas": p["vale"]["parcelas"], "valor": p["falta"], "atrasada_de": p["mes"] if p in late else ""}
             for p in parts if p in late or p["situacao"] == WAITING and p["mes"] == month]
    items.sort(key=lambda i: (plain(i["funcionario"]), i["data"], i["numero"]))
    return {"mes": month, "total": rules.money(sum(i["valor"] for i in items)), "itens": items} if items else None


def due_by_month(advances: list[dict]) -> dict[tuple[int, str], float]:
    """Quanto ainda vai ser descontado de cada pessoa em cada mês, para a estimativa da folha: ``{(funcionario_id, "2026-12"): 300.0}``."""
    due: dict[tuple[int, str], float] = {}
    for advance in advances:
        for part in advance["descontos"]:
            if part["situacao"] == WAITING:
                key = advance["funcionario_id"], part["mes"]
                due[key] = due.get(key, 0) + part["falta"]
    return due


def missed(advances: list[dict]) -> list[dict]:
    """Os vales que um holerite devia ter descontado e não descontou, ou só em parte."""
    return [a for a in advances if a["situacao"] in (MISSED, PART)]


def spent() -> list[dict]:
    """Os vales que contam em Gastos por aqui: os que não estão em Pagamentos Pix nem no Caixa."""
    places = elsewhere()
    return [advance for advance in rows(SHEET) if not advance["ja_lancado"] and advance["id"] not in places]


# --------------------------------------------------------------------------- na conferência do holerite


def check(payslip: dict) -> tuple[list[str], bool]:
    """Os vales na conferência de um holerite, guardado ou não: ``(avisos, os descontos de vale são de vales lançados)``. ``itens`` em lista."""
    id_, month = payslip["funcionario_id"], payslip["competencia"]
    if not id_ or not month:
        return [], False
    if payslip["tipo"] == ADVANCE:
        value = payslip["proventos"] or payslip["valor"]
        same = [a for a in rows(SHEET) if a["funcionario_id"] == id_ and a["valor"] == value and f"{as_day(a['data']):%Y-%m}" == month]
        return ["Já há um vale lançado à mão com este valor no mesmo mês. Se for o mesmo dinheiro, exclua o vale."] if same else [], False
    if payslip["tipo"] not in (PAYMENT, TERMINATION) or not payslip["itens"]:
        return [], False
    debts, extra, monthly = _accounts(id_, payslip)[id_]
    due = [d for d in debts if d["mes"] <= month and _situation(d, monthly) in (MISSED, PART)]
    left = rules.money(sum(d["falta"] for d in due))
    notes = []
    if left:
        days = sorted({as_day(d["vale"]["data"]) for d in due})
        notes.append(f"Faltou descontar {moeda(left)} {'do vale' if len(days) == 1 else 'dos vales'} de "
                     f"{' e '.join(f'{day:%d/%m/%Y}' for day in days)}. Fale com a contabilidade antes de pagar.")
    return notes, not extra.get(month) and any(month in d["em"] for d in debts)


# --------------------------------------------------------------------------- lançar, corrigir, dar como quitado e excluir


def _clean(data: dict) -> dict:
    today, day, value = date.today(), as_day(data.get("data")), data.get("valor") or 0
    parts, month, closed = data.get("parcelas") or 1, valid_month(data.get("primeiro_mes")), as_day(data.get("quitado_em"))
    if not 0 < value <= MAX_VALUE:
        raise EmployeeError(422, "valor_invalido", "Informe o valor do vale.")
    if day is None:
        raise EmployeeError(422, "sem_data", "Informe o dia em que o dinheiro foi entregue.")
    if day > today or day.year < 2000:
        raise EmployeeError(422, "data_invalida", "Confira o dia em que o dinheiro foi entregue: ele não pode estar no futuro.")
    if not 1 <= parts <= MAX_PARTS:
        raise EmployeeError(422, "parcelas_invalidas", f"Informe em quantos holerites o vale é descontado, de 1 a {MAX_PARTS}.")
    # um vale do começo do mês ainda pode entrar na folha do mês anterior, que é paga até o 5º dia útil
    if not month or not -1 <= (int(month[:4]) - day.year) * 12 + int(month[5:]) - day.month <= 24:
        raise EmployeeError(422, "mes_invalido", "Confira o mês do primeiro desconto: ele não pode ser de antes do vale.")
    if closed and not day <= closed <= today:
        raise EmployeeError(422, "quitacao_invalida", "O dia da quitação precisa ser depois do vale e não pode estar no futuro.")
    return {"data": day, "valor": rules.money(value), "parcelas": parts, "primeiro_mes": month, "quitado_em": closed,
            "observacoes": text(data.get("observacoes"), 300), "ja_lancado": "Sim" if data.get("ja_lancado") else ""}


def save(data: dict, user: str, id_: int | None = None) -> dict:
    """Lança um vale ou muda o que já foi lançado. O mesmo vale não entra duas vezes sem a pessoa confirmar (``confirmado``)."""
    with lock:
        current = {} if id_ is None else get(id_, SHEET)
        merged = {**current, **data}
        employee, fields = get(merged.get("funcionario_id"), registry.SHEET), _clean(merged)
        who = {"funcionario_id": employee["id"], "funcionario": employee["nome"]}
        fields = {name: value for name, value in {**who, **fields}.items()
                  if value != (as_day(current.get(name)) if name in ("data", "quitado_em") else current.get(name))}
        if {"funcionario_id", "valor", "data"} & fields.keys() and not data.get("confirmado"):
            _refuse_repeated({**merged, **fields, **who}, id_)
        if "funcionario_id" in fields:
            fields["centro_custo"] = registry.center_for(employee, ADVANCE)
        if id_ is None:
            id_ = write([add(SHEET, fields)], user)[0]["id"]
        elif fields:
            write([change(SHEET, id_, fields)], user)
        return next(advance for advance in listing(employee["id"])["vales"] if advance["id"] == id_)


def _refuse_repeated(advance: dict, id_: int | None) -> None:
    day, value = as_day(advance["data"]), rules.money(advance["valor"])
    if any(a["id"] != id_ and (a["funcionario_id"], a["valor"], as_day(a["data"])) == (advance["funcionario_id"], value, day) for a in rows(SHEET)):
        raise EmployeeError(409, "repetido", f"{advance['funcionario']} já tem um vale de {moeda(value)} neste dia.")
    if any(p["tipo"] == ADVANCE and p["funcionario_id"] == advance["funcionario_id"] and p["competencia"] == f"{day:%Y-%m}"
           and value in (p["valor"], p["proventos"]) for p in rows(payslips.SHEET)):
        raise EmployeeError(409, "repetido", f"{advance['funcionario']} já tem um adiantamento de {moeda(value)} em Holerites, neste mês.")


def delete(id_: int, user: str) -> None:
    with lock:
        get(id_, SHEET)
        write([remove(SHEET, id_)], user)
