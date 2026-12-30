"""O que a empresa tem para pagar aos funcionários, para o sininho, o Telegram, o e-mail, o Painel e a previsão de saídas.

Quem vê essas telas pode não ter permissão para ver os salários. Por isso tudo sai somado e sem nomes, e o que é de uma pessoa
só não diz nem o que é: "Rescisão" com o valor ao lado já contaria quanto alguém recebeu.
"""

from __future__ import annotations

from datetime import date, timedelta

from . import labor_rules as rules
from . import advances, payslips, registry, vacation
from .base import as_day, month_name, rows
from .models import INSTALLMENTS, PAID, PAYMENT, PENDING, REGISTERED, THIRTEENTH, VACATION
from .overview import SPENDING_NAMES, WAITING, paid_out, thirteenth


def _people(number: int) -> str:
    return f"{number} pessoa{'s' if number != 1 else ''}"


def _name(kind: str, month: str, installment: str = "") -> str:
    name = "Folha" if kind == PAYMENT else SPENDING_NAMES[kind]
    return f"{name} de {month[:4]}: {installment}" if kind == THIRTEENTH else f"{name} de {month_name(month)}"


def _grouped(entries: list[tuple]) -> list[dict]:
    """Soma ``(nome, vencimento, pago em, status, pessoa, valor)`` por nome e datas, no formato das listas de boletos e Pix."""
    groups: dict[tuple, dict] = {}
    for *key, person, value in entries:
        people = groups.setdefault(tuple(key), {})
        people[person] = people.get(person, 0) + value
    merged: dict[tuple, dict] = {}
    for (name, *when), people in groups.items():
        target = merged.setdefault((name if len(people) > 1 else "", *when), {})
        for person, value in people.items():
            target[person] = target.get(person, 0) + value
    result = []
    for (name, due, paid_on, status), people in merged.items():
        text = f"{name} · {_people(len(people))}" if name else f"Pagamento de {'funcionário' if len(people) == 1 else f'{len(people)} funcionários'}"
        value = rules.money(sum(people.values()))
        # o id não leva a quantidade de pessoas: um aviso já visto não volta como novo quando uma delas recebe
        result.append({"id": f"folha-{name}-{due}-{paid_on or status}", "tipo_pagamento": "folha", "beneficiario": text, "vencimento": due,
                       "valor": value, "valor_pago": value if paid_on else None, "status": status, "data_pagamento": paid_on, "estimado": False})
    return sorted(result, key=lambda r: (r["vencimento"] or date.max, r["id"]))


def launched() -> list[dict]:
    """Os holerites guardados, pagos ou não, e os vales. O da Prestação de Serviço fica de fora: o gasto dela é o Pix (ou o Caixa) em que
    foi paga."""
    due, found = payslips.deadlines(), []
    for payslip in paid_out():
        paid_on = as_day(payslip["data_pagamento"]) if payslip["status"] == PAID else None
        installment = payslips.installment_of(payslip) if payslip["tipo"] == THIRTEENTH else ""
        found.append((_name(payslip["tipo"], payslip["competencia"], installment), due(payslip) or paid_on, paid_on, payslip["status"],
                      payslip["funcionario_id"], payslip["valor"]))
    return _grouped(found)


def _salary(employee: dict, month: str, trips: list[dict]) -> float:
    """Quanto o salário do mês deve dar, pelo cadastro: sem o INSS e o imposto de renda de quem é registrado, e sem os dias de férias."""
    gross, year = employee.get("salario") or 0, int(month[:4])
    if registry.bond_of(employee) == REGISTERED:
        contribution = rules.social_security(gross, year)
        gross -= contribution + rules.income_tax(gross, contribution, year)
    first, last = rules.month_bounds(month)
    away = sum((min(last, as_day(v["data_fim"])) - max(first, as_day(v["data_inicio"]))).days + 1 for v in trips
               if v["funcionario_id"] == employee["id"] and as_day(v["data_inicio"]) <= last and as_day(v["data_fim"]) >= first)
    return gross * max(0, 30 - away) / 30


def expected(today: date, until: date) -> list[dict]:
    """O que ainda não tem holerite, mas já tem data: a folha dos próximos meses, as férias marcadas e as parcelas do 13º.

    É uma estimativa e só vale até o dia do pagamento. Depois dele não dá para dizer que atrasou: pode ter sido pago sem ninguém
    guardar o holerite aqui."""
    trips, people, found = rows(vacation.SHEET), registry.by_id(), []
    discounts = advances.due_by_month(advances.listing()["vales"])  # o vale já saiu do dinheiro da empresa: a folha dele vem menor

    def add(name: str, due: date, person: int, value: float | None) -> None:
        if value and today <= due <= until:
            found.append((name, due, None, PENDING, person, value))

    start = rules.add_months(today.replace(day=1), -1)
    while (due := rules.salary_deadline(month := f"{start:%Y-%m}")) <= until:
        for employee in payslips.lacking(month) if due >= today else ():
            add(_name(PAYMENT, month), due, employee["id"], max(0, _salary(employee, month, trips) - discounts.get((employee["id"], month), 0)))
        start = rules.add_months(start, 1)
    for trip in vacation.overview()["agenda"]:
        employee = people.get(trip["funcionario_id"])
        if employee and trip["situacao"] == "Marcada" and not trip["holerite_id"]:
            value = vacation.estimate(employee, trip["dias"], trip["dias_vendidos"] or 0)
            add(_name(VACATION, f"{as_day(trip['data_inicio']):%Y-%m}"), trip["pagar_ate"], employee["id"], value and value["total"])
    bonus = thirteenth(today.year)
    for person in bonus["pessoas"]:
        for installment, part in zip(INSTALLMENTS, person["parcelas"], strict=False):
            if part["situacao"] == WAITING:
                name = _name(THIRTEENTH, str(today.year), installment)
                add(name, bonus["prazos"][installment], person["funcionario_id"], part["estimativa"])
    return [{**row, "id": f"previsto-{row['id']}", "beneficiario": f"{row['beneficiario']} (estimativa)", "estimado": True}
            for row in _grouped(found)]


def vacation_deadlines(today: date) -> list[dict]:
    """Os prazos das férias que não são um pagamento: entregar o aviso, e começar antes de os dias serem pagos em dobro."""
    free, days = vacation.overview(), {}
    for trip in free["agenda"]:
        if trip["aviso_ate"] and trip["situacao"] == "Marcada" and not (trip["aviso_entregue"] or trip["holerite_id"]):
            days.setdefault(("Entregar o aviso de férias", trip["aviso_ate"]), set()).add(trip["funcionario_id"])
    for person in free["pessoas"]:
        for period in person["periodos"]:
            if period["situacao"] in (vacation.OPEN, vacation.NEAR) and period["comecar_ate"]:
                days.setdefault(("Último dia para as férias começarem", period["comecar_ate"]), set()).add(person["funcionario_id"])
    return [{"id": f"ferias-{name}-{day}", "tipo_pagamento": "ferias", "beneficiario": f"{name} · {_people(len(people))}", "vencimento": day,
             "valor": 0, "status": PENDING} for (name, day), people in days.items() if day >= today]


def to_pay(today: date, until: date | None = None) -> list[dict]:
    """O que foi lançado e, com ``until``, também a estimativa do que falta chegar até esse dia."""
    return [*launched(), *(expected(today, until) if until else ())]


def reminders(today: date, days: int = 60) -> list[dict]:
    """Os avisos de vencimento: o que falta pagar e os prazos das férias (o maior aviso com antecedência é de 60 dias)."""
    return [*to_pay(today, today + timedelta(days=days)), *vacation_deadlines(today)]
