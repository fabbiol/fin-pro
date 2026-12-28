"""Aba Funcionários pela API: ler, conferir e guardar holerites, pagar, horas extras do dia, férias, 13º, cadastro e permissão."""

import io
import time
import zipfile
from datetime import date

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from payslip_samples import COMPANY, JOAO, MARIA, PEDRO, everyone, pdf, two_copies, vacation_slip

from app import acesso, contexto, main, relatorio_geral, usuarios
from app.arquivos import RepositorioArquivos
from app.banco import BancoBoletos
from app.boleto import leitores
from app.employees import base, overtime, overview, payslips, registry, vacation
from app.employees.models import EMPLOYEE_SHEETS

URL = "/api/funcionarios"
TODAY = date(2026, 12, 28)  # segunda-feira; a semana de 42 horas já vale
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
    for module in (base, overtime, overview, payslips, registry, vacation):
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
    assert (maria["horas_mes"], maria["valor_hora"]) == (210, 11.0)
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
    # só com o pedido da pessoa o salário muda; e as horas do mês do holerite em diante são refeitas
    client.post(f"{URL}/horas", json={"data": "2026-11-03", "linhas": [{"funcionario_id": maria["id"], "minutos": 60, "adicional": 50}]})
    again = _read(client, pdf([two_copies(MARIA)]))[0]
    assert _save(client, [_line(again, substitui=again["repetido"]["id"], atualizar_salario=True)]).status_code == 201
    assert client.get(f"{URL}/{maria['id']}").json()["funcionario"]["salario"] == 2310
    assert client.get(f"{URL}/horas", params={"mes": "2026-11"}).json()["lancamentos"][0]["valor_hora"] == 10.5


def test_avisa_quando_o_cpf_do_holerite_esta_no_cadastro_de_outra_pessoa(client):
    joao = _employee(client, nome=JOAO["name"], cpf=MARIA["cpf"])  # o CPF da Maria foi digitado no cadastro do João
    found = _read(client, pdf([two_copies(MARIA)]))[0]
    assert found["funcionario_id"] == joao["id"]
    assert f"no nome de {MARIA['name']}, mas o CPF é o do cadastro de {JOAO['name']}" in found["avisos"][0]
    # o mesmo nome escrito mais curto não é outra pessoa
    assert client.patch(f"{URL}/{joao['id']}", json={"nome": "Maria Santos"}).status_code == 200
    assert not any("no nome de" in w for w in _read(client, pdf([two_copies(MARIA)]))[0]["avisos"])


def test_recibo_de_ferias_ja_marca_as_ferias(client):
    maria = _employee(client, ferias_desde="2025-03-10")
    found = _read(client, vacation_slip())[0]
    trip = {"periodo_inicio": found["periodo_inicio"], "data_inicio": found["data_inicio"], "dias": 20, "dias_vendidos": found["dias_vendidos"]}
    saved = _save(client, [_line(found, competencia="2027-01", ferias=trip, pago=False, data="2026-12-30")])
    assert saved.status_code == 201, saved.text
    payslip = saved.json()["guardados"][0]
    period = client.get(f"{URL}/ferias").json()["pessoas"][0]["periodos"][0]
    assert (period["situacao"], period["saldo"], period["marcadas"][0]["holerite_id"]) == ("Marcada", 0, payslip["id"])
    assert client.delete(f"{URL}/holerites/{payslip['id']}").status_code == 204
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


# --------------------------------------------------------------------------- horas extras


def _hours(client, day: str, *lines, **extra):
    return client.post(f"{URL}/horas", json={"data": day, "linhas": [dict(zip(("funcionario_id", "minutos", "adicional"), x, strict=False))
                                                                    for x in lines], **extra})


def test_horas_sao_lancadas_por_dia_e_somadas_no_mes(client):
    maria, joao = _employee(client), _employee(client, nome=JOAO["name"], cpf=JOAO["cpf"], tipo_hora="Valor fixo", hora_fixa=20, salario=None)
    before = _hours(client, "2026-12-15", (maria["id"], 90, 50), (joao["id"], 120, 50))
    assert before.status_code == 200 and before.json()["avisos"] == []
    after = _hours(client, "2026-12-20", (maria["id"], 60, 100)).json()  # domingo
    assert after["nota"] == "Domingo" and after["sugestao"] == 100 and after["avisos"] == []

    month = client.get(f"{URL}/horas", params={"mes": "2026-12"}).json()
    by_name = {p["funcionario"]: p for p in month["pessoas"]}
    # até 15/12 o salário é dividido por 220 (R$ 10,50); depois da mudança, por 210 (R$ 11,00)
    mine = [(h["valor_hora"], h["valor"]) for h in reversed(month["lancamentos"]) if h["funcionario_id"] == maria["id"]]
    assert mine == [(10.5, 23.63), (11.0, 22.0)]
    assert (by_name[MARIA["name"]]["horas"], by_name[MARIA["name"]]["valor"], by_name[MARIA["name"]]["dias"]) == ("2h30", 45.63, 2)
    assert (by_name[JOAO["name"]]["horas"], by_name[JOAO["name"]]["valor"]) == ("2h", 60)
    # descanso: dezembro tem 4 domingos e o Natal (5 de descanso, 26 úteis); desde o dia 16 é 1/6
    assert by_name[MARIA["name"]]["descanso"] == round(23.63 / 26 * 5 + 22 / 6, 2)
    assert month["total"]["horas"] == "4h30" and month["total"]["valor"] == 105.63
    assert by_name[JOAO["name"]]["holerite"] == {"situacao": "sem_holerite"}


def test_o_que_a_lei_limita_vira_aviso_e_o_impossivel_e_recusado(client):
    maria = _employee(client, admissao="2026-12-01", desligamento="2026-12-22")
    warned = _hours(client, "2026-12-21", (maria["id"], 180, 30)).json()["avisos"]
    assert any("pelo menos 50%" in w for w in warned) and any("limite da lei é 2h" in w for w in warned)
    assert "em dobro" in _hours(client, "2026-12-20", (maria["id"], 60, 50)).json()["avisos"][0]
    for day, line, code in (("2026-12-29", (maria["id"], 60, 50), "data_futura"), ("2026-11-30", (maria["id"], 60, 50), "fora_da_empresa"),
                            ("2026-12-23", (maria["id"], 60, 50), "fora_da_empresa"), ("2026-12-10", (maria["id"], 0, 50), "horas_invalidas"),
                            ("2026-12-10", (maria["id"], 60, None), "adicional_invalido"), ("2026-12-10", (999, 60, 50), "sem_funcionario")):
        assert _error(_hours(client, day, line), 422, "conferir_linhas")["linhas"][0]["codigo"] == code
    too_much = _hours(client, "2026-12-10", (maria["id"], 900, 50), (maria["id"], 600, 100))
    assert _error(too_much, 422, "conferir_linhas")["linhas"][0]["codigo"] == "horas_demais"
    assert client.get(f"{URL}/horas/dia", params={"data": "2026-12-10"}).json()["lancamentos"] == []


def test_corrigir_repetir_e_excluir_horas(client):
    maria = _employee(client)
    line = (maria["id"], 60, 50)
    first = _hours(client, "2026-12-10", line).json()["lancamentos"][0]
    _error(_hours(client, "2026-12-10", line), 409, "horas_repetidas")
    assert len(_hours(client, "2026-12-10", line, confirmado=True).json()["lancamentos"]) == 2
    # um aumento de salário não muda o que já foi lançado...
    client.patch(f"{URL}/{maria['id']}", json={"salario": 4200})
    fixed = client.patch(f"{URL}/horas/{first['id']}", json={"minutos": 120}).json()
    assert (fixed["valor_hora"], fixed["valor"]) == (10.5, 31.5)
    # ...a não ser que a pessoa peça para recalcular a partir de um dia
    client.patch(f"{URL}/{maria['id']}", json={"recalcular_desde": "2026-12-01"})
    day = client.get(f"{URL}/horas/dia", params={"data": "2026-12-10"}).json()
    assert {h["valor_hora"] for h in day["lancamentos"]} == {round(4200 / 220, 4)}
    kept, gone = day["lancamentos"]
    changed = client.post(f"{URL}/horas", json={"data": "2026-12-10", "excluir": [gone["id"]], "linhas": [
        {"id": kept["id"], "funcionario_id": maria["id"], "minutos": 30, "adicional": 60, "observacoes": "carga atrasada"}]}).json()
    assert [(h["id"], h["horas"], h["adicional"], h["observacoes"]) for h in changed["lancamentos"]] == [(kept["id"], "0h30", 60, "carga atrasada")]
    stale = client.post(f"{URL}/horas", json={"data": "2026-12-10", "excluir": [gone["id"]]})
    _error(stale, 409, "mudou")  # outra pessoa já tinha excluído
    assert client.delete(f"{URL}/horas/{kept['id']}").status_code == 204


def test_trocar_as_horas_de_duas_linhas_nao_e_repeticao(client):
    maria = _employee(client)
    one, two = _hours(client, "2026-12-10", (maria["id"], 60, 50), (maria["id"], 120, 50)).json()["lancamentos"]
    swap = [{"id": one["id"], "funcionario_id": maria["id"], "minutos": 120, "adicional": 50},
            {"id": two["id"], "funcionario_id": maria["id"], "minutos": 60, "adicional": 50}]
    assert client.post(f"{URL}/horas", json={"data": "2026-12-10", "linhas": swap}).json()["gravados"] == 2
    # duas linhas iguais já confirmadas: mandar as duas de novo, sem mudar nada, não pergunta outra vez
    twins = [{**line, "minutos": 90} for line in swap]
    detail = _error(client.post(f"{URL}/horas", json={"data": "2026-12-10", "linhas": twins}), 409, "horas_repetidas")
    assert [p["indice"] for p in detail["linhas"]] == [0, 1]
    assert client.post(f"{URL}/horas", json={"data": "2026-12-10", "linhas": twins, "confirmado": True}).json()["gravados"] == 2
    assert client.post(f"{URL}/horas", json={"data": "2026-12-10", "linhas": twins}).json()["gravados"] == 0
    # mudar o dia de um lançamento também confere o dia novo
    other = _hours(client, "2026-12-11", (maria["id"], 90, 50)).json()["lancamentos"][0]
    _error(client.patch(f"{URL}/horas/{other['id']}", json={"data": "2026-12-10"}), 409, "horas_repetidas")
    assert client.patch(f"{URL}/horas/{other['id']}", json={"data": "2026-12-09"}).json()["data"] == "2026-12-09"


def test_horas_sem_salario_ganham_valor_quando_o_cadastro_e_completado(client):
    maria = _employee(client, salario=None)
    _hours(client, "2026-12-10", (maria["id"], 60, 50))
    assert client.get(f"{URL}/horas", params={"mes": "2026-12"}).json()["total"]["sem_valor"] == 1
    client.patch(f"{URL}/{maria['id']}", json={"salario": 2200})
    assert client.get(f"{URL}/horas", params={"mes": "2026-12"}).json()["lancamentos"][0]["valor"] == 15


def test_compara_com_o_holerite_e_guarda_o_demonstrativo(client):
    _save(client, [_line(_read(client, pdf([two_copies(MARIA)]))[0])])
    maria = client.get(URL).json()["funcionarios"][0]
    # 10 horas a 50% com a hora de R$ 11,00 do holerite; no cadastro o divisor de novembro ainda é 220
    for day in ("03", "04", "05", "06", "09"):
        _hours(client, f"2026-11-{day}", (maria["id"], 120, 50))
    person = client.get(f"{URL}/horas", params={"mes": "2026-11"}).json()["pessoas"][0]
    assert person["valor"] == 157.5 and person["holerite"]["horas"] == 165 and person["holerite"]["descanso"] == 27.5
    assert person["holerite"]["situacao"] == "diferente"

    statement = client.get(f"{URL}/horas/demonstrativo", params={"mes": "2026-11", "funcionario_id": maria["id"]})
    text = " ".join(s.texto for s in leitores.ler_pdf(statement.content)[0][0].segmentos)
    assert MARIA["name"] in text and "157,50" in text and "Descanso semanal" in text and COMPANY in text

    ask = {"mes": "2026-11", "funcionarios": [maria["id"]], "descanso": False, "pago": True, "data": "2026-12-05"}
    stored = client.post(f"{URL}/horas/holerite", json=ask).json()["guardados"][0]
    assert (stored["tipo"], stored["valor"], stored["status"], stored["tem_arquivo"]) == ("Horas extras", 157.5, "Pago", True)
    assert _error(client.post(f"{URL}/horas/holerite", json=ask), 409, "conferir_linhas")["linhas"][0]["repetido"]["id"] == stored["id"]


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
    assert check["estimativa"] == {"base": 2310, "media_horas": 0, "descanso": 1540, "vendidos": 770, "terco": 770, "total": 3080}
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


def test_decimo_terceiro_do_ano(client):
    maria, joao = _employee(client, salario=2400), _employee(client, nome=JOAO["name"], cpf=JOAO["cpf"], admissao="2026-07-01", salario=1200)
    _hours(client, "2026-12-10", (maria["id"], 60, 50))
    found = _read(client, pdf([two_copies(MARIA, title="Recibo de 13º Salário - 1ª Parcela", month="Novembro/2026",
                                          items=[("0200", "13 SALARIO 1 PARCELA", "12/12", 1200.0, None)])]))[0]
    assert (found["tipo"], found["parcela"]) == ("13º salário", "1ª parcela")
    _save(client, [_line(found, pago=True, data="2026-11-30")])
    year = client.get(f"{URL}/decimo", params={"ano": 2026}).json()
    assert year["prazos"] == {"1ª parcela": "2026-11-30", "2ª parcela": "2026-12-18"}
    by_name = {p["funcionario"]: p for p in year["pessoas"]}
    first, second = by_name[MARIA["name"]]["parcelas"]
    overtime_share = round(round(2400 / 220, 4) * 1.5 / 12, 2)
    assert by_name[MARIA["name"]]["total"] == 2400 + overtime_share
    assert (first["situacao"], first["valor"], second["situacao"]) == ("Paga", 1200, "Sem holerite")  # o prazo da 2ª passou em 18/12
    assert (by_name[JOAO["name"]]["avos"], by_name[JOAO["name"]]["total"]) == (6, 600)
    assert year["total"]["pago"] == 1200 and joao["id"] == by_name[JOAO["name"]]["funcionario_id"]
    other = client.get(f"{URL}/holerites", params={"tipo": "Pagamento"}).json()  # a tela mostra a quantidade de cada tipo, com qualquer um escolhido
    assert (other["holerites"], other["por_tipo"]) == ([], [{"tipo": "13º salário", "quantidade": 1, "valor": 1200}])

    late = _read(client, pdf([two_copies(MARIA, title="Recibo de 13º Salário - 2ª Parcela", month="Dezembro/2026",
                                         items=[("0201", "13 SALARIO 2 PARCELA", "12/12", 1200.0, None)])]))[0]
    _save(client, [_line(late, data="2026-12-18")])
    parts = client.get(f"{URL}/decimo", params={"ano": 2026}).json()["pessoas"]
    assert [p["parcelas"][1]["situacao"] for p in parts if p["funcionario"] == MARIA["name"]] == ["Atrasada"]


# --------------------------------------------------------------------------- cadastro, resumo e planilhas


def test_cadastro_confere_os_dados(client):
    maria = _employee(client, ferias_desde="2026-03-10")
    _error(client.post(URL, json={"nome": "Outra", "cpf": MARIA["cpf"]}), 409, "cpf_repetido")
    for change, code in (({"cpf": "111.111.111-11"}, "cpf_invalido"), ({"nome": " "}, "nome_obrigatorio"), ({"salario": -1}, "salario_invalido"),
                         ({"desligamento": "2020-01-01"}, "saida_invalida"), ({"jornada_semanal": 60}, "jornada_invalida"),
                         ({"tipo_hora": "Valor fixo"}, "hora_fixa_obrigatoria"), ({"ferias_desde": "2026-05-01"}, "ferias_desde_invalido"),
                         ({"empregador_cnpj": "123"}, "cnpj_invalido"), ({"centro_custo": "Não existe"}, "centro_invalido")):
        _error(client.patch(f"{URL}/{maria['id']}", json=change), 422, code)
    assert client.patch(f"{URL}/{maria['id']}", json={"admissao": "2025-01-02"}).json()["ferias_desde"] is None  # o período antigo não existe mais
    assert client.patch(f"{URL}/{maria['id']}", json={}).json()["id"] == maria["id"]  # nada para mudar


def test_quem_tem_registros_nao_e_excluido_e_o_nome_novo_vai_para_todos(client):
    maria = _employee(client)
    _hours(client, "2026-12-10", (maria["id"], 60, 50))
    _error(client.delete(f"{URL}/{maria['id']}"), 409, "tem_registros")
    client.patch(f"{URL}/{maria['id']}", json={"nome": "Maria Exemplo Souza"})
    card = client.get(f"{URL}/{maria['id']}").json()
    assert card["registros"] == {"holerites": 0, "horas": 1, "ferias": 0} and card["horas"][0]["horas"] == "1h"
    assert client.get(f"{URL}/horas", params={"mes": "2026-12"}).json()["pessoas"][0]["funcionario"] == "Maria Exemplo Souza"
    left = client.patch(f"{URL}/{maria['id']}", json={"desligamento": "2026-12-20"}).json()
    assert left["situacao"] == "Saiu" and left["falta"] == []
    other = _employee(client, nome=JOAO["name"], cpf=JOAO["cpf"])
    assert client.delete(f"{URL}/{other['id']}").status_code == 204


def test_resumo_mostra_numeros_e_o_que_precisa_de_atencao(client):
    assert client.get(f"{URL}/resumo").json()["avisos"] == []  # vazio: nenhum aviso à toa
    _save(client, [_line(f, data="2026-12-07") for f in _read(client, everyone())])
    summary = client.get(f"{URL}/resumo").json()
    assert summary["funcionarios"] == {"ativos": 3, "sairam": 0}
    assert (summary["folha"]["mes"], summary["folha"]["total"], summary["folha"]["anterior"]) == ("2026-11", round(3 * NET, 2), 0)
    assert summary["a_pagar"] == {"quantidade": 3, "valor": round(3 * NET, 2)}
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
    _hours(client, "2026-11-10", (maria["id"], 90, 50))
    _hours(client, "2026-11-15", (maria["id"], 60, 100))
    answer = client.get(f"{URL}/holerites/exportar", params={"mes": "2026-11", "funcionario_id": maria["id"]})
    rows = list(load_workbook(io.BytesIO(answer.content)).active.iter_rows(values_only=True))
    assert "novembro de 2026" in rows[1][0] and MARIA["name"] in rows[1][0]
    assert rows[3][:4] == ("Mês", "Funcionário", "Função", "Tipo")
    assert rows[4][:8] == ("novembro de 2026", MARIA["name"], MARIA["role"], "Pagamento", None, 2502.5, 225.23, NET) and rows[5][7] == NET
    book = load_workbook(io.BytesIO(client.get(f"{URL}/horas/exportar", params={"mes": "2026-11"}).content))
    summary = list(book["Resumo"].iter_rows(values_only=True))
    assert summary[3][2:7] == ("Função", "Dias", "Total de horas", "Horas a 50%", "Horas a 100%")
    assert summary[4][:8] == (MARIA["name"], MARIA["cpf"], MARIA["role"], 2, "2h30", "1h30", "1h", 44.63) and summary[5][7] == 44.63
    daily = list(book["Dia a dia"].iter_rows(values_only=True))
    assert [r[1] for r in daily[4:6]] == ["ter", "Feriado: Proclamação da República"]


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


class Entries:
    def __init__(self, *records):
        self.records = records

    def listar(self):
        return [{"id": i, "status": "Pago", **record} for i, record in enumerate(self.records, 1)]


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
