"""Cadastro dos funcionários: dados, vínculo, situação, valor da diária e o que ainda falta informar.

* A situação (Ativo ou Saiu) vem da data de saída, então não tem como ficar errada.
* O vínculo diz o que esperar da pessoa: só quem é registrado tem holerite, férias e 13º. Sem ele, a pessoa é registrada.
* A diária da Prestação de Serviço é a digitada (aqui ou no resumo do período) ou, sem ela, a do salário (÷ 26, com 50% a mais).
* Mudou o salário ou a diária? As horas já lançadas continuam com a diária que tinham, a menos que a pessoa peça para
  recalcular a partir de um período.
* Quem tem holerite, horas ou férias guardados não é excluído: informa-se a data de saída.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from difflib import SequenceMatcher

from ..boleto.texto import cnpj_valido
from ..pix import ErroPix, cpf_valido, inferir_tipo, normalizar_chave
from . import labor_rules as rules
from .base import EmployeeError, add, as_day, center, change, get, lock, remove, rows, service_center, text, write
from .models import BONDS, OVERTIME, PAYMENT, REGISTERED, THIRTEENTH, VACATION
from .payslip_reader import name_parts, plain

SHEET = "funcionarios"
CHILDREN = ("holerites", "horas", "ferias", "vales")
TEXTS = {"codigo": 20, "cargo": 80, "departamento": 60, "empregador": 120, "observacoes": 500}
LABELS = {"admissao": "a data de admissão", "salario": "o salário", "cpf": "o CPF",
          "ferias_desde": "desde quando as férias estão em aberto"}
MAX_SALARY, MAX_DAILY = 1_000_000, 50_000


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


def away(employee: dict, first: date, last: date) -> bool:
    """Está afastado (INSS ou licença) em todos os dias entre as duas datas?"""
    since, until = as_day(employee.get("afastado_desde")), as_day(employee.get("afastado_ate"))
    return since is not None and since <= first and (until is None or until >= last)


def bond_of(employee: dict) -> str:
    return employee["vinculo"] if employee.get("vinculo") in BONDS else REGISTERED


def has(employee: dict, kind: str) -> bool:
    """O vínculo da pessoa dá direito a isto? ``kind``: ``PAYMENT`` (holerite todo mês), ``VACATION`` ou ``THIRTEENTH``."""
    return kind in BONDS[bond_of(employee)]


def daily_of(employee: dict) -> float | None:
    """A diária da pessoa na Prestação de Serviço: a digitada ou a do salário. ``None`` = não há nenhum dos dois no cadastro."""
    return employee.get("diaria_fixa") or (rules.daily_rate(employee["salario"]) if employee.get("salario") else None)


def open_since(employee: dict) -> date | None:
    """Começo do período de férias mais antigo ainda em aberto. ``None`` = ninguém informou, e o sistema não supõe."""
    admission, informed = as_day(employee.get("admissao")), as_day(employee.get("ferias_desde"))
    if informed or admission is None:
        return informed
    return admission if rules.period_start(admission, 1) > date.today() else None  # menos de um ano de casa: é o primeiro


def missing(employee: dict) -> list[str]:
    """O que falta no cadastro para reconhecer o holerite e para as contas saírem certas. De quem não tem férias, por exemplo, a
    admissão não faz falta."""
    if not is_active(employee) and as_day(employee.get("desligamento")):
        return []
    needed = {"cpf": PAYMENT, "admissao": VACATION}
    gaps = [key for key, kind in needed.items() if has(employee, kind) and not employee.get(key)]
    if has(employee, THIRTEENTH) and not daily_of(employee):
        gaps.append("salario")
    if has(employee, VACATION) and employee.get("admissao") and open_since(employee) is None:
        gaps.append("ferias_desde")
    return gaps


def public(employee: dict) -> dict:
    """O funcionário como a tela mostra: com o vínculo, a situação, a diária e o que falta informar."""
    departure, today = as_day(employee.get("desligamento")), date.today()
    gaps = missing(employee)
    return {**employee, "vinculo": bond_of(employee), "situacao": "Saiu" if departure and departure < today else "Ativo",
            "afastado": away(employee, today, today), "diaria": daily_of(employee), "falta": gaps, "falta_texto": [LABELS[key] for key in gaps]}


def employees() -> list[dict]:
    return sorted((public(e) for e in rows(SHEET)), key=lambda e: (e["situacao"] == "Saiu", plain(e["nome"])))


def by_id() -> dict[int, dict]:
    return {e["id"]: e for e in rows(SHEET)}


def look_alike(one: str, other: str) -> bool:
    """Um nome é o outro com sobrenomes a menos, abreviados ou cortados ("MARIA E. SANTOS" e "Maria Exemplo dos Santos")."""
    (first, few), (second, many) = sorted((name_parts(one), name_parts(other)), key=lambda parts: len(parts[1]))
    return first == second and all(any(a.startswith(b) or b.startswith(a) for b in many) for a in few)


def _evidence(employee: dict, name: str, code: str, admission: str) -> int | None:
    """O nome não é igual: quantas provas (código e admissão) dizem que é esta pessoa? ``None`` = não é ela."""
    admitted = as_day(employee.get("admissao"))
    same_code = bool(code) and code == employee.get("codigo")
    other_code = bool(code and employee.get("codigo")) and not same_code
    same_day = admitted is not None and admission == admitted.isoformat()
    other_day = bool(admitted and admission) and not same_day
    # com o mesmo código, vale também uma letra trocada (Souza e Sousa, ou uma foto mal lida)
    close = look_alike(name, employee["nome"]) or (
        same_code and SequenceMatcher(None, plain(name), plain(employee["nome"])).ratio() >= 0.8)
    return same_code + same_day if close and not other_code and not other_day else None


def find(cpf: str = "", name: str = "", code: str = "", people: list[dict] | None = None, admission: str = "") -> tuple[dict | None, str]:
    """Acha a pessoa pelo CPF, pelo nome completo ou, sem os dois, pelo nome parecido. Devolve ``(funcionário, como achou)``.

    * Dois com o mesmo nome: o código desempata; se não desempatar, ninguém é escolhido (a pessoa decide na tela).
    * Nome abreviado, cortado ou com uma letra trocada: com o mesmo código e a mesma admissão, é a pessoa ("codigo"); sem
      essas provas, só se for a única parecida ("parecido"), e a tela pede para conferir."""
    people = rows(SHEET) if people is None else people
    digits, wanted = re.sub(r"\D", "", cpf or ""), plain(name)
    if digits:
        match = next((e for e in people if re.sub(r"\D", "", e.get("cpf") or "") == digits), None)
        if match:
            return match, "cpf"
    people = [e for e in people if wanted and not (digits and e.get("cpf"))]  # nome igual, mas com outro CPF, é outra pessoa
    same = [e for e in people if plain(e["nome"]) == wanted]
    if same:
        if len(same) > 1 and code:
            same = [e for e in same if e.get("codigo") == code]
        return (same[0], "nome") if len(same) == 1 else (None, "")
    near = [(e, proofs) for e in people if (proofs := _evidence(e, name, code, admission)) is not None]
    sure = [e for e, proofs in near if proofs == 2]
    if len(sure) == 1:
        return sure[0], "codigo"
    return (near[0][0], "parecido") if len(near) == 1 else (None, "")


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

    if "pix_chave" in data:
        key = text(data["pix_chave"])
        kind = (data.get("pix_tipo") or inferir_tipo(key) or "") if key else ""
        if key and not kind:
            raise EmployeeError(422, "chave_pix_invalida", "Não reconheci esta chave Pix. Confira se está completa ou escolha o tipo dela.")
        try:
            fields.update(pix_tipo=kind, pix_chave=normalizar_chave(kind, key) if key else "")
        except ErroPix as exc:
            raise EmployeeError(422, "chave_pix_invalida", str(exc)) from exc
    if "vinculo" in data:
        fields["vinculo"] = data["vinculo"] or REGISTERED
        if fields["vinculo"] not in BONDS:
            raise EmployeeError(422, "vinculo_invalido", "Escolha o vínculo na lista.")

    admission, departure = as_day(merged.get("admissao")), as_day(merged.get("desligamento"))
    if admission and not date(1950, 1, 1) <= admission <= date.today() + timedelta(days=366):
        raise EmployeeError(422, "admissao_invalida", "Confira a data de admissão.")
    if departure and admission and departure < admission:
        raise EmployeeError(422, "saida_invalida", "A data de saída não pode ser antes da admissão.")
    since, until = as_day(merged.get("afastado_desde")), as_day(merged.get("afastado_ate"))
    if until and (since is None or until < since):
        raise EmployeeError(422, "afastamento_invalido", "Confira o afastamento: informe o primeiro dia e, se já souber, o último.")
    fields.update({key: as_day(data[key]) for key in ("admissao", "desligamento", "afastado_desde", "afastado_ate") if key in data})

    for key, label, limit in (("salario", "salário", MAX_SALARY), ("diaria_fixa", "valor da diária", MAX_DAILY)):
        if key in data:
            if data[key] is not None and not 0 <= data[key] <= limit:
                raise EmployeeError(422, f"{key}_invalido", f"Confira o {label}.")
            fields[key] = data[key] or None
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
    """As horas que mudam junto com o cadastro: as que estavam sem a diária e, se pedido, todas a partir de ``since``."""
    daily = daily_of(employee)
    return [change("horas", entry["id"], {"diaria": daily}) for entry in rows("horas")
            if daily and entry["funcionario_id"] == employee["id"] and entry["diaria"] != daily
            and (not entry["diaria"] or (since and (as_day(entry["data"]) or date.min) >= since))]


def save(data: dict, user: str, id_: int | None = None, recalculate_since: date | None = None) -> dict:
    """Cadastra ou altera um funcionário. O nome novo vai também para os holerites, as horas, as férias e os vales dele."""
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


def center_for(employee: dict, kind: str) -> str:
    """O centro de custo de um holerite novo: o da pessoa ou, na Prestação de Serviço, o que é separado dos salários."""
    return service_center() if kind == OVERTIME else employee.get("centro_custo") or center()


def rename_center(old: str, new: str, user: str) -> None:
    """O centro de custo mudou de nome em Gastos: o cadastro, os holerites, as horas e os vales acompanham."""
    with lock:
        write([change(sheet, r["id"], {"centro_custo": new}) for sheet in (SHEET, "holerites", "horas", "vales") for r in rows(sheet)
               if (r.get("centro_custo") or "").lower() == old.lower() and r["centro_custo"] != new], user)


def records_of(id_: int) -> dict[str, int]:
    return {sheet: sum(1 for r in rows(sheet) if r["funcionario_id"] == id_) for sheet in CHILDREN}


def delete(id_: int, user: str) -> dict:
    """Exclui um cadastro feito por engano. Com holerite, horas, férias ou vales guardados, o certo é informar a saída."""
    with lock:
        employee = get(id_, SHEET)
        if any(records_of(id_).values()):
            raise EmployeeError(409, "tem_registros", f"{employee['nome']} tem holerites, horas, férias ou vales guardados e não pode ser "
                                "excluído. Se a pessoa saiu da empresa, informe a data de saída no cadastro.")
        return write([remove(SHEET, id_)], user)[0]
