"""Aba Funcionários pela API: holerites, Prestação de Serviço (horas pagas por diária), férias, 13º, cadastro e permissão."""

import io
import time
import zipfile
from datetime import date

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from payslip_samples import COMPANY, JOAO, MARIA, PEDRO, THIRTEENTH_FINAL, THIRTEENTH_FIRST, everyone, pdf, two_copies, vacation_slip

from app import acesso, contexto, main, relatorio_geral, usuarios
from app.arquivos import RepositorioArquivos
from app.banco import BancoBoletos
from app.boleto import leitores
from app.employees import advances, base, holidays, overtime, overview, payslips, receipts, registry, reports, vacation
from app.employees.models import EMPLOYEE_SHEETS, OVERTIME
from app.rotas import employees as routes

URL = "/api/funcionarios"
TODAY = date(2026, 12, 28)  # segunda-feira; o período aberto da Prestação de Serviço é o de dezembro/janeiro
NET = 2277.27  # o líquido de SALARY_ITEMS


class FrozenDate(date):
    @classmethod
    def today(cls):
        return cls(TODAY.year, TODAY.month, TODAY.day)


@pytest.fixture(autouse=True)
def system(tmp_path, monkeypatch):
    """Banco, holerites e centros de custo só do teste, com o dia de hoje parado em 28/12/2026."""
    bank = BancoBoletos(tmp_path / "funcionarios.db", tmp_path / "funcionarios.xlsx", tmp_path / "backups", abas=EMPLOYEE_SHEETS,
                        centros=False, nome_backup="funcionarios")
    accounts = BancoBoletos(tmp_path / "boletos.db", tmp_path / "boletos.xlsx", tmp_path / "backups")
    accounts.garantir()
    monkeypatch.setattr(contexto, "funcionarios", bank)
    monkeypatch.setattr(contexto, "planilha", accounts)
    monkeypatch.setattr(contexto, "holerites", RepositorioArquivos(tmp_path / "holerites"))
    for module in (advances, base, holidays, overtime, overview, payslips, receipts, registry, reports, routes, vacation):
        monkeypatch.setattr(module, "date", FrozenDate)
    yield bank
    bank.parar()
    accounts.parar()


@pytest.fixture
def client(system):
    with TestClient(main.app, client=("127.0.0.1", 50000)) as test_client:
        yield test_client


def _finished(client, data: bytes) -> dict:
    """Envia o arquivo e espera a leitura em segundo plano."""
    answer = client.post(f"{URL}/holerites/ler", files={"arquivo": ("folha.pdf", data, "application/pdf")})
    assert answer.status_code == 202, answer.text
    task = answer.json()
    for _ in range(600):
        if task["status"] in ("concluida", "erro"):
            return task
        time.sleep(0.05)
        task = client.get(f"{URL}/holerites/ler/{task['id']}").json()
    raise AssertionError("a leitura não terminou")


def _read(client, data: bytes) -> list[dict]:
    task = _finished(client, data)
    assert task["status"] == "concluida", task
    return task["resultado"]["holerites"]


def _line(found: dict, **changes) -> dict:
    """A linha como a tela manda depois da conferência: cadastra quem é novo e guarda como a pagar."""
    person = {k: found[k] or None for k in ("nome", "cpf", "codigo", "cargo", "departamento", "empregador", "empregador_cnpj", "admissao")}
    keep = ("rascunho", "funcionario_id", "competencia", "tipo", "parcela", "valor", "proventos", "descontos", "salario_base", "inss", "irrf",
            "fgts", "itens")
    return {**{k: found[k] for k in keep}, "novo": None if found["funcionario_id"] else person, "lido": person, **changes}


def _save(client, lines: list[dict], discarded=()):
    return client.post(f"{URL}/holerites", json={"holerites": lines, "descartados": list(discarded)})


def _employee(client, **data) -> dict:
    answer = client.post(URL, json={"nome": MARIA["name"], "cpf": MARIA["cpf"], "admissao": "2024-03-10", "salario": 2310, **data})
    assert answer.status_code == 201, answer.text
    return answer.json()


def _error(answer, status: int, code: str) -> dict:
    assert answer.status_code == status, answer.text
    assert answer.json()["detail"]["codigo"] == code, answer.text
    return answer.json()["detail"]


# --------------------------------------------------------------------------- holerites: ler, conferir e guardar


def test_pdf_da_contabilidade_vira_cadastro_e_holerites(client):
    found = _read(client, everyone())
    assert [(f["nome"], f["funcionario_id"], f["repetido"], f["avisos"]) for f in found] == [
        (p["name"], None, None, []) for p in (MARIA, JOAO, PEDRO)]
    assert client.get(f"{URL}/holerites").json()["holerites"] == []  # ler não guarda nada

    saved = _save(client, [_line(f) for f in found])
    assert saved.status_code == 201, saved.text
    assert saved.json()["novos_funcionarios"] == 3
    people = {e["nome"]: e for e in client.get(URL).json()["funcionarios"]}
    assert set(people) == {MARIA["name"], JOAO["name"], PEDRO["name"]}
    maria = people[MARIA["name"]]
    assert (maria["cpf"], maria["admissao"], maria["salario"], maria["centro_custo"]) == (MARIA["cpf"], "2024-03-10", 2310.0, "Pessoal")
    assert (maria["diaria"], maria["diaria_fixa"]) == (133.27, None)  # 2.310 ÷ 26 + 50%
    assert maria["falta"] == ["ferias_desde"]  # mais de um ano de casa: o sistema não sabe o que já foi tirado

    listed = client.get(f"{URL}/holerites", params={"mes": "2026-11"}).json()
    assert listed["total"] == {"quantidade": 3, "valor": round(3 * NET, 2)} == listed["a_pagar"]
    assert listed["sem_holerite"] == [] and listed["meses"] == ["2026-11"]
    drivers = client.get(f"{URL}/holerites", params={"q": "motorista"}).json()["holerites"]
    assert [p["funcionario"] for p in drivers] == [PEDRO["name"]]  # a busca também acha pela função
    first = next(p for p in listed["holerites"] if p["funcionario"] == MARIA["name"])
    assert first["itens"][0] == {"descricao": "SALARIO EMPREGADO", "referencia": "30 Dias", "vencimento": 2310.0, "desconto": None}
    file = client.get(f"{URL}/holerites/{first['id']}/arquivo")
    assert file.headers["content-type"] == "application/pdf" and "no-store" in file.headers["cache-control"]
    pages, _ = leitores.ler_pdf(file.content)
    text = " ".join(s.texto for p in pages for s in p.segmentos)
    assert MARIA["name"] in text and JOAO["name"] not in text  # cada um só com a sua folha


def test_o_mesmo_holerite_nao_entra_duas_vezes_sem_a_pessoa_escolher(client):
    data = pdf([two_copies(MARIA)])
    first = _save(client, [_line(_read(client, data)[0], pago=True, data="2026-12-05")]).json()["guardados"][0]
    client.post(f"{URL}/holerites/{first['id']}/comprovante", files={"arquivo": ("pix.pdf", b"%PDF-1.4 recibo", "application/pdf")})

    again = _read(client, data)[0]
    assert again["funcionario_id"] == first["funcionario_id"] and again["achado_por"] == "cpf"
    assert again["repetido"]["id"] == first["id"] and again["repetido"]["status"] == "Pago"
    detail = _error(_save(client, [_line(again)]), 422, "conferir_linhas")
    assert detail["linhas"][0]["codigo"] == "repetido" and detail["linhas"][0]["repetido"]["id"] == first["id"]
    assert client.get(f"{URL}/holerites").json()["total"]["quantidade"] == 1

    # substituir: entra o arquivo novo e o valor corrigido, mas o pagamento e o comprovante continuam
    replaced = _save(client, [_line(again, substitui=first["id"], valor=2300)]).json()
    assert replaced["substituidos"] == 1
    after = replaced["guardados"][0]
    assert (after["id"], after["valor"], after["status"], after["data_pagamento"][:10]) == (first["id"], 2300, "Pago", "2026-12-05")
    assert after["tem_comprovante"] and after["arquivo"] != first["arquivo"]

    both = _save(client, [_line(_read(client, data)[0], confirmado=True)])
    assert both.status_code == 201 and client.get(f"{URL}/holerites").json()["total"]["quantidade"] == 2


def test_se_uma_linha_tem_problema_nada_e_guardado_e_todas_sao_mostradas(client):
    found = _read(client, everyone())
    lines = [_line(found[0]), _line(found[1], novo=None), _line(found[2], valor=None)]
    detail = _error(_save(client, lines), 422, "conferir_linhas")
    assert [(p["indice"], p["codigo"]) for p in detail["linhas"]] == [(1, "sem_funcionario"), (2, "valor_invalido")]
    assert client.get(URL).json()["funcionarios"] == [] and client.get(f"{URL}/holerites").json()["holerites"] == []
    # a mesma pessoa duas vezes na lista também é barrada
    twice = _error(_save(client, [_line(found[0]), _line(_read(client, pdf([two_copies(MARIA)]))[0])]), 422, "conferir_linhas")
    assert twice["linhas"][0]["codigo"] == "repetido_na_lista"


def test_rascunho_descartado_e_arquivo_guardado_uma_vez_so(client):
    found = _read(client, everyone())
    saved = _save(client, [_line(found[0])], discarded=[found[1]["rascunho"]])
    assert saved.status_code == 201
    assert client.get(f"{URL}/holerites/rascunhos/{found[1]['rascunho']}").status_code == 404
    assert client.get(f"{URL}/holerites/rascunhos/{found[2]['rascunho']}").status_code == 200  # ainda não decidiu
    detail = _error(_save(client, [_line(found[0])]), 422, "conferir_linhas")  # dois cliques em Guardar
    assert detail["linhas"][0]["codigo"] == "ja_guardado"
    assert client.post(f"{URL}/holerites/descartar", json={"rascunhos": [found[0]["rascunho"], found[2]["rascunho"]]}).json() == {"apagados": 1}


def test_arquivo_que_nao_e_holerite_pode_ser_preenchido_a_mao(client):
    found = _read(client, pdf([lambda c: c.drawString(50, 700, "Lista de compras")]))[0]
    assert found["nome"] == "" and found["valor"] is None and "Não reconheci um holerite" in found["avisos"][0]
    maria = _employee(client)
    saved = _save(client, [_line(found, funcionario_id=maria["id"], novo=None, competencia="2026-10", valor=1900.5)])
    assert saved.status_code == 201 and saved.json()["guardados"][0]["funcionario"] == MARIA["name"]


def test_holerite_completa_so_o_que_falta_no_cadastro(client):
    maria = _employee(client, cpf="", salario=2000, cargo="Secretária")
    found = _read(client, pdf([two_copies(MARIA)]))[0]
    assert (found["funcionario_id"], found["achado_por"]) == (maria["id"], "nome")
    assert "salário base deste holerite é diferente" in " ".join(found["avisos"])
    _save(client, [_line(found)])
    after = client.get(f"{URL}/{maria['id']}").json()["funcionario"]
    assert (after["cpf"], after["cargo"], after["salario"], after["empregador"]) == (MARIA["cpf"], "Secretária", 2000, COMPANY)
    # só com o pedido da pessoa o salário muda; e a diária é refeita do período que fecha no mês do holerite em diante
    _sheet(client, "2026-10", (maria["id"], "2026-10-20", 480))
    _sheet(client, "2026-11", (maria["id"], "2026-10-21", 480))
    again = _read(client, pdf([two_copies(MARIA)]))[0]
    assert _save(client, [_line(again, substitui=again["repetido"]["id"], atualizar_salario=True)]).status_code == 201
    assert client.get(f"{URL}/{maria['id']}").json()["funcionario"]["salario"] == 2310
    assert [_services(client, month)["lancamentos"][0]["diaria"] for month in ("2026-10", "2026-11")] == [115.38, 133.27]


def test_avisa_quando_o_cpf_do_holerite_esta_no_cadastro_de_outra_pessoa(client):
    joao = _employee(client, nome=JOAO["name"], cpf=MARIA["cpf"])  # o CPF da Maria foi digitado no cadastro do João
    found = _read(client, pdf([two_copies(MARIA)]))[0]
    assert found["funcionario_id"] == joao["id"]
    assert f"no nome de {MARIA['name']}, mas o CPF é o do cadastro de {JOAO['name']}" in found["avisos"][0]
    # o mesmo nome escrito mais curto não é outra pessoa
    assert client.patch(f"{URL}/{joao['id']}", json={"nome": "Maria Santos"}).status_code == 200
    assert not any("no nome de" in w for w in _read(client, pdf([two_copies(MARIA)]))[0]["avisos"])


@pytest.mark.parametrize("employee, how, note", [
    ({"nome": "Maria Exemplo dos Santos"}, "nome", ""),
    ({"nome": "Maria Exemplo", "codigo": "12"}, "codigo", ""),  # o mesmo código e a mesma admissão: é a pessoa
    ({"nome": "Maria Ezemplo dos Santos", "codigo": "12"}, "codigo", ""),
    ({"nome": "Maria E. Santos"}, "parecido", "Reconheci pelo nome parecido"),
    ({"nome": "Maria"}, "parecido", "Reconheci pelo nome parecido"),
    ({"nome": "Maria Exemplo", "codigo": "99"}, "", "No cadastro já há Maria Exemplo"),
    ({"nome": "Maria Exemplo", "admissao": "2020-01-06"}, "", "No cadastro já há Maria Exemplo"),
    ({"nome": "Marta Exemplo dos Santos"}, "", "")])
def test_holerite_sem_cpf_acha_a_pessoa_no_cadastro(client, employee, how, note):
    saved = _employee(client, **{"cpf": None, "salario": 6000, **employee})
    found = _read(client, pdf([two_copies(MARIA, **THIRTEENTH_FIRST)]))[0]
    assert (found["achado_por"], found["funcionario_id"]) == (how, saved["id"] if how else None)
    assert [text.startswith(note) for text in found["avisos"]] == ([True] if note else []), found["avisos"]


def test_dois_parecidos_no_cadastro_a_pessoa_escolhe(client):
    for name in ("Maria Exemplo", "Maria dos Santos"):
        _employee(client, nome=name, cpf=None)
    found = _read(client, pdf([two_copies(MARIA, **THIRTEENTH_FIRST)]))[0]
    assert found["funcionario_id"] is None and found["avisos"][0].startswith("No cadastro já há Maria Exemplo e Maria dos Santos")


@pytest.mark.parametrize("bonus_first", [False, True], ids=["mensal antes", "13º antes"])
def test_o_holerite_do_mes_e_o_do_13_juntos_cadastram_a_pessoa_uma_vez_so(client, bonus_first):
    """O do mês traz o CPF e o do 13º, não: é a mesma pessoa nova, e o cadastro fica com o CPF."""
    files = [everyone(), everyone(**THIRTEENTH_FIRST)]
    found = [line for data in (reversed(files) if bonus_first else files) for line in _read(client, data)]
    saved = _save(client, [_line(f) for f in found])
    assert saved.status_code == 201 and (saved.json()["novos_funcionarios"], len(saved.json()["guardados"])) == (3, 6), saved.text
    people = client.get(URL).json()["funcionarios"]
    assert sorted((e["nome"], e["cpf"]) for e in people) == sorted((p["name"], p["cpf"]) for p in (MARIA, JOAO, PEDRO))


def test_recibo_de_ferias_ja_marca_as_ferias(client):
    maria = _employee(client, ferias_desde="2025-03-10")
    found = _read(client, vacation_slip())[0]
    trip = {"periodo_inicio": found["periodo_inicio"], "data_inicio": found["data_inicio"], "dias": 20, "dias_vendidos": found["dias_vendidos"]}
    saved = _save(client, [_line(found, competencia="2027-01", ferias=trip, pago=False, data="2026-12-30")])
    assert saved.status_code == 201, saved.text
    payslip = saved.json()["guardados"][0]
    period = client.get(f"{URL}/ferias").json()["pessoas"][0]["periodos"][0]
    assert (period["situacao"], period["saldo"], period["marcadas"][0]["holerite_id"]) == ("Marcada", 0, payslip["id"])
    assert client.post(f"{URL}/holerites/excluir", json={"ids": [payslip["id"]]}).json() == {"excluidos": 1}
    assert client.get(f"{URL}/ferias").json()["pessoas"][0]["periodos"][0]["marcadas"][0]["holerite_id"] is None  # as férias ficam
    assert maria["id"] == client.get(f"{URL}/ferias").json()["agenda"][0]["funcionario_id"]


def test_ferias_divididas_no_mesmo_arquivo_enxergam_uma_a_outra(client):
    """Duas partes do mesmo período, guardadas de uma vez: juntas não podem passar dos 30 dias."""
    _employee(client, ferias_desde="2025-03-10")
    slips = [_read(client, vacation_slip())[0], _read(client, vacation_slip())[0]]
    trips = [{"periodo_inicio": "2025-03-10", "data_inicio": day, "dias": 20} for day in ("2027-01-04", "2027-02-01")]
    lines = [_line(f, competencia=m, ferias=trip) for f, m, trip in zip(slips, ("2027-01", "2027-02"), trips, strict=True)]
    assert _error(_save(client, lines), 422, "conferir_linhas")["linhas"][0]["codigo"] == "dias_demais"
    lines[1]["ferias"]["dias"] = 10
    assert _save(client, lines).status_code == 201
    assert client.get(f"{URL}/ferias").json()["pessoas"][0]["periodos"][0]["tirados"] == 30


def test_pagar_corrigir_e_comprovante(client):
    saved = _save(client, [_line(f, pago=False, data="2026-12-07") for f in _read(client, everyone())]).json()["guardados"]
    ids = [p["id"] for p in saved]
    assert client.get(f"{URL}/holerites").json()["atrasados"]["quantidade"] == 3
    _error(client.post(f"{URL}/holerites/pagar", json={"ids": ids, "data": "2027-01-05"}), 422, "data_futura")
    assert client.post(f"{URL}/holerites/pagar", json={"ids": ids[:2], "data": "2026-12-07"}).json() == {
        "pagos": 2, "ja_estavam_pagos": 0, "valor": round(2 * NET, 2)}
    assert client.post(f"{URL}/holerites/pagar", json={"ids": ids, "data": "2026-12-08"}).json()["ja_estavam_pagos"] == 2

    one = client.patch(f"{URL}/holerites/{ids[0]}", json={"competencia": "2026-10", "observacoes": "refeito"}).json()
    assert (one["competencia"], one["data_pagamento"][:10], one["observacoes"]) == ("2026-10", "2026-12-07", "refeito")
    assert client.patch(f"{URL}/holerites/{ids[0]}", json={"centro_custo": "Obras"}).json()["centro_custo"] == "Obras"
    assert [line["centro_custo"] for line in overview.for_spending() if line["competencia"] == "2026-10"] == ["Obras"]
    back = client.patch(f"{URL}/holerites/{ids[0]}", json={"pago": False, "data": None}).json()
    assert (back["status"], back["data_pagamento"], back["vencimento"]) == ("Pendente", None, None)
    moved = {"funcionario_id": saved[1]["funcionario_id"], "competencia": "2026-11"}
    _error(client.patch(f"{URL}/holerites/{ids[0]}", json=moved), 409, "repetido")
    assert client.patch(f"{URL}/holerites/{ids[0]}", json={**moved, "confirmado": True}).json()["funcionario"] == JOAO["name"]

    receipt = client.post(f"{URL}/holerites/{ids[1]}/comprovante", files={"arquivo": ("pix.pdf", b"%PDF-1.4 recibo", "application/pdf")})
    assert receipt.json()["tem_comprovante"] and client.get(f"{URL}/holerites/{ids[1]}/comprovante").content == b"%PDF-1.4 recibo"
    assert client.post(f"{URL}/holerites/{ids[1]}/comprovante", files={"arquivo": ("x.txt", b"nada", "text/plain")}).status_code == 422
    assert client.delete(f"{URL}/holerites/{ids[1]}/comprovante").json()["tem_comprovante"] is False
    _error(client.get(f"{URL}/holerites/{ids[1]}/comprovante"), 404, "arquivo_nao_encontrado")


@pytest.fixture
def bonuses(client) -> dict:
    """Os dois arquivos do 13º guardados, com três pessoas cada: os números dos holerites de cada parcela. Só a 1ª foi paga."""
    ids = {}
    for name, model in (("1ª parcela", THIRTEENTH_FIRST), ("2ª parcela", THIRTEENTH_FINAL)):
        lines = [_line(f, pago=name == "1ª parcela", data="2026-12-18") for f in _read(client, everyone(**model))]
        ids[name] = [p["id"] for p in _save(client, lines).json()["guardados"]]
    return ids


def _saved_bonuses(client) -> dict:
    """Os holerites guardados que a aba do 13º mostra, por parcela."""
    return {group["parcela"]: [p["id"] for p in group["holerites"]] for group in _thirteenth(client)[0]["guardados"]}


def test_o_13_separado_por_parcela(client, bonuses):
    assert _saved_bonuses(client) == bonuses
    _save(client, [_line(f) for f in _read(client, everyone())])
    page = client.get(f"{URL}/holerites", params={"mes": "2026-12", "parcela": "2ª parcela"}).json()
    assert sorted(p["id"] for p in page["holerites"]) == bonuses["2ª parcela"] and page["sem_holerite"] == []
    page = client.get(f"{URL}/holerites", params={"ano": "2026", "parcela": "1ª parcela"}).json()
    assert (page["total"], page["pagos"]["quantidade"]) == ({"quantidade": 3, "valor": 9000}, 3)
    assert [(i["parcela"], i["quantidade"]) for i in page["por_parcela"]] == [("1ª parcela", 3), ("2ª parcela", 3)]
    sheet = client.get(f"{URL}/holerites/exportar", params={"ano": "2026", "tipo": "13º salário", "parcela": "1ª parcela"}).content
    rows = list(load_workbook(io.BytesIO(sheet)).active.iter_rows(values_only=True))
    assert "13º salário · 1ª parcela" in rows[1][0] and [row[4] for row in rows[4:7]] == ["1ª parcela"] * 3


def test_excluir_varios_holerites_de_uma_vez(client, bonuses):
    def spent() -> float:
        return round(sum(line["valor"] for line in overview.for_spending()), 2)

    before, first = spent(), bonuses["1ª parcela"]
    _error(client.post(f"{URL}/holerites/excluir", json={"ids": [*first, 999]}), 404, "nao_encontrado")
    assert client.post(f"{URL}/holerites/excluir", json={"ids": []}).status_code == 422
    assert (_saved_bonuses(client), spent()) == (bonuses, before)  # um deles não existe: nenhum é excluído
    assert client.post(f"{URL}/holerites/excluir", json={"ids": [*first, first[0]]}).json() == {"excluidos": 3}  # mesmo já pagos
    assert (_saved_bonuses(client), spent()) == ({"2ª parcela": bonuses["2ª parcela"]}, round(before - 9000, 2))
    assert len(client.get(URL).json()["funcionarios"]) == 3  # as pessoas continuam no cadastro
    assert [f["repetido"] for f in _read(client, everyone(**THIRTEENTH_FIRST))] == [None] * 3  # e o arquivo pode ser enviado de novo


def test_mudar_a_parcela_o_tipo_ou_o_mes_de_varios(client, bonuses):
    first, second = bonuses.values()

    def move(ids: list, **changes) -> int:
        answer = client.post(f"{URL}/holerites/tipo", json={"ids": ids, **changes})
        assert answer.status_code == 200, answer.text
        return answer.json()["alterados"]

    whole = {"tipo": "13º salário", "parcela": "Parcela única"}
    assert (move(second, **whole), move(second, **whole)) == (3, 0)  # na segunda vez já estava assim
    assert _saved_bonuses(client) == {"1ª parcela": first, "Parcela única": second}
    assert move(second[:1], competencia="2026-10") == 1
    one = client.get(f"{URL}/holerites", params={"mes": "2026-10"}).json()["holerites"][0]
    assert (one["id"], one["parcela"], one["status"]) == (second[0], "Parcela única", "Pendente")  # só o mês mudou

    # o mesmo tipo, mês e parcela de outro holerite da pessoa: a tela pergunta antes
    clash = {"ids": second, "tipo": "13º salário", "parcela": "1ª parcela", "competencia": "2026-11"}
    repeated = _error(client.post(f"{URL}/holerites/tipo", json=clash), 409, "repetido")
    assert all(p["name"] in repeated["mensagem"] for p in (MARIA, JOAO, PEDRO)) and _saved_bonuses(client)["1ª parcela"] == first
    assert move(second, tipo="13º salário", parcela="1ª parcela", competencia="2026-11", confirmado=True) == 3
    assert sorted(_saved_bonuses(client)["1ª parcela"]) == sorted(first + second)

    # a Prestação de Serviço tem centro de custo próprio, na ida e na volta
    for kind, cost_center in (("Prestação de Serviço", "Prestação de Serviço"), ("Pagamento", "Pessoal")):
        assert move(second, tipo=kind) == 3 and _saved_bonuses(client) == {"1ª parcela": first}
        moved = client.get(f"{URL}/holerites", params={"tipo": kind}).json()["holerites"]
        assert [(p["parcela"] or "", p["centro_custo"]) for p in moved] == [("", cost_center)] * 3

    for wrong, code in (({"tipo": "Outro"}, "tipo_invalido"), ({"tipo": "13º salário", "parcela": "3ª"}, "parcela_invalida"),
                        ({"competencia": ""}, "mes_invalido"), ({"competencia": "2028-01"}, "mes_invalido")):
        _error(client.post(f"{URL}/holerites/tipo", json={"ids": first, **wrong}), 422, code)
    _error(client.post(f"{URL}/holerites/tipo", json={"ids": [*first, 999], **whole}), 404, "nao_encontrado")
    assert _saved_bonuses(client) == {"1ª parcela": first}


# --------------------------------------------------------------------------- Prestação de Serviço


def _sheet(client, month: str, *cells, dailies=()):
    """Guarda a planilha de um período. Cada célula: ``(funcionário, dia, minutos, antes, motivo, adicional)``; ``antes`` começa em 0."""
    fields = ("funcionario_id", "data", "minutos", "antes", "observacoes", "adicional")
    return client.post(f"{URL}/horas", json={
        "mes": month, "celulas": [{"antes": 0, **dict(zip(fields, cell, strict=False))} for cell in cells],
        "diarias": [{"funcionario_id": id_, "diaria": value} for id_, value in dailies]})


def _services(client, month: str) -> dict:
    return client.get(f"{URL}/horas", params={"mes": month}).json()


def _person(client, month: str, name: str) -> dict:
    return next(p for p in _services(client, month)["pessoas"] if p["funcionario"] == name)


def test_a_soma_das_horas_dividida_por_8_vezes_a_diaria(client):
    maria, joao = _employee(client, salario=2600), _employee(client, nome=JOAO["name"], cpf=JOAO["cpf"], salario=2000, diaria_fixa=100)
    assert (maria["diaria"], joao["diaria"]) == (150, 100)  # a digitada vale no lugar da conta do salário
    assert _sheet(client, "2026-12", (maria["id"], "2026-11-21", 210), (maria["id"], "2026-12-20", 660, 0, "Domingo"),
                  (maria["id"], "2026-12-10", 90, 0, "Almoço"), (joao["id"], "2026-12-10", 90)).status_code == 204
    assert _sheet(client, "2027-01", (maria["id"], "2026-12-21", 60)).status_code == 204

    period = _services(client, "2026-12")
    assert (period["nome"], period["inicio"], period["fim"], period["fechado"]) == ("novembro/dezembro de 2026", "2026-11-21", "2026-12-20", True)
    # 3,5 + 1,5 + 11 = 16 horas = 2 dias; domingo vale a mesma diária
    assert [(p["funcionario"], p["minutos"] / 60, p["datas"], p["diarias"], p["diaria"], p["total"]) for p in period["pessoas"]] == [
        (JOAO["name"], 1.5, 1, 0.1875, 100, 18.75), (MARIA["name"], 16, 3, 2, 150, 300)]
    total = period["total"]
    assert (total["minutos"] / 60, total["diarias"], total["total"], total["falta"], total["sem_pagamento"]) == (17.5, 2.1875, 318.75, 318.75, 2)
    assert [(h["funcionario_id"], h["data"], h["minutos"], h["observacoes"]) for h in period["lancamentos"]] == [
        (maria["id"], "2026-11-21", 210, ""), (maria["id"], "2026-12-10", 90, "Almoço"), (joao["id"], "2026-12-10", 90, ""),
        (maria["id"], "2026-12-20", 660, "Domingo")]

    now = client.get(f"{URL}/horas").json()  # sem dizer o período, vale o de hoje
    assert (now["mes"], now["nome"], now["fechado"]) == ("2027-01", "dezembro de 2026/janeiro de 2027", False)
    assert now["feriados"] == {"2026-12-25": "Natal", "2027-01-01": "Ano-Novo"} and now["total"]["minutos"] == 60
    assert now["pessoas"][0]["pagamento"]["situacao"] == "aberto"


def test_se_uma_celula_tem_problema_nada_e_guardado(client):
    maria = _employee(client, admissao="2026-12-01", desligamento="2026-12-22")
    good = (maria["id"], "2026-12-10", 60)
    for month, day, minutes, code in (("2027-01", "2026-12-29", 60, "data_futura"), ("2026-12", "2026-11-30", 60, "fora_da_empresa"),
                                      ("2027-01", "2026-12-23", 60, "fora_da_empresa"), ("2026-12", "2026-12-11", 1441, "horas_invalidas"),
                                      ("2026-12", "2026-12-11", -30, "horas_invalidas"), ("2026-12", "2026-12-21", 60, "fora_do_periodo")):
        detail = _error(_sheet(client, month, (maria["id"], day, minutes)), 422, "conferir_celulas")
        assert [(p["indice"], p["codigo"]) for p in detail["celulas"]] == [(0, code)]
    detail = _error(_sheet(client, "2026-12", good, (999, "2026-12-11", 60)), 422, "conferir_celulas")
    assert [(p["indice"], p["codigo"]) for p in detail["celulas"]] == [(1, "sem_funcionario")]
    _error(_sheet(client, "2026-12", good, dailies=[(maria["id"], 0)]), 422, "diaria_fixa_invalido")
    _error(_sheet(client, "2026-13", good), 422, "mes_invalido")
    assert _services(client, "2026-12")["lancamentos"] == []


def test_corrigir_uma_celula_guarda_o_motivo_e_nao_passa_por_cima_de_outra_pessoa(client):
    maria = _employee(client)
    _sheet(client, "2026-12", (maria["id"], "2026-12-10", 60, 0, "Almoço"), (maria["id"], "2026-12-11", 60))
    assert _sheet(client, "2026-12", (maria["id"], "2026-12-10", 90, 60), (maria["id"], "2026-12-11", 0, 60)).status_code == 204
    cells = [(h["data"], h["minutos"], h["observacoes"]) for h in _services(client, "2026-12")["lancamentos"]]
    assert cells == [("2026-12-10", 90, "Almoço")]  # a que ficou vazia saiu

    # a tela de outra pessoa ainda mostrava 1 hora no dia 10 e nada no dia 11: a mudança dela não apaga a que já foi feita
    detail = _error(_sheet(client, "2026-12", (maria["id"], "2026-12-11", 120), (maria["id"], "2026-12-10", 120, 60)), 409, "mudou")
    assert [(c["indice"], c["mensagem"]) for c in detail["celulas"]] == [(1, "Outra pessoa mudou este dia para 1,5. Confira e guarde de novo.")]
    assert len(_services(client, "2026-12")["lancamentos"]) == 1
    _sheet(client, "2026-12", (maria["id"], "2026-12-10", 90, 90, "Carga atrasada"))
    assert _services(client, "2026-12")["lancamentos"][0]["observacoes"] == "Carga atrasada"


def test_o_dia_lancado_em_partes_vira_uma_celula_so(client):
    maria = _employee(client, salario=2600)
    entry = {"funcionario": MARIA["name"], "funcionario_id": maria["id"], "data": date(2026, 12, 10), "diaria": 150.0}
    with base.lock:  # era possível até a versão anterior: o almoço e o fim do dia em dois lançamentos
        base.write([base.add("horas", {**entry, "minutos": 60, "observacoes": "Almoço"}),
                    base.add("horas", {**entry, "minutos": 120, "observacoes": "Carga atrasada"})], "teste")
    [cell] = _services(client, "2026-12")["lancamentos"]
    assert (cell["minutos"], cell["observacoes"]) == (180, "Almoço, Carga atrasada")
    _sheet(client, "2026-12", (maria["id"], "2026-12-10", 240, 180))
    [stored] = [h for h in base.rows("horas")]
    assert (stored["minutos"], stored["observacoes"], stored["diaria"]) == (240, "Almoço, Carga atrasada", 150)


def test_a_diaria_digitada_vale_daquele_periodo_em_diante_menos_no_que_ja_foi_pago(client, monkeypatch):
    maria = _employee(client, salario=2600)
    for month, day in (("2026-10", "2026-10-10"), ("2026-11", "2026-11-10"), ("2026-12", "2026-12-10"), ("2027-01", "2026-12-22")):
        _sheet(client, month, (maria["id"], day, 480))
    _paid_with(monkeypatch, {"recebedor": MARIA["name"], "valor": 150, "data_pagamento": "2026-12-22", "descricao": "diária",
                             "centro_custo": OVERTIME})
    _sheet(client, "2026-11", (maria["id"], "2026-11-11", 240), dailies=[(maria["id"], 163.37)])  # as horas novas também
    values = {month: (person := _person(client, month, MARIA["name"]))["diaria"] and (person["diaria"], person["total"])
              for month in ("2026-10", "2026-11", "2026-12", "2027-01")}
    assert values == {"2026-10": (150, 150), "2026-11": (163.37, 245.06), "2026-12": (150, 150), "2027-01": (163.37, 163.37)}
    assert client.get(f"{URL}/{maria['id']}").json()["funcionario"]["diaria_fixa"] == 163.37  # e as dos próximos períodos

    # corrigir o que é antigo não desfaz a diária nova; no período atual, a digitada é sempre a de agora em diante
    _sheet(client, "2026-10", dailies=[(maria["id"], 155)])
    assert _person(client, "2026-10", MARIA["name"])["total"] == 155 and _person(client, "2027-01", MARIA["name"])["diaria"] == 163.37
    _sheet(client, "2027-01", dailies=[(maria["id"], 170)])
    assert client.get(f"{URL}/{maria['id']}").json()["funcionario"]["diaria"] == 170


def test_um_aumento_no_cadastro_nao_mistura_duas_diarias_no_mesmo_periodo(client):
    maria = _employee(client, salario=2600)
    _sheet(client, "2026-12", (maria["id"], "2026-12-01", 480))
    client.patch(f"{URL}/{maria['id']}", json={"salario": 3120})
    _sheet(client, "2026-12", (maria["id"], "2026-12-08", 480))
    _sheet(client, "2027-01", (maria["id"], "2026-12-28", 480))
    assert [_person(client, month, MARIA["name"])["diaria"] for month in ("2026-12", "2027-01")] == [150, 180]
    client.patch(f"{URL}/{maria['id']}", json={"recalcular_desde": "2026-12-05"})  # no meio do período, por quem usa a API
    person = _person(client, "2026-12", MARIA["name"])
    assert [(part["diaria"], part["diarias"], part["valor"]) for part in person["partes"]] == [(150, 1, 150), (180, 1, 180)]
    assert (person["diaria"], person["total"]) == (180, 330)
    _sheet(client, "2026-12", dailies=[(maria["id"], 200)])  # a digitada no resumo junta tudo numa só
    assert [part["valor"] for part in _person(client, "2026-12", MARIA["name"])["partes"]] == [400]


def test_o_dia_de_folga_pode_valer_100_por_cento(client):
    maria = _employee(client, salario=2600)  # diária de R$ 150,00 com 50% e de R$ 200,00 com 100%
    _sheet(client, "2026-12", (maria["id"], "2026-12-01", 480, 0, "Almoço"), (maria["id"], "2026-12-06", 240, 0, "Domingo"))
    assert _person(client, "2026-12", MARIA["name"])["total"] == 225  # sem escolher, tudo continua com 50%
    assert _services(client, "2026-12")["duas_folgas_desde"] == "2026-12-16"

    _sheet(client, "2026-12", (maria["id"], "2026-12-06", 240, 240, None, 100))
    person = _person(client, "2026-12", MARIA["name"])
    parts = [(p["diaria"], p["adicional"], p["diarias"], p["valor"]) for p in person["partes"]]
    assert parts == [(150, 50, 1, 150), (200, 100, 0.5, 100)] and (person["diaria"], person["total"]) == (150, 250)
    _sheet(client, "2026-12", (maria["id"], "2026-12-06", 480, 240))  # mudou só as horas: o 100% e o motivo continuam
    day = next(h for h in _services(client, "2026-12")["lancamentos"] if h["data"] == "2026-12-06")
    assert (day["minutos"], day["adicional"], day["observacoes"]) == (480, 100, "Domingo")
    _sheet(client, "2026-12", dailies=[(maria["id"], 160)])  # a diária digitada é a de 50%; a do dia de folga acompanha
    assert [p["valor"] for p in _person(client, "2026-12", MARIA["name"])["partes"]] == [160, 213.33]

    book = load_workbook(io.BytesIO(client.get(f"{URL}/horas/exportar", params={"mes": "2026-12"}).content))
    lines = list(book["Resumo"].iter_rows(values_only=True))
    assert lines[3][3:6] == ("Valor da diária", "Total", "Adicional")
    assert [line[3:6] for line in lines[4:6]] == [(160, 160, 50), (213.33, 213.33, 100)]
    receipt = client.get(f"{URL}/horas/recibo", params={"mes": "2026-12", "funcionario_id": maria["id"]})
    text = " ".join(s.texto for s in leitores.ler_pdf(receipt.content)[0][0].segmentos)
    assert "Domingo · com 100%" in text and "R$ 213,33 (100%)" in text and "R$ 373,33" in text
    _sheet(client, "2026-12", (maria["id"], "2026-12-06", 480, 480, None, 50))
    assert _person(client, "2026-12", MARIA["name"])["total"] == 320
    assert _sheet(client, "2026-12", (maria["id"], "2026-12-07", 60, 0, "", 75)).status_code == 422


def test_horas_sem_salario_ganham_a_diaria_quando_o_cadastro_e_completado(client):
    maria = _employee(client, salario=None)
    assert "salario" in client.get(f"{URL}/{maria['id']}").json()["funcionario"]["falta"]
    _sheet(client, "2026-12", (maria["id"], "2026-12-10", 240))
    person = _person(client, "2026-12", MARIA["name"])
    assert (person["sem_valor"], person["total"], person["diaria"]) == (True, 0, None)
    assert "Prestação de Serviço sem valor" in " ".join(a["titulo"] for a in client.get(f"{URL}/resumo").json()["avisos"])
    client.patch(f"{URL}/{maria['id']}", json={"salario": 2600})
    assert _person(client, "2026-12", MARIA["name"])["total"] == 75


def test_quem_aparece_na_planilha(client):
    maria, joao, pedro = (_employee(client, nome=p["name"], cpf=p["cpf"]) for p in (MARIA, JOAO, PEDRO))
    gone = _employee(client, nome="Antiga Exemplo", cpf="", desligamento="2025-01-31")
    assert _services(client, "2026-11")["equipe"] == [joao["id"], maria["id"], pedro["id"]]  # ninguém tem horas: todos, menos quem já saiu
    _sheet(client, "2026-11", (pedro["id"], "2026-11-10", 60))
    _sheet(client, "2026-12", (maria["id"], "2026-12-10", 60))
    assert [_services(client, month)["equipe"] for month in ("2026-11", "2026-12", "2027-01")] == [
        [pedro["id"]], [maria["id"], pedro["id"]], [maria["id"]]]  # as do período e as do anterior
    client.patch(f"{URL}/{pedro['id']}", json={"desligamento": "2026-11-20"})
    assert _services(client, "2026-12")["equipe"] == [maria["id"]] and gone["id"] not in _services(client, "2025-03")["equipe"]


class Entries:
    """Um repositório de Pix ou do Caixa com os lançamentos do teste."""

    def __init__(self, *records):
        self.records = records

    def listar(self):
        return [{"id": i, "status": "Pago", **record} for i, record in enumerate(self.records, 1)]


def _paid_with(monkeypatch, *pix, cash=()):
    monkeypatch.setattr(contexto, "repositorio_pix", Entries(*pix))
    monkeypatch.setattr(contexto, "repositorio_caixa", Entries(*({"movimento": "Saída", "tipo": "Gasto", **c} for c in cash)))


@pytest.fixture
def team(client):
    """Três pessoas com R$ 300,00 a receber do período que fechou em 20/12/2026 (16h com a diária de R$ 150,00)."""
    people = [_employee(client, nome=p["name"], cpf=p["cpf"], salario=2600) for p in (MARIA, JOAO, PEDRO)]
    assert _sheet(client, "2026-12", *((p["id"], day, 480) for p in people for day in ("2026-12-05", "2026-12-12"))).status_code == 204
    return people


def test_o_pix_com_o_nome_e_o_valor_diz_quem_ja_recebeu(client, team, monkeypatch):
    day = date(2026, 12, 23)
    _paid_with(monkeypatch,
               {"recebedor": "Maria E. dos Santos", "valor": 300, "data_pagamento": day, "centro_custo": OVERTIME,
                "tipo_chave": "celular", "chave": "11 90000-0000"},
               {"recebedor": "Pedro Fretes e Cargas", "valor": 300, "data_pagamento": day},  # só o primeiro nome é igual
               cash=[{"descricao": "Diárias do João", "valor": 300, "data": day}])
    found = {p["funcionario"]: p["pagamento"] for p in _services(client, "2026-12")["pessoas"]}
    assert {name: (p["situacao"], p["onde"], p["data"]) for name, p in found.items()} == {
        MARIA["name"]: ("pago", "Pix", "2026-12-23"), JOAO["name"]: ("pago", "Caixa", "2026-12-23"), PEDRO["name"]: ("falta", "", None)}
    total = _services(client, "2026-12")["total"]
    assert (total["pago"], total["falta"], total["sem_pagamento"]) == (600, 300, 1)
    alert = next(a for a in client.get(f"{URL}/resumo").json()["avisos"] if "Prestação de Serviço" in a["titulo"])
    assert (alert["titulo"], alert["link"]) == ("Prestação de Serviço: falta pagar 1 pessoa", "#/funcionarios?aba=horas&mes=2026-12")
    assert PEDRO["name"] in alert["detalhe"]


@pytest.mark.parametrize("pix, expected", [
    ({"status": "Pendente", "vencimento": date(2026, 12, 30)}, ("lancado", 0)),  # lançado, ainda sem pagar
    ({"status": "Cancelado"}, ("falta", 0)),
    ({"data_pagamento": date(2026, 12, 16)}, ("falta", 0)),  # é do período anterior
    ({"data_pagamento": date(2027, 1, 16)}, ("pago", 0)),
    ({"data_pagamento": date(2027, 1, 17)}, ("falta", 0)),  # já é do período seguinte
    ({"data_pagamento": date(2027, 2, 1), "descricao": "Prestação de Serviço · novembro/dezembro de 2026"}, ("pago", 0)),  # atrasado, com o período
    ({"valor": 299.5}, ("pago", 0)),  # arredondado por quem pagou
    ({"valor": 250}, ("pago", 50)),  # com desconto: a diferença aparece
    ({"valor": 250, "centro_custo": "Obras"}, ("falta", 0)),  # outro valor e outro centro: não é da Prestação de Serviço
    ({"valor": 2300, "centro_custo": f"Pessoal R$ 2.000,00 + {OVERTIME} R$ 300,00"}, ("pago", 0))])  # os dois no mesmo Pix
def test_que_pix_conta_para_o_periodo(client, team, monkeypatch, pix, expected):
    paid_on = None if "vencimento" in pix else date(2026, 12, 23)
    _paid_with(monkeypatch, {"recebedor": MARIA["name"], "valor": 300, "data_pagamento": paid_on, "centro_custo": OVERTIME, **pix})
    payment = _person(client, "2026-12", MARIA["name"])["pagamento"]
    assert (payment["situacao"], payment["diferenca"]) == expected


def test_cada_pix_paga_uma_pessoa_e_dois_pix_podem_somar(client, monkeypatch):
    one, other = "José Exemplo da Silva", "José Modelo da Silva"
    for name in (one, other):
        person = _employee(client, nome=name, cpf="", salario=2600)
        _sheet(client, "2026-12", (person["id"], "2026-12-05", 480))
    day = {"data_pagamento": date(2026, 12, 23), "centro_custo": OVERTIME}
    _paid_with(monkeypatch, {"recebedor": "José", "valor": 150, **day})  # serve para os dois: vale para um só
    assert sorted(p["pagamento"]["situacao"] for p in _services(client, "2026-12")["pessoas"]) == ["falta", "pago"]
    _paid_with(monkeypatch, {"recebedor": one, "valor": 100, **day}, {"recebedor": one, "valor": 50, **day},
               {"recebedor": "José", "valor": 90, **day})
    assert _person(client, "2026-12", one)["pagamento"]["ids"] == [1, 2]
    assert _person(client, "2026-12", other)["pagamento"]["situacao"] == "falta"  # "José" com outro valor pode ser qualquer um dos dois


def test_pix_no_centro_dos_salarios_e_a_chave_para_o_proximo(client, team, monkeypatch):
    day = date(2026, 12, 23)
    _paid_with(monkeypatch, {"recebedor": MARIA["name"], "valor": 300, "data_pagamento": day, "centro_custo": "Pessoal"},
               {"recebedor": JOAO["name"], "valor": 300, "data_pagamento": day, "centro_custo": ""},
               {"recebedor": PEDRO["name"], "valor": 80, "data_pagamento": date(2026, 5, 2), "tipo_chave": "email", "chave": "antiga@exemplo.com"},
               {"recebedor": PEDRO["name"].upper(), "valor": 80, "data_pagamento": date(2026, 6, 2), "tipo_chave": "email",
                "chave": "nova@exemplo.com"})
    people = {p["funcionario"]: p for p in _services(client, "2026-12")["pessoas"]}
    assert [people[p["name"]]["pagamento"]["no_salario"] for p in (MARIA, JOAO, PEDRO)] == [[1], [2], []]  # em Gastos, misturaria com o salário
    assert people[PEDRO["name"]]["pix"] == {"tipo_chave": "email", "chave": "nova@exemplo.com"} and people[MARIA["name"]]["pix"] is None


def test_marcar_como_pago_guarda_o_recibo_e_nao_conta_em_gastos(client, team):
    maria, joao, _ = team
    ask = {"mes": "2026-12", "funcionarios": [maria["id"], joao["id"]], "data": "2026-12-22"}
    _error(client.post(f"{URL}/horas/pagar", json={**ask, "data": "2027-01-05"}), 422, "data_futura")
    _error(client.post(f"{URL}/horas/pagar", json={**ask, "mes": "2026-10"}), 422, "sem_horas")
    stored = client.post(f"{URL}/horas/pagar", json=ask).json()["guardados"]
    assert [(p["tipo"], p["funcionario"], p["valor"], p["status"], p["centro_custo"]) for p in stored] == [
        (OVERTIME, name, 300, "Pago", OVERTIME) for name in (JOAO["name"], MARIA["name"])]
    text = " ".join(s.texto for s in leitores.ler_pdf(client.get(f"{URL}/holerites/{stored[1]['id']}/arquivo").content)[0][0].segmentos)
    assert MARIA["name"] in text and "300,00" in text and "novembro/dezembro de 2026" in text and JOAO["name"] not in text
    payment = _person(client, "2026-12", MARIA["name"])["pagamento"]
    assert (payment["situacao"], payment["onde"], payment["data"], payment["ids"]) == ("pago", "Recibo", "2026-12-22", [stored[1]["id"]])
    _error(client.post(f"{URL}/horas/pagar", json=ask), 409, "conferir_pagamentos")
    assert overview.for_spending() == []  # em Gastos conta o Pix ou o Caixa, no centro próprio
    summary = client.get(f"{URL}/resumo").json()
    assert summary["meses"][-1]["tipos"] == {OVERTIME: 900} and summary["folha"] is None  # as horas dos três, uma vez só


def test_o_centro_de_custo_da_prestacao_de_servico_e_separado_do_salario(client, team):
    centers = {c["nome"]: c for c in client.get("/api/centros").json()["centros"]}
    assert centers[OVERTIME]["ativo"] and "Pessoal" in centers
    assert _services(client, "2026-12")["centro_custo"] == OVERTIME
    client.post(f"{URL}/horas/pagar", json={"mes": "2026-12", "funcionarios": [team[0]["id"]], "data": "2026-12-22"})
    assert client.put("/api/centros", json={"nome_anterior": OVERTIME, "nome": "Diárias"}).status_code == 200
    period = _services(client, "2026-12")
    assert period["centro_custo"] == "Diárias" and {h["centro_custo"] for h in period["lancamentos"]} == {"Diárias"}
    assert client.get(f"{URL}/holerites").json()["holerites"][0]["centro_custo"] == "Diárias"
    _sheet(client, "2027-01", (team[0]["id"], "2026-12-28", 60))  # não cria de novo o centro com o nome antigo
    assert OVERTIME not in [c["nome"] for c in client.get("/api/centros").json()["centros"]]


def test_as_horas_extras_de_antes_passam_para_a_diaria_ao_abrir(client, system):
    maria, joao = _employee(client, salario=2600), _employee(client, nome=JOAO["name"], cpf=JOAO["cpf"], salario=None)
    old = {"funcionario": MARIA["name"], "funcionario_id": maria["id"]}
    with base.lock:
        base.write([base.add("horas", {**old, "data": date(2026, 12, 10), "minutos": 240}),
                    base.add("horas", {"funcionario": JOAO["name"], "funcionario_id": joao["id"], "data": date(2026, 12, 10), "minutos": 60}),
                    base.add("holerites", {**old, "competencia": "2026-11", "tipo": "Horas extras", "valor": 90, "status": "Pago",
                                           "centro_custo": "Pessoal"})], "teste")
    overtime.prepare()
    assert [(p["total"], p["sem_valor"]) for p in _services(client, "2026-12")["pessoas"]] == [(0, True), (75, False)]
    slip = client.get(f"{URL}/holerites").json()["holerites"][0]
    assert (slip["tipo"], slip["centro_custo"], slip["valor"]) == (OVERTIME, OVERTIME, 90) and overview.for_spending() == []
    before = [system.historico_do_registro(1, name) for name in ("horas", "holerites")]
    overtime.prepare()  # a cada vez que o sistema abre: não sobra nada para arrumar
    assert [system.historico_do_registro(1, name) for name in ("horas", "holerites")] == before


# --------------------------------------------------------------------------- férias e 13º


def test_ferias_periodos_prazos_e_marcacao(client):
    maria = _employee(client, admissao="2024-02-05")
    person = client.get(f"{URL}/ferias").json()["pessoas"][0]
    assert person["precisa_informar"] and [p["situacao"] for p in person["periodos"]] == ["A informar", "Em formação"]
    client.patch(f"{URL}/{maria['id']}", json={"ferias_desde": "2025-02-05"})
    first, forming = client.get(f"{URL}/ferias").json()["pessoas"][0]["periodos"]
    assert (first["inicio"], first["limite"], first["situacao"], first["saldo"], first["comecar_ate"]) == (
        "2025-02-05", "2027-02-04", "Vence logo", 30, "2027-01-06")
    assert (forming["situacao"], forming["avos"]) == ("Em formação", 11)

    ask = {"funcionario_id": maria["id"], "periodo_inicio": "2025-02-05", "data_inicio": "2027-01-04", "dias": 20, "dias_vendidos": 10}
    check = client.post(f"{URL}/ferias/conferir", json=ask).json()
    assert (check["data_fim"], check["retorno"], check["pagar_ate"]) == ("2027-01-23", "2027-01-24", "2026-12-31")
    assert any("30 dias de antecedência" in w for w in check["avisos"])
    assert check["estimativa"] == {"base": 2310, "descanso": 1540, "vendidos": 770, "terco": 770, "total": 3080}
    assert client.get(f"{URL}/ferias").json()["agenda"] == []  # conferir não grava

    saved = client.post(f"{URL}/ferias", json=ask)
    assert saved.status_code == 201
    trip = client.get(f"{URL}/ferias").json()["agenda"][0]
    assert (trip["situacao"], trip["pagar_ate"]) == ("Marcada", "2026-12-31")  # 2 dias antes caem no sábado, e na sexta é feriado
    assert client.get(f"{URL}/ferias").json()["pessoas"][0]["periodos"][0]["situacao"] == "Marcada"  # só vira "Tirada" depois que as férias acabam
    id_ = saved.json()["ferias"]["id"]
    _error(client.post(f"{URL}/ferias", json={**ask, "data_inicio": "2027-01-10"}), 409, "ferias_em_cima")
    _error(client.post(f"{URL}/ferias", json={**ask, "data_inicio": "2027-02-01", "dias": 5, "dias_vendidos": 0}), 422, "dias_demais")
    _error(client.patch(f"{URL}/ferias/{id_}", json={"dias": 15, "dias_vendidos": 10, "faltas": 6}), 422, "dias_demais")
    _error(client.patch(f"{URL}/ferias/{id_}", json={"dias": 14, "dias_vendidos": 9, "faltas": 6}), 422, "venda_demais")
    assert client.patch(f"{URL}/ferias/{id_}", json={"dias": 14, "dias_vendidos": 0}).json()["ferias"]["data_fim"][:10] == "2027-01-17"
    notice = client.get(f"{URL}/ferias/{id_}/aviso")
    text = " ".join(s.texto for s in leitores.ler_pdf(notice.content)[0][0].segmentos)
    assert "04/01/2027" in text and "17/01/2027" in text and MARIA["name"] in text
    assert client.delete(f"{URL}/ferias/{id_}").status_code == 204


def _thirteenth(client) -> tuple[dict, dict]:
    year = client.get(f"{URL}/decimo", params={"ano": 2026}).json()
    return year, {p["funcionario"]: p for p in year["pessoas"]}


def _bonus(person: dict) -> list:
    """A linha da pessoa na tela: 13º inteiro, 1ª parcela, INSS, imposto de renda e líquido da 2ª."""
    first, second = (p["valor"] if p["valor"] is not None else p["estimativa"] for p in person["parcelas"])
    return [person["total"], first, person["inss"], person["irrf"], second]


def test_decimo_terceiro_estimado_ja_com_os_descontos(client):
    maria = _employee(client, salario=6000)
    _employee(client, nome=JOAO["name"], cpf=JOAO["cpf"], admissao="2026-07-01", salario=1200)
    _employee(client, nome=PEDRO["name"], cpf=PEDRO["cpf"], admissao="2026-01-05", salario=None)
    _sheet(client, "2026-12", (maria["id"], "2026-12-10", 60))  # a estimativa do 13º usa só o salário
    year, people = _thirteenth(client)
    assert (year["prazos"], year["tabelas"]) == ({"1ª parcela": "2026-11-30", "2ª parcela": "2026-12-18"}, 2026)
    assert _bonus(people[MARIA["name"]]) == [6000, 3000, 641.5, 385.1, 1973.4]
    assert (people[JOAO["name"]]["avos"], _bonus(people[JOAO["name"]])) == (6, [600, 300, 45, 0, 255])
    assert _bonus(people[PEDRO["name"]]) == [None] * 5
    assert all(p["estimado"] and {x["situacao"] for x in p["parcelas"]} == {"Sem holerite"} for p in year["pessoas"])  # os dois prazos passaram
    assert year["total"] == {"total": 6600, "primeira": 3300, "inss": 686.5, "irrf": 385.1, "outros": 0, "segunda": 2228.4,
                             "pessoas": 3, "na_rescisao": 0, "sem_salario": 1, "estimados": 2, "pago": 0, "a_pagar": 0}


def test_decimo_terceiro_com_os_numeros_do_holerite(client):
    maria = _employee(client, salario=5000)  # o cadastro ficou com o salário antigo: vale o que está no holerite
    first = _read(client, pdf([two_copies(MARIA, **THIRTEENTH_FIRST)]))[0]
    assert (first["funcionario_id"], first["tipo"], first["parcela"], first["valor"]) == (maria["id"], "13º salário", "1ª parcela", 3000)
    _save(client, [_line(first, pago=True, data="2026-11-30")])
    person = _thirteenth(client)[1][MARIA["name"]]
    assert person["estimado"] and [p["situacao"] for p in person["parcelas"]] == ["Paga", "Sem holerite"]
    assert _bonus(person) == [5000, 3000, 501.5, 0, 1498.5]  # a 1ª já é a do holerite; o resto, estimado
    by_type = client.get(f"{URL}/holerites", params={"tipo": "Pagamento"}).json()  # a tela mostra a quantidade de cada tipo
    assert (by_type["holerites"], by_type["por_tipo"]) == ([], [{"tipo": "13º salário", "quantidade": 1, "valor": 3000}])

    final = _read(client, pdf([two_copies(MARIA, **THIRTEENTH_FINAL)]))[0]
    _save(client, [_line(final, data="2026-12-18")])
    year, people = _thirteenth(client)
    person = people[MARIA["name"]]
    assert not person["estimado"] and _bonus(person) == [6000, 3000, 641.5, 385.1, 1973.4]
    assert [p["situacao"] for p in person["parcelas"]] == ["Paga", "Atrasada"]
    assert (year["total"]["pago"], year["total"]["a_pagar"], year["total"]["estimados"]) == (3000, 1973.4, 0)


def _bonus_slip(installment: str, value: float, income=None, discounts=None, inss=None, items="", status="Pendente") -> dict:
    return {"id": 1, "funcionario_id": 1, "tipo": "13º salário", "parcela": installment, "competencia": "2026-12", "valor": value,
            "proventos": income, "descontos": discounts, "inss": inss, "irrf": None, "salario_base": 2400, "itens": items, "status": status}


BACK = "13o. SALARIO (1a. PARCELA) | 1º |  | 1200.00"  # a 1ª parcela, descontada no holerite da 2ª
FIRST = _bonus_slip("1ª parcela", 1200, 1200, 0, status="Pago")


@pytest.mark.parametrize("slips, employee, twelfths, expected, others, status", [
    ([_bonus_slip("2ª parcela", 1007, 2400, 1393, 193, BACK)], {}, 12, [2400, 1200, 193, 0, 1007], 0, ["No holerite da 2ª", "Atrasada"]),
    ([FIRST, _bonus_slip("2ª parcela", 1007, 1200, 193, 193)], {}, 12, [2400, 1200, 193, 0, 1007], 0, ["Paga", "Atrasada"]),
    ([FIRST, _bonus_slip("2ª parcela", 1007, 2400, 1393, 193)], {}, 12, [2400, 1200, 193, 0, 1007], 0, ["Paga", "Atrasada"]),
    ([FIRST, _bonus_slip("2ª parcela", 707, 2400, 1693, 193, BACK)], {}, 12, [2400, 1200, 193, 0, 707], 300, ["Paga", "Atrasada"]),
    ([_bonus_slip("Parcela única", 2207, 2400, 193, 193)], {}, 12, [2400, None, 193, 0, 2207], 0, ["Parcela única", "Atrasada"]),
    ([FIRST, _bonus_slip("2ª parcela", 1000)], {}, 12, [2400, 1200, 191.68, 0, 1000], 0, ["Paga", "Atrasada"]),
    ([_bonus_slip("1ª parcela", 0.01, 0.01, 0), _bonus_slip("2ª parcela", 0, 0.01, 0.01, items=BACK.replace("1200.00", "0.01"))], {}, 0,
     [0.01, 0.01, 0, 0, 0], 0, ["Atrasada", "Nada a pagar"]),
    ([_bonus_slip("1ª parcela", 0.01, 0.01, 0)], {}, 0, [0, 0.01, 0, 0, 0], 0, ["Atrasada", "Sem holerite"]),
    ([_bonus_slip("1ª parcela", 500, 500, 0)], {"admissao": date(2026, 7, 1)}, 6, [1200, 500, 90, 0, 610], 0, ["Atrasada", "Sem holerite"]),
    ([], {"desligamento": date(2026, 6, 30)}, 6, [1200, 0, 90, 0, 1110], 0, ["Na rescisão", "Na rescisão"]),
    ([], {"admissao": date(2026, 11, 16)}, 2, [400, 200, 30, 0, 170], 0, ["Sem holerite", "Sem holerite"]),
    ([], {"admissao": date(2026, 11, 17)}, 1, [200, 0, 15, 0, 185], 0, ["Parcela única", "Sem holerite"]),
    ([], {"admissao": date(2026, 12, 20)}, 0, [0, 0, 0, 0, 0], 0, ["Sem direito", "Sem direito"]),
], ids=["só o da 2ª", "2ª só com a metade", "2ª sem os itens", "com pensão", "parcela única", "só o líquido", "afastado", "afastado, só a 1ª",
        "entrou em julho", "saiu em junho", "entrou a tempo da 1ª", "entrou depois da 1ª", "entrou no fim do ano"])
def test_cada_jeito_de_vir_o_holerite_do_decimo_terceiro(monkeypatch, slips, employee, twelfths, expected, others, status):
    person = {"id": 1, "nome": "Maria", "admissao": date(2024, 3, 10), "desligamento": None, "salario": 2400, **employee}
    monkeypatch.setattr(overview, "rows", lambda sheet: slips)
    monkeypatch.setattr(registry, "employees", lambda: [person])
    found = overview.thirteenth(2026)["pessoas"][0]
    assert (_bonus(found), found["outros"], found["avos"]) == (expected, others, twelfths)
    assert [p["situacao"] for p in found["parcelas"]] == status


# --------------------------------------------------------------------------- cadastro, resumo e planilhas


def test_cadastro_confere_os_dados(client):
    maria = _employee(client, ferias_desde="2026-03-10")
    _error(client.post(URL, json={"nome": "Outra", "cpf": MARIA["cpf"]}), 409, "cpf_repetido")
    for change, code in (({"cpf": "111.111.111-11"}, "cpf_invalido"), ({"nome": " "}, "nome_obrigatorio"), ({"salario": -1}, "salario_invalido"),
                         ({"desligamento": "2020-01-01"}, "saida_invalida"), ({"diaria_fixa": -5}, "diaria_fixa_invalido"),
                         ({"ferias_desde": "2026-05-01"}, "ferias_desde_invalido"),
                         ({"empregador_cnpj": "123"}, "cnpj_invalido"), ({"centro_custo": "Não existe"}, "centro_invalido")):
        _error(client.patch(f"{URL}/{maria['id']}", json=change), 422, code)
    assert client.patch(f"{URL}/{maria['id']}", json={"admissao": "2025-01-02"}).json()["ferias_desde"] is None  # o período antigo não existe mais
    assert client.patch(f"{URL}/{maria['id']}", json={}).json()["id"] == maria["id"]  # nada para mudar


def test_quem_tem_registros_nao_e_excluido_e_o_nome_novo_vai_para_todos(client):
    maria = _employee(client)
    _sheet(client, "2026-12", (maria["id"], "2026-12-10", 60))
    _error(client.delete(f"{URL}/{maria['id']}"), 409, "tem_registros")
    client.patch(f"{URL}/{maria['id']}", json={"nome": "Maria Exemplo Souza"})
    card = client.get(f"{URL}/{maria['id']}").json()
    assert card["registros"] == {"holerites": 0, "horas": 1, "ferias": 0, "vales": 0}
    assert [(s["mes"], s["nome"], s["minutos"]) for s in card["servicos"]] == [("2026-12", "novembro/dezembro de 2026", 60)]
    assert _services(client, "2026-12")["pessoas"][0]["funcionario"] == "Maria Exemplo Souza"
    left = client.patch(f"{URL}/{maria['id']}", json={"desligamento": "2026-12-20"}).json()
    assert left["situacao"] == "Saiu" and left["falta"] == []
    other = _employee(client, nome=JOAO["name"], cpf=JOAO["cpf"])
    assert client.delete(f"{URL}/{other['id']}").status_code == 204


def test_resumo_mostra_numeros_e_o_que_precisa_de_atencao(client):
    assert client.get(f"{URL}/resumo").json()["avisos"] == []  # vazio: nenhum aviso à toa
    _save(client, [_line(f, data="2026-12-07") for f in _read(client, everyone())])
    summary = client.get(f"{URL}/resumo").json()
    assert summary["funcionarios"] == {"ativos": 3, "sairam": 0}
    assert summary["folha"] == {"mes": "2026-11", "total": round(3 * NET, 2), "anterior": None, "outros": []}
    assert summary["a_pagar"] == {"quantidade": 3, "valor": round(3 * NET, 2)}
    assert (summary["servico"]["mes"], summary["servico"]["fim"], summary["servico"]["total"]["pessoas"]) == ("2027-01", "2027-01-20", 0)
    assert len(summary["meses"]) == 12 and summary["meses"][-2]["tipos"] == {"Pagamento": round(3 * NET, 2)}
    titles = [a["titulo"] for a in summary["avisos"]]
    assert titles[0] == "3 holerites com o pagamento atrasado"
    assert any("13º: 2ª parcela venceu em 18/12/2026" in t for t in titles) and any("cadastros incompletos" in t for t in titles)

    # o 13º de dezembro chega antes da folha do mês: o número do resumo continua sendo a última folha
    bonus = _read(client, everyone([MARIA], month="Dezembro/2026", title="Recibo de 13º Salário - 2ª Parcela"))
    _save(client, [_line(bonus[0], data="2026-12-18")])
    summary = client.get(f"{URL}/resumo").json()
    assert summary["folha"]["mes"] == "2026-11" and list(summary["meses"][-1]["tipos"]) == ["13º salário"]


def test_planilhas_para_o_contador(client):
    _save(client, [_line(f) for f in _read(client, everyone())])
    maria = next(e for e in client.get(URL).json()["funcionarios"] if e["nome"] == MARIA["name"])
    _sheet(client, "2026-11", (maria["id"], "2026-11-10", 90, 0, "Almoço"), (maria["id"], "2026-11-14", 240))
    answer = client.get(f"{URL}/holerites/exportar", params={"mes": "2026-11", "funcionario_id": maria["id"]})
    rows = list(load_workbook(io.BytesIO(answer.content)).active.iter_rows(values_only=True))
    assert "novembro de 2026" in rows[1][0] and MARIA["name"] in rows[1][0]
    assert rows[3][:4] == ("Mês", "Funcionário", "Função", "Tipo")
    assert rows[4][:8] == ("novembro de 2026", MARIA["name"], MARIA["role"], "Pagamento", None, 2502.5, 225.23, NET) and rows[5][7] == NET
    book = load_workbook(io.BytesIO(client.get(f"{URL}/horas/exportar", params={"mes": "2026-11"}).content))
    summary = list(book["Resumo"].iter_rows(values_only=True))
    assert summary[0][0] == "RESUMO PRESTAÇÃO DE SERVIÇO / OUTUBRO/NOVEMBRO DE 2026"
    assert summary[3] == ("Nº", "Nome", "Dias trabalhados", "Valor da diária", "Total", "Função", "Pagamento")
    assert summary[4] == (1, MARIA["name"], 0.6875, 133.27, 91.62, MARIA["role"], "Falta pagar")
    assert summary[5][2:5] == (0.6875, None, 91.62)
    grid = list(book["Horas"].iter_rows(values_only=True))  # só os dias em que alguém trabalhou, como na planilha da empresa
    assert grid[3:6] == [("Nome", "10/nov", "14/nov", "Soma total", "Conversão para dias"), (MARIA["name"], 1.5, 4, 5.5, 0.6875),
                         ("Total", None, None, 5.5, 0.6875)]

    receipt = client.get(f"{URL}/horas/recibo", params={"mes": "2026-11", "funcionario_id": maria["id"]})
    text = " ".join(s.texto for s in leitores.ler_pdf(receipt.content)[0][0].segmentos)
    assert MARIA["name"] in text and "0,6875" in text and "R$ 91,62" in text and COMPANY in text
    assert "1,5 (1h30)" in text and "5,5 (5h30)" in text and "Almoço" in text
    _error(client.get(f"{URL}/horas/recibo", params={"mes": "2026-10"}), 404, "sem_horas")


# --------------------------------------------------------------------------- sigilo


@pytest.fixture
def accounts(tmp_path, monkeypatch):
    manager, original = usuarios.GerenciadorUsuarios(tmp_path / "usuarios.json"), contexto.usuarios
    monkeypatch.setattr(contexto, "usuarios", manager)
    acesso.configurar_usuarios(manager)
    manager.criar("Fábio", "fabio", "senha-do-dono", "administrador")
    everything = [p for p in usuarios.PERMISSOES if p != "funcionarios"]
    manager.criar("Almir", "almir", "almir-2026", "comum", everything)
    yield manager
    acesso.configurar_usuarios(original)


def test_so_quem_tem_a_permissao_ve_a_aba_e_os_holerites(client, accounts):
    found = _read_as_owner(client)
    draft = found["rascunho"]
    with TestClient(main.app, client=("192.168.0.50", 50000)) as phone:
        assert phone.get(f"{URL}/holerites").status_code == 401
        assert phone.post("/api/usuarios/entrar", json={"login": "almir", "senha": "almir-2026"}).status_code == 200
        for path in ("", "/resumo", "/holerites", "/horas", "/ferias", "/decimo", f"/holerites/rascunhos/{draft}"):
            assert phone.get(f"{URL}{path}").status_code == 403, path
        assert phone.post(f"{URL}/holerites/ler", files={"arquivo": ("a.pdf", b"%PDF", "application/pdf")}).status_code == 403
        assert phone.get(f"/api/arquivos/{draft}").status_code == 404  # nem pela rota geral dos arquivos
        accounts.alterar(next(u["id"] for u in accounts.listar() if u["login"] == "almir"), permissoes=["funcionarios"])
        assert phone.get(f"{URL}/holerites").status_code == 200


def _read_as_owner(client) -> dict:
    client.post("/api/usuarios/entrar", json={"login": "fabio", "senha": "senha-do-dono"})
    return _read(client, pdf([two_copies(MARIA)]))[0]


def test_a_leitura_dos_holerites_nao_aparece_na_rota_geral(client):
    task = _finished(client, pdf([two_copies(MARIA)]))
    assert task["nome"] == "holerites"  # sem o nome do arquivo, que pode ter o da pessoa
    assert client.get(f"/api/leituras/tarefas/{task['id']}").status_code == 404
    failed = _finished(client, b"isto nao e um arquivo")
    assert failed["status"] == "erro" and "Não consegui abrir" in failed["erro"]["mensagem"]


def test_para_gastos_vai_so_a_soma_sem_o_nome_de_ninguem(client):
    _save(client, [_line(f, data="2026-12-07") for f in _read(client, everyone())])
    line = overview.for_spending()[0]
    assert (line["valor"], line["quantidade"], line["centro_custo"], line["vencimento"]) == (round(3 * NET, 2), 3, "Pessoal", date(2026, 12, 7))
    assert (line["beneficiario"], line["numero_documento"]) == ("Folha de pagamento", "novembro de 2026 · 3 holerites")
    assert not any(p["name"].split()[0] in str(line).upper() for p in (MARIA, JOAO, PEDRO))


def test_a_folha_entra_em_gastos_no_fechamento_e_nos_relatorios(client, monkeypatch):
    for name in ("repositorio", "repositorio_pix", "repositorio_caixa"):
        monkeypatch.setattr(contexto, name, Empty())
    found = _read(client, everyone())
    paid = [_line(f, pago=True, data="2026-12-04") for f in found[:2]]
    saved = _save(client, [*paid, _line(found[2], data="2026-12-07")]).json()["guardados"]
    client.post(f"{URL}/holerites/{saved[0]['id']}/comprovante", files={"arquivo": ("pix.pdf", b"%PDF-1.4 recibo", "application/pdf")})
    two, three = round(2 * NET, 2), round(3 * NET, 2)

    december = {"de": "2026-12-01", "ate": "2026-12-31"}
    spent = client.get("/api/gastos", params=december).json()
    assert (spent["total"], spent["total_folha"], spent["total_pix"]) == (three, three, 0)
    assert [(c["centro"], c["folha"], c["pagos"], c["pendentes"]) for c in spent["centros"]] == [("Pessoal", three, two, NET)]
    assert (spent["maiores"][0]["nome"], spent["maiores"][0]["quantidade"]) == ("Folha de pagamento", 2)  # uma linha só, com os pagos e os a pagar
    assert client.get("/api/gastos", params={**december, "tipo": "folha", "situacao": "pagos"}).json()["total"] == two
    assert client.get("/api/gastos", params={**december, "tipo": "pix"}).json()["total"] == 0
    sheet = load_workbook(io.BytesIO(client.get("/api/gastos/exportar", params=december).content))["Por centro de custo"]
    assert [c.value for c in sheet[3]][3:6] == ["Dinheiro (R$)", "Folha (R$)", "Total (R$)"] and sheet["E4"].value == three

    closing = client.get("/api/relatorios/fechamento", params={"mes": "2026-12"}).json()
    totals = closing["totais"]
    assert (totals["pago"], totals["em_aberto"], totals["folha"], totals["sem_comprovante"]) == (two, NET, 2, 0)
    files = client.get("/api/relatorios/fechamento/arquivo", params={"mes": "2026-12", "formato": "zip"}).content
    with zipfile.ZipFile(io.BytesIO(files)) as package:
        assert sorted(package.namelist()) == ["fechamento-2026-12.pdf", "fechamento-2026-12.xlsx"]  # sem holerite nem comprovante da folha
        paid_sheet = load_workbook(io.BytesIO(package.read("fechamento-2026-12.xlsx")))["Pagos"]
        texts = " ".join(str(c.value) for row in paid_sheet.iter_rows() for c in row)
        pages, _ = leitores.ler_pdf(package.read("fechamento-2026-12.pdf"))
        texts += " ".join(s.texto for page in pages for s in page.segmentos)
    assert "Folha de pagamento" in texts and "Em Funcionários" in texts
    everything = f"{spent} {closing} {texts}".upper()
    assert not any(p["name"].split()[0] in everything for p in (MARIA, JOAO, PEDRO))

    month = relatorio_geral.montar(date(2026, 12, 1), lambda permission: permission == "gastos", TODAY)
    assert month["contas"]["por_tipo"]["Folha"] == {"valor": two, "quantidade": 1}
    assert month["contas"]["pago"] == two == month["historico"][-1]["folha"] and month["contas"]["vencimento"]["em_aberto"] == NET
    book = load_workbook(io.BytesIO(relatorio_geral.gerar_xlsx(month)))
    assert [c.value for c in book["Últimos 12 meses"][4]][:6] == ["Mês", "Boletos", "Pix", "Dinheiro", "Folha", "Total pago"]


class Empty:
    """Boletos, Pix e caixa sem nada: neste teste só a folha conta."""

    def listar(self):
        return []


def test_avisa_quando_o_mesmo_pagamento_esta_no_pix_ou_no_caixa(client, monkeypatch):
    """O holerite já conta como gasto: o Pix ou a saída do Caixa com o mesmo valor, para a mesma pessoa, contaria em dobro."""
    day = date(2026, 12, 4)
    monkeypatch.setattr(contexto, "repositorio_pix", Entries(
        {"recebedor": "Maria E. dos Santos", "valor": NET, "data_pagamento": day},
        {"recebedor": "Pedro dos Santos Fretes", "valor": NET, "data_pagamento": day},  # só o primeiro nome é igual: é outra pessoa
        {"recebedor": "Maria Exemplo dos Santos", "valor": 80, "data_pagamento": day},
        {"recebedor": "Maria Exemplo dos Santos", "valor": NET, "data_pagamento": date(2026, 9, 4)}))
    cash = {"movimento": "Saída", "tipo": "Gasto", "valor": NET, "data": day}
    monkeypatch.setattr(contexto, "repositorio_caixa", Entries({**cash, "descricao": "Salário do João"}))
    _save(client, [_line(f, pago=True, data="2026-12-04") for f in _read(client, everyone())])

    def twice() -> list[dict]:
        return [a for a in client.get(f"{URL}/resumo").json()["avisos"] if "duas vezes" in a["titulo"]]
    warning = twice()[0]
    assert (warning["titulo"], warning["link"]) == ("2 pagamentos podem estar duas vezes em Gastos", "#/pix")
    assert warning["detalhe"].endswith(f"{MARIA['name']} (Pix de 04/12/2026), {JOAO['name']} (Caixa de 04/12/2026)")
    for name in ("repositorio_pix", "repositorio_caixa"):
        monkeypatch.setattr(contexto, name, Empty())
    assert twice() == []


def test_centro_de_custo_renomeado_acompanha_o_cadastro_e_os_holerites(client, accounts):
    _read_as_owner(client)
    _save(client, [_line(f, pago=True, data="2026-12-04") for f in _read(client, everyone())])
    center = next(c for c in client.get("/api/centros").json()["centros"] if c["nome"] == "Pessoal")
    assert (center["folha"], center["total"]) == (3, round(3 * NET, 2))

    accounts.alterar(next(u["id"] for u in accounts.listar() if u["login"] == "almir"), permissoes=["lancar"])
    with TestClient(main.app, client=("192.168.0.50", 50000)) as phone:  # quem só lança vê a lista de centros, mas não a soma da folha
        phone.post("/api/usuarios/entrar", json={"login": "almir", "senha": "almir-2026"})
        center = next(c for c in phone.get("/api/centros").json()["centros"] if c["nome"] == "Pessoal")
        assert (center["folha"], center["total"]) == (0, 0)

    assert client.put("/api/centros", json={"nome_anterior": "Pessoal", "nome": "Equipe"}).status_code == 200
    assert {e["centro_custo"] for e in client.get(URL).json()["funcionarios"]} == {"Equipe"}
    assert {p["centro_custo"] for p in client.get(f"{URL}/holerites").json()["holerites"]} == {"Equipe"}
    assert [c["nome"] for c in client.get("/api/centros").json()["centros"] if c["folha"]] == ["Equipe"]
