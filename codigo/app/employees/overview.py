"""O 13º do ano, o resumo da aba (números, avisos e os últimos 12 meses) e a folha somada para Gastos e o Fechamento."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from . import labor_rules as rules
from . import overtime, payments, payslips, registry, vacation
from .base import as_day, get, month_name, rows, service_center
from .models import ADVANCE, INSTALLMENTS, OVERTIME, PAID, PAYMENT, PAYSLIP_TYPES, PENDING, TERMINATION, THIRTEENTH, VACATION

FIRST, SECOND, WHOLE = INSTALLMENTS
# a Prestação de Serviço fica de fora: em Gastos conta o Pix (ou o Caixa) em que ela foi paga
SPENDING_NAMES = {PAYMENT: "Folha de pagamento", VACATION: "Férias", THIRTEENTH: "13º salário", ADVANCE: "Adiantamento de salário",
                  TERMINATION: "Rescisão"}
NO_PAYSLIP, WAITING = "Sem holerite", "Aguardando"  # parcela do 13º que ainda não tem holerite: depois e antes do prazo


def _names(people: list[str], limit: int = 4) -> str:
    return ", ".join(people[:limit]) + (f" e mais {len(people) - limit}" if len(people) > limit else "")


# --------------------------------------------------------------------------- 13º salário


def _installment(payslip: dict) -> str:
    """A parcela do holerite; sem ela, o mês diz qual é (até novembro, a 1ª)."""
    return payslip.get("parcela") or (FIRST if (payslip["competencia"] or "")[5:] <= "11" else SECOND)


def thirteenth(year: int) -> dict:
    """Quanto cada um tem de 13º no ano, os prazos e o que já tem holerite. Os valores são estimados, antes dos descontos."""
    first, last, today = date(year, 1, 1), date(year, 12, 31), date.today()
    stored = [p for p in rows(payslips.SHEET) if p["tipo"] == THIRTEENTH and (p["competencia"] or "").startswith(str(year))]
    deadlines = {FIRST: rules.thirteenth_deadline(year, 1), SECOND: rules.thirteenth_deadline(year, 2)}
    people = []
    for employee in registry.employees():
        if not registry.worked_in(employee, first, last):
            continue
        admission, departure = as_day(employee.get("admissao")), as_day(employee.get("desligamento"))
        left = departure is not None and departure <= last
        twelfths = rules.thirteenth_twelfths(admission, departure, year)
        total = rules.money(employee["salario"] * twelfths / 12) if employee.get("salario") else None
        half = rules.money(total / 2) if total is not None else None
        mine = [p for p in stored if p["funcionario_id"] == employee["id"]]
        parts = []
        for name, value in ((FIRST, half), (SECOND, rules.money(total - half) if total is not None else None)):
            slips = [p for p in mine if _installment(p) in (name, WHOLE)]
            overdue = deadlines[name] < today
            if slips:
                status = "Paga" if all(p["status"] == PAID for p in slips) else "Atrasada" if overdue else "A pagar"
            elif left or not twelfths:
                status = "Na rescisão" if left else "Sem direito"
            else:  # sem holerite não dá para dizer que não foi paga: pode ter sido, sem ninguém guardar aqui
                status = NO_PAYSLIP if overdue else WAITING
            parts.append({"parcela": name, "estimativa": value, "situacao": status, "valor": sum(p["valor"] or 0 for p in slips) or None,
                          "holerites": [p["id"] for p in slips]})
        people.append({"funcionario_id": employee["id"], "funcionario": employee["nome"], "avos": twelfths,
                       "sem_admissao": admission is None, "saiu": departure if left else None, "total": total, "parcelas": parts})
    return {"ano": year, "prazos": deadlines, "pessoas": people,
            "total": {"estimativa": rules.money(sum(p["total"] or 0 for p in people)), "sem_salario": sum(p["total"] is None for p in people),
                      "pago": rules.money(sum(p["valor"] or 0 for p in stored if p["status"] == PAID)),
                      "a_pagar": rules.money(sum(p["valor"] or 0 for p in stored if p["status"] == PENDING))}}


# --------------------------------------------------------------------------- resumo


def _series(today: date) -> list[dict]:
    """O custo dos últimos 12 meses por tipo: o líquido dos holerites e a Prestação de Serviço do período que fecha em cada mês."""
    months = [f"{rules.add_months(today.replace(day=1), -n):%Y-%m}" for n in range(11, -1, -1)]
    services = overtime.totals()
    values = {month: {**dict.fromkeys(PAYSLIP_TYPES, 0.0), OVERTIME: services.get(month, 0.0)} for month in months}
    for payslip in rows(payslips.SHEET):
        if payslip["competencia"] in values and payslip["tipo"] != OVERTIME:  # o recibo repete o que já foi somado das horas
            values[payslip["competencia"]][payslip["tipo"]] += payslip["valor"] or 0
    return [{"mes": month, "nome": month_name(month), "total": rules.money(sum(values[month].values())),
             "folha": rules.money(sum(value for kind, value in values[month].items() if kind != OVERTIME)),
             "tipos": {kind: rules.money(value) for kind, value in values[month].items() if value}} for month in months]


def _counted_twice(stored: list[dict]) -> list[tuple[str, str]]:
    """Holerites que parecem estar também em Pix ou no Caixa: a mesma pessoa, o mesmo valor e datas próximas. Em Gastos, contariam em dobro.

    Devolve ``[(onde está o outro lançamento, texto para o aviso), ...]``."""
    services, by_value = service_center().lower(), {}
    for entry in payments.entries():
        if entry["centro_custo"].lower() != services:
            by_value.setdefault(round(entry["valor"] * 100), []).append(entry)
    found = []
    for payslip in stored:
        if payslip["tipo"] not in SPENDING_NAMES:
            continue
        day = as_day(payslip["data_pagamento"] or payslip["vencimento"]) or rules.month_bounds(payslip["competencia"])[1]
        same_value = by_value.get(round((payslip["valor"] or 0) * 100), [])
        match = next((e for e in same_value if abs((e["data"] - day).days) <= 15 and payments.is_about(payslip["funcionario"], e)), None)
        if match:
            same_value.remove(match)  # cada lançamento explica um holerite só
            found.append((match["onde"], f"{payslip['funcionario']} ({match['onde']} de {match['data']:%d/%m/%Y})"))
    return found


def _alerts(people: list[dict], today: date, closed: dict) -> list[dict]:
    """O que precisa de atenção, do mais urgente para o menos. ``closed``: o último período da Prestação de Serviço que já fechou."""
    alerts: list[dict] = []

    def alert(level: str, title: str, detail: str, link: str) -> None:
        alerts.append({"nivel": level, "titulo": title, "detalhe": detail,
                       "link": link if link.startswith("#") else f"#/funcionarios?aba={link}"})

    stored = [payslips.public(p) for p in rows(payslips.SHEET)]
    late = [p for p in stored if p["atrasado"]]
    if late:
        alert("erro", f"{len(late)} holerite{'s' if len(late) > 1 else ''} com o pagamento atrasado",
              _names(list(dict.fromkeys(p["funcionario"] for p in late))), "holerites&status=Pendente")

    twice = _counted_twice(stored)
    if twice:
        alert("aviso", f"{len(twice)} pagamento{'s podem' if len(twice) > 1 else ' pode'} estar duas vezes em Gastos",
              "O holerite já conta como gasto. Se for o mesmo pagamento, exclua o lançamento do Pix ou do Caixa: "
              + _names([name for _, name in twice]), "#/pix" if twice[0][0] == "Pix" else "#/caixa?aba=movimento")

    free = vacation.overview()
    near = [(p["funcionario"], x) for p in free["pessoas"] for x in p["periodos"] if x["situacao"] in (vacation.OVERDUE, vacation.NEAR)]
    for level, status, title in (("erro", vacation.OVERDUE, "Férias vencidas"), ("aviso", vacation.NEAR, "Férias perto do prazo")):
        chosen = [f"{name} (até {x['limite']:%d/%m/%Y})" for name, x in near if x["situacao"] == status]
        if chosen:
            alert(level, title, _names(chosen), "ferias")
    for trip in free["agenda"]:
        start = as_day(trip["data_inicio"])
        if 0 < (start - today).days <= 35:
            alert("aviso", f"{trip['funcionario']} sai de férias em {start:%d/%m/%Y}",
                  f"Pague as férias até {vacation.pay_until(start):%d/%m/%Y}.", "ferias")

    if today.month >= 11:
        bonus = thirteenth(today.year)
        for index, name in enumerate((FIRST, SECOND) if today.month == 12 else (FIRST,)):
            lacking = [p["funcionario"] for p in bonus["pessoas"] if p["parcelas"][index]["situacao"] in (NO_PAYSLIP, WAITING)]
            deadline = bonus["prazos"][name]
            if lacking and stored:
                alert("aviso", f"13º: {name} {'venceu' if deadline < today else 'vence'} em {deadline:%d/%m/%Y}",
                      f"Sem holerite guardado: {_names(lacking)}", f"decimo&ano={today.year}")

    previous = f"{today.replace(day=1) - timedelta(days=1):%Y-%m}"
    if today.day >= 5 and any(p["tipo"] == PAYMENT for p in stored):  # nos primeiros dias a folha ainda está sendo feita
        without = [p["nome"] for p in payslips.without_payslip(previous)]
        if without:
            alert("aviso", f"Faltam holerites de {month_name(previous)}", _names(without), f"holerites&mes={previous}")

    unpaid = [p["funcionario"] for p in closed["pessoas"] if p["pagamento"]["situacao"] == "falta"]
    if unpaid:
        alert("aviso", f"Prestação de Serviço: falta pagar {len(unpaid)} pessoa{'s' if len(unpaid) > 1 else ''}",
              f"Período de {closed['nome']}, fechado em {closed['fim']:%d/%m/%Y}: {_names(unpaid)}", f"horas&mes={closed['mes']}")
    no_value = sorted({h["funcionario"] for h in rows(overtime.SHEET) if not h["diaria"]})
    if no_value:
        alert("aviso", "Prestação de Serviço sem valor", f"Falta a diária ou o salário no cadastro: {_names(no_value)}", "cadastro")
    gaps = [p["nome"] for p in people if p["falta"]]
    if gaps:
        alert("info", f"{len(gaps)} cadastro{'s' if len(gaps) > 1 else ''} incompleto{'s' if len(gaps) > 1 else ''}", _names(gaps), "cadastro")
    return alerts


def overview() -> dict:
    today = date.today()
    everyone = registry.employees()
    active = [e for e in everyone if e["situacao"] == "Ativo"]
    series = _series(today)
    # a folha mais nova que já chegou: o 13º e as férias aparecem antes dela, num mês que ainda não fechou
    latest = next((s for kind in (PAYMENT, None) for s in reversed(series) if (s["tipos"].get(kind) if kind else s["folha"])), None)
    before = series[series.index(latest) - 1] if latest and series.index(latest) else None
    pending = [p for p in rows(payslips.SHEET) if p["status"] == PENDING]
    current = rules.period_of(today)
    period, closed = (overtime.of_period(f"{rules.add_months(date.fromisoformat(f'{current}-01'), back):%Y-%m}") for back in (0, -1))
    return {"hoje": today, "funcionarios": {"ativos": len(active), "sairam": len(everyone) - len(active)},
            "folha": {"mes": latest["mes"], "total": latest["folha"], "anterior": before["folha"] if before else None} if latest else None,
            "a_pagar": {"quantidade": len(pending), "valor": rules.money(sum(p["valor"] or 0 for p in pending))},
            "servico": {key: period[key] for key in ("mes", "nome", "fim", "total")}, "avisos": _alerts(active, today, closed), "meses": series}


# --------------------------------------------------------------------------- ficha de uma pessoa


def card(id_: int) -> dict:
    """Tudo de um funcionário numa tela só."""
    employee = registry.public(get(id_, registry.SHEET))
    periods = sorted({rules.period_of(h["data"]) for h in overtime.stored() if h["funcionario_id"] == id_}, reverse=True)[:12]
    services = [{"mes": period["mes"], "nome": period["nome"], **period["pessoas"][0]} for period in (overtime.of_period(m, id_) for m in periods)]
    return {"funcionario": employee, "holerites": payslips.search(employee_id=id_)["holerites"], "servicos": services,
            "ferias": vacation.periods(employee), "registros": registry.records_of(id_)}


# --------------------------------------------------------------------------- Gastos, Fechamento do mês e Relatórios


def for_spending() -> list[dict]:
    """A folha no formato da análise de Gastos: somada por tipo, mês, centro de custo e datas, sem o nome de ninguém.

    Quem vê os Gastos pode não ter permissão para ver os salários. O mês fica fora do nome porque Gastos soma por nome."""
    groups: dict[tuple, list[dict]] = {}
    for payslip in rows(payslips.SHEET):
        if not payslip.get("valor") or payslip["tipo"] not in SPENDING_NAMES:
            continue
        paid_on, stored_on = as_day(payslip.get("data_pagamento")), as_day(payslip.get("data_lancamento"))
        due = as_day(payslip.get("vencimento")) or paid_on or rules.month_bounds(payslip["competencia"])[1]
        groups.setdefault((payslip["tipo"], payslip.get("parcela") or "", payslip["competencia"], payslip.get("centro_custo") or "",
                           payslip["status"], due, paid_on, stored_on), []).append(payslip)
    result = []
    for (kind, installment, month, center, status, due, paid_on, stored_on), found in groups.items():
        value = rules.money(sum(p["valor"] for p in found))
        detail = " · ".join(filter(None, (installment, month_name(month), f"{len(found)} holerite{'s' if len(found) > 1 else ''}")))
        result.append({"id": min(p["id"] for p in found), "valor": value, "valor_pago": value if status == PAID else None,
                       "centro_custo": center, "status": status, "vencimento": due, "data_pagamento": paid_on,
                       "data_lancamento": datetime.combine(stored_on, datetime.min.time()) if stored_on else None,
                       "beneficiario": SPENDING_NAMES[kind], "descricao": detail, "numero_documento": detail,
                       "comprovante": "", "comprovante_nome": "", "pago_por": "", "competencia": month, "quantidade": len(found)})
    return sorted(result, key=lambda r: (r["vencimento"], r["id"]))
