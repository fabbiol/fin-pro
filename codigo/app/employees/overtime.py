"""Prestação de Serviço: as horas a mais (no almoço, no sábado…), pagas por diária, como na planilha da empresa.

* A planilha tem uma linha para cada pessoa e uma coluna para cada dia. As horas são somadas e divididas por 8: são os dias
  trabalhados. Dias × valor da diária = total, arredondado uma vez só, no fim.
* O valor da diária é o que se digita no resumo do período. Enquanto ninguém digita, vale o do cadastro ou a conta do salário
  (÷ 26, com 50% a mais).
* O período fecha todo dia 20: "outubro/novembro" vai de 21/10 a 20/11 e é guardado pelo mês em que fecha ("2026-11").
* Cada lançamento guarda a diária dele: um aumento não muda os períodos que já passaram.
* Num dia de folga trabalhado, a célula pode valer 100% a mais em vez de 50%. Quem escolhe é a pessoa, dia a dia: a tela só avisa.
* Nada daqui entra sozinho em Gastos. Lá conta o pagamento, lançado em Pix ou no Caixa no centro de custo próprio
  (``base.service_center``), e ``payments`` o procura para dizer quem já recebeu.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from .. import contexto as ctx
from . import labor_rules as rules
from . import payments, registry
from .base import EmployeeError, add, as_day, change, hours_text, lock, period_name, remove, rows, service_center, text, write
from .models import OVERTIME, PAID, PENDING
from .payslip_reader import plain
from .payslips import SHEET as PAYSLIPS
from .payslips import payment_of, same_as
from .payslips import public as public_payslip
from .reports import service_pdf

SHEET = "horas"
DAY_MINUTES = 24 * 60
USUAL, REST_DAY = 50, 100  # o adicional, em %: o de todo dia, que já está no valor da diária, e o do dia de folga
OLD_NAME = "Horas extras"  # como a Prestação de Serviço se chamava quando a aba foi criada
TOLERANCE = 1.0  # em reais: quem paga pode ter arredondado o valor


def stored() -> list[dict]:
    """Os lançamentos, com a data, os minutos e o adicional prontos para a conta. Os que perderam a data ou as horas não contam."""
    return [{**h, "data": as_day(h["data"]), "minutos": round(h["minutos"]), "adicional": REST_DAY if h["adicional"] == REST_DAY else USUAL}
            for h in rows(SHEET) if h["data"] and h["minutos"]]


def _own_center() -> str:
    """O centro de custo da Prestação de Serviço, criado na primeira vez."""
    name = service_center()
    if plain(name) not in {plain(c["nome"]) for c in ctx.planilha.listar_centros()}:
        ctx.planilha.salvar_centro(name, "Diárias: 8 horas valem 1 dia trabalhado", True, usuario="Fin Pro")
    return name


def prepare() -> None:
    """Ao abrir o sistema: cria o centro de custo próprio e passa para a diária o que foi guardado quando a conta era por hora.

    Pode repetir sem problema: depois da primeira vez, não sobra o que arrumar."""
    with lock:
        people = registry.by_id()
        if not people:
            return
        name = _own_center()
        operations = [change(PAYSLIPS, p["id"], {"tipo": OVERTIME, "centro_custo": name}) for p in rows(PAYSLIPS) if p["tipo"] == OLD_NAME]
        for entry in rows(SHEET):
            daily = entry["diaria"] or registry.daily_of(people.get(entry["funcionario_id"], {}))
            if (daily, entry["centro_custo"] or name) != (entry["diaria"], entry["centro_custo"]):
                operations.append(change(SHEET, entry["id"], {"diaria": daily, "centro_custo": entry["centro_custo"] or name}))
        write(operations, "Fin Pro")


# --------------------------------------------------------------------------- a planilha


def _check(employee: dict | None, day: date, minutes: int, first: date, last: date) -> None:
    if employee is None:
        raise EmployeeError(422, "sem_funcionario", "Esta pessoa não está mais no cadastro.")
    if not first <= day <= last:
        raise EmployeeError(422, "fora_do_periodo", f"{day:%d/%m/%Y} não é deste período.")
    if not 0 <= minutes <= DAY_MINUTES:
        raise EmployeeError(422, "horas_invalidas", "Um dia tem no máximo 24 horas.")
    if minutes and day > date.today():
        raise EmployeeError(422, "data_futura", "Este dia ainda não chegou. Lance as horas depois de feitas.")
    if minutes and not registry.is_active(employee, day):
        raise EmployeeError(422, "fora_da_empresa", f"{employee['nome']} não trabalhava na empresa em {day:%d/%m/%Y}. Confira o cadastro.")


def _reasons(entries: list[dict]) -> str:
    return ", ".join(dict.fromkeys(h["observacoes"] for h in entries if h["observacoes"]))


def _rate(employee: dict, entries: list[dict]) -> float | None:
    """A diária da pessoa no período: a que já está nas horas dele ou, sem horas, a do cadastro."""
    return next((h["diaria"] for h in reversed(entries) if h["diaria"]), None) or registry.daily_of(employee)


def save(period: str, cells: list[dict], dailies: list[dict], user: str) -> None:
    """Grava o que mudou na planilha do período. Se uma célula tiver problema, nada é gravado.

    ``cells``: ``{funcionario_id, data, minutos, antes, observacoes, adicional}``: o total da pessoa no dia (0 apaga). ``antes``
    são os minutos que a tela mostrava: se alguém mudou o dia enquanto isso, ninguém grava por cima. ``observacoes`` é o motivo;
    nele e no adicional, ``None`` deixa como está. ``dailies``: ``{funcionario_id, diaria}``, a do resumo (veja ``_change_daily``)."""
    with lock:
        people, (first, last), center = registry.by_id(), rules.period_bounds(period), service_center()
        before = {h["id"]: h for h in sorted(stored(), key=lambda h: (h["data"], h["id"]))}
        after = {id_: dict(h) for id_, h in before.items()}
        days, problems = defaultdict(list), []
        for entry in after.values():
            days[entry["funcionario_id"], entry["data"]].append(entry)
        for index, cell in enumerate(cells):
            employee, day, minutes = people.get(cell["funcionario_id"]), cell["data"], cell["minutos"]
            found = days[cell["funcionario_id"], day]
            known = sum(h["minutos"] for h in found)
            try:
                _check(employee, day, minutes, first, last)
                if known != cell["antes"]:
                    raise EmployeeError(409, "mudou", f"Outra pessoa mudou este dia para {hours_text(known)}. Confira e guarde de novo."
                                        if known else "Outra pessoa apagou as horas deste dia. Confira e guarde de novo.")
            except EmployeeError as exc:
                problems.append({"indice": index, "codigo": exc.codigo, "mensagem": str(exc)})
                continue
            fields = {"minutos": minutes, "observacoes": text(_reasons(found) if cell["observacoes"] is None else cell["observacoes"], 300),
                      "adicional": cell["adicional"] or (found[-1]["adicional"] if found else USUAL)}
            for extra in found[1 if minutes else 0:]:  # o dia lançado em partes vira uma célula só
                del after[extra["id"]]
            if minutes and found:
                found[0].update(fields)
            elif minutes:
                mine = [h for h in after.values() if h["funcionario_id"] == employee["id"] and first <= h["data"] <= last]
                after[f"nova {index}"] = {**fields, "funcionario_id": employee["id"], "funcionario": employee["nome"], "data": day,
                                          "diaria": _rate(employee, mine), "centro_custo": center}
        if problems:
            changed = all(problem["codigo"] == "mudou" for problem in problems)
            raise EmployeeError(409 if changed else 422, "mudou" if changed else "conferir_celulas",
                                "Nada foi guardado ainda. Confira as células marcadas.", celulas=problems)

        operations = []
        for item in dailies:
            if item["funcionario_id"] not in people:
                raise EmployeeError(422, "sem_funcionario", "Uma das pessoas não está mais no cadastro. Atualize a página.")
            operations += _change_daily(people[item["funcionario_id"]], item["diaria"], period, after)
        operations += [remove(SHEET, id_) for id_ in before if id_ not in after]
        for key, entry in after.items():
            fields = {name: value for name, value in entry.items() if key not in before or value != before[key][name]}
            if fields:
                operations.append(change(SHEET, key, fields) if key in before else add(SHEET, fields))
        _own_center()
        write(operations, user)


def _change_daily(employee: dict, daily: float, period: str, entries: dict) -> list[dict]:
    """Troca a diária da pessoa neste período e nos seguintes que ainda não foram pagos. Devolve a mudança do cadastro, se houver.

    Nos seguintes e no cadastro só muda a diária que era igual à deste período: um aumento já informado continua valendo."""
    fields = registry.clean({"diaria_fixa": daily}, employee)
    if not fields["diaria_fixa"]:
        raise EmployeeError(422, "diaria_fixa_invalido", f"Informe o valor da diária de {employee['nome']}.")
    first, last = rules.period_bounds(period)
    mine = [h for h in entries.values() if h["funcionario_id"] == employee["id"]]
    old = _rate(employee, [h for h in mine if first <= h["data"] <= last])
    following = {rules.period_of(h["data"]) for h in mine if h["data"] > last and h["diaria"] in (None, old)}
    unpaid = {p for p in following if not of_period(p, employee["id"])["pessoas"][0]["pagamento"]["ids"]}
    for entry in mine:
        if first <= entry["data"] <= last or (entry["diaria"] in (None, old) and rules.period_of(entry["data"]) in unpaid):
            entry["diaria"] = daily
    follows = period == rules.period_of(date.today()) or registry.daily_of(employee) in (None, old)
    return [change(registry.SHEET, employee["id"], fields)] if follows and employee.get("diaria_fixa") != daily else []


# --------------------------------------------------------------------------- o período


def _sums(entries: list[dict]) -> list[dict]:
    """As horas de cada pessoa em dias trabalhados e em reais. Os dias com outra diária ou com 100% viram outra parte da conta."""
    people: dict[int, dict] = {}
    for entry in entries:
        person = people.setdefault(entry["funcionario_id"], {"funcionario_id": entry["funcionario_id"], "funcionario": entry["funcionario"],
                                                             "minutos": 0, "diaria": None, "datas": set(), "partes": defaultdict(int)})
        person["minutos"] += entry["minutos"]
        person["diaria"] = entry["diaria"] or person["diaria"]
        person["datas"].add(entry["data"])
        person["partes"][entry["diaria"], entry["adicional"]] += entry["minutos"]
    for person in people.values():
        parts = []
        for (daily, extra), minutes in person["partes"].items():
            rate = rules.rest_day_rate(daily) if daily and extra == REST_DAY else daily
            parts.append({"diaria": rate, "adicional": extra, "minutos": minutes, "diarias": rules.service_days(minutes),
                          "valor": rules.service_value(minutes, rate) if rate else None})
        person.update(diarias=rules.service_days(person["minutos"]), datas=len(person["datas"]), partes=parts,
                      sem_valor=any(part["valor"] is None for part in parts), total=rules.money(sum(part["valor"] or 0 for part in parts)))
    return sorted(people.values(), key=lambda p: plain(p["funcionario"]))


def _days(entries: list[dict]) -> list[dict]:
    """Uma célula para cada pessoa e dia: o que foi lançado em partes no mesmo dia aparece somado."""
    days = defaultdict(list)
    for entry in entries:
        days[entry["funcionario_id"], entry["data"]].append(entry)
    return [{**found[-1], "minutos": sum(h["minutos"] for h in found), "observacoes": _reasons(found)} for found in days.values()]


def _team(first: date, last: date, everyone: dict[int, dict]) -> list[int]:
    """Quem aparece na planilha: quem tem horas neste período ou no anterior. Sem ninguém, quem trabalhava na empresa."""
    entries = stored()
    here = {h["funcionario_id"] for h in entries if first <= h["data"] <= last}
    lately = {h["funcionario_id"] for h in entries if rules.add_months(first, -1) <= h["data"] < first}
    working = {id_ for id_, employee in everyone.items() if registry.worked_in(employee, first, last)}
    return sorted(here | (lately & working) or working, key=lambda id_: plain(everyone[id_]["nome"]) if id_ in everyone else "")


def totals() -> dict[str, float]:
    """O total de cada período, para o gráfico do Resumo."""
    periods = defaultdict(list)
    for entry in stored():
        periods[rules.period_of(entry["data"])].append(entry)
    return {period: rules.money(sum(p["total"] for p in _sums(entries))) for period, entries in periods.items()}


def of_period(period: str, employee_id: int | None = None) -> dict:
    """O período como a tela, o Excel e os recibos mostram: as horas de cada dia, o total de cada pessoa e quem já recebeu."""
    first, last = rules.period_bounds(period)
    entries = sorted((h for h in stored() if first <= h["data"] <= last and employee_id in (None, h["funcionario_id"])),
                     key=lambda h: (h["data"], h["id"]))
    people, everyone, center, closed = _sums(entries), registry.by_id(), service_center(), last < date.today()
    paid = payments.of_service(period, people, everyone, center) if people else {}
    keys = payments.last_keys() if people else {}
    receipts = {p["funcionario_id"]: p for p in rows(PAYSLIPS) if p["tipo"] == OVERTIME and p["competencia"] == period and p["status"] == PAID}
    for person in people:
        payment, receipt = paid.get(person["funcionario_id"]), receipts.get(person["funcionario_id"])
        if receipt and not (payment and payment["situacao"] == "pago"):
            payment = {"situacao": "pago", "onde": "Recibo", "data": as_day(receipt["data_pagamento"]), "valor": receipt["valor"],
                       "ids": [receipt["id"]], "no_salario": []}
        payment = payment or {"situacao": "falta" if closed else "aberto", "onde": "", "data": None, "valor": 0.0, "ids": [], "no_salario": []}
        gap = rules.money(person["total"] - payment["valor"])
        # o que foi pago pode estar arredondado; diferença maior aparece na tela
        person["pagamento"] = {**payment, "diferenca": gap if payment["ids"] and abs(gap) > TOLERANCE else 0.0}
        employee = everyone.get(person["funcionario_id"], {})
        person["cpf"], person["pix"] = employee.get("cpf") or "", payments.key_of(employee, keys)
    minutes = sum(p["minutos"] for p in people)
    paid_people = [p["pagamento"] for p in people if p["pagamento"]["situacao"] == "pago"]
    owed = [p for p in people if p["pagamento"]["situacao"] != "pago"]
    return {"mes": period, "nome": period_name(period), "inicio": first, "fim": last, "fechado": closed, "centro_custo": center,
            "feriados": {day.isoformat(): rules.holiday(day) for day in rules.days_between(first, last) if rules.holiday(day)},
            "duas_folgas_desde": rules.TWO_REST_DAYS_SINCE,
            "equipe": _team(first, last, everyone), "pessoas": people, "lancamentos": _days(entries),
            "total": {"pessoas": len(people), "minutos": minutes, "diarias": rules.service_days(minutes),
                      "total": rules.money(sum(p["total"] for p in people)), "sem_valor": sum(p["sem_valor"] for p in people),
                      "pago": rules.money(sum(p["valor"] for p in paid_people)), "sem_pagamento": len(owed),
                      "falta": rules.money(sum(p["total"] for p in owed) + sum(max(p["diferenca"], 0) for p in paid_people))}}


def mark_paid(period: str, employee_ids: list[int], day: date, user: str) -> dict:
    """Marca quem já recebeu, quando o pagamento não aparece em Pix nem no Caixa: o recibo do período fica em Holerites."""
    with lock:
        when, people, slips = payment_of({"pago": True, "data": day}), registry.by_id(), rows(PAYSLIPS)
        operations, problems, data = [], [], of_period(period)
        for person in (p for p in data["pessoas"] if p["funcionario_id"] in employee_ids):
            employee = people[person["funcionario_id"]]
            fields = {"competencia": period, "tipo": OVERTIME, "parcela": "", "funcionario_id": employee["id"], "funcionario": employee["nome"]}
            known = same_as(fields, slips)
            if known and known["status"] == PENDING:
                operations.append(change(PAYSLIPS, known["id"], when))
            elif known or person["sem_valor"]:
                problems.append(f"{employee['nome']} já tem um recibo pago deste período em Holerites." if known
                                else f"Falta o valor da diária de {employee['nome']}.")
            else:
                meta = ctx.holerites.salvar(service_pdf(data, [employee]), f"Prestação de Serviço {period} - {employee['nome']}.pdf")
                items = [f"Prestação de Serviço{' com 100%' if part['adicional'] == REST_DAY else ''} | {hours_text(part['minutos'])} h | "
                         f"{part['valor']:.2f} | " for part in person["partes"]]
                operations.append(add(PAYSLIPS, {**fields, **when, "valor": person["total"], "proventos": person["total"], "descontos": 0.0,
                                                 "itens": "\n".join(items), "centro_custo": data["centro_custo"],
                                                 "arquivo": ctx.holerites.caminho_relativo(meta["id"]), "arquivo_nome": meta["nome"],
                                                 "observacoes": "Recibo feito pelo Fin Pro"}))
        if problems:
            raise EmployeeError(409, "conferir_pagamentos", " ".join(problems))
        if not operations:
            raise EmployeeError(422, "sem_horas", "Não há horas lançadas neste período para as pessoas escolhidas.")
        return {"guardados": [public_payslip(p) for p in write(operations, user)]}
