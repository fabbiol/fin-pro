"""Férias: os períodos de cada um, quanto falta tirar, o prazo, a marcação e uma estimativa do valor.

* O período começa na admissão e se repete a cada ano. Quem tem mais de um ano de casa precisa informar, uma vez, desde
  quando as férias estão em aberto: o sistema não sabe o que foi tirado antes de ele existir e não acusa férias vencidas à toa.
* O que a lei proíbe por conta (dias a mais do que o direito, vender mais de 1/3, datas em cima de outras) é recusado.
* O que depende de acordo ou de prazo (dia do início, partes menores que o mínimo, prazo vencido) vira aviso e não trava.
"""

from __future__ import annotations

from datetime import date, timedelta

from . import labor_rules as rules
from . import registry
from .base import EmployeeError, add, as_day, change, get, lock, remove, rows, text, write

SHEET = "ferias"
SOON = 90  # dias antes do prazo em que o aviso aparece
FORMING, OPEN, NEAR, OVERDUE, BOOKED, DONE, UNKNOWN = "Em formação", "A tirar", "Vence logo", "Vencida", "Marcada", "Tirada", "A informar"


def entries_of(employee_id: int, everyone: list[dict] | None = None) -> list[dict]:
    mine = [v for v in (rows(SHEET) if everyone is None else everyone) if v["funcionario_id"] == employee_id]
    return sorted(mine, key=lambda v: as_day(v.get("data_inicio")) or date.min)


def _used(entries: list[dict]) -> tuple[int, int]:
    return sum(v.get("dias") or 0 for v in entries), sum(v.get("dias_vendidos") or 0 for v in entries)


def periods(employee: dict, entries: list[dict] | None = None, today: date | None = None) -> list[dict]:
    """Os períodos de férias da pessoa, do mais antigo em aberto ao que está se formando agora."""
    admission, today = as_day(employee.get("admissao")), today or date.today()
    if admission is None:
        return []
    entries = entries_of(employee["id"]) if entries is None else entries
    departure = as_day(employee.get("desligamento"))
    since = registry.open_since(employee)
    result = []
    for start, end, limit in rules.acquisition_periods(admission, min(today, departure or today)):
        mine = [v for v in entries if as_day(v.get("periodo_inicio")) == start]
        if not mine and since and start < since:
            continue  # tiradas antes de o Fin Pro controlar as férias
        absences = max((v.get("faltas") or 0 for v in mine), default=0)
        right, (taken, sold) = rules.vacation_days(absences), _used(mine)
        balance, forming = max(0, right - taken - sold), end >= today
        if balance == 0 or (since and start < since):
            status = BOOKED if any(as_day(v["data_fim"]) >= today for v in mine) else DONE
        elif forming:
            status = FORMING
        elif since is None:
            status = UNKNOWN
        else:
            status = OVERDUE if limit < today else NEAR if (limit - today).days <= SOON else OPEN
        result.append({"inicio": start, "fim": end, "limite": limit, "faltas": absences, "direito": right, "tirados": taken,
                       "vendidos": sold, "saldo": balance, "situacao": status, "dias_para_o_limite": (limit - today).days,
                       "avos": rules.worked_twelfths(start, today) if forming else 12,
                       # último dia para começar e ainda tirar tudo dentro do prazo
                       "comecar_ate": limit - timedelta(days=balance - 1) if balance else None, "marcadas": mine})
    unknown = [p for p in result if p["situacao"] == UNKNOWN and not p["marcadas"]]
    return [p for p in result if p not in unknown[:-1]]  # vários períodos sem informação: basta mostrar o último


def overtime_average(employee_id: int, first: date, last: date) -> float:
    """Média por mês das horas extras do período de 12 meses: entra na conta das férias (CLT, art. 142) e do 13º."""
    total = sum(h.get("valor") or 0 for h in rows("horas")
                if h["funcionario_id"] == employee_id and first <= (as_day(h.get("data")) or date.min) <= last)
    return rules.money(total / 12)


def estimate(employee: dict, period_start: date, days: int, sold: int) -> dict | None:
    """Quanto devem dar as férias, antes dos descontos: salário e média das horas extras, mais 1/3, mais os dias vendidos."""
    if not employee.get("salario"):
        return None
    average = overtime_average(employee["id"], period_start, rules.add_months(period_start, 12) - timedelta(days=1))
    per_day = (employee["salario"] + average) / 30
    rest, extra = rules.money(per_day * days), rules.money(per_day * sold)
    return {"base": rules.money(employee["salario"] + average), "media_horas": average, "descanso": rest, "vendidos": extra,
            "terco": rules.money((rest + extra) / 3), "total": rules.money((rest + extra) * 4 / 3)}


# --------------------------------------------------------------------------- marcar as férias


def prepare(data: dict, employee: dict, entries: list[dict], id_: int | None = None) -> tuple[dict, list[str]]:
    """Confere as férias que vão ser marcadas. Devolve ``(campos para gravar, avisos)``.

    ``entries``: as férias já marcadas da pessoa; ``id_``: a que está sendo editada."""
    admission, departure = as_day(employee.get("admissao")), as_day(employee.get("desligamento"))
    if admission is None:
        raise EmployeeError(422, "sem_admissao", "Informe a data de admissão no cadastro antes de marcar as férias.")
    start, days = as_day(data.get("data_inicio")), data.get("dias") or 0
    sold, absences = data.get("dias_vendidos") or 0, data.get("faltas") or 0
    if start is None or days < 1:
        raise EmployeeError(422, "ferias_incompletas", "Informe o dia em que as férias começam e quantos dias são.")
    known = rules.acquisition_periods(admission, max(start, date.today()))
    period = next((p for p in known if p[0] == as_day(data.get("periodo_inicio"))), None)
    if period is None:
        raise EmployeeError(422, "periodo_invalido", "Escolha na lista o período a que estas férias se referem.")
    end = start + timedelta(days=days - 1)
    if departure and end > departure:
        raise EmployeeError(422, "depois_da_saida", "As férias passam da data de saída desta pessoa.")
    others = [v for v in entries if v["id"] != id_]
    clash = next((v for v in others if as_day(v["data_inicio"]) <= end and as_day(v["data_fim"]) >= start), None)
    if clash:
        raise EmployeeError(409, "ferias_em_cima", f"Já há férias marcadas de {as_day(clash['data_inicio']):%d/%m/%Y} a "
                            f"{as_day(clash['data_fim']):%d/%m/%Y}.")
    same = [v for v in others if as_day(v["periodo_inicio"]) == period[0]]
    right, (taken, already_sold) = rules.vacation_days(absences), _used(same)
    if taken + already_sold + days + sold > right:
        left = max(0, right - taken - already_sold)
        raise EmployeeError(422, "dias_demais", f"Neste período {'resta 1 dia' if left == 1 else f'restam {left} dias'} de férias"
                            + (f" (o direito é de {right} dias, com {absences} faltas)." if right < rules.FULL_VACATION else "."))
    if already_sold + sold > right // 3:
        raise EmployeeError(422, "venda_demais", f"Dá para vender no máximo 1/3 das férias: {right // 3} dias neste período.")

    parts, left = [*(v.get("dias") or 0 for v in same), days], right - taken - already_sold - days - sold
    warnings = []
    if len(parts) > 3:
        warnings.append("As férias podem ser divididas em até 3 partes.")
    if days < 5:
        warnings.append("Cada parte das férias precisa ter pelo menos 5 dias.")
    if (len(parts) > 1 or left) and max(parts) < 14 and left < 14:
        warnings.append("Uma das partes das férias precisa ter pelo menos 14 dias.")
    elif 0 < left < 5:
        warnings.append(f"{'Sobraria 1 dia' if left == 1 else f'Sobrariam {left} dias'}, menos que o mínimo de 5 por parte.")
    reason = rules.bad_vacation_start(start)
    if reason:
        warnings.append(f"Pela lei, {reason}.")
    if start <= period[1]:
        warnings.append(f"Este período só se completa em {period[1]:%d/%m/%Y}: seriam férias antecipadas.")
    elif end > period[2]:
        warnings.append(f"O prazo deste período é {period[2]:%d/%m/%Y}: os dias depois dele são pagos em dobro.")
    if start > date.today() and (start - date.today()).days < 30:
        warnings.append("O aviso de férias deve ser entregue com 30 dias de antecedência.")
    return {"periodo_inicio": period[0], "periodo_fim": period[1], "faltas": absences, "data_inicio": start, "data_fim": end, "dias": days,
            "dias_vendidos": sold, "observacoes": text(data.get("observacoes"), 300)}, warnings


def pay_until(start: date) -> date:
    """Último dia para pagar as férias: 2 dias antes de elas começarem (CLT, art. 145), num dia em que o banco paga."""
    return rules.previous_business_day(start - timedelta(days=2))


def operations(fields: dict, employee: dict, entries: list[dict], id_: int | None = None) -> list[dict]:
    """O que gravar: as férias e, se as faltas mudaram, as outras partes do mesmo período (o direito é um só)."""
    fields = {**fields, "funcionario_id": employee["id"], "funcionario": employee["nome"]}
    others = [change(SHEET, v["id"], {"faltas": fields["faltas"]}) for v in entries
              if v["id"] != id_ and as_day(v["periodo_inicio"]) == fields["periodo_inicio"] and (v.get("faltas") or 0) != fields["faltas"]]
    return [add(SHEET, fields) if id_ is None else change(SHEET, id_, fields), *others]


def save(data: dict, user: str, id_: int | None = None, only_check: bool = False) -> dict:
    """Marca (ou altera) as férias. ``only_check``: só confere e calcula, para a tela avisar antes de gravar."""
    with lock:
        current = get(id_, SHEET) if id_ else {}
        merged = {**current, **data}
        employee = get(merged.get("funcionario_id"), "funcionarios")
        entries = entries_of(employee["id"])
        fields, warnings = prepare(merged, employee, entries, id_)
        result = {"avisos": warnings, "estimativa": estimate(employee, fields["periodo_inicio"], fields["dias"], fields["dias_vendidos"]),
                  "data_fim": fields["data_fim"], "retorno": fields["data_fim"] + timedelta(days=1),
                  "aviso_ate": fields["data_inicio"] - timedelta(days=30),
                  "pagar_ate": pay_until(fields["data_inicio"])}
        if not only_check:
            result["ferias"] = write(operations(fields, employee, entries, id_), user)[0]
        return result


def delete(id_: int, user: str) -> dict:
    with lock:
        get(id_, SHEET)
        return write([remove(SHEET, id_)], user)[0]


# --------------------------------------------------------------------------- lista da tela


def overview() -> dict:
    """As férias de quem trabalha na empresa, com o que está marcado e o que precisa de atenção primeiro."""
    everyone, today = rows(SHEET), date.today()
    people = []
    for employee in registry.employees():
        if employee["situacao"] != "Ativo":
            continue
        entries = entries_of(employee["id"], everyone)
        mine = periods(employee, entries, today)
        people.append({"funcionario_id": employee["id"], "funcionario": employee["nome"], "cargo": employee.get("cargo") or "",
                       "admissao": as_day(employee.get("admissao")), "periodos": mine,
                       "desde_opcoes": [start for start, _, _ in rules.acquisition_periods(as_day(employee["admissao"]), today)]
                       if employee.get("admissao") else [],
                       "precisa_informar": "ferias_desde" in employee["falta"]})
    order = {OVERDUE: 0, NEAR: 1, UNKNOWN: 2, OPEN: 3, FORMING: 4, BOOKED: 5, DONE: 6}
    people.sort(key=lambda p: (min((order[x["situacao"]] for x in p["periodos"]), default=7),
                               min((x["limite"] for x in p["periodos"] if x["saldo"]), default=date.max), registry.plain(p["funcionario"])))
    schedule = [{**v, "situacao": "Em férias" if as_day(v["data_inicio"]) <= today else "Marcada", "pagar_ate": pay_until(as_day(v["data_inicio"]))}
                for v in sorted(everyone, key=lambda v: as_day(v["data_inicio"]) or date.min) if (as_day(v["data_fim"]) or date.min) >= today]
    return {"pessoas": people, "agenda": schedule}
