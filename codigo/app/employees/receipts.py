"""Comprovantes do pagamento dos funcionários: de quem é, de qual holerite, e a baixa.

O comprovante mostra quanto a pessoa recebeu. Por isso o que chega por e-mail ou Telegram não fica na caixa de entrada, que todos os
usuários veem: vai para a aba Funcionários, como os holerites.

* De quem é: pela chave Pix do cadastro ou pelo nome de quem recebeu. O CPF, que o banco mostra pela metade, só desempata.
* O que chega sozinho dá baixa na hora quando não há dúvida: um holerite só, da mesma pessoa, com o mesmo valor e perto do prazo.
  Nos outros casos, e no que é enviado na própria aba, alguém confere e confirma.
* O que a pessoa anexa num holerite é daquele holerite, com qualquer valor: ele fica pago no dia que está no comprovante.
* O Pix que está em Pagamentos Pix com o mesmo valor, como o da Prestação de Serviço, continua lá: esse todos já veem.
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import date
from pathlib import Path

from .. import comprovante
from .. import contexto as ctx
from ..boleto.codigo import somente_digitos
from . import labor_rules as rules
from . import advances, payroll_check, payslip_reader, payslips, registry
from .base import EmployeeError, as_day, change, get, lock, month_name, rows, write
from .models import PENDING
from .payslip_reader import name_parts, plain

SHEET = payslips.SHEET
DAYS_AROUND = 20  # do prazo do holerite ao dia do comprovante: mais longe que isso, pode ser o de outro mês
MAX_CHOICES = 30
RE_CPF = re.compile(r"(?<![\w*•])[\d*•x]{3}\.?(\d{3})\.?(\d{3})-?[\d*•x]{2}(?![\w*•])")  # inteiro ou "***.222.333-**"


# --------------------------------------------------------------------------- de quem é


def _has_key(receipt: dict, key: str) -> bool:
    """A chave de quem recebeu é esta? O banco escreve o celular e o CPF com ou sem pontuação."""
    printed = re.sub(r"\s", "", str(receipt.get("chave_pix") or "")).lower()
    if key.startswith("+") or key.isdigit():
        return somente_digitos(key)[-11:] in somente_digitos(printed)
    return key in printed


def people_of(receipt: dict, people: list[dict]) -> list[dict]:
    """De quem pode ser o comprovante, entre os do cadastro. Vazio = não é de nenhum funcionário."""
    owner = [e for e in people if e.get("pix_chave") and _has_key(receipt, e["pix_chave"])]
    if owner:
        return owner
    name, text = receipt.get("beneficiario") or "", receipt.get("texto_normalizado") or ""
    if name:
        alike = [e for e in people if registry.look_alike(name, e["nome"]) and name_parts(name)[1] & name_parts(e["nome"])[1]]
    else:  # o banco usa um rótulo que o leitor não conhece: vale o nome completo em qualquer lugar, menos o de quem pagou
        payer, words = comprovante.pagador(text)["pagador"] or "", set(re.findall(r"[a-z0-9]+", text))
        alike = [e for e in people if name_parts(e["nome"])[1] and not registry.look_alike(payer, e["nome"])
                 and {name_parts(e["nome"])[0], *name_parts(e["nome"])[1]} <= words]
    same = [e for e in alike if plain(e["nome"]) == plain(name)] or alike
    numbers = {"".join(middle) for middle in RE_CPF.findall(text)}
    return [e for e in same if somente_digitos(e.get("cpf") or "")[3:9] in numbers] or same


def is_private(receipt: dict) -> bool:
    """É o pagamento de um funcionário, que só a aba deve mostrar?"""
    if receipt["codigos"] or not people_of(receipt, rows(registry.SHEET)):
        return False
    launched = comprovante.candidatos(receipt, ctx.repositorio.listar(), ctx.repositorio_pix.listar())
    return not any("mesmo valor" in c["motivos"] and len(c["motivos"]) > 1 for c in launched)


# --------------------------------------------------------------------------- de qual holerite


def options(receipt: dict) -> dict:
    """O que foi lido e os holerites que ele pode ter pago. ``sugerido``: o número do holerite, quando não há dúvida.

    É feito de novo a cada vez que a aba mostra o comprovante, porque o holerite pode ser guardado depois dele."""
    people, due = people_of(receipt, rows(registry.SHEET)), payslips.deadlines()
    value, paid_on = receipt.get("valor_pago"), as_day(receipt.get("data_pagamento"))
    day, ids = paid_on or date.today(), {e["id"] for e in people}

    def same_value(payslip: dict) -> bool:
        return value is not None and round(payslip["valor"] * 100) == round(value * 100)

    def days_away(payslip: dict) -> int:
        when = as_day(payslip["data_pagamento"]) or due(payslip)
        first, last = (when, when) if when else rules.month_bounds(payslip["competencia"])
        return max((first - day).days, (day - last).days, 0)

    stored = [p for p in rows(SHEET) if p["valor"]]
    theirs = [p for p in stored if p["funcionario_id"] in ids]
    near = [p for p in theirs if same_value(p) and days_away(p) <= DAYS_AROUND]
    free = [p for p in near if not p["comprovante"]]
    best = [p for p in free if p["status"] == PENDING] or free
    sure = len(best) == 1 and paid_on is not None and paid_on <= date.today() and not receipt.get("agendado")
    choices = theirs or [p for p in stored if same_value(p)] or [p for p in stored if p["status"] == PENDING]
    choices = sorted((p for p in choices if not p["comprovante"]), key=lambda p: (not same_value(p), p["status"] != PENDING, days_away(p)))
    return {"valor": value, "data": paid_on, "agendado": bool(receipt.get("agendado")), "beneficiario": receipt.get("beneficiario") or "",
            "pessoas": [e["nome"] for e in people], "sugerido": best[0]["id"] if sure else None,
            "holerites": [{**{name: p[name] for name in ("id", "funcionario", "tipo", "parcela", "valor", "status")},
                           "mes_nome": month_name(p["competencia"])} for p in choices[:MAX_CHOICES]],
            # outra cópia do mesmo comprovante: chegou pelo Telegram e por e-mail, por exemplo
            "repetido": bool(near and not free)}


def received() -> list[dict]:
    """Os holerites e os comprovantes que esperam na aba. Duas cópias do mesmo comprovante não são sugeridas para o mesmo holerite."""
    found, taken = [], set()
    for item in payslips.received():
        receipt = options(item["comprovante"]["extraido"]) if item["comprovante"] else None
        if receipt and receipt["sugerido"]:
            if receipt["sugerido"] in taken:
                receipt.update(sugerido=None, repetido=True)
            taken.add(receipt["sugerido"])
        found.append({**item, "comprovante": receipt})
    return found


# --------------------------------------------------------------------------- separar e guardar


def _groups(texts: list[str]) -> list[tuple[list[int], dict]]:
    """As páginas de cada comprovante e o que foi lido nele. O holerite e o boleto que vierem no meio ficam à parte (``{}``)."""
    groups: list[tuple[list[int], dict]] = []
    for index, text in enumerate(texts):
        other = payslip_reader.is_payslip(text) or comprovante.parece_boleto(text)
        receipt = comprovante.extrair(text) if comprovante.eh_comprovante(text) and not payslip_reader.is_payslip(text) else {}
        if groups and groups[-1][1] and not other and receipt.get("valor_pago") is None:
            groups[-1][0].append(index)  # sem um valor pago, é a segunda página do comprovante anterior
        else:
            groups.append(([index], receipt))
    return groups


def separate(data: bytes, texts: list[str], mine=is_private) -> tuple[bytes, list[int], list[tuple[bytes, dict]]]:
    """Tira do arquivo os comprovantes de funcionários. Quem paga vários de uma vez costuma mandar um PDF só, com um por página.

    Devolve ``(o arquivo sem eles, as páginas que ficaram, [(comprovante, o que foi lido), ...])``. ``texts``: o texto de cada página;
    ``mine(lido)`` diz se o comprovante sai."""
    taken, left = [], []
    for pages, receipt in _groups(texts):
        if receipt and mine(receipt):
            taken.append((pages, receipt))
        else:
            left += pages
    if not taken:
        return data, left, []
    parts = [pages for pages, _ in taken] + ([left] if left else [])
    files = payslip_reader.split(data, [payslip_reader.Draft({}, pages) for pages in parts])
    return files.pop() if left else b"", left, [(content, receipt) for content, (_, receipt) in zip(files, taken, strict=True)]


def keep(found: list[tuple[bytes, dict]], name: str) -> list[dict]:
    """Guarda os comprovantes na pasta da aba e devolve o que vai para a lista de espera (veja ``entrada.CaixaEntrada``)."""
    kept = []
    for number, (content, receipt) in enumerate(found, 1):
        who = receipt["beneficiario"] or f"comprovante {number}"
        meta = ctx.holerites.salvar(content, name if len(found) == 1 else f"{Path(name).stem} - {who}{Path(name).suffix}")
        payslip_id = options(receipt)["sugerido"]
        kept.append({"arquivo_id": meta["id"], "comprovante": {
            "extraido": receipt, "sugerido": {"aba": "holerites", "id": payslip_id} if payslip_id else None}})
    return kept


def read_upload(data: bytes, name: str, user: str, on_progress=None) -> dict:
    """Lê o arquivo enviado na aba: os comprovantes vão para a lista de espera, e os holerites são conferidos antes de guardar."""
    try:
        pages = payslip_reader.read_pages(data, on_progress)
    except payslip_reader.PayslipError as exc:
        raise EmployeeError(422, "leitura_falhou", str(exc)) from exc
    texts = dict.fromkeys(range(pages[-1].index + 1), "") | {page.index: page.text for page in pages}
    data, left, found = separate(data, list(texts.values()), mine=lambda receipt: True)
    if found:
        ctx.caixa_entrada.esperar(keep(found, name), name, user)
        pages = [replace(page, index=left.index(page.index)) for page in pages if page.index in left]
    drafts = payslips.read_file(data, name, pages) if pages else []
    return {"arquivo": name, "comprovantes": len(found),
            "holerites": [{**d, **payroll_check.of_draft(d), "avisos": [*d["avisos"], *advances.check(d)[0]]} for d in drafts]}


# --------------------------------------------------------------------------- dar baixa


def register(items: list[dict], user: str) -> list[dict]:
    """Dá baixa nos holerites e anexa os comprovantes, todos ou nenhum. ``items``: ``[{"holerite_id", "arquivo_id", "data"}, ...]``.

    O holerite que já estava pago só ganha o comprovante: a data que a pessoa informou fica."""
    with lock:
        operations, seen = [], set()
        for item in items:
            payslip, meta = get(item["holerite_id"], SHEET), ctx.holerites.meta(item["arquivo_id"] or "")
            if meta is None:
                raise EmployeeError(404, "arquivo_nao_encontrado", "O arquivo do comprovante não está mais aqui. Envie de novo.")
            if payslip["comprovante"] or payslip["id"] in seen:
                raise EmployeeError(409, "ja_tem_comprovante", f"Já há um comprovante para o holerite de {payslip['funcionario']}, "
                                    f"de {month_name(payslip['competencia'])}. Confira se não é o mesmo pagamento.")
            seen.add(payslip["id"])
            paid = payslips.paid_on(payslip, as_day(item["data"]) or date.today()) if payslip["status"] == PENDING else {}
            operations.append(change(SHEET, payslip["id"], {
                "comprovante": ctx.holerites.caminho_relativo(meta["id"]), "comprovante_nome": meta["nome"], **paid}))
        return [payslips.public(p) for p in write(operations, user)]


def attach(id_: int, data: bytes, name: str, user: str) -> dict:
    """O comprovante que a pessoa anexou neste holerite. Se não der para ler o dia, vale hoje. Agendamento não dá baixa.

    Devolve o holerite e, em ``comprovante``, o que foi lido (``valor`` e ``agendado``), para a tela avisar se não bater."""
    get(id_, SHEET)
    try:
        texts = [page.text for page in payslip_reader.read_pages(data)]
    except payslip_reader.PayslipError:
        texts = []
    receipt = next((receipt for _, receipt in _groups(texts) if receipt), {})
    meta = ctx.holerites.salvar(data, name or "comprovante")
    with lock:
        payslip, day = get(id_, SHEET), min(receipt.get("data_pagamento") or date.today(), date.today())
        paid = payslips.paid_on(payslip, day) if payslip["status"] == PENDING and not receipt.get("agendado") else {}
        saved = write([change(SHEET, id_, {"comprovante": ctx.holerites.caminho_relativo(meta["id"]), "comprovante_nome": meta["nome"],
                                           **paid})], user)[0]
    return {**payslips.public(saved), "comprovante": {"valor": receipt.get("valor_pago"), "agendado": bool(receipt.get("agendado"))}}


def _waiting(ids) -> dict[str, dict]:
    waiting = {item["id"]: item for item in payslips.received() if item["comprovante"]}
    if not set(ids) <= set(waiting):
        raise EmployeeError(404, "comprovante_nao_encontrado", "Este comprovante não está mais na lista. Atualize a página.")
    return waiting


def settle(chosen: dict[str, int], user: str) -> list[dict]:
    """Dá baixa com os comprovantes que esperavam. ``chosen``: ``{comprovante: holerite que a pessoa escolheu}``."""
    waiting = _waiting(chosen)
    saved = register([{"holerite_id": payslip_id, "arquivo_id": waiting[id_]["arquivo_id"],
                       "data": waiting[id_]["comprovante"]["extraido"]["data_pagamento"]} for id_, payslip_id in chosen.items()], user)
    ctx.caixa_entrada.concluir_holerites(set(chosen), "pago")
    return saved


def give_back(id_: str) -> None:
    """Não era de um funcionário: o comprovante volta para Recebidos, em Ler boletos, com os boletos e Pix parecidos."""
    item = _waiting([id_])[id_]
    path, receipt = ctx.holerites.caminho_original(item["arquivo_id"]), item["comprovante"]["extraido"]
    if path is None:
        raise EmployeeError(404, "arquivo_nao_encontrado", "O arquivo do comprovante não está mais aqui. Envie de novo.")
    receipt = {**receipt, "data_pagamento": as_day(receipt["data_pagamento"]), "vencimento": as_day(receipt["vencimento"])}
    launched = comprovante.candidatos(receipt, ctx.repositorio.listar(), ctx.repositorio_pix.listar())
    ctx.caixa_entrada.virar_comprovante(id_, {
        "boletos": [], "pix": [], "arquivo": ctx.arquivos.salvar(path.read_bytes(), item["nome_arquivo"]),
        "comprovante": {"extraido": comprovante.publico(receipt), "candidatos": launched, "sugerido": None}})
    ctx.holerites.remover(item["arquivo_id"])
