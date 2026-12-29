"""Vales e empréstimos: as parcelas, o desconto achado no holerite, o que ficou para trás e o que conta em Gastos."""

from datetime import date

import pytest
from payslip_samples import JOAO, MARIA, SALARY_ITEMS, everyone
from test_employees import URL, _employee, _error, _line, _paid_with, _read, _save, client, system  # noqa: F401 - fixtures

from app import contexto
from app.employees import advances, payables
from app.employees.models import PAYMENT, TERMINATION, THIRTEENTH

VALES = f"{URL}/vales"


@pytest.mark.parametrize(("name", "kind", "expected"), [
    ("VALE", PAYMENT, True), ("Adiantamento Salarial", PAYMENT, True), ("DESC. ADTO SALARIO", PAYMENT, True), ("EMPRÉSTIMO 3/10", PAYMENT, True),
    ("VALE TRANSPORTE", PAYMENT, False), ("VALE-REFEIÇÃO", PAYMENT, False), ("INSS", PAYMENT, False), ("FALTAS", PAYMENT, False),
    ("EMPRESTIMO CONSIGNADO", PAYMENT, False), ("CREDITO DO TRABALHADOR", PAYMENT, False), ("ADIANTAMENTO DE FERIAS", PAYMENT, False),
    ("13o. SALARIO (1a. PARCELA)", THIRTEENTH, False), ("ADIANTAMENTO", THIRTEENTH, False), ("VALE", THIRTEENTH, True),
])
def test_quais_descontos_do_holerite_sao_de_vale(name, kind, expected):
    assert advances.is_advance(name, kind) is expected


def _debt(value: float, parts: int = 1, first: str = "2026-11", day: str = "", closed: date | None = None) -> dict:
    return {"valor": value, "parcelas": float(parts), "primeiro_mes": first, "data": date.fromisoformat(day or f"{first}-10"), "quitado_em": closed}


def _slip(month: str, *discounts: float, kind: str = PAYMENT) -> dict:
    items = [{"descricao": "SALARIO", "desconto": None}, *({"descricao": "VALE", "desconto": value} for value in discounts)]
    return {"competencia": month, "tipo": kind, "itens": items}


@pytest.mark.parametrize(("debts", "slips", "expected", "extra"), [
    # nada chegou ainda; o holerite descontou; não descontou; descontou só uma parte
    ([_debt(300)], [], ["A descontar"], {}),
    ([_debt(300)], [_slip("2026-11", 300)], ["Descontado"], {}),
    ([_debt(300)], [_slip("2026-11")], ["Não descontado"], {}),
    ([_debt(300)], [_slip("2026-11", 200)], ["Descontou só parte"], {}),
    # três parcelas, com a diferença dos centavos na última; o desconto que faltou num mês veio no outro
    ([_debt(1000, 3, "2026-09")], [_slip("2026-09", 333.33), _slip("2026-10", 333.33)], ["Descontado", "Descontado", "A descontar"], {}),
    ([_debt(600, 2, "2026-10")], [_slip("2026-10"), _slip("2026-11", 300, 300)], ["Descontado", "Descontado"], {}),
    ([_debt(600, 2, "2026-10")], [_slip("2026-10"), _slip("2026-11", 300)], ["Não descontado", "Descontado"], {}),
    ([_debt(600, 2, "2026-10")], [_slip("2026-10", 600)], ["Descontado", "Descontado"], {}),  # descontou tudo de uma vez
    # dois vales no mesmo desconto, e um desconto que passa do que a pessoa devia
    ([_debt(100), _debt(200)], [_slip("2026-11", 300)], ["Descontado", "Descontado"], {}),
    ([_debt(100)], [_slip("2026-11", 250)], ["Descontado"], {"2026-11": 150.0}),
    ([], [_slip("2026-11", 250)], [], {"2026-11": 250.0}),
    # um desconto de antes do vale não é dele, nem o que veio depois de quitado
    ([_debt(300)], [_slip("2026-09", 300)], ["A descontar"], {"2026-09": 300.0}),
    ([_debt(300, closed=date(2026, 11, 20))], [_slip("2026-12", 300)], ["Quitado"], {"2026-12": 300.0}),
    # na rescisão, tudo o que falta é acertado
    ([_debt(600, 2, "2026-11")], [_slip("2026-11", 600, kind=TERMINATION)], ["Descontado", "Descontado"], {}),
    ([_debt(600, 2, "2026-11")], [_slip("2026-11", 300, kind=TERMINATION)], ["Descontado", "Não descontado"], {}),
])
def test_o_que_cada_holerite_descontou(debts, slips, expected, extra):
    found, unknown = advances._account(debts, slips)
    monthly = {s["competencia"]: True for s in slips}
    assert [advances._situation(d, monthly) for d in found] == expected
    assert unknown == extra


def _advance(client, person: dict, **data) -> dict:  # noqa: F811
    body = {"funcionario_id": person["id"], "data": "2026-11-10", "valor": 300, "primeiro_mes": "2026-11", **data}
    answer = client.post(VALES, json=body)
    assert answer.status_code == 201, answer.text
    return answer.json()


def _payslip(client, person: dict, month: str = "Novembro/2026", *discounts: tuple[str, float]) -> dict:  # noqa: F811
    """Lê o holerite do mês com estes descontos: devolve como ele aparece na conferência."""
    items = [*SALARY_ITEMS, *((str(9000 + n), name, "", None, value) for n, (name, value) in enumerate(discounts))]
    return _read(client, everyone([person], month=month, items=items))[0]


def test_vale_em_parcelas_descontado_no_holerite(client):  # noqa: F811
    maria = _employee(client)
    loan = _advance(client, maria, valor=1000, parcelas=3, observacoes="Conserto do carro")
    assert [(p["mes"], p["valor"]) for p in loan["descontos"]] == [("2026-11", 333.33), ("2026-12", 333.33), ("2027-01", 333.34)]
    assert (loan["situacao"], loan["falta"]) == ("A descontar", 1000.0)

    found = _payslip(client, MARIA, "Novembro/2026", ("EMPRESTIMO 1/3", 333.33))
    assert not any("descontar" in note for note in found["avisos"])
    assert _save(client, [_line(found)]).status_code == 201
    listing = client.get(VALES).json()
    (loan,) = listing["vales"]
    assert [p["situacao"] for p in loan["descontos"]] == ["Descontado", "A descontar", "A descontar"]
    assert (loan["falta"], listing["falta"], listing["sem_vale"]) == (666.67, 666.67, [])
    assert listing["ultimo_holerite"] == {str(maria["id"]): "2026-11"}  # o próximo vale dela começa em dezembro
    assert listing["proxima_folha"]["mes"] == "2026-12"
    assert [(i["funcionario"], i["numero"], i["parcelas"], i["valor"], i["atrasada_de"]) for i in listing["proxima_folha"]["itens"]] == [
        (maria["nome"], 2, 3, 333.33, "")]


def test_o_holerite_que_nao_desconta_avisa_na_conferencia_e_no_resumo(client):  # noqa: F811
    maria = _employee(client)
    loan = _advance(client, maria)
    found = _payslip(client, MARIA, "Novembro/2026", ("VALE", 100.0))
    assert any("Faltou descontar R$ 200,00 do vale de 10/11/2026" in note for note in found["avisos"])
    assert _save(client, [_line(found)]).status_code == 201
    listing = client.get(VALES).json()
    assert (listing["vales"][0]["situacao"], listing["vales"][0]["falta"]) == ("Descontou só parte", 200.0)
    assert [(i["valor"], i["atrasada_de"]) for i in listing["proxima_folha"]["itens"]] == [(200.0, "2026-11")]  # vai na lista da próxima
    alert = next(a for a in client.get(f"{URL}/resumo").json()["avisos"] if "vale" in a["titulo"])
    assert (alert["titulo"], alert["link"]) == ("1 vale não foi descontado no holerite", "#/funcionarios?aba=vales")

    # deixar para o mês que vem, ou acertar de outro jeito, tira o aviso
    moved = client.patch(f"{VALES}/{loan['id']}", json={"primeiro_mes": "2026-12"}).json()
    assert (moved["situacao"], moved["falta"]) == ("A descontar", 200.0)
    closed = client.patch(f"{VALES}/{loan['id']}", json={"primeiro_mes": "2026-11", "quitado_em": "2026-12-20"}).json()
    assert (closed["situacao"], closed["falta"]) == ("Quitado", 0.0)
    assert [p["situacao"] for p in closed["descontos"]] == ["Quitado"]
    assert not [a for a in client.get(f"{URL}/resumo").json()["avisos"] if "vale" in a["titulo"]]
    assert client.patch(f"{VALES}/{loan['id']}", json={"quitado_em": None}).json()["falta"] == 200.0  # quitado por engano


def test_desconto_sem_vale_lancado_aparece_para_conferir(client):  # noqa: F811
    maria = _employee(client)
    for month, discount in (("Outubro/2026", 0), ("Novembro/2026", 450.0)):
        found = _payslip(client, MARIA, month, *([("ADIANTAMENTO SALARIAL", discount)] if discount else []))
        if discount:  # ninguém lançou o vale: o desconto novo pede atenção
            assert [(c["tipo"], c["atencao"]) for c in found["mudancas"]] == [("Desconto novo", True)]
        assert _save(client, [_line(found)]).status_code == 201
    assert client.get(VALES).json()["sem_vale"] == [{"funcionario_id": maria["id"], "funcionario": maria["nome"], "mes": "2026-11", "valor": 450.0}]
    _advance(client, maria, valor=450)
    assert client.get(VALES).json()["sem_vale"] == []
    changed = client.get(f"{URL}/holerites", params={"mes": "2026-11"}).json()["mudancas"]["mudaram"]
    assert [(c["tipo"], c["atencao"]) for c in changed[0]["mudancas"]] == [("Desconto novo", False)]  # agora tem explicação


def test_o_vale_conta_uma_vez_so_em_gastos_e_sem_nomes(client, monkeypatch):  # noqa: F811
    maria, joao = _employee(client), _employee(client, nome=JOAO["name"], cpf=JOAO["cpf"])
    _advance(client, maria), _advance(client, joao, valor=500), _advance(client, joao, valor=80, ja_lancado=True)

    def spending() -> dict:
        return client.get("/api/gastos", params={"de": "2026-11-01", "ate": "2026-11-30", "tipo": "folha"}).json()

    assert (spending()["total_folha"], [(m["nome"], m["total"]) for m in spending()["maiores"]]) == (800.0, [("Vales e empréstimos", 800.0)])
    outside = payables.launched()
    assert [(r["beneficiario"], r["valor"], r["status"]) for r in outside] == [("Vales e empréstimos de novembro de 2026 · 2 pessoas", 800.0, "Pago")]
    summary = client.get(f"{URL}/resumo").json()
    assert next(m for m in summary["meses"] if m["mes"] == "2026-11")["tipos"] == {"Adiantamento": 880.0}

    _paid_with(monkeypatch, {"recebedor": MARIA["name"], "descricao": "Vale", "valor": 300, "data_pagamento": date(2026, 11, 11)})
    assert spending()["total_folha"] == 500.0  # o da Maria já está em Pagamentos Pix
    assert [v["pago_em"] and v["pago_em"]["onde"] for v in client.get(VALES).json()["vales"]] == [None, None, "Pix"]


def test_a_estimativa_da_folha_ja_vem_sem_o_vale(client):  # noqa: F811
    maria = _employee(client)
    before = next(r for r in payables.expected(date(2026, 12, 28), date(2027, 1, 31)) if "funcion" in r["beneficiario"])["valor"]
    _advance(client, maria, data="2026-12-10", primeiro_mes="2026-12")
    after = next(r for r in payables.expected(date(2026, 12, 28), date(2027, 1, 31)) if "funcion" in r["beneficiario"])["valor"]
    assert round(before - after, 2) == 300.0


def test_conferir_antes_de_lancar(client):  # noqa: F811
    maria = _employee(client)
    body = {"funcionario_id": maria["id"], "data": "2026-11-10", "valor": 300, "primeiro_mes": "2026-11"}
    for wrong, code in (({"funcionario_id": 999}, "nao_encontrado"), ({"valor": 0}, "valor_invalido"), ({"data": None}, "sem_data"),
                        ({"data": "2027-01-10"}, "data_invalida"), ({"parcelas": 61}, "parcelas_invalidas"),
                        ({"primeiro_mes": "2025-01"}, "mes_invalido"), ({"primeiro_mes": ""}, "mes_invalido"),
                        ({"quitado_em": "2026-10-01"}, "quitacao_invalida")):
        _error(client.post(VALES, json={**body, **wrong}), 404 if code == "nao_encontrado" else 422, code)
    assert client.get(VALES).json()["vales"] == []

    first = _advance(client, maria)
    _error(client.post(VALES, json=body), 409, "repetido")  # dois cliques não viram dois vales
    second = _advance(client, maria, confirmado=True)
    assert client.delete(f"{VALES}/{second['id']}").status_code == 204
    _error(client.delete(f"{VALES}/{second['id']}"), 404, "nao_encontrado")
    assert [v["id"] for v in client.get(VALES).json()["vales"]] == [first["id"]]


def test_o_vale_acompanha_o_cadastro(client):  # noqa: F811
    maria, joao = _employee(client), _employee(client, nome=JOAO["name"], cpf=JOAO["cpf"])
    loan = _advance(client, maria)
    client.patch(f"{URL}/{maria['id']}", json={"nome": "Maria Nova da Silva"})
    assert client.get(VALES).json()["vales"][0]["funcionario"] == "Maria Nova da Silva"
    _error(client.delete(f"{URL}/{maria['id']}"), 409, "tem_registros")
    changed = client.patch(f"{VALES}/{loan['id']}", json={"funcionario_id": joao["id"]}).json()
    assert changed["funcionario"] == JOAO["name"]
    assert contexto.funcionarios.obter(loan["id"], "vales")["lancado_por"]
    assert client.put("/api/centros", json={"nome_anterior": "Pessoal", "nome": "Equipe"}).status_code == 200
    assert contexto.funcionarios.obter(loan["id"], "vales")["centro_custo"] == "Equipe"
