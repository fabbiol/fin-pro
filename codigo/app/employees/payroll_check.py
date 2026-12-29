"""Conferir a folha antes de pagar: o que mudou no holerite de cada pessoa desde o anterior, quem entrou e quem saiu.

Só o holerite de pagamento é comparado. Diferenças de poucos reais não aparecem, nem o que o reajuste do salário explica. O INSS e o
imposto de renda acompanham os vencimentos: só aparecem quando mudam mais do que eles. A falta aparece sempre.
"""

from __future__ import annotations

import re
from datetime import timedelta
from difflib import get_close_matches

from . import labor_rules as rules
from . import advances, payslips, registry, vacation
from .base import as_day, month_name, rows
from .models import PAYMENT, PENDING
from .payslip_reader import plain

MIN_VALUE, MIN_SHARE = 10, 0.05  # em reais e em relação ao que era: menos que isso não é mostrado
RE_PART = re.compile(r"\b\d{1,3}\s*/\s*\d{1,3}\b")  # "EMPRESTIMO 3/10": o número da parcela muda todo mês
RE_ABSENCE = re.compile(r"\b(?:faltas?|atrasos?|suspensao)\b")
RE_TAX = re.compile(r"\b(?:inss|irrf|irpf|irf|imposto)\b")


# --------------------------------------------------------------------------- dois holerites


def _items(payslip: dict, column: str) -> dict[str, dict]:
    """Os itens da coluna ("vencimento" ou "desconto"), somados pela descrição."""
    found: dict[str, dict] = {}
    for item in payslip["itens"]:
        if item.get(column):
            name = " ".join(RE_PART.sub(" ", plain(item["descricao"])).split())
            same = found.setdefault(name, {"item": item["descricao"], "referencia": item.get("referencia") or "", "valor": 0.0})
            same["valor"] = rules.money(same["valor"] + item[column])
    return found


def _pairs(now: dict[str, dict], before: dict[str, dict]) -> list[tuple[dict | None, dict | None]]:
    """Cada item com o mesmo item do outro holerite. Uma letra trocada numa foto não faz dele outro item, mas "50%" e "100%" são dois."""
    def numbers(name: str) -> list[str]:
        return re.findall(r"\b\d+\b", name)

    left, pairs = dict(before), []
    for name, item in now.items():
        alike = [other for other in left if other not in now and numbers(other) == numbers(name)]
        match = name if name in left else next(iter(get_close_matches(name, alike, 1, 0.85)), None)
        pairs.append((item, left.pop(match) if match else None))
    return pairs + [(None, item) for item in left.values()]


def _adds_up(payslip: dict) -> bool:
    """Os itens foram todos lidos? Eles precisam dar o líquido."""
    net = sum((i.get("vencimento") or 0) - (i.get("desconto") or 0) for i in payslip["itens"])
    return bool(payslip["itens"]) and abs(net - (payslip["valor"] or 0)) < 0.05


def compare(now: dict, before: dict, known: bool = False) -> list[dict]:
    """O que mudou de um holerite para o outro: ``[{"tipo", "item", "referencia", "de", "para", "atencao"}, ...]``. Os itens vêm em lista.

    ``atencao``: a pessoa passa a receber menos por um desconto, uma falta ou um salário menor. ``known``: o desconto de vale é o de um
    vale lançado, e não pede atenção."""
    old_salary, new_salary = before.get("salario_base"), now.get("salario_base")
    raised = new_salary / old_salary if old_salary and new_salary else 1
    changes: list[dict] = []

    def add(kind: str, old: float | None, new: float | None, item: dict | None = None, less: bool = False) -> None:
        changes.append({"tipo": kind, "item": (item or {}).get("item", ""), "referencia": (item or {}).get("referencia", ""), "de": old, "para": new,
                        "atencao": less})

    def matters(old: float, new: float) -> bool:
        return all(abs(new - reference) >= max(MIN_VALUE, MIN_SHARE * max(reference, new)) for reference in (old, old * raised))

    if raised != 1:
        add("Salário base", old_salary, new_salary, less=raised < 1)
    if _adds_up(now) and _adds_up(before):
        income, past_income = (sum(i["valor"] for i in _items(payslip, "vencimento").values()) for payslip in (now, before))
        for column, label in (("desconto", "Desconto"), ("vencimento", "Vencimento")):
            for new, old in _pairs(_items(now, column), _items(before, column)):
                name, was, value = plain((new or old)["item"]), old["valor"] if old else 0, new["valor"] if new else 0
                discount = column == "desconto"
                if new and discount and RE_ABSENCE.search(name):
                    add("Falta ou atraso", None, value, new, less=True)
                elif abs(value - was) > abs(income - past_income) / 2 + MIN_VALUE if discount and RE_TAX.search(name) else matters(was, value):
                    add(f"{label} novo" if not old else f"Sem o {label.lower()}" if not new else f"{label} {'maior' if value > was else 'menor'}",
                        was or None, value or None, new or old, less=discount and value > was and not (known and advances.is_advance(name)))
    else:
        for name, label in (("proventos", "Total de vencimentos"), ("descontos", "Total de descontos")):
            if None not in (now.get(name), before.get(name)) and matters(before[name], now[name]):
                add(label, before[name], now[name], less=name == "descontos" and now[name] > before[name])
    if not changes and matters(before["valor"] or 0, now["valor"] or 0):
        add("Valor líquido", before["valor"], now["valor"])
    return changes


# --------------------------------------------------------------------------- a folha de um mês


def _payrolls() -> dict[str, dict[int, dict]]:
    """Os holerites de pagamento guardados: ``{"2026-11": {funcionario_id: holerite}}``."""
    found: dict[str, dict[int, dict]] = {}
    for payslip in rows(payslips.SHEET):
        if payslip["tipo"] == PAYMENT and payslip["competencia"]:
            found.setdefault(payslip["competencia"], {})[payslip["funcionario_id"]] = payslip
    return found


def _previous(employee_id: int, month: str, payrolls: dict[str, dict[int, dict]]) -> dict | None:
    """O último holerite de pagamento da pessoa antes deste mês."""
    earlier = max((m for m, people in payrolls.items() if m < month and employee_id in people), default=None)
    return earlier and {**payrolls[earlier][employee_id], "itens": payslips.items_from_text(payrolls[earlier][employee_id]["itens"])}


def of_draft(fields: dict) -> dict:
    """O holerite que acabou de ser lido, comparado com o anterior da pessoa: ``{"mudancas": [...], "comparado_com": "outubro de 2026"}``."""
    comparable = fields["funcionario_id"] and fields["tipo"] == PAYMENT and fields["competencia"] and fields["valor"] is not None
    before = _previous(fields["funcionario_id"], fields["competencia"], _payrolls()) if comparable else None
    return {"mudancas": compare(fields, before, advances.check(fields)[1]) if before else [],
            "comparado_com": month_name(before["competencia"]) if before else ""}


def of_month(month: str) -> dict | None:
    """A folha do mês comparada com a anterior. None quando não há as duas."""
    payrolls = _payrolls()
    now, previous = payrolls.get(month), max((m for m in payrolls if m < month), default=None)
    if not now or not previous:
        return None
    first, last = rules.month_bounds(month)
    people = {e["id"]: e for e in registry.employees()}
    trips = {v["funcionario_id"]: v for v in rows(vacation.SHEET)
             if as_day(v["data_inicio"]) <= last and as_day(v["data_inicio"]) + timedelta(days=(v["dias"] or 0) - 1) >= first}
    changed, joined, gone = [], [], []
    for id_, payslip in now.items():
        before, person = _previous(id_, month, payrolls), {"funcionario_id": id_, "funcionario": payslip["funcionario"]}
        if before is None:
            admission = as_day(people.get(id_, {}).get("admissao"))
            recent = admission and admission >= rules.month_bounds(previous)[0]
            joined.append({**person, "motivo": f"entrou em {admission:%d/%m/%Y}" if recent else "é o primeiro holerite guardado"})
            continue
        payslip = {**payslip, "itens": payslips.items_from_text(payslip["itens"])}
        changes = compare(payslip, before, advances.check(payslip)[1])
        if changes:
            trip = trips.get(id_)
            changed.append({**person, "de": before["valor"], "para": payslip["valor"], "mudancas": changes,
                            "desde": month_name(before["competencia"]) if before["competencia"] != previous else "",
                            "ferias": trip and as_day(trip["data_inicio"])})
    for id_, payslip in payrolls[previous].items():
        if id_ not in now:
            person = people.get(id_, {})
            left, away = as_day(person.get("desligamento")), as_day(person.get("afastado_desde"))
            reason = f"saiu em {left:%d/%m/%Y}" if left and left <= last else f"afastado desde {away:%d/%m/%Y}" \
                if away and registry.away(person, first, last) else "sem holerite neste mês"
            gone.append({"funcionario_id": id_, "funcionario": payslip["funcionario"], "motivo": reason})

    def total(payroll: dict[int, dict]) -> float:
        return rules.money(sum(p["valor"] or 0 for p in payroll.values()))

    by_name = {name: sorted(found, key=lambda p: plain(p["funcionario"])) for name, found in
               (("mudaram", changed), ("entraram", joined), ("sairam", gone))}
    return {"mes": month, "mes_nome": month_name(month), "anterior_nome": month_name(previous), "total": total(now), "quantidade": len(now),
            "total_anterior": total(payrolls[previous]), "quantidade_anterior": len(payrolls[previous]),
            "a_pagar": any(p["status"] == PENDING for p in now.values()), **by_name}
