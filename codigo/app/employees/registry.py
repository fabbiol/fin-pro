"""Cadastro dos funcionários: dados, situação, valor da hora e o que ainda falta informar.

* A situação (Ativo ou Saiu) vem da data de saída, então não tem como ficar errada.
* O valor da hora é o do salário dividido pelas horas do mês (a lei muda esse número com o tempo) ou um valor fixo.
* Mudou o salário ou a hora? As horas já lançadas continuam com o valor de quando foram lançadas, a menos que a pessoa
  peça para recalcular a partir de um dia.
* Quem tem holerite, horas ou férias guardados não é excluído: informa-se a data de saída.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from ..boleto.texto import cnpj_valido
from ..pix import cpf_valido
from . import labor_rules as rules
from .base import EmployeeError, add, as_day, center, change, get, lock, remove, rows, text, write
from .models import BY_SALARY, FIXED
from .payslip_reader import plain

SHEET = "funcionarios"
CHILDREN = ("holerites", "horas", "ferias")
TEXTS = {"codigo": 20, "cargo": 80, "departamento": 60, "empregador": 120, "observacoes": 500}
LABELS = {"admissao": "a data de admissão", "salario": "o salário", "hora_fixa": "o valor da hora", "cpf": "o CPF",
          "ferias_desde": "desde quando as férias estão em aberto"}
MAX_SALARY = 1_000_000


# --------------------------------------------------------------------------- consultas


def is_active(employee: dict, day: date | None = None) -> bool:
    """Trabalha na empresa nesse dia? (sem data de admissão, vale só a de saída)"""
    day = day or date.today()
    admission, departure = as_day(employee.get("admissao")), as_day(employee.get("desligamento"))
    return (admission is None or admission <= day) and (departure is None or departure >= day)


def worked_in(employee: dict, first: date, last: date) -> bool:
    """Trabalhou em algum dia entre as duas datas?"""
    admission, departure = as_day(employee.get("admissao")), as_day(employee.get("desligamento"))
    return (admission is None or admission <= last) and (departure is None or departure >= first)


def hour_on(employee: dict, day: date) -> float | None:
    """Quanto vale a hora normal da pessoa nesse dia. ``None`` = falta o salário (ou o valor fixo) no cadastro."""
    if employee.get("tipo_hora") == FIXED:
        return employee.get("hora_fixa") or None
    return rules.hour_value(employee["salario"], employee.get("jornada_semanal"), day) if employee.get("salario") else None


def open_since(employee: dict) -> date | None:
    """Começo do período de férias mais antigo ainda em aberto. ``None`` = ninguém informou, e o sistema não supõe."""
    admission, informed = as_day(employee.get("admissao")), as_day(employee.get("ferias_desde"))
    if informed or admission is None:
        return informed
    return admission if rules.period_start(admission, 1) > date.today() else None  # menos de um ano de casa: é o primeiro


def missing(employee: dict) -> list[str]:
    """O que falta no cadastro para as contas de horas, férias e 13º saírem certas."""
    if not is_active(employee) and as_day(employee.get("desligamento")):
        return []
    gaps = [key for key in ("cpf", "admissao") if not employee.get(key)]
    if not hour_on(employee, date.today()):
        gaps.append("hora_fixa" if employee.get("tipo_hora") == FIXED else "salario")
    if employee.get("admissao") and open_since(employee) is None:
        gaps.append("ferias_desde")
    return gaps


def public(employee: dict) -> dict:
    """O funcionário como a tela mostra: com a situação, o valor da hora de hoje e o que falta informar."""
    departure = as_day(employee.get("desligamento"))
    gaps = missing(employee)
    return {**employee, "situacao": "Saiu" if departure and departure < date.today() else "Ativo",
            "valor_hora": hour_on(employee, date.today()), "horas_mes": rules.monthly_hours(employee.get("jornada_semanal"), date.today()),
            "falta": gaps, "falta_texto": [LABELS[key] for key in gaps]}


def employees() -> list[dict]:
    return sorted((public(e) for e in rows(SHEET)), key=lambda e: (e["situacao"] == "Saiu", plain(e["nome"])))


def by_id() -> dict[int, dict]:
    return {e["id"]: e for e in rows(SHEET)}


def find(cpf: str = "", name: str = "", code: str = "", people: list[dict] | None = None) -> tuple[dict | None, str]:
    """Acha a pessoa pelo CPF e, sem ele, pelo nome completo. Devolve ``(funcionário, como achou)``.

    Dois com o mesmo nome: o código desempata; se não desempatar, ninguém é escolhido (a pessoa decide na tela)."""
    people = rows(SHEET) if people is None else people
    digits, wanted = re.sub(r"\D", "", cpf or ""), plain(name)
    if digits:
        match = next((e for e in people if re.sub(r"\D", "", e.get("cpf") or "") == digits), None)
        if match:
            return match, "cpf"
    # nome igual, mas com outro CPF, é outra pessoa
    same = [e for e in people if wanted and plain(e["nome"]) == wanted and not (digits and e.get("cpf"))]
    if len(same) > 1 and code:
        same = [e for e in same if e.get("codigo") == code]
    return (same[0], "nome") if len(same) == 1 else (None, "")


# --------------------------------------------------------------------------- gravação


def clean(data: dict, current: dict | None = None) -> dict:
    """Confere os campos que vieram e devolve só o que vai ser gravado. ``current``: o cadastro que está sendo editado."""
    fields = {key: text(data[key], limit) for key, limit in TEXTS.items() if key in data}
    merged = {**(current or {}), **data}
    if "nome" in data or current is None:
        fields["nome"] = text(data.get("nome"))
        if len(fields["nome"]) < 3:
            raise EmployeeError(422, "nome_obrigatorio", "Informe o nome do funcionário.")
    if "cpf" in data:
        digits = re.sub(r"\D", "", data["cpf"] or "")
        if digits and not cpf_valido(digits):
            raise EmployeeError(422, "cpf_invalido", "O CPF não confere. Verifique os números.")
        fields["cpf"] = f"{digits[:3]}.{digits[3:6]}.{digits[6:9]}-{digits[9:]}" if digits else ""
        owner = next((e for e in rows(SHEET) if digits and e.get("cpf") == fields["cpf"] and e["id"] != (current or {}).get("id")), None)
        if owner:
            raise EmployeeError(409, "cpf_repetido", f"Este CPF já está no cadastro de {owner['nome']}.", funcionario_id=owner["id"])
    if "empregador_cnpj" in data:
        fields["empregador_cnpj"] = text(data["empregador_cnpj"], 20)
        if fields["empregador_cnpj"] and not cnpj_valido(fields["empregador_cnpj"]):
            raise EmployeeError(422, "cnpj_invalido", "O CNPJ do empregador não confere. Verifique os números.")

    admission, departure = as_day(merged.get("admissao")), as_day(merged.get("desligamento"))
    if admission and not date(1950, 1, 1) <= admission <= date.today() + timedelta(days=366):
        raise EmployeeError(422, "admissao_invalida", "Confira a data de admissão.")
    if departure and admission and departure < admission:
        raise EmployeeError(422, "saida_invalida", "A data de saída não pode ser antes da admissão.")
    fields.update({key: as_day(data[key]) for key in ("admissao", "desligamento") if key in data})

    kind = merged.get("tipo_hora") or BY_SALARY
    if kind not in (BY_SALARY, FIXED):
        raise EmployeeError(422, "tipo_hora_invalido", "Escolha se a hora vem do salário ou se tem valor fixo.")
    if "tipo_hora" in data or current is None:
        fields["tipo_hora"] = kind
    for key, label, limit in (("salario", "salário", MAX_SALARY), ("hora_fixa", "valor da hora", 10_000)):
        if key in data:
            if data[key] is not None and not 0 <= data[key] <= limit:
                raise EmployeeError(422, f"{key}_invalido", f"Confira o {label}.")
            fields[key] = data[key] or None
    if kind == FIXED and not merged.get("hora_fixa"):
        raise EmployeeError(422, "hora_fixa_obrigatoria", "Informe quanto vale a hora desta pessoa.")
    if "jornada_semanal" in data:
        if data["jornada_semanal"] is not None and not 1 <= data["jornada_semanal"] <= 44:
            raise EmployeeError(422, "jornada_invalida", "As horas por semana vão de 1 a 44.")
        fields["jornada_semanal"] = data["jornada_semanal"]
    if "centro_custo" in data or current is None:
        fields["centro_custo"] = center(data.get("centro_custo"))
    if "ferias_desde" in data or "admissao" in data:
        since = as_day(merged.get("ferias_desde"))
        starts = {start for start, _, _ in rules.acquisition_periods(admission, date.today())} if admission else set()
        if since and since not in starts:
            if "ferias_desde" in data and since != as_day((current or {}).get("ferias_desde")):
                raise EmployeeError(422, "ferias_desde_invalido", "Escolha na lista desde quando as férias estão em aberto.")
            since = None  # a admissão mudou: o período escolhido antes não existe mais
        fields["ferias_desde"] = since
    return fields


def hours_again(employee: dict, since: date | None) -> list[dict]:
    """As horas que mudam junto com o cadastro: as que estavam sem valor e, se pedido, todas a partir de ``since``."""
    operations = []
    for entry in rows("horas"):
        day = as_day(entry.get("data"))
        if entry["funcionario_id"] != employee["id"] or day is None:
            continue
        hour = hour_on(employee, day)
        if hour and (not entry.get("valor_hora") or (since and day >= since and entry["valor_hora"] != hour)):
            operations.append(change("horas", entry["id"], {
                "valor_hora": hour, "valor": rules.overtime_value(entry["minutos"], hour, entry["adicional"])}))
    return operations


def save(data: dict, user: str, id_: int | None = None, recalculate_since: date | None = None) -> dict:
    """Cadastra ou altera um funcionário. O nome novo vai também para os holerites, as horas e as férias dele."""
    with lock:
        if id_ is None:
            return public(write([add(SHEET, clean(data))], user)[0])
        current = get(id_, SHEET)
        fields = {key: value for key, value in clean(data, current).items() if value != current.get(key)}
        after = {**current, **fields}
        operations = [change(SHEET, id_, fields)] if fields else []
        if "nome" in fields:
            operations += [change(sheet, r["id"], {"funcionario": fields["nome"]})
                           for sheet in CHILDREN for r in rows(sheet) if r["funcionario_id"] == id_]
        saved = write([*operations, *hours_again(after, recalculate_since)], user)
        return public(saved[0] if fields else current)


def rename_center(old: str, new: str, user: str) -> None:
    """O centro de custo mudou de nome em Gastos: o cadastro e os holerites acompanham."""
    with lock:
        write([change(sheet, r["id"], {"centro_custo": new}) for sheet in (SHEET, "holerites") for r in rows(sheet)
               if (r.get("centro_custo") or "").lower() == old.lower() and r["centro_custo"] != new], user)


def records_of(id_: int) -> dict[str, int]:
    return {sheet: sum(1 for r in rows(sheet) if r["funcionario_id"] == id_) for sheet in CHILDREN}


def delete(id_: int, user: str) -> dict:
    """Exclui um cadastro feito por engano. Com holerite, horas ou férias guardados, o certo é informar a saída."""
    with lock:
        employee = get(id_, SHEET)
        if any(records_of(id_).values()):
            raise EmployeeError(409, "tem_registros", f"{employee['nome']} tem holerites, horas ou férias guardados e não pode ser "
                                "excluído. Se a pessoa saiu da empresa, informe a data de saída no cadastro.")
        return write([remove(SHEET, id_)], user)[0]
