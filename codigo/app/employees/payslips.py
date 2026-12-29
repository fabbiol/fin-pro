"""Holerites: a leitura para conferência, a gravação em lote, o pagamento, o comprovante e a lista da tela.

* Ler o arquivo não guarda nada na lista: a pessoa confere cada holerite, corrige o que precisar e só então guarda.
* O mesmo holerite (pessoa, tipo, mês e parcela) não entra duas vezes sem a pessoa escolher: não guardar, substituir o
  antigo ou guardar os dois. Ao substituir, o pagamento e o comprovante do antigo são mantidos.
* Funcionário que ainda não está no cadastro é criado com os dados do holerite. Num cadastro que já existe, só os campos
  vazios são completados; o salário só muda se a pessoa pedir.
* Nada vira Pago sozinho: a pessoa diz se já pagou ou quando vai pagar.
* O holerite assinado é outro arquivo do mesmo holerite, separado do comprovante. Guardar o assinado não muda o valor nem o pagamento.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from .. import contexto as ctx
from ..arquivos import RepositorioArquivos
from ..boleto.texto import cnpj_valido
from . import labor_rules as rules
from . import payslip_reader, registry, vacation
from .base import EmployeeError, add, as_day, center, change, get, lock, month_name, remove, rows, text, valid_month, write
from .models import INSTALLMENTS, OVERTIME, PAID, PAYMENT, PAYSLIP_TYPES, PENDING, TERMINATION, THIRTEENTH, UNSIGNED, VACATION
from .payslip_reader import name_parts, plain

SHEET = "holerites"
AMOUNTS = ("proventos", "descontos", "salario_base", "inss", "irrf", "fgts")
FILES = {"arquivo": "O arquivo deste holerite não foi encontrado.", "comprovante": "Este holerite não tem comprovante.",
         "assinado": "Este holerite ainda não tem o assinado."}  # os arquivos de cada holerite e o que dizer quando falta
MAX_AMOUNT = 10_000_000


# --------------------------------------------------------------------------- itens do holerite (guardados como texto)


def items_to_text(items: list[dict] | None) -> str:
    def cell(value) -> str:
        return f"{value:.2f}" if isinstance(value, (int, float)) else text(value, 80).replace("|", "/")

    return "\n".join(" | ".join(cell(item.get(key)) for key in ("descricao", "referencia", "vencimento", "desconto"))
                     for item in items or [] if text(item.get("descricao")))


def items_from_text(stored: str | None) -> list[dict]:
    items = []
    for line in (stored or "").splitlines():
        cells = [cell.strip() for cell in line.split("|")] + [""] * 4
        amounts = [float(cell) if re.fullmatch(r"-?\d+(?:\.\d+)?", cell) else None for cell in cells[2:4]]
        items.append({"descricao": cells[0], "referencia": cells[1], "vencimento": amounts[0], "desconto": amounts[1]})
    return items


# --------------------------------------------------------------------------- lista


def key(payslip: dict) -> tuple:
    """O que faz dois holerites serem o mesmo."""
    return payslip.get("funcionario_id"), payslip.get("tipo"), payslip.get("competencia"), payslip.get("parcela") or ""


def installment_of(payslip: dict) -> str:
    """A parcela do holerite do 13º; sem ela, o mês diz qual é (até novembro, a 1ª)."""
    return payslip.get("parcela") or INSTALLMENTS[0 if (payslip["competencia"] or "")[5:] <= "11" else 1]


def deadlines():
    """Devolve ``due(holerite)``, que diz até quando pagar: a data que a pessoa informou ou, sem ela, o prazo da lei."""
    people = registry.by_id()
    trips = {v["holerite_id"]: as_day(v["data_inicio"]) for v in rows(vacation.SHEET) if v.get("holerite_id")}

    def due(payslip: dict) -> date | None:
        kind, month, informed = payslip["tipo"], payslip["competencia"], as_day(payslip.get("vencimento"))
        if informed or not valid_month(month):
            return informed
        if kind == PAYMENT:
            return rules.salary_deadline(month)
        if kind == THIRTEENTH:
            return rules.thirteenth_deadline(int(month[:4]), 1 if installment_of(payslip) == INSTALLMENTS[0] else 2)
        if kind == VACATION and trips.get(payslip["id"]):
            return vacation.pay_until(trips[payslip["id"]])
        departure = as_day(people.get(payslip["funcionario_id"], {}).get("desligamento"))
        return rules.termination_deadline(departure) if kind == TERMINATION and departure else None

    return due


def unsigned(payslip: dict) -> bool:
    """Se já foi pago e ainda não tem o holerite assinado."""
    return payslip["status"] == PAID and bool(payslip.get("valor")) and not payslip.get("assinado")


def to_sign(payslips: list[dict]) -> list[dict]:
    """Quem ainda não assinou o holerite que recebeu, e se há o comprovante, que pela lei vale o mesmo (CLT, art. 464).

    Se todos têm o comprovante e ninguém assinou, a empresa se prova pelos comprovantes: não falta nada."""
    missing: dict[int, dict] = {}
    for payslip in filter(unsigned, payslips):
        person = missing.setdefault(payslip["funcionario_id"], {"id": payslip["funcionario_id"], "nome": payslip["funcionario"], "tipos": [],
                                                                "comprovante": True})
        person["tipos"].append(payslip["tipo"])
        person["comprovante"] &= bool(payslip.get("comprovante"))
    signs = any(p.get("assinado") for p in payslips) or not all(person["comprovante"] for person in missing.values())
    return list(missing.values()) if signs else []


def public(payslip: dict, due=None) -> dict:
    """O holerite como a tela mostra. ``due``: o que ``deadlines`` devolveu, para não buscar tudo de novo a cada um."""
    day = (due or deadlines())(payslip)
    return {**payslip, "itens": items_from_text(payslip.get("itens")), "mes_nome": month_name(payslip.get("competencia") or ""),
            "pagar_ate": day,
            # líquido zero (quem está afastado, por exemplo) não tem o que pagar: não atrasa
            "atrasado": payslip.get("status") == PENDING and bool(payslip.get("valor")) and day is not None and day < date.today(),
            **{f"tem_{field}": bool(payslip.get(field)) for field in FILES}}


def summary(payslip: dict) -> dict:
    """O holerite já guardado, em poucas palavras, para avisar que o novo é repetido."""
    return {"id": payslip["id"], "valor": payslip.get("valor"), "status": payslip.get("status"),
            "data_lancamento": payslip.get("data_lancamento"), "tem_assinado": bool(payslip.get("assinado"))}


def same_as(payslip: dict, stored: list[dict] | None = None, ignore: int | None = None) -> dict | None:
    return next((p for p in (rows(SHEET) if stored is None else stored) if p["id"] != ignore and key(p) == key(payslip)), None)


def lacking(month: str) -> list[dict]:
    """Quem deve ter o holerite de pagamento do mês e ainda não tem, mesmo que o mês não tenha acabado.

    Não se espera o de quem ficou afastado o mês todo, nem o de quem saiu e já tem a rescisão, que acerta os últimos dias."""
    first, last = rules.month_bounds(month)
    stored = [p for p in rows(SHEET) if p["tipo"] in (PAYMENT, TERMINATION)]
    have = {p["funcionario_id"] for p in stored if p["competencia"] == month}
    settled = {p["funcionario_id"] for p in stored if p["tipo"] == TERMINATION}  # a rescisão pode ter o mês em que foi paga
    return [e for e in registry.employees()
            if registry.has(e, PAYMENT) and e["id"] not in have and registry.worked_in(e, first, last) and not registry.away(e, first, last)
            and not (e["id"] in settled and first <= (as_day(e.get("desligamento")) or date.min) <= last)]


def without_payslip(month: str) -> list[dict]:
    """De quem falta o holerite do mês. Enquanto o mês não acaba, a folha nem foi feita: não falta nenhum."""
    return [{"id": e["id"], "nome": e["nome"]} for e in lacking(month)] if rules.month_bounds(month)[1] < date.today() else []


def raises() -> list[dict]:
    """Quem está no cadastro com o salário menor que o do último holerite: houve um reajuste e o cadastro ficou para trás.

    O contrário não é aviso: o aumento pode ter sido digitado antes de o holerite chegar."""
    latest: dict[int, dict] = {}
    for payslip in rows(SHEET):
        known = latest.get(payslip["funcionario_id"])
        if payslip["tipo"] == PAYMENT and payslip.get("salario_base") and (known is None or payslip["competencia"] > known["competencia"]):
            latest[payslip["funcionario_id"]] = payslip
    return [{"id": e["id"], "nome": e["nome"], "de": e["salario"], "para": latest[e["id"]]["salario_base"], "mes": latest[e["id"]]["competencia"]}
            for e in registry.employees() if e["situacao"] == "Ativo" and e.get("salario") and e["id"] in latest
            and latest[e["id"]]["salario_base"] - e["salario"] >= 0.01]


def apply_raises(ids: list[int], user: str) -> int:
    """Passa para o cadastro o salário do último holerite destas pessoas. As horas já lançadas ficam com a diária que tinham."""
    with lock:
        chosen = [r for r in raises() if r["id"] in set(ids)]
        write([change(registry.SHEET, r["id"], {"salario": r["para"]}) for r in chosen], user)
        return len(chosen)


def search(month: str = "", year: str = "", kind: str = "", employee_id: int | None = None, status: str = "", q: str = "",
           installment: str = "") -> dict:
    """Os holerites do filtro, do mais novo para o mais antigo, com os totais. ``installment``: só uma das parcelas do 13º;
    ``status`` também pode ser ``UNSIGNED``."""
    wanted, people, due = plain(q), registry.by_id(), deadlines()
    matches = []
    for payslip in rows(SHEET):
        if ((month and payslip["competencia"] != month) or (year and not (payslip["competencia"] or "").startswith(year))
                or (status and not (unsigned(payslip) if status == UNSIGNED else payslip["status"] == status))
                or (employee_id and payslip["funcionario_id"] != employee_id)):
            continue
        role = people.get(payslip["funcionario_id"], {}).get("cargo")
        seen = (payslip["funcionario"], role, payslip["tipo"], payslip["parcela"], payslip["observacoes"])
        if wanted and wanted not in plain(" ".join(str(value or "") for value in seen)):
            continue
        matches.append(public(payslip, due))
    matches.sort(key=lambda p: plain(p["funcionario"]))
    matches.sort(key=lambda p: p["competencia"] or "", reverse=True)
    bonuses = [p for p in matches if p["tipo"] == THIRTEENTH]
    found = [p for p in (bonuses if installment else matches)
             if (not kind or p["tipo"] == kind) and (not installment or installment_of(p) == installment)]

    whole = month and not (kind or installment or status or q or employee_id)  # todos os holerites do mês

    def total(condition=lambda p: True, among: list[dict] = found) -> dict:
        chosen = [p for p in among if condition(p)]
        return {"quantidade": len(chosen), "valor": rules.money(sum(p["valor"] or 0 for p in chosen))}

    return {"holerites": found, "total": total(), "pagos": total(lambda p: p["status"] == PAID),
            "a_pagar": total(lambda p: p["status"] == PENDING), "atrasados": total(lambda p: p["atrasado"]),
            # todos os tipos do período, mesmo com um deles escolhido: a tela mostra a quantidade de cada um
            "por_tipo": [{"tipo": t, **total(lambda p, t=t: p["tipo"] == t, matches)} for t in PAYSLIP_TYPES
                         if any(p["tipo"] == t for p in matches)],
            "por_parcela": [{"parcela": i, **total(lambda p, i=i: installment_of(p) == i, bonuses)} for i in INSTALLMENTS
                            if any(installment_of(p) == i for p in bonuses)],
            "sem_holerite": without_payslip(month) if whole else [], "sem_assinatura": to_sign(matches) if whole else [],
            "meses": sorted({p["competencia"] for p in rows(SHEET) if p["competencia"]}, reverse=True)}


# --------------------------------------------------------------------------- ler o arquivo, para conferir


def _same_person(one: str, other: str) -> bool:
    """Se os dois nomes podem ser da mesma pessoa: o mesmo primeiro nome e, quando os dois têm, um sobrenome em comum."""
    (first, surnames), (second, others) = name_parts(one), name_parts(other)
    return first == second and (not surnames or not others or bool(surnames & others))


def _person_notes(fields: dict, employee: dict | None, how: str, people: list[dict]) -> list[str]:
    """O que pode estar errado em de quem é o holerite. ``how``: como a pessoa foi achada no cadastro."""
    notes = []
    if how == "parecido":
        notes.append(f"Reconheci pelo nome parecido: no holerite está {fields['nome']} e, no cadastro, {employee['nome']}. "
                     "Confira se é a mesma pessoa.")
    if how == "cpf" and fields["nome"] and not _same_person(employee["nome"], fields["nome"]):
        # um CPF digitado no cadastro errado mandaria o holerite para a pasta de outra pessoa
        notes.append(f"Este holerite está no nome de {fields['nome']}, mas o CPF é o do cadastro de {employee['nome']}. "
                     "Confira de quem ele é antes de guardar.")
    alike = [e["nome"] for e in people if registry.look_alike(fields["nome"], e["nome"])] if employee is None and fields["nome"] else []
    if alike:
        notes.append(f"No cadastro já há {' e '.join(alike[:3])}. Se for a mesma pessoa, escolha na lista; se for outra, cadastre como nova.")
    if not (fields["nome"] or fields["cpf"]) and fields["valor"] is None:
        notes.append("Não reconheci um holerite aqui. Veja se é o arquivo certo e preencha os dados, ou não guarde.")
    if fields["pessoas"] > 1:
        notes.append("Esta parte da folha tem mais de um CPF. Confira de quem é o holerite e se o arquivo mostra uma pessoa só.")
    return notes


def _value_notes(fields: dict, employee: dict | None) -> list[str]:
    """O que merece atenção nos valores e no cadastro."""
    notes = []
    income, discounts, net = fields["proventos"], fields["descontos"], fields["valor"]
    if None not in (income, net) and abs(income - (discounts or 0) - net) >= 0.01:
        notes.append("Os vencimentos menos os descontos não dão o valor líquido. Confira os valores com o arquivo.")
    if employee and fields["tipo"] != OVERTIME and not registry.has(employee, PAYMENT):
        notes.append(f"No cadastro, o vínculo de {employee['nome']} é {registry.bond_of(employee)}. Se agora a pessoa tem registro, mude lá.")
    if employee and employee.get("salario") and fields["salario_base"] and abs(employee["salario"] - fields["salario_base"]) >= 0.01:
        notes.append("O salário base deste holerite é diferente do que está no cadastro.")
    return notes


def received() -> list[dict]:
    """Os holerites e os comprovantes que chegaram e esperam conferência (veja ``app.entrada`` e ``receipts``)."""
    return ctx.caixa_entrada.holerites() if ctx.caixa_entrada else []


def read_file(data: bytes, name: str, pages: list[payslip_reader.Page]) -> list[dict]:
    """Separa um holerite por pessoa. Os arquivos ficam guardados à espera da conferência."""
    people = rows(registry.SHEET)
    drafts = payslip_reader.read(data, known=[e["nome"] for e in people], pages=pages)
    files = payslip_reader.split(data, drafts)
    stored, found = rows(SHEET), []
    for draft, content in zip(drafts, files, strict=True):
        fields = draft.data
        if fields["empregador_cnpj"] and not cnpj_valido(fields["empregador_cnpj"]):
            fields["empregador_cnpj"] = ""  # um número lido errado numa foto não pode travar o cadastro
        part = fields["nome"] or f"página {draft.pages[0] + 1}"
        file_name = name if len(drafts) == 1 else f"{Path(name).stem} - {part}.pdf"
        meta = ctx.holerites.salvar(content, file_name)
        employee, how = registry.find(fields["cpf"], fields["nome"], fields["codigo"], people, fields["admissao"])
        fields["funcionario_id"] = employee["id"] if employee else None
        repeated = same_as(fields, stored) if employee else None
        whose = _person_notes(fields, employee, how, people)
        found.append({**fields, "rascunho": meta["id"], "arquivo_nome": meta["nome"], "arquivo_tipo": meta["tipo"],
                      "paginas": [n + 1 for n in sorted(draft.pages)], "achado_por": how, "avisos": [*whose, *_value_notes(fields, employee)],
                      "avisos_pessoa": whose, "repetido": summary(repeated) if repeated else None})
    return found


# --------------------------------------------------------------------------- guardar os holerites conferidos


def files_in_use() -> set[str]:
    """Os arquivos que algum holerite guarda: a limpeza não pode apagar nenhum deles."""
    return {RepositorioArquivos.id_de_caminho(payslip[field]) for payslip in rows(SHEET) for field in FILES if payslip.get(field)}


def _file_of(draft_id: str, in_use: set[str]) -> dict:
    meta = ctx.holerites.meta(draft_id or "")
    if meta is None:
        raise EmployeeError(422, "arquivo_expirou", "O arquivo deste holerite não está mais aqui. Envie de novo.")
    if draft_id in in_use:
        raise EmployeeError(409, "ja_guardado", "Este holerite já foi guardado.")
    return meta


def _stored(field: str, meta: dict) -> dict:
    """O arquivo já salvo, nas colunas do holerite. ``field``: um dos ``FILES``."""
    return {field: ctx.holerites.caminho_relativo(meta["id"]), f"{field}_nome": meta["nome"]}


def payment_of(data: dict) -> dict:
    """Situação e datas: já pagou (e quando) ou vai pagar (e quando, se souber)."""
    day = as_day(data.get("data"))
    if not data.get("pago"):
        return {"status": PENDING, "vencimento": day, "data_pagamento": None}
    if day is None:
        raise EmployeeError(422, "sem_data", "Informe o dia em que foi pago.")
    if day > date.today():
        raise EmployeeError(422, "data_futura", "O dia do pagamento ainda não chegou. Marque como “vou pagar”.")
    return {"status": PAID, "vencimento": day, "data_pagamento": day}


def clean(data: dict) -> dict:
    """Os campos do holerite conferidos (só os que vieram)."""
    fields: dict = {}
    if "competencia" in data:
        fields["competencia"] = valid_month(data["competencia"])
        if not fields["competencia"] or fields["competencia"] > f"{date.today() + timedelta(days=120):%Y-%m}":
            raise EmployeeError(422, "mes_invalido", "Informe o mês a que o holerite se refere.")
    if "tipo" in data:
        fields["tipo"] = data["tipo"]
        if data["tipo"] not in PAYSLIP_TYPES:
            raise EmployeeError(422, "tipo_invalido", "Escolha o tipo do holerite.")
    if "parcela" in data or "tipo" in data:
        installment = data.get("parcela") or ""
        if installment and installment not in INSTALLMENTS:
            raise EmployeeError(422, "parcela_invalida", "Escolha a parcela do 13º.")
        fields["parcela"] = installment if data.get("tipo", THIRTEENTH) == THIRTEENTH else ""
    if "valor" in data:
        if data["valor"] is None or not 0 <= data["valor"] <= MAX_AMOUNT:
            raise EmployeeError(422, "valor_invalido", "Informe o valor líquido do holerite.")
        fields["valor"] = rules.money(data["valor"])
    for name in AMOUNTS:
        if name in data:
            if data[name] is not None and not 0 <= data[name] <= MAX_AMOUNT:
                raise EmployeeError(422, "valor_invalido", "Confira os valores do holerite.")
            fields[name] = data[name]
    if "observacoes" in data:
        fields["observacoes"] = text(data["observacoes"], 500)
    if "itens" in data:
        fields["itens"] = items_to_text(data["itens"])
    return fields


def _new_person(data: dict) -> dict:
    """O cadastro de quem apareceu pela primeira vez, com o que veio no holerite."""
    allowed = ("nome", "cpf", "codigo", "cargo", "departamento", "empregador", "empregador_cnpj", "admissao")
    return registry.clean({name: data[name] for name in allowed if data.get(name) not in (None, "")})


def _completed(employee: dict, item: dict) -> dict:
    """O que o holerite acrescenta a um cadastro que já existe: só campos vazios, e o salário novo se a pessoa pediu."""
    seen = item.get("lido") or {}
    names = ("cpf", "codigo", "cargo", "departamento", "empregador", "empregador_cnpj", "admissao")
    new = {name: seen[name] for name in names if seen.get(name) and not employee.get(name)}
    if item.get("salario_base") and (item.get("atualizar_salario") or not employee.get("salario")):
        new["salario"] = item["salario_base"]
    try:
        return registry.clean(new, employee) if new else {}
    except EmployeeError:  # ex.: o CPF lido já é de outra pessoa. O holerite é guardado; o cadastro fica como estava
        return {}


def save_batch(items: list[dict], discarded: list[str], user: str) -> dict:
    """Guarda os holerites conferidos. Se alguma linha tiver problema, nada é gravado e a resposta diz qual e por quê.

    ``assinado``: o arquivo é o holerite já assinado. Se o holerite está guardado, entra só o arquivo; se não, entra um novo, assinado."""
    with lock:
        people, stored, in_use = registry.by_id(), rows(SHEET), files_in_use()
        ready, problems, new_people, seen, taken, planned = [], [], {}, {}, {}, {}
        for index, item in enumerate(items):
            try:
                file = _file_of(item.get("rascunho"), in_use)
                employee = people.get(item.get("funcionario_id"))
                person_key = None
                if employee is None:
                    data = item.get("novo") or {}
                    person_key = re.sub(r"\D", "", data.get("cpf") or "") or plain(data.get("nome"))
                    if item.get("funcionario_id") or not person_key:
                        raise EmployeeError(422, "sem_funcionario", "Escolha de quem é este holerite.")
                    # o holerite do mês traz o CPF e o do 13º, não: é uma pessoa nova só, com os dados dos dois
                    same, how = registry.find(data.get("cpf") or "", data.get("nome") or "", data.get("codigo") or "",
                                              [{**p, "key": k} for k, p in new_people.items()])
                    person_key = same["key"] if how in ("cpf", "nome") else person_key
                    new_people[person_key] = {**_new_person(data), **{k: v for k, v in new_people.get(person_key, {}).items() if v}}
                    employee = {"id": None, **new_people[person_key]}
                who = person_key or employee["id"]
                fields = {**clean({name: item.get(name) for name in ("competencia", "tipo", "parcela")}), "funcionario_id": employee["id"]}
                identity = (who, *key(fields)[1:])
                replaces = twin = None
                if item.get("substitui"):
                    replaces = next((p for p in stored if p["id"] == item["substitui"]), None)
                    if replaces is None or key(replaces) != key(fields):
                        raise EmployeeError(409, "mudou", "O holerite que seria substituído mudou. Escolha de novo.")
                    twin = taken.get(replaces["id"])
                elif not item.get("confirmado"):
                    twin = seen.get(identity)
                    repeated = same_as(fields, stored) if employee["id"] and twin is None else None
                    if repeated and item.get("assinado") and not repeated.get("assinado"):
                        replaces = repeated
                    elif repeated:
                        raise EmployeeError(409, "repetido", "Já há um holerite guardado desta pessoa, com o mesmo tipo e mês.",
                                            repetido=summary(repeated))
                if twin is not None:
                    raise EmployeeError(409, "repetido_na_lista", f"É igual ao holerite da linha {twin + 1}: mesma pessoa, tipo e mês.")
                signs, holiday = bool(replaces and item.get("assinado")), None
                if signs:  # o valor, o pagamento e as férias já estão no holerite guardado
                    fields = _stored("assinado", file)
                else:
                    fields.update(clean({name: item.get(name) for name in ("valor", *AMOUNTS, "observacoes", "itens")}), **payment_of(item),
                                  **_stored("arquivo", file), **(_stored("assinado", file) if item.get("assinado") else {}))
                    if fields["tipo"] == VACATION and item.get("ferias"):
                        entries = [*(vacation.entries_of(employee["id"]) if employee["id"] else []), *planned.get(who, [])]
                        same = next((v for v in entries if as_day(v["data_inicio"]) == as_day(item["ferias"].get("data_inicio"))), None)
                        # férias que já estavam marcadas: só liga o holerite a elas
                        holiday = (same, None) if same else (None, vacation.prepare(item["ferias"], employee, entries)[0])
                seen.setdefault(identity, index)
                if replaces:
                    taken[replaces["id"]] = index
                in_use.add(item["rascunho"])
                if holiday and holiday[1]:
                    planned.setdefault(who, []).append({**holiday[1], "id": f"linha {index}"})
                ready.append({"item": item, "fields": fields, "employee": employee, "new": person_key, "replaces": replaces,
                              "vacation": holiday, "signs": signs})
            except EmployeeError as exc:
                problems.append({"indice": index, "codigo": exc.codigo, "mensagem": str(exc), **exc.extra})
        if problems:
            raise EmployeeError(422, "conferir_linhas", "Confira os holerites marcados. Nada foi guardado ainda.", linhas=problems)
        if not ready:
            raise EmployeeError(422, "nada_para_guardar", "Escolha pelo menos um holerite para guardar.")
        saved = _write_ready(ready, new_people, people, user)
    forget_drafts(discarded)
    due = deadlines()
    signed = sum(r["signs"] for r in ready)
    return {"guardados": [public(p, due) for p in saved], "novos_funcionarios": len(new_people), "assinados": signed,
            "substituidos": sum(1 for r in ready if r["replaces"]) - signed}


def _write_ready(ready: list[dict], new_people: dict, people: dict[int, dict], user: str) -> list[dict]:
    # do assinado de um holerite que já está guardado, nada vai para o cadastro
    newest_first = sorted((r for r in ready if not r["signs"]), key=lambda r: r["fields"]["competencia"], reverse=True)
    for entry in newest_first:  # quem é novo entra com o salário do holerite mais recente
        if entry["new"] and entry["item"].get("salario_base"):
            new_people[entry["new"]].setdefault("salario", entry["item"]["salario_base"])
    created = dict(zip(new_people, write([add(registry.SHEET, data) for data in new_people.values()], user), strict=True))
    operations, updates = [], {}
    for entry in newest_first:
        employee = created.get(entry["new"]) or people[entry["employee"]["id"]]
        entry["employee"] = employee
        if employee["id"] not in people:
            continue
        update = updates.setdefault(employee["id"], {"fields": {}, "since": None})
        new = _completed({**employee, **update["fields"]}, entry["item"])
        if "salario" in update["fields"]:
            new.pop("salario", None)  # já veio de um holerite mais novo
        elif "salario" in new:
            update["since"] = rules.period_bounds(entry["fields"]["competencia"])[0]  # a diária do período que fecha neste mês
        update["fields"].update(new)
    for entry in ready:
        employee, fields, old = entry["employee"], entry["fields"], entry["replaces"]
        if entry["signs"]:
            operations.append(change(SHEET, old["id"], fields))
            continue
        fields.update(funcionario_id=employee["id"], funcionario=employee["nome"], centro_custo=registry.center_for(employee, fields["tipo"]))
        if old is None:
            operations.append(add(SHEET, fields))
            continue
        if old["status"] == PAID:  # o pagamento já feito não se perde com o holerite corrigido
            fields = {k: v for k, v in fields.items() if k not in ("status", "vencimento", "data_pagamento")}
        operations.append(change(SHEET, old["id"], fields))
    for id_, update in updates.items():
        if not update["fields"]:
            continue
        operations.append(change(registry.SHEET, id_, update["fields"]))
        operations += registry.hours_again({**people[id_], **update["fields"]}, update["since"])
    saved = write(operations, user)[:len(ready)]
    links = []
    for entry, payslip in zip(ready, saved, strict=True):
        if entry["vacation"]:
            same, fields = entry["vacation"]
            entries = vacation.entries_of(entry["employee"]["id"])
            links += [change(vacation.SHEET, same["id"], {"holerite_id": payslip["id"]})] if same else \
                vacation.operations({**fields, "holerite_id": payslip["id"]}, entry["employee"], entries)
    write(links, user)
    return saved


def forget_drafts(draft_ids: list[str]) -> int:
    """Apaga na hora os arquivos que a pessoa decidiu não guardar (os que já viraram holerite ficam)."""
    in_use = files_in_use()
    gone = [draft for draft in draft_ids if draft not in in_use and ctx.holerites.meta(draft)]
    for draft in gone:
        ctx.holerites.remover(draft)
    return len(gone)


# --------------------------------------------------------------------------- alterar, pagar e excluir


def update(id_: int, data: dict, user: str) -> dict:
    with lock:
        current = get(id_, SHEET)
        fields = clean(data)
        if data.get("funcionario_id") and data["funcionario_id"] != current["funcionario_id"]:
            employee = get(data["funcionario_id"], registry.SHEET)
            fields.update(funcionario_id=employee["id"], funcionario=employee["nome"],
                          centro_custo=registry.center_for(employee, fields.get("tipo", current["tipo"])))
        if "centro_custo" in data:
            fields["centro_custo"] = center(data["centro_custo"])
        if "pago" in data:
            fields.update(payment_of(data))
        after = {**current, **fields}
        repeated = same_as(after, ignore=id_) if key(after) != key(current) else None
        if repeated and not data.get("confirmado"):
            raise EmployeeError(409, "repetido", "Já há um holerite desta pessoa com o mesmo tipo e mês.", repetido=summary(repeated))
        fields = {name: value for name, value in fields.items() if value != current.get(name)}
        return public(write([change(SHEET, id_, fields)], user)[0] if fields else current)


def paid_on(payslip: dict, day: date) -> dict:
    """O que muda no holerite que foi pago neste dia. A data prevista, quando havia uma, fica."""
    if day > date.today():
        raise EmployeeError(422, "data_futura", "O dia do pagamento ainda não chegou.")
    return {"status": PAID, "data_pagamento": day, "vencimento": as_day(payslip.get("vencimento")) or day}


def pay(ids: list[int], day: date, user: str) -> dict:
    """Marca como pagos os que ainda estão pendentes."""
    with lock:
        chosen = [get(id_, SHEET) for id_ in dict.fromkeys(ids)]
        pending = [p for p in chosen if p["status"] == PENDING]
        write([change(SHEET, p["id"], paid_on(p, day)) for p in pending], user)
        return {"pagos": len(pending), "ja_estavam_pagos": len(chosen) - len(pending),
                "valor": rules.money(sum(p["valor"] or 0 for p in pending))}


def reclassify(ids: list[int], data: dict, user: str) -> int:
    """Muda o tipo, a parcela do 13º ou o mês de vários holerites de uma vez. Devolve quantos mudaram."""
    fields = clean(data)
    with lock:
        people, stored, changed = registry.by_id(), {p["id"]: p for p in rows(SHEET)}, {}
        for id_ in dict.fromkeys(ids):
            current = get(id_, SHEET)
            new = {name: value for name, value in fields.items() if value != (current.get(name) or "")}
            if "tipo" in new and OVERTIME in (new["tipo"], current["tipo"]):  # a Prestação de Serviço tem centro de custo próprio
                new["centro_custo"] = registry.center_for(people.get(current["funcionario_id"], {}), new["tipo"])
            if new:
                changed[id_], stored[id_] = new, {**current, **new}
        same = Counter(key(p) for p in stored.values())
        repeated = sorted({stored[id_]["funcionario"] for id_ in changed if same[key(stored[id_])] > 1})
        if repeated and not data.get("confirmado"):
            names = ", ".join(repeated[:3]) + (f" e mais {len(repeated) - 3}" if len(repeated) > 3 else "")
            raise EmployeeError(409, "repetido", f"Com esta mudança, fica mais de um holerite do mesmo tipo e mês para {names}.")
        write([change(SHEET, id_, new) for id_, new in changed.items()], user)
        return len(changed)


def delete(ids: list[int], user: str) -> int:
    """Exclui os holerites, todos ou nenhum. As férias ligadas a eles continuam marcadas; os arquivos saem na próxima limpeza."""
    with lock:
        gone = {get(id_, SHEET)["id"] for id_ in ids}
        linked = [change(vacation.SHEET, v["id"], {"holerite_id": None}) for v in rows(vacation.SHEET) if v.get("holerite_id") in gone]
        write([*(remove(SHEET, id_) for id_ in gone), *linked], user)
        return len(gone)


def sign(id_: int, data: bytes, name: str, user: str) -> dict:
    """Guarda o holerite assinado que a pessoa anexou neste holerite."""
    get(id_, SHEET)
    meta = ctx.holerites.salvar(data, name or "holerite assinado")
    with lock:
        return public(write([change(SHEET, id_, _stored("assinado", meta))], user)[0])


def detach(id_: int, field: str, user: str) -> dict:
    """Tira o ``comprovante`` ou o ``assinado`` do holerite."""
    with lock:
        get(id_, SHEET)
        return public(write([change(SHEET, id_, {field: "", f"{field}_nome": ""})], user)[0])


def file_of(id_: int, field: str) -> tuple[Path, str, str]:
    """Um dos ``FILES`` do holerite, para abrir: caminho, tipo e nome."""
    found = ctx.holerites.visualizacao(RepositorioArquivos.id_de_caminho(get(id_, SHEET).get(field)) or "")
    if found is None:
        raise EmployeeError(404, "arquivo_nao_encontrado", FILES[field])
    return found
