"""O 13º do ano, o resumo da aba (números, avisos e os últimos 12 meses) e a folha somada para Gastos e o Fechamento."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

from ..caixa.servico import moeda
from . import labor_rules as rules
from . import advances, overtime, payments, payslips, registry, vacation
from .base import as_day, get, month_name, rows, service_center
from .models import (
    ADVANCE, INSTALLMENTS, LOAN, OVERTIME, PAID, PAYMENT, PAYSLIP_TYPES, PENDING, REGISTERED, TERMINATION, THIRTEENTH, VACATION,
)
from .payslip_reader import plain

FIRST, SECOND, WHOLE = INSTALLMENTS
# a Prestação de Serviço fica de fora: em Gastos conta o Pix (ou o Caixa) em que ela foi paga
SPENDING_NAMES = {PAYMENT: "Folha de pagamento", VACATION: "Férias", THIRTEENTH: "13º salário", ADVANCE: "Adiantamento de salário",
                  TERMINATION: "Rescisão", LOAN: "Vales e empréstimos"}
NO_PAYSLIP, WAITING = "Sem holerite", "Aguardando"  # parcela do 13º que ainda não tem holerite: depois e antes do prazo
SOON = 7  # dias antes de um prazo em que ele entra nos avisos


def _days(number: int) -> str:
    return f"{number} dia{'s' if number != 1 else ''}"


def _names(people: list[str], limit: int = 4) -> str:
    return ", ".join(people[:limit]) + (f" e mais {len(people) - limit}" if len(people) > limit else "")


# --------------------------------------------------------------------------- 13º salário


def _sum(slips: list[dict], name: str) -> float:
    return rules.money(sum(p.get(name) or 0 for p in slips))


def _advance_in(payslip: dict) -> float:
    """A 1ª parcela que o holerite da 2ª mostra como desconto ("13o. SALARIO (1a. PARCELA)")."""
    items = [(plain(item["descricao"]), item["desconto"] or 0) for item in payslips.items_from_text(payslip.get("itens"))]
    return sum(value for name, value in items if "13" in name and re.search(r"parc|adiant", name))


def _counted(gross: float, slips: list[dict], twelfths: int) -> int:
    """Quantos meses a contabilidade contou, pelo valor do holerite: quem ficou afastado tem menos do que diz o cadastro."""
    base = next((p["salario_base"] for p in slips if p.get("salario_base")), None)
    return min(twelfths, round(12 * gross / base)) if base else twelfths


def _in_termination(slips: list[dict], twelfths: int, advance: float) -> dict | None:
    """O 13º que veio na rescisão, pelos itens dela. ``advance``: a 1ª parcela, se já tinha sido paga. ``None`` = não há 13º nela."""
    items = [(plain(item["descricao"]), item) for p in slips for item in payslips.items_from_text(p.get("itens"))]
    items = [(name, item) for name, item in items if re.search(r"\b13(?:o|\b)|decimo terceiro", name) and "feria" not in name]
    gross = rules.money(sum(item["vencimento"] or 0 for _, item in items))
    if not gross:
        return None

    def discount(pattern: str) -> float:
        return rules.money(sum(item["desconto"] or 0 for name, item in items if re.search(pattern, name)))

    inss, irrf = discount(r"inss|previd"), discount(r"irrf|imposto|\bir\b")
    returned, base = discount(r"parc|adiant") or advance, next((p["salario_base"] for p in slips if p.get("salario_base")), None)
    return {"estimado": False, "avos": min(12, round(12 * gross / base)) if base else twelfths,  # o aviso indenizado também conta meses
            "total": gross, "inss": inss, "irrf": irrf, "outros": 0.0, "primeira": returned or None,
            "segunda": max(0.0, rules.money(gross - returned - inss - irrf))}


def _bonus(employee: dict, twelfths: int, at_once: bool, first: list[dict], final: list[dict], year: int) -> dict:
    """A conta do 13º de uma pessoa, do valor inteiro ao líquido. ``first`` e ``final``: os holerites da 1ª parcela e da última.
    ``at_once``: quem recebe de uma vez, porque saiu ou porque entrou depois da 1ª parcela.

    Com o holerite da última parcela, valem os números dele. Sem ele, é uma estimativa pelo salário e pelas tabelas do ano."""
    advance = _sum(first, "valor") if first else None
    if final and all(p.get("proventos") is not None for p in final):
        inss, irrf, net = (_sum(final, name) for name in ("inss", "irrf", "valor"))
        # o holerite da 2ª pode trazer o 13º inteiro, com a 1ª parcela como desconto, ou só a metade que faltava
        returned = rules.money(sum(map(_advance_in, final)))
        if not returned and advance and rules.money(_sum(final, "descontos") - inss - irrf) >= advance:
            returned = advance  # sem a lista dos itens: a 1ª parcela cabe nos outros descontos
        gross = rules.money(_sum(final, "proventos") + (0 if returned else advance or 0))
        others = max(0.0, rules.money(gross - (returned or advance or 0) - inss - irrf - net))
        return {"estimado": False, "avos": _counted(gross, final, twelfths), "total": gross, "inss": inss, "irrf": irrf,
                "outros": others, "primeira": advance if first else returned or None, "segunda": net}
    if first:
        # quem entrou durante o ano recebe a 1ª pelos meses até ali; só uma diferença maior quer dizer que ficou afastado
        shown = _counted(2 * advance, first, twelfths)
        twelfths = shown if twelfths - shown > 2 else twelfths
    result = {"estimado": True, "avos": twelfths, "total": None, "inss": None, "irrf": None, "outros": 0.0, "primeira": None, "segunda": None}
    if employee.get("salario"):
        gross = rules.money(employee["salario"] * twelfths / 12)
        half = advance if first else 0.0 if at_once else rules.cut(gross / 2)
        inss = rules.social_security(gross, year)
        irrf = rules.income_tax(gross, inss, year)
        result.update(total=gross, inss=inss, irrf=irrf, primeira=half, segunda=max(0.0, rules.money(gross - half - inss - irrf)))
    return result


def thirteenth(year: int) -> dict:
    """O 13º de cada um no ano, como no holerite: o valor inteiro, a 1ª parcela, o INSS, o imposto de renda e o líquido da 2ª."""
    first_day, last_day, today = date(year, 1, 1), date(year, 12, 31), date.today()
    everything, due = rows(payslips.SHEET), payslips.deadlines()
    stored = [p for p in everything if p["tipo"] == THIRTEENTH and (p["competencia"] or "").startswith(str(year))]
    deadlines = {FIRST: rules.thirteenth_deadline(year, 1), SECOND: rules.thirteenth_deadline(year, 2)}
    people = []
    for employee in registry.employees():
        mine = [p for p in stored if p["funcionario_id"] == employee["id"]]
        if not registry.worked_in(employee, first_day, last_day) or not (mine or registry.has(employee, THIRTEENTH)):
            continue
        admission, departure = as_day(employee.get("admissao")), as_day(employee.get("desligamento"))
        left = departure is not None and departure <= last_day
        twelfths = rules.thirteenth_twelfths(admission, departure, year)
        first, final = [p for p in mine if payslips.installment_of(p) == FIRST], [p for p in mine if payslips.installment_of(p) != FIRST]
        settled = left and not final  # o 13º foi acertado na rescisão, e não nas parcelas
        # a 1ª parcela é pelos meses até 30/11: quem entrou depois de 16/11 não tem nenhum e recebe tudo em dezembro
        late = twelfths > 0 and not rules.thirteenth_twelfths(admission, date(year, 11, 30), year)
        bonus = _bonus(employee, twelfths, left or late, first, final, year)
        if settled:
            slips = [p for p in everything if p["tipo"] == TERMINATION and p["funcionario_id"] == employee["id"]]
            bonus = _in_termination(slips, twelfths, _sum(first, "valor")) or bonus
        parts = []
        for name, slips, value in ((FIRST, first, bonus.pop("primeira")), (SECOND, final, bonus.pop("segunda"))):
            overdue = deadlines[name] < today
            real = _sum(slips, "valor") if slips else None if bonus["estimado"] else value
            if slips:
                paid = all(p["status"] == PAID for p in slips)
                status = "Paga" if paid else "Nada a pagar" if not real else "Atrasada" if overdue else "A pagar"
            elif settled:
                status = "Na rescisão"
            elif name == FIRST and (real or late or any(payslips.installment_of(p) == WHOLE for p in final)):
                status = "No holerite da 2ª" if real else WHOLE  # o último holerite já diz o que houve com a 1ª
            elif left or not twelfths:
                status = "Na rescisão" if left else "Sem direito"
            else:  # sem holerite não dá para dizer que não foi paga: pode ter sido, sem ninguém guardar aqui
                status = NO_PAYSLIP if overdue else WAITING
            parts.append({"parcela": name, "situacao": status, "valor": real, "estimativa": value if real is None else None,
                          "holerites": [p["id"] for p in slips]})
        people.append({"funcionario_id": employee["id"], "funcionario": employee["nome"], "sem_admissao": admission is None,
                       "saiu": departure if left else None, "na_rescisao": settled, **bonus, "parcelas": parts})
    # quem acertou tudo na rescisão fica fora dos totais: não há parcela para pagar
    staff, gone = [p for p in people if not p["na_rescisao"]], {p["funcionario_id"] for p in people if p["na_rescisao"]}
    totals = {name: _sum(staff, name) for name in ("total", "inss", "irrf", "outros")}
    for name, index in (("primeira", 0), ("segunda", 1)):
        totals[name] = rules.money(sum(p["parcelas"][index]["valor"] or p["parcelas"][index]["estimativa"] or 0 for p in staff))
    # os holerites guardados de cada parcela: a tela mostra, corrige e exclui daqui mesmo
    saved = [{"parcela": name, "holerites": [payslips.public(p, due) for p in stored if payslips.installment_of(p) == name]} for name in INSTALLMENTS]
    paid = {status: _sum([p for p in stored if p["status"] == status and p["funcionario_id"] not in gone], "valor") for status in (PAID, PENDING)}
    return {"ano": year, "tabelas": rules.tax_year(year), "prazos": deadlines, "pessoas": people,
            "guardados": [group for group in saved if group["holerites"]],
            "total": {**totals, "pessoas": len(staff), "na_rescisao": len(gone), "sem_salario": sum(p["total"] is None for p in staff),
                      "estimados": sum(p["estimado"] and bool(p["total"]) for p in people), "pago": paid[PAID], "a_pagar": paid[PENDING]}}


# --------------------------------------------------------------------------- resumo


def _series(today: date) -> list[dict]:
    """O custo dos últimos 12 meses por tipo: o líquido dos holerites, a Prestação de Serviço do período que fecha em cada mês e os vales."""
    months = [f"{rules.add_months(today.replace(day=1), -n):%Y-%m}" for n in range(11, -1, -1)]
    services = overtime.totals()
    values = {month: {**dict.fromkeys(PAYSLIP_TYPES, 0.0), OVERTIME: services.get(month, 0.0)} for month in months}
    for payslip in rows(payslips.SHEET):
        if payslip["competencia"] in values and payslip["tipo"] != OVERTIME:  # o recibo repete o que já foi somado das horas
            values[payslip["competencia"]][payslip["tipo"]] += payslip["valor"] or 0
    for advance in rows(advances.SHEET):  # o desconto dele já diminuiu o líquido do holerite
        month = f"{as_day(advance['data']):%Y-%m}"
        if month in values:
            values[month][ADVANCE] += advance["valor"]
    return [{"mes": month, "nome": month_name(month), "total": rules.money(sum(values[month].values())),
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

    waiting = payslips.received()
    proofs = sum(item["comprovante"] is not None for item in waiting)
    if len(waiting) > proofs:
        alert("aviso", "Chegou um holerite" if len(waiting) - proofs == 1 else f"Chegaram {len(waiting) - proofs} holerites",
              "Por e-mail ou Telegram. Confira para guardar.", "holerites")
    if proofs:
        alert("aviso", "Um comprovante espera conferência" if proofs == 1 else f"{proofs} comprovantes esperam conferência",
              "Confirme qual holerite foi pago para dar baixa.", "holerites")
    due = payslips.deadlines()
    stored = [payslips.public(p, due) for p in rows(payslips.SHEET)]
    free = vacation.overview()
    late = [p for p in stored if p["atrasado"]]
    if late:
        alert("erro", f"{len(late)} holerite{'s' if len(late) > 1 else ''} com o pagamento atrasado",
              _names(list(dict.fromkeys(p["funcionario"] for p in late))), "holerites&status=Pendente")
    trips = {v["holerite_id"] for v in free["agenda"]}  # as férias marcadas têm o aviso delas, mais abaixo
    soon = [p for p in stored if p["status"] == PENDING and p["valor"] and p["id"] not in trips
            and p["pagar_ate"] and 0 <= (p["pagar_ate"] - today).days <= SOON]
    for day in sorted({p["pagar_ate"] for p in soon}):
        chosen = [p for p in soon if p["pagar_ate"] == day]
        kinds = dict.fromkeys(f"{SPENDING_NAMES.get(p['tipo'], p['tipo'])} de {p['mes_nome']}" for p in chosen)
        alert("aviso", f"Pague até {day:%d/%m/%Y}: {len(chosen)} holerite{'s' if len(chosen) > 1 else ''}",
              f"{', '.join(kinds)} · {moeda(sum(p['valor'] for p in chosen))}", "holerites&status=Pendente")

    owed = advances.missed(advances.listing()["vales"])
    if owed:
        alert("aviso", f"{len(owed)} vale{'s não foram descontados' if len(owed) > 1 else ' não foi descontado'} no holerite",
              f"{_names(list(dict.fromkeys(a['funcionario'] for a in owed)))}. Fale com a contabilidade ou mude o mês do desconto.", "vales")
    twice = _counted_twice(stored)
    if twice:
        alert("aviso", f"{len(twice)} pagamento{'s podem' if len(twice) > 1 else ' pode'} estar duas vezes em Gastos",
              "O holerite já conta como gasto. Se for o mesmo pagamento, exclua o lançamento do Pix ou do Caixa: "
              + _names([name for _, name in twice]), "#/pix" if twice[0][0] == "Pix" else "#/caixa?aba=movimento")

    for level, status, title, detail in (
            ("erro", vacation.OVERDUE, "Férias vencidas: agora são pagas em dobro", lambda x: f"venceu em {x['limite']:%d/%m/%Y}"),
            ("erro", vacation.LATE, "Férias que já não cabem no prazo", lambda x: f"{_days(x['em_dobro'])} em dobro se começar amanhã"),
            ("aviso", vacation.NEAR, "Férias perto do prazo", lambda x: f"começar até {x['comecar_ate']:%d/%m/%Y}")):
        chosen = [f"{p['funcionario']} ({detail(x)})" for p in free["pessoas"] for x in p["periodos"] if x["situacao"] == status]
        if chosen:
            alert(level, title, _names(chosen), "ferias")
    notices = [f"{v['funcionario']} ({'até' if v['aviso_ate'] >= today else 'era até'} {v['aviso_ate']:%d/%m/%Y})" for v in free["agenda"]
               if v["aviso_ate"] and v["situacao"] == "Marcada" and not (v["aviso_entregue"] or v["holerite_id"])
               and (v["aviso_ate"] - today).days <= SOON]
    if notices:
        alert("aviso", "Entregue o aviso de férias", f"{_names(notices)}. O aviso já está pronto para imprimir e assinar.", "ferias")
    paid = {p["id"] for p in stored if p["status"] == PAID}
    for trip in free["agenda"]:
        start = as_day(trip["data_inicio"])
        if 0 < (start - today).days <= 35 and trip["holerite_id"] not in paid:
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
            alert("aviso", f"Faltam holerites de {month_name(previous)}",
                  f"{_names(without)}. Quem não é registrado ou está afastado sai deste aviso quando você informa no cadastro.",
                  f"holerites&mes={previous}")

    unpaid = [p["funcionario"] for p in closed["pessoas"] if p["pagamento"]["situacao"] == "falta"]
    if unpaid:
        alert("aviso", f"Prestação de Serviço: falta pagar {len(unpaid)} pessoa{'s' if len(unpaid) > 1 else ''}",
              f"Período de {closed['nome']}, fechado em {closed['fim']:%d/%m/%Y}: {_names(unpaid)}", f"horas&mes={closed['mes']}")
    no_value = sorted({h["funcionario"] for h in rows(overtime.SHEET) if not h["diaria"]})
    if no_value:
        alert("aviso", "Prestação de Serviço sem valor", f"Falta a diária ou o salário no cadastro: {_names(no_value)}", "cadastro")
    raised = payslips.raises()
    if raised:
        alert("aviso", f"{len(raised)} salário{'s mudaram' if len(raised) > 1 else ' mudou'} no holerite, mas não no cadastro",
              f"{_names([r['nome'] for r in raised])}. Dá para atualizar todos de uma vez.", "cadastro")
    # em dezembro já vale olhar o mínimo que começa em janeiro
    year, minimum = rules.minimum_wage(today.year + (today.month == 12))
    below = [p["nome"] for p in people if p["vinculo"] == REGISTERED and p["salario"] and p["salario"] < minimum]
    if below:
        alert("aviso", f"{len(below)} salário{'s' if len(below) > 1 else ''} abaixo do mínimo de {year}",
              f"É {moeda(minimum)}, ou proporcional para quem trabalha menos horas: {_names(below)}. Confira também o piso da categoria.",
              "cadastro")
    gaps = [p["nome"] for p in people if p["falta"]]
    if gaps:
        alert("info", f"{len(gaps)} cadastro{'s' if len(gaps) > 1 else ''} incompleto{'s' if len(gaps) > 1 else ''}", _names(gaps), "cadastro")
    return alerts


def overview() -> dict:
    today = date.today()
    everyone = registry.employees()
    active = [e for e in everyone if e["situacao"] == "Ativo"]
    series = _series(today)
    # a folha mais nova que já chegou: o 13º e as férias aparecem antes dela, num mês que ainda não fechou. O salário é comparado
    # só com o salário do mês anterior; o que veio a mais no mês (13º, férias…) aparece à parte
    latest = next((s for s in reversed(series) if s["tipos"].get(PAYMENT)), None)
    before = series[series.index(latest) - 1] if latest and series.index(latest) else None
    payroll = latest and {
        "mes": latest["mes"], "total": latest["tipos"][PAYMENT], "anterior": before["tipos"].get(PAYMENT) if before else None,
        "outros": [{"tipo": kind, "valor": value} for kind, value in latest["tipos"].items() if kind not in (PAYMENT, OVERTIME)]}
    pending = [p for p in rows(payslips.SHEET) if p["status"] == PENDING]
    current = rules.period_of(today)
    period, closed = (overtime.of_period(f"{rules.add_months(date.fromisoformat(f'{current}-01'), back):%Y-%m}") for back in (0, -1))
    return {"hoje": today, "funcionarios": {"ativos": len(active), "sairam": len(everyone) - len(active)},
            "folha": payroll,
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


def paid_out() -> list[dict]:
    """O que conta em Gastos: os holerites e os vales, estes no formato de um holerite já pago. Os que estão em Pix ou no Caixa contam lá."""
    loans = [{**a, "tipo": LOAN, "parcela": "", "competencia": f"{as_day(a['data']):%Y-%m}", "status": PAID, "vencimento": a["data"],
              "data_pagamento": a["data"]} for a in advances.spent()]
    return [p for p in [*rows(payslips.SHEET), *loans] if p.get("valor") and p["tipo"] in SPENDING_NAMES]


def for_spending() -> list[dict]:
    """A folha no formato da análise de Gastos: somada por tipo, mês, centro de custo e datas, sem o nome de ninguém.

    Quem vê os Gastos pode não ter permissão para ver os salários. O mês fica fora do nome porque Gastos soma por nome."""
    groups: dict[tuple, list[dict]] = {}
    for payslip in paid_out():
        paid_on, stored_on = as_day(payslip.get("data_pagamento")), as_day(payslip.get("data_lancamento"))
        due = as_day(payslip.get("vencimento")) or paid_on or rules.month_bounds(payslip["competencia"])[1]
        groups.setdefault((payslip["tipo"], payslip.get("parcela") or "", payslip["competencia"], payslip.get("centro_custo") or "",
                           payslip["status"], due, paid_on, stored_on), []).append(payslip)
    result = []
    for (kind, installment, month, center, status, due, paid_on, stored_on), found in groups.items():
        value = rules.money(sum(p["valor"] for p in found))
        amount = f"{len(found)} {'vale' if kind == LOAN else 'holerite'}{'s' if len(found) > 1 else ''}"
        detail = " · ".join(filter(None, (installment, month_name(month), amount)))
        result.append({"id": min(p["id"] for p in found), "valor": value, "valor_pago": value if status == PAID else None,
                       "centro_custo": center, "status": status, "vencimento": due, "data_pagamento": paid_on,
                       "data_lancamento": datetime.combine(stored_on, datetime.min.time()) if stored_on else None,
                       "beneficiario": SPENDING_NAMES[kind], "descricao": detail, "numero_documento": detail,
                       "comprovante": "", "comprovante_nome": "", "pago_por": "", "competencia": month, "quantidade": len(found)})
    return sorted(result, key=lambda r: (r["vencimento"], r["id"]))
