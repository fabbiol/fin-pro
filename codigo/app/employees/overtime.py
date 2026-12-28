"""Horas extras: o lançamento de cada dia, o total do mês e a conferência com o holerite.

* Lança-se por dia, só quando alguém faz hora a mais. Uma pessoa pode ter mais de uma linha no dia (adicionais diferentes).
* O adicional é escolhido pelo financeiro em cada lançamento; o sistema só sugere (50%, ou 100% em domingo e feriado).
* Cada lançamento guarda o valor da hora daquele dia: um aumento de salário não muda os meses que já passaram.
* As horas calculadas não entram sozinhas em Gastos: o que conta é o holerite. Dá para guardar o demonstrativo do mês como
  um holerite de horas extras, quando elas são pagas à parte.
"""

from __future__ import annotations

from datetime import date

from .. import contexto as ctx
from . import labor_rules as rules
from . import registry
from .base import EmployeeError, add, as_day, center, change, duration, get, lock, month_name, remove, rows, text, write
from .models import FIXED, OVERTIME, PAYMENT
from .payslips import SHEET as PAYSLIPS
from .payslips import overtime_paid, payment_of, same_as, summary
from .payslips import public as public_payslip
from .reports import overtime_pdf

SHEET = "horas"
DAY_MINUTES = 24 * 60
MAX_EXTRA = 500  # adicional, em %
TOLERANCE = 0.5  # diferença de centavos entre a nossa conta e a do holerite


def public(entry: dict) -> dict:
    day = as_day(entry.get("data"))
    return {**entry, "data": day, "horas": duration(entry.get("minutos")), "dia": rules.day_note(day) if day else ""}


# --------------------------------------------------------------------------- um dia


def of_day(day: date) -> dict:
    """O que já foi lançado no dia e quem trabalhava na empresa nele."""
    return {"data": day, "nota": rules.day_note(day), "sugestao": rules.suggested_extra(day),
            "funcionarios": [{"id": e["id"], "nome": e["nome"], "cargo": e.get("cargo") or "", "valor_hora": registry.hour_on(e, day)}
                             for e in registry.employees() if registry.is_active(e, day)],
            "lancamentos": [public(h) for h in rows(SHEET) if as_day(h.get("data")) == day]}


def _valued(employee: dict, day: date, minutes: int, extra: float, current: dict | None = None) -> dict:
    """O valor da hora e o do lançamento. Ao editar, a hora continua a de antes, a não ser que o dia novo tenha outro divisor."""
    hour = (current or {}).get("valor_hora")
    if hour and employee.get("tipo_hora") != FIXED:
        weekly = employee.get("jornada_semanal")
        if rules.monthly_hours(weekly, day) != rules.monthly_hours(weekly, as_day(current["data"])):
            hour = None
    hour = hour or registry.hour_on(employee, day)
    return {"valor_hora": hour, "valor": rules.overtime_value(minutes, hour, extra) if hour else None}


def _check(employee: dict | None, day: date, minutes, extra) -> None:
    if employee is None:
        raise EmployeeError(422, "sem_funcionario", "Escolha o funcionário.")
    if day > date.today():
        raise EmployeeError(422, "data_futura", "Este dia ainda não chegou. Lance as horas depois de feitas.")
    if not registry.is_active(employee, day):
        raise EmployeeError(422, "fora_da_empresa", f"{employee['nome']} não trabalhava na empresa nesse dia. Confira a data ou o cadastro.")
    if not minutes or not 0 < minutes <= DAY_MINUTES:
        raise EmployeeError(422, "horas_invalidas", "Informe quantas horas foram feitas (até 24 horas no dia).")
    if extra is None or not 0 <= extra <= MAX_EXTRA:
        raise EmployeeError(422, "adicional_invalido", f"Informe o adicional, de 0% a {MAX_EXTRA}%.")


def _check_day(entry: dict, others: list[dict], confirmed: bool) -> None:
    """``others``: os outros lançamentos do mesmo dia, de qualquer pessoa."""
    mine = [h for h in others if h["funcionario_id"] == entry["funcionario_id"]]
    if sum(h["minutos"] for h in mine) + entry["minutos"] > DAY_MINUTES:
        raise EmployeeError(422, "horas_demais", f"{entry['funcionario']} passa de 24 horas neste dia.")
    if not confirmed and any((h["minutos"], h["adicional"]) == (entry["minutos"], entry["adicional"]) for h in mine):
        raise EmployeeError(409, "horas_repetidas", f"{entry['funcionario']} já tem {duration(entry['minutos'])} com {entry['adicional']:g}% "
                            "neste dia.")


def _warnings(day: date, entries: list[dict]) -> list[str]:
    """Avisos sobre o dia inteiro, já com o que foi lançado. Não impedem de guardar."""
    notes, totals = [], {}
    for entry in entries:
        totals[entry["funcionario"]] = totals.get(entry["funcionario"], 0) + entry["minutos"]
        if entry["adicional"] < rules.WEEKDAY_EXTRA:
            notes.append(f"{entry['funcionario']}: a lei manda pagar pelo menos 50% a mais pela hora extra.")
        elif rules.is_rest_day(day) and entry["adicional"] < rules.REST_DAY_EXTRA:
            notes.append(f"{entry['funcionario']}: {rules.day_note(day).lower()} sem folga para compensar é pago em dobro (100%).")
    if day.weekday() < 5 and not rules.is_rest_day(day):
        notes += [f"{name}: {duration(minutes)} de hora extra no dia. O limite da lei é 2h por dia."
                  for name, minutes in totals.items() if minutes > rules.MAX_EXTRA_MINUTES_PER_DAY]
    return list(dict.fromkeys(notes))


def save_day(day: date, lines: list[dict], removed: list[int], user: str, confirmed: bool = False) -> dict:
    """Grava as horas de um dia, de uma ou várias pessoas. Se uma linha tiver problema, nada é gravado."""
    with lock:
        people = registry.by_id()
        kept = {h["id"]: h for h in rows(SHEET) if as_day(h.get("data")) == day}
        missing = [id_ for id_ in removed if id_ not in kept]
        if missing or any(line.get("id") and line["id"] not in kept for line in lines):
            raise EmployeeError(409, "mudou", "Alguém mudou as horas deste dia agora há pouco. Atualize a página e confira.")
        for id_ in removed:
            del kept[id_]
        operations, problems, after, changed = [remove(SHEET, id_) for id_ in removed], [], dict(kept), {}
        for index, line in enumerate(lines):
            employee, minutes, extra = people.get(line.get("funcionario_id")), line.get("minutos"), line.get("adicional")
            current = kept.get(line.get("id"))
            try:
                _check(employee, day, minutes, extra)
                old = {**current, "valor_hora": None} if current and current["funcionario_id"] != employee["id"] else current
                fields = {"data": day, "funcionario_id": employee["id"], "funcionario": employee["nome"], "minutos": minutes, "adicional": extra,
                          "observacoes": text(line.get("observacoes"), 300), **_valued(employee, day, minutes, extra, old)}
                key = line.get("id") or f"linha {index}"
                after[key] = fields
                if current is None:
                    operations.append(add(SHEET, fields))
                elif any((as_day(current[name]) if name == "data" else current.get(name)) != value for name, value in fields.items()):
                    operations.append(change(SHEET, line["id"], fields))
                else:
                    continue
                changed[key] = index
            except EmployeeError as exc:
                problems.append({"indice": index, "codigo": exc.codigo, "mensagem": str(exc)})
        for key, index in changed.items():  # com o dia inteiro montado: o que passou do dia ou ficou igual a outro lançamento
            try:
                _check_day(after[key], [entry for other, entry in after.items() if other != key], confirmed)
            except EmployeeError as exc:
                problems.append({"indice": index, "codigo": exc.codigo, "mensagem": str(exc)})
        if problems:
            only_twins = all(p["codigo"] == "horas_repetidas" for p in problems)
            raise EmployeeError(409 if only_twins else 422, "horas_repetidas" if only_twins else "conferir_linhas",
                                problems[0]["mensagem"] if len(problems) == 1 else "Confira as linhas marcadas. Nada foi guardado ainda.",
                                linhas=problems)
        write(operations, user)
        return {**of_day(day), "gravados": len(operations) - len(removed), "excluidos": len(removed),
                "avisos": _warnings(day, list(after.values()))}


def update(id_: int, data: dict, user: str) -> dict:
    """Corrige um lançamento pela lista do mês (dia, horas, adicional ou observação)."""
    with lock:
        current = get(id_, SHEET)
        employee = get(current["funcionario_id"], registry.SHEET)
        day = as_day(data.get("data")) or as_day(current["data"])
        minutes, extra = data.get("minutos", current["minutos"]), data.get("adicional", current["adicional"])
        _check(employee, day, minutes, extra)
        fields = {"data": day, "minutos": minutes, "adicional": extra, "observacoes": text(data.get("observacoes", current["observacoes"]), 300),
                  **_valued(employee, day, minutes, extra, current)}
        same_day = [h for h in rows(SHEET) if h["id"] != id_ and as_day(h["data"]) == day]
        only_note = (as_day(current["data"]), current["minutos"], current["adicional"]) == (day, minutes, extra)
        _check_day({**current, **fields}, same_day, only_note or bool(data.get("confirmado")))
        saved = write([change(SHEET, id_, fields)], user)[0]
        return {**public(saved), "avisos": _warnings(day, [*same_day, saved])}


def delete(id_: int, user: str) -> dict:
    with lock:
        get(id_, SHEET)
        return write([remove(SHEET, id_)], user)[0]


# --------------------------------------------------------------------------- o mês


def _compare(month: str, employee_id: int, hours: float, share: float) -> dict:
    """As horas calculadas aqui e as que o holerite pagou."""
    payslips = [p for p in rows(PAYSLIPS) if p["funcionario_id"] == employee_id and p["competencia"] == month and p["tipo"] in (PAYMENT, OVERTIME)]
    if not payslips:
        return {"situacao": "sem_holerite"}
    paid = [overtime_paid(p) for p in payslips]
    paid_hours, paid_share = rules.money(sum(p[0] for p in paid)), rules.money(sum(p[1] for p in paid))
    if not paid_hours and not any(p.get("itens") for p in payslips):
        return {"situacao": "sem_itens"}
    gap = rules.money(paid_hours + paid_share - hours - (share if paid_share else 0))
    return {"situacao": "nao_consta" if not paid_hours and hours else "confere" if abs(gap) <= TOLERANCE else "diferente",
            "horas": paid_hours, "descanso": paid_share, "diferenca": gap}


def of_month(month: str, employee_id: int | None = None) -> dict:
    """As horas do mês: cada lançamento e o total de cada pessoa, com o descanso semanal e a comparação com o holerite."""
    first, last = rules.month_bounds(month)
    registered = registry.by_id()
    entries = [h for h in rows(SHEET) if first <= (as_day(h.get("data")) or date.min) <= last
               and employee_id in (None, h["funcionario_id"])]
    entries.sort(key=lambda h: (as_day(h["data"]), h["id"]))
    people = {}
    for entry in entries:
        person = people.setdefault(entry["funcionario_id"], {
            "funcionario_id": entry["funcionario_id"], "funcionario": entry["funcionario"], "minutos": 0, "valor": 0.0, "dias": set(),
            "sem_valor": 0, "adicionais": {}, "valores": []})
        person["minutos"] += entry["minutos"]
        person["valor"] = rules.money(person["valor"] + (entry["valor"] or 0))
        person["dias"].add(as_day(entry["data"]))
        person["sem_valor"] += entry["valor"] is None
        person["valores"].append((as_day(entry["data"]), entry["valor"] or 0))
        part = person["adicionais"].setdefault(entry["adicional"], {"adicional": entry["adicional"], "minutos": 0, "valor": 0.0})
        part["minutos"] += entry["minutos"]
        part["valor"] = rules.money(part["valor"] + (entry["valor"] or 0))
    result = []
    for person in sorted(people.values(), key=lambda p: registry.plain(p["funcionario"])):
        share = rules.rest_share(person.pop("valores"))
        result.append({**person, "horas": duration(person["minutos"]), "dias": len(person["dias"]), "descanso": share,
                       "cpf": (registered.get(person["funcionario_id"]) or {}).get("cpf") or "",
                       "total": rules.money(person["valor"] + share),
                       "adicionais": [{**a, "horas": duration(a["minutos"])} for _, a in sorted(person["adicionais"].items())],
                       "holerite": _compare(month, person["funcionario_id"], person["valor"], share)})
    minutes = sum(p["minutos"] for p in result)
    return {"mes": month, "mes_nome": month_name(month), "lancamentos": [public(h) for h in reversed(entries)], "pessoas": result,
            "total": {"minutos": minutes, "horas": duration(minutes), "valor": rules.money(sum(p["valor"] for p in result)),
                      "descanso": rules.money(sum(p["descanso"] for p in result)), "total": rules.money(sum(p["total"] for p in result)),
                      "pessoas": len(result), "sem_valor": sum(p["sem_valor"] for p in result)}}


def save_as_payslips(month: str, employee_ids: list[int], payment: dict, with_share: bool, user: str) -> dict:
    """Guarda o demonstrativo do mês como holerite de "Horas extras", para quem recebe as horas à parte do salário."""
    with lock:
        when, people, stored = payment_of(payment), registry.by_id(), rows(PAYSLIPS)
        operations, problems, data = [], [], of_month(month)
        for index, person in enumerate(p for p in data["pessoas"] if p["funcionario_id"] in employee_ids):
            employee = people[person["funcionario_id"]]
            fields = {"competencia": month, "tipo": OVERTIME, "parcela": "", "funcionario_id": employee["id"], "funcionario": employee["nome"]}
            repeated = same_as(fields, stored)
            if repeated or person["sem_valor"]:
                problems.append({"indice": index, "funcionario": employee["nome"], **({"repetido": summary(repeated)} if repeated else {}),
                                 "mensagem": f"{employee['nome']} já tem um holerite de horas extras deste mês." if repeated
                                 else f"Falta o valor da hora de {employee['nome']} no cadastro."})
                continue
            value = person["total"] if with_share else person["valor"]
            items = [f"Horas extras {a['adicional']:g}% | {a['horas']} | {a['valor']:.2f} | " for a in person["adicionais"]]
            items += [f"Descanso semanal (DSR) sobre horas extras |  | {person['descanso']:.2f} | "] if with_share else []
            meta = ctx.holerites.salvar(overtime_pdf(data, employee, with_share), f"Horas extras {month} - {employee['nome']}.pdf")
            operations.append(add(PAYSLIPS, {**fields, **when, "valor": value, "proventos": value, "descontos": 0.0, "itens": "\n".join(items),
                                             "centro_custo": employee.get("centro_custo") or center(),
                                             "arquivo": ctx.holerites.caminho_relativo(meta["id"]), "arquivo_nome": meta["nome"],
                                             "observacoes": "Demonstrativo feito pelo Fin Pro"}))
        if problems:
            raise EmployeeError(409, "conferir_linhas", " ".join(p["mensagem"] for p in problems), linhas=problems)
        if not operations:
            raise EmployeeError(422, "sem_horas", "Não há horas extras lançadas neste mês para as pessoas escolhidas.")
        return {"guardados": [public_payslip(p) for p in write(operations, user)]}
