"""Folha, férias e 13º fora da aba Funcionários: Painel, previsão de saídas, avisos, resumo da semana e bot. Sempre sem nomes."""

import json
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from payslip_samples import JOAO, MARIA, PEDRO, THIRTEENTH_FIRST, everyone, pdf, two_copies
from test_employees import NET, TODAY, URL, _employee, _line, _read, _save, accounts, client, system  # noqa: F401 - fixtures

from app import bot, contexto, main, resumo_semanal, servicos
from app.employees import payables
from app.notificacoes.regras import montar_alertas, montar_mensagem

NAMES = {word for person in (MARIA, JOAO, PEDRO) for word in person["name"].split()}


def _shown(rows: list[dict]) -> list[tuple]:
    return [(str(r["vencimento"]), r["beneficiario"], r["valor"]) for r in rows]


def _no_names(*things) -> None:
    text = json.dumps(things, default=str, ensure_ascii=False)
    assert not [name for name in NAMES if name in text]


@pytest.fixture
def november(client) -> list[dict]:  # noqa: F811
    """A folha de novembro de três pessoas, guardada sem dizer que foi paga."""
    return _save(client, [_line(f) for f in _read(client, everyone())]).json()["guardados"]


def test_a_folha_sai_somada_e_o_que_e_de_uma_pessoa_so_nao_diz_o_que_e(client, november):  # noqa: F811
    assert _shown(payables.launched()) == [("2026-12-05", "Folha de novembro de 2026 · 3 pessoas", round(3 * NET, 2))]
    before = payables.launched()[0]["id"]
    client.post(f"{URL}/holerites/pagar", json={"ids": [november[0]["id"]], "data": "2026-12-04"})
    paid, pending = payables.launched()
    assert (pending["beneficiario"], pending["id"]) == ("Folha de novembro de 2026 · 2 pessoas", before)  # o aviso continua o mesmo
    assert (paid["beneficiario"], paid["status"], paid["data_pagamento"]) == ("Pagamento de funcionário", "Pago", date(2026, 12, 4))
    client.post(f"{URL}/holerites/pagar", json={"ids": [november[1]["id"]], "data": "2026-12-04"})
    paid, pending = payables.launched()  # agora é o que falta que é de uma pessoa só
    assert (paid["beneficiario"], pending["beneficiario"]) == ("Folha de novembro de 2026 · 2 pessoas", "Pagamento de funcionário")
    _no_names(payables.reminders(TODAY))


def test_a_previsao_estima_o_que_ainda_nao_tem_holerite(client):  # noqa: F811
    maria = _employee(client, ferias_desde="2025-03-10")
    _employee(client, nome=JOAO["name"], cpf=JOAO["cpf"], admissao="2025-01-02", salario=2310)
    _employee(client, nome="Diarista", cpf="", vinculo="Diarista", salario=2310)
    client.post(f"{URL}/ferias", json={"funcionario_id": maria["id"], "periodo_inicio": "2025-03-10", "data_inicio": "2027-01-04", "dias": 20})
    net = round(2310 - 183.58, 2)  # o INSS de 2026; o imposto de renda é zero
    assert _shown(payables.expected(TODAY, date(2027, 2, 28))) == [
        ("2026-12-31", "Pagamento de funcionário (estimativa)", 2053.33),  # as férias da Maria
        ("2027-01-07", "Folha de dezembro de 2026 · 2 pessoas (estimativa)", round(2 * net, 2)),
        ("2027-02-05", "Folha de janeiro de 2027 · 2 pessoas (estimativa)", round(net + net * 10 / 30, 2))]
    assert payables.expected(date(2027, 1, 8), date(2027, 1, 31)) == []  # passou o dia: sem holerite não dá para dizer que atrasou
    client.patch(f"{URL}/{maria['id']}", json={"afastado_desde": "2026-11-20"})
    assert "Folha" not in str(_shown(payables.expected(TODAY, date(2027, 1, 20))))  # só o João recebe em janeiro


def test_o_decimo_terceiro_que_vai_vencer_entra_na_previsao(client, monkeypatch):  # noqa: F811
    import test_employees

    monkeypatch.setattr(test_employees, "TODAY", date(2026, 11, 20))
    for person in (MARIA, JOAO):
        _employee(client, nome=person["name"], cpf=person["cpf"], admissao="2025-01-02", salario=3000)
    found = [r for r in _shown(payables.expected(date(2026, 11, 20), date(2026, 12, 31))) if "13º" in r[1]]
    assert found[0] == ("2026-11-30", "13º salário de 2026: 1ª parcela · 2 pessoas (estimativa)", 3000)
    assert found[1][:2] == ("2026-12-18", "13º salário de 2026: 2ª parcela · 2 pessoas (estimativa)")
    slips = pdf([two_copies(person, **THIRTEENTH_FIRST) for person in (MARIA, JOAO)])
    _save(client, [_line(f) for f in _read(client, slips)])
    assert [r[0] for r in _shown(payables.expected(date(2026, 11, 20), date(2026, 12, 31))) if "1ª parcela" in r[1]] == []
    assert ("2026-11-30", "13º salário de 2026: 1ª parcela · 2 pessoas", 6000) in _shown(payables.launched())


def test_painel_e_previsao_somam_boletos_pix_e_folha(november):
    due = date(2026, 12, 5)
    boletos = [{"id": 7, "beneficiario": "Loja", "valor": 100, "vencimento": due, "status": "Pendente"}]
    pix = [{"id": 7, "recebedor": "Frete", "valor": 50, "vencimento": due, "status": "Pendente"}]
    panel = servicos.painel(boletos, TODAY, pix, payables.launched())
    numbers = panel["indicadores"]
    assert (numbers["pendentes_valor"], numbers["vencidos_qtd"], numbers["vencidos_folha_qtd"]) == (round(150 + 3 * NET, 2), 3, 1)
    assert [r["tipo_pagamento"] for r in panel["vencidos"]] == ["boleto", "pix", "folha"]
    assert [b["beneficiario"] for b in panel["top_beneficiarios"]] == ["Loja", "Frete"]  # a folha não é um fornecedor

    first = date(2026, 12, 1)
    forecast = servicos.previsao_saidas(boletos, pix, first, 8, payables.to_pay(first, date(2027, 1, 25)))
    week = forecast["semanas"][0]
    assert (week["boletos"], week["pix"], week["folha"], week["total"]) == (100, 50, round(3 * NET, 2), round(150 + 3 * NET, 2))
    assert forecast["totais"]["estimado"] == forecast["semanas"][5]["folha"] > 0  # a folha de dezembro, em 07/01, ainda sem holerite
    _no_names(panel, forecast)


def test_avisos_dizem_o_prazo_da_folha_e_das_ferias(client, november):  # noqa: F811
    maria = client.get(URL).json()["funcionarios"][1]
    client.patch(f"{URL}/{maria['id']}", json={"admissao": "2024-03-10", "ferias_desde": "2025-03-10"})
    client.post(f"{URL}/ferias", json={"funcionario_id": maria["id"], "periodo_inicio": "2025-03-10", "data_inicio": "2027-02-01", "dias": 30})
    alerts = montar_alertas(payables.reminders(TODAY), TODAY, 7)
    assert [(a["beneficiario"], a["categoria"], a["fim_de_semana"]) for a in alerts] == [
        ("Folha de novembro de 2026 · 3 pessoas", "vencido", False),
        ("Entregar o aviso de férias · 1 pessoa", "proximos", False)]  # cai no sábado, e não pode ficar para segunda
    message = montar_mensagem(alerts, TODAY, "http://x")
    assert message.titulo == "1 prazo a vencer e 1 vencido" and "http://x/#/funcionarios" in message.texto
    assert "R$ 0,00" not in message.telegram + message.texto + message.html + message.resumo
    assert montar_mensagem(alerts[:1], TODAY, "http://x").titulo == "Pagamento de funcionários vencido"
    assert montar_mensagem(alerts[1:], TODAY, "http://x").itens[0][:2] == (
        "Prazo das férias vence em 5 dias", "Entregar o aviso de férias · 1 pessoa · vence em 5 dias (sábado, 02/01)")
    _no_names(alerts, message.telegram, message.html)


def test_resumo_da_semana_e_bot_falam_da_folha(client, november):  # noqa: F811
    monday, total = date(2026, 11, 30), f"{3 * NET:_.2f}".replace(".", ",").replace("_", ".")
    text = resumo_semanal.mensagem(resumo_semanal.coletar("segunda", monday), "http://x").texto
    assert "A pagar nesta semana (funcionários)" in text and f"Folha de novembro de 2026 · 3 pessoas — R$ {total}" in text
    week = bot.responder("/semana", hoje=monday)[0]
    assert "Funcionários · vence 05/12" in week and total in week
    assert total in bot.responder("/previsao", hoje=monday)[0]
    client.post(f"{URL}/holerites/pagar", json={"ids": [p["id"] for p in november], "data": "2026-12-04"})
    friday = resumo_semanal.mensagem(resumo_semanal.coletar("sexta", date(2026, 12, 4)), "http://x")
    assert friday.titulo == f"Semana: pago R$ {total}" and "Funcionários (folha, férias e 13º)" in friday.texto
    assert f"Pago neste mês: <b>R$ {total}</b>" in bot.responder("/resumo", hoje=date(2026, 12, 4))[0]
    _no_names(text, week, friday.texto)


def test_quem_nao_ve_os_salarios_ve_o_total_sem_nomes(accounts, november):  # noqa: F811
    with TestClient(main.app, client=("192.168.0.50", 50000)) as phone:
        phone.post("/api/usuarios/entrar", json={"login": "almir", "senha": "almir-2026"})
        assert phone.get(f"{URL}/holerites").status_code == 403
        panel = phone.get("/api/painel").json()
        assert [r["valor"] for r in panel["vencidos"] + panel["proximos"]] == [round(3 * NET, 2)]
        _no_names(panel, phone.get("/api/previsao").json(), phone.get("/api/notificacoes").json())


def test_um_problema_nos_funcionarios_nao_derruba_o_painel(november, monkeypatch):
    monkeypatch.setattr(payables, "launched", lambda: 1 / 0)
    assert contexto.folha(TODAY, TODAY + timedelta(days=30)) == []
    assert contexto._lembretes_dos_funcionarios() == []
