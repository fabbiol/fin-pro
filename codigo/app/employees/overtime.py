"""Prestação de Serviço: as horas a mais (no almoço, no sábado…), pagas por diária.

* A conta: 8 horas valem 1 diária, e a diária é o salário ÷ 26 com 50% a mais, ou a combinada no cadastro. O total é
  arredondado uma vez só, com as horas do período somadas, como na planilha da empresa.
* O período fecha todo dia 20: "outubro/novembro" vai de 21/10 a 20/11 e é guardado pelo mês em que fecha ("2026-11").
* Cada lançamento guarda a diária de quando foi feito: um aumento de salário não muda o que já passou.
* Nada daqui entra sozinho em Gastos. Lá conta o pagamento, lançado em Pix ou no Caixa no centro de custo próprio
  (``base.service_center``), e ``payments`` o procura para dizer quem já recebeu.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from .. import contexto as ctx
from . import labor_rules as rules
from . import payments, registry
from .base import EmployeeError, add, as_day, change, duration, get, lock, period_name, remove, rows, service_center, text, write
from .models import OVERTIME, PAID, PENDING
from .payslip_reader import plain
from .payslips import SHEET as PAYSLIPS
from .payslips import payment_of, same_as
from .payslips import public as public_payslip
from .reports import service_pdf

SHEET = "horas"
DAY_MINUTES = 24 * 60
OLD_NAME = "Horas extras"  # como a Prestação de Serviço se chamava quando a aba foi criada
TOLERANCE = 1.0  # em reais: quem paga pode ter arredondado o valor


def stored() -> list[dict]:
    """Os lançamentos, com a data e os minutos prontos para a conta. Os que perderam um dos dois no Excel não contam."""
    return [{**h, "data": as_day(h["data"]), "minutos": round(h["minutos"])} for h in rows(SHEET) if h["data"] and h["minutos"]]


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


# --------------------------------------------------------------------------- lançar


def _check(employee: dict | None, day: date | None, minutes) -> None:
    if employee is None:
        raise EmployeeError(422, "sem_funcionario", "Escolha o funcionário.")
    if day is None:
        raise EmployeeError(422, "sem_data", "Informe o dia.")
    if day > date.today():
        raise EmployeeError(422, "data_futura", "Este dia ainda não chegou. Lance as horas depois de feitas.")
    if not registry.is_active(employee, day):
        raise EmployeeError(422, "fora_da_empresa", f"{employee['nome']} não trabalhava na empresa em {day:%d/%m/%Y}. Confira a data ou o cadastro.")
    if not minutes or not 0 < minutes <= DAY_MINUTES:
        raise EmployeeError(422, "horas_invalidas", "Informe quantas horas foram feitas (até 24 horas no dia).")


def _check_day(entry: dict, others: list[dict], confirmed: bool) -> None:
    """``others``: os outros lançamentos da pessoa no mesmo dia."""
    if sum(h["minutos"] for h in others) + entry["minutos"] > DAY_MINUTES:
        raise EmployeeError(422, "horas_demais", f"{entry['funcionario']} passa de 24 horas em {entry['data']:%d/%m/%Y}.")
    # as mesmas horas com motivos diferentes (almoço e depois do expediente) são dois serviços; sem o motivo, pode ser engano
    twins = [h for h in others if h["minutos"] == entry["minutos"]
             and (not h["observacoes"] or not entry["observacoes"] or plain(h["observacoes"]) == plain(entry["observacoes"]))]
    if twins and not confirmed:
        raise EmployeeError(409, "horas_repetidas", f"{entry['funcionario']} já tem {duration(entry['minutos'])} em {entry['data']:%d/%m/%Y}.")


def save(lines: list[dict], removed: list[int], user: str, confirmed: bool = False) -> dict:
    """Grava de uma vez as linhas da tela, de qualquer pessoa e dia. Se uma tiver problema, nada é gravado.

    ``lines``: ``{id (se já estava guardada), funcionario_id, data, minutos, observacoes}``; ``removed``: as que saíram da tela."""
    with lock:
        people, after = registry.by_id(), {h["id"]: h for h in stored()}
        if any(id_ not in after for id_ in [*removed, *(line["id"] for line in lines if line.get("id"))]):
            raise EmployeeError(409, "mudou", "Alguém mudou estas horas agora há pouco. Atualize a página e confira.")
        removed = set(removed)
        operations = [remove(SHEET, id_) for id_ in removed]
        for id_ in removed:
            del after[id_]
        center, problems, changed = service_center(), [], {}
        for index, line in enumerate(lines):
            employee, day, minutes, current = people.get(line.get("funcionario_id")), line.get("data"), line.get("minutos"), after.get(line.get("id"))
            try:
                _check(employee, day, minutes)
            except EmployeeError as exc:
                problems.append({"indice": index, "codigo": exc.codigo, "mensagem": str(exc)})
                continue
            fields = {"funcionario_id": employee["id"], "funcionario": employee["nome"], "data": day, "minutos": minutes,
                      "observacoes": text(line.get("observacoes"), 300)}
            if current is None or current["funcionario_id"] != employee["id"] or not current["diaria"]:
                fields["diaria"] = registry.daily_of(employee)
            if current is None:
                operations.append(add(SHEET, {**fields, "centro_custo": center}))
            elif any(current[name] != value for name, value in fields.items()):
                operations.append(change(SHEET, current["id"], fields))
            else:
                continue
            key = line.get("id") or f"linha {index}"
            after[key] = {**(current or {}), **fields}
            changed[key] = index
        for key, index in changed.items():  # com tudo montado: o que passou do dia ou ficou igual a outro lançamento
            entry = after[key]
            try:
                _check_day(entry, [h for other, h in after.items() if other != key and h["funcionario_id"] == entry["funcionario_id"]
                                   and h["data"] == entry["data"]], confirmed)
            except EmployeeError as exc:
                problems.append({"indice": index, "codigo": exc.codigo, "mensagem": str(exc)})
        if problems:
            only_twins = all(p["codigo"] == "horas_repetidas" for p in problems)
            raise EmployeeError(409 if only_twins else 422, "horas_repetidas" if only_twins else "conferir_linhas",
                                problems[0]["mensagem"] if len(problems) == 1 else "Confira as linhas marcadas. Nada foi guardado ainda.",
                                linhas=problems)
        _own_center()
        write(operations, user)
        return {"gravados": len(changed), "excluidos": len(removed)}


def delete(id_: int, user: str) -> dict:
    with lock:
        get(id_, SHEET)
        return write([remove(SHEET, id_)], user)[0]


# --------------------------------------------------------------------------- o período


def _sums(entries: list[dict]) -> list[dict]:
    """As horas de cada pessoa em diárias e em reais. Se a diária mudou no meio do período, cada valor vira uma parte da conta."""
    people: dict[int, dict] = {}
    for entry in entries:
        person = people.setdefault(entry["funcionario_id"], {"funcionario_id": entry["funcionario_id"], "funcionario": entry["funcionario"],
                                                             "minutos": 0, "datas": set(), "partes": defaultdict(int)})
        person["minutos"] += entry["minutos"]
        person["datas"].add(entry["data"])
        person["partes"][entry["diaria"]] += entry["minutos"]
    for person in people.values():
        parts = [{"diaria": daily, "minutos": minutes, "horas": duration(minutes), "diarias": rules.service_days(minutes),
                  "valor": rules.service_value(minutes, daily) if daily else None} for daily, minutes in person["partes"].items()]
        person.update(horas=duration(person["minutos"]), diarias=rules.service_days(person["minutos"]), datas=len(person["datas"]),
                      partes=parts, sem_valor=None in person["partes"], total=rules.money(sum(part["valor"] or 0 for part in parts)))
    return sorted(people.values(), key=lambda p: plain(p["funcionario"]))


def totals() -> dict[str, float]:
    """O total de cada período, para o gráfico do Resumo."""
    periods = defaultdict(list)
    for entry in stored():
        periods[rules.period_of(entry["data"])].append(entry)
    return {period: rules.money(sum(p["total"] for p in _sums(entries))) for period, entries in periods.items()}


def of_period(period: str, employee_id: int | None = None) -> dict:
    """O período como a tela, o Excel e os recibos mostram: cada lançamento, o total de cada pessoa e quem já recebeu."""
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
        person["cpf"] = everyone.get(person["funcionario_id"], {}).get("cpf") or ""
        person["pix"] = keys.get(plain(person["funcionario"]))
    minutes = sum(p["minutos"] for p in people)
    paid_people = [p["pagamento"] for p in people if p["pagamento"]["situacao"] == "pago"]
    owed = [p for p in people if p["pagamento"]["situacao"] != "pago"]
    return {"mes": period, "nome": period_name(period), "inicio": first, "fim": last, "fechado": closed, "centro_custo": center,
            "feriados": {day.isoformat(): rules.holiday(day) for day in rules.days_between(first, last) if rules.holiday(day)},
            "pessoas": people, "lancamentos": [{**h, "horas": duration(h["minutos"])} for h in reversed(entries)],
            "total": {"pessoas": len(people), "minutos": minutes, "horas": duration(minutes), "diarias": rules.service_days(minutes),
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
                                else f"Falta o salário de {employee['nome']} no cadastro.")
            else:
                meta = ctx.holerites.salvar(service_pdf(data, [employee]), f"Prestação de Serviço {period} - {employee['nome']}.pdf")
                items = [f"Prestação de Serviço | {part['horas']} | {part['valor']:.2f} | " for part in person["partes"]]
                operations.append(add(PAYSLIPS, {**fields, **when, "valor": person["total"], "proventos": person["total"], "descontos": 0.0,
                                                 "itens": "\n".join(items), "centro_custo": data["centro_custo"],
                                                 "arquivo": ctx.holerites.caminho_relativo(meta["id"]), "arquivo_nome": meta["nome"],
                                                 "observacoes": "Recibo feito pelo Fin Pro"}))
        if problems:
            raise EmployeeError(409, "conferir_pagamentos", " ".join(problems))
        if not operations:
            raise EmployeeError(422, "sem_horas", "Não há horas lançadas neste período para as pessoas escolhidas.")
        return {"guardados": [public_payslip(p) for p in write(operations, user)]}
