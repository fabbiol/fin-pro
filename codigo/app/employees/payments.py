"""O pagamento dos funcionários: o Pix de um holerite, quem já recebeu e o que pode estar contado duas vezes em Pix e no Caixa.

Só procura, não grava nada. Um Pix não diz de qual funcionário é: a pessoa é achada pelo nome do recebedor ou da descrição, e
o período da Prestação de Serviço, pela descrição ("outubro/novembro de 2026") ou, sem ela, pela data.
"""

from __future__ import annotations

import re
from datetime import timedelta

from .. import contexto as ctx
from .. import cost_center
from ..caixa.servico import saidas_para_gastos
from ..pix import formatar_chave, gerar_copia_e_cola, qrcode_svg
from . import labor_rules as rules
from .base import as_day, get, month_name
from .models import DEFAULT_CENTER, PAID
from .payslip_reader import MONTHS, RE_PERIOD, name_parts, plain

SERVICE_WORDS = re.compile(r"\b(?:diarias?|prestacao|servicos?|horas?)\b")
PAYROLL_WORDS = re.compile(r"\b(?:salarios?|holerites?|folha|ferias|13|decimo|adiantamento|vale|rescisao)\b")


def entries() -> list[dict]:
    """Os Pix e os gastos do Caixa num formato só, com as palavras em que se procura o nome da pessoa.

    Um pagamento dividido entre centros de custo (o salário e o serviço no mesmo Pix) vira um lançamento para cada parte."""
    found = [("Pix", r["id"], r.get("recebedor"), r.get("descricao"), r.get("valor_pago") or r.get("valor"),
              as_day(r.get("data_pagamento") or r.get("vencimento")), r.get("status") == PAID, r.get("centro_custo"))
             for r in ctx.repositorio_pix.listar() if r.get("status") != "Cancelado"]
    found += [("Caixa", r["id"], r["pago_por"], f"{r['beneficiario']} {r['descricao']}", r["valor"], as_day(r["data_pagamento"]), True,
               r["centro_custo"]) for r in saidas_para_gastos()]
    result = []
    for place, id_, receiver, description, value, day, paid, center in found:
        parts = cost_center.allocate(center, value) if value and day else []
        result += [{"onde": place, "id": id_, "recebedor": plain(receiver), "descricao": plain(description), "valor": share, "data": day,
                    "pago": paid, "centro_custo": name, "dividido": len(parts) > 1,
                    "palavras": set(re.findall(r"[a-z0-9]+", plain(f"{receiver} {description}")))} for name, share in parts]
    return result


def last_keys() -> dict[str, dict]:
    """A última chave Pix usada para cada recebedor, pelo nome completo: ``{"maria da silva": {"tipo_chave", "chave"}}``."""
    return {plain(r["recebedor"]): {"tipo_chave": r["tipo_chave"], "chave": r["chave"]}
            for r in sorted(ctx.repositorio_pix.listar(), key=lambda r: r["id"]) if r.get("recebedor") and r.get("chave")}


def key_of(employee: dict, last: dict[str, dict]) -> dict | None:
    """A chave Pix da pessoa: a do cadastro ou, sem ela, a do último Pix (``last``: o que ``last_keys`` devolveu)."""
    if employee.get("pix_chave"):
        return {"tipo_chave": employee["pix_tipo"], "chave": employee["pix_chave"]}
    return last.get(plain(employee.get("nome")))


def pix_of(payslip_id: int) -> dict:
    """O Pix de um holerite, para pagar pelo QR code ou pelo código. Ele não é lançado em Pagamentos Pix, que todos os usuários veem.

    Sem a chave no cadastro, vem só a sugestão: a do último Pix para a pessoa."""
    payslip = get(payslip_id, "holerites")
    employee = get(payslip["funcionario_id"], "funcionarios")
    kind, key = employee.get("pix_tipo") or "", employee.get("pix_chave") or ""
    result = {"recebedor": employee["nome"], "valor": payslip["valor"], "tipo_chave": kind, "chave": key}
    if not key:
        return {**result, "sugestao": key_of(employee, last_keys())}
    code = gerar_copia_e_cola(kind, key, payslip["valor"], employee["nome"],
                              descricao=f"{payslip['tipo']} {month_name(payslip['competencia'])}")
    return {**result, "chave_formatada": formatar_chave(kind, key), "copia_e_cola": code, "qrcode": qrcode_svg(code).decode()}


def closeness(name: str, entry: dict) -> int:
    """O quanto o lançamento fala desta pessoa. 0 = não fala; 1 = só tem o primeiro nome no meio do texto; 2 ou mais = tem
    também sobrenomes, ou o recebedor é só o primeiro nome."""
    first, surnames = name_parts(name)
    return 1 + len(surnames & entry["palavras"]) + (entry["recebedor"] == first) if first in entry["palavras"] else 0


def is_about(name: str, entry: dict) -> bool:
    """Com o mesmo valor, o primeiro nome basta se a descrição falar de salário, diária…"""
    score = closeness(name, entry)
    return score > 1 or bool(score and (PAYROLL_WORDS.search(entry["descricao"]) or SERVICE_WORDS.search(entry["descricao"])))


def _period(entry: dict) -> str:
    """O período pago: o escrito na descrição ou o que já tinha fechado na data (com 3 dias de folga, para quem paga antes)."""
    written = RE_PERIOD.search(entry["descricao"])
    if written:
        return f"{written[2]}-{MONTHS.index(written[1]) + 1:02d}"
    return f"{entry['data'] - timedelta(days=rules.CLOSING_DAY - 4):%Y-%m}"


def of_service(period: str, people: list[dict], everyone: dict[int, dict], center: str) -> dict[int, dict]:
    """O que cada pessoa já recebeu da Prestação de Serviço do período: ``{funcionario_id: pagamento}``.

    Primeiro vale o lançamento com o valor exato. Sem ele, somam-se os Pix para a pessoa que falam do serviço ou estão no
    centro de custo dele: um pagamento com desconto ou em duas vezes. ``everyone``: o cadastro inteiro, para um Pix de
    "José Antônio da Silva" não contar para "José Carlos da Silva"."""
    candidates = []
    for entry in sorted(entries(), key=lambda e: (not e["pago"], e["data"])):
        if _period(entry) == period:
            scores = {id_: closeness(employee["nome"], entry) for id_, employee in everyone.items()}
            best = max(scores.values(), default=0)
            candidates.append((entry, best, {id_ for id_, score in scores.items() if score and score == best}))
    chosen: dict[int, list[dict]] = {}
    for person in people:
        exact = next((c for c in candidates if person["funcionario_id"] in c[2] and round(c[0]["valor"] * 100) == round(person["total"] * 100)
                      and is_about(person["funcionario"], c[0])), None)
        if exact:
            candidates.remove(exact)  # cada lançamento paga uma pessoa só
            chosen[person["funcionario_id"]] = [exact[0]]
    for person in people:
        if person["funcionario_id"] not in chosen:
            chosen[person["funcionario_id"]] = [
                entry for entry, best, who in candidates if who == {person["funcionario_id"]} and best > 1 and entry["onde"] == "Pix"
                and (entry["centro_custo"].lower() == center.lower() or not entry["dividido"] and SERVICE_WORDS.search(entry["descricao"]))]
    return {id_: _payment(found, center, everyone.get(id_, {})) for id_, found in chosen.items() if found}


def _payment(found: list[dict], center: str, employee: dict) -> dict:
    salary = {"", DEFAULT_CENTER.lower(), (employee.get("centro_custo") or "").lower()} - {center.lower()}
    return {"situacao": "pago" if all(e["pago"] for e in found) else "lancado", "onde": found[0]["onde"], "data": max(e["data"] for e in found),
            "valor": rules.money(sum(e["valor"] for e in found)), "ids": [e["id"] for e in found],
            # Pix sem centro de custo ou no centro dos salários: em Gastos, ficam misturados
            "no_salario": [e["id"] for e in found if e["onde"] == "Pix" and not e["dividido"] and e["centro_custo"].lower() in salary]}
