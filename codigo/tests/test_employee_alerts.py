"""O que a aba Funcionários avisa, e quando: vínculo, prazos da lei, férias, 13º de quem saiu, reajuste e salário mínimo."""

from datetime import date

import pytest
import test_employees
from payslip_samples import JOAO, MARIA, PEDRO, SALARY_ITEMS, THIRTEENTH_FIRST, everyone, pdf, two_copies
from test_employees import NET, URL, _employee, _error, _line, _read, _save, client, system  # noqa: F401 - fixtures

NOVEMBER = {"month": "Novembro/2026"}


@pytest.fixture
def today(monkeypatch):
    """Muda o dia de hoje do teste (veja ``test_employees.FrozenDate``)."""
    return lambda *day: monkeypatch.setattr(test_employees, "TODAY", date(*day))


def _titles(client) -> list[str]:  # noqa: F811
    return [a["titulo"] for a in client.get(f"{URL}/resumo").json()["avisos"]]


def _alert(client, start: str) -> str:  # noqa: F811
    """O detalhe do aviso que começa assim, ou "" se ele não aparece."""
    return next((a["detalhe"] for a in client.get(f"{URL}/resumo").json()["avisos"] if a["titulo"].startswith(start)), "")


def _slip(person=MARIA, **options) -> bytes:
    return pdf([two_copies(person, **options)])


def _raise(value: float) -> dict:
    """Os itens e o salário base de um holerite com outro salário."""
    return {"salary": value, "items": [(SALARY_ITEMS[0][0], SALARY_ITEMS[0][1], "30 Dias", value, None)]}


def _termination(client, employee: dict, **fields) -> dict:  # noqa: F811
    """Uma rescisão guardada, com o 13º proporcional nos itens (o leitor não precisa entender o modelo de cada contabilidade)."""
    found = _read(client, _slip())[0]
    items = [{"descricao": "SALDO DE SALARIO", "referencia": "10", "vencimento": 770, "desconto": None},
             {"descricao": "13º SALARIO PROPORCIONAL", "referencia": "9/12", "vencimento": 1732.5, "desconto": None},
             {"descricao": "1/3 DE FERIAS", "referencia": "", "vencimento": 577.5, "desconto": None},
             {"descricao": "INSS 13º SALARIO", "referencia": "7,5", "vencimento": None, "desconto": 131.6},
             {"descricao": "INSS", "referencia": "7,5", "vencimento": None, "desconto": 57.75}]
    line = _line(found, funcionario_id=employee["id"], novo=None, tipo="Rescisão", competencia="2026-09", valor=2890.65, itens=items, **fields)
    answer = _save(client, [line])
    assert answer.status_code == 201, answer.text
    return answer.json()["guardados"][0]


# --------------------------------------------------------------------------- prazos


def test_o_salario_sem_data_vence_no_quinto_dia_util(client, today):  # noqa: F811
    today(2026, 12, 1)
    _save(client, [_line(f) for f in _read(client, everyone())])  # a folha de novembro, sem dizer quando paga
    slip = client.get(f"{URL}/holerites").json()["holerites"][0]
    assert (slip["vencimento"], slip["pagar_ate"], slip["atrasado"]) == (None, "2026-12-05", False)  # o sábado conta
    assert _alert(client, "Pague até 05/12/2026: 3 holerites") == f"Folha de pagamento de novembro de 2026 · R$ {3 * NET:_.2f}".replace(
        ".", ",").replace("_", ".")
    today(2026, 12, 7)
    found = client.get(f"{URL}/holerites").json()
    assert found["atrasados"]["quantidade"] == 3 and _titles(client)[0] == "3 holerites com o pagamento atrasado"
    # a data que a pessoa informou vale mais que o prazo da lei
    client.patch(f"{URL}/holerites/{slip['id']}", json={"pago": False, "data": "2026-12-10"})
    changed = next(p for p in client.get(f"{URL}/holerites").json()["holerites"] if p["id"] == slip["id"])
    assert (changed["pagar_ate"], changed["atrasado"]) == ("2026-12-10", False)


def test_prazo_do_decimo_terceiro_das_ferias_e_da_rescisao(client):  # noqa: F811
    maria = _employee(client, ferias_desde="2026-03-10", desligamento="2027-02-28")
    _save(client, [_line(_read(client, _slip(**THIRTEENTH_FIRST))[0])])
    holiday = client.post(f"{URL}/ferias", json={"funcionario_id": maria["id"], "periodo_inicio": "2025-03-10", "data_inicio": "2027-01-04",
                                                 "dias": 30}).json()["ferias"]
    line = _line(_read(client, _slip())[0], tipo="Férias", competencia="2027-01", valor=3000,
                 ferias={"periodo_inicio": "2025-03-10", "data_inicio": holiday["data_inicio"][:10], "dias": 30})
    assert _save(client, [line]).status_code == 201
    _termination(client, maria)
    due = {p["tipo"]: p["pagar_ate"] for p in client.get(f"{URL}/holerites").json()["holerites"]}
    assert due == {"13º salário": "2026-11-30", "Férias": "2026-12-31", "Rescisão": "2027-03-10"}


# --------------------------------------------------------------------------- vínculo, afastamento e holerites que faltam


def test_so_falta_o_holerite_de_quem_deveria_ter_um(client, today):  # noqa: F811
    _save(client, [_line(_read(client, _slip())[0])])
    names = {"Diarista": {"vinculo": "Diarista"}, "Prestador": {"vinculo": "Prestador"}, "Estagio": {"vinculo": "Estagiário"},
             "Afastado": {"afastado_desde": "2026-10-20"}, "Voltou": {"afastado_desde": "2026-10-20", "afastado_ate": "2026-11-29"},
             "Saiu": {"desligamento": "2026-11-10"}}
    people = {name: _employee(client, nome=f"{name} da Silva", cpf="", **data) for name, data in names.items()}
    lacking = client.get(f"{URL}/holerites", params={"mes": "2026-11"}).json()["sem_holerite"]
    assert [p["nome"].split()[0] for p in lacking] == ["Estagio", "Voltou", "Saiu"]  # quem voltou no dia 30 tem um dia para receber
    _termination(client, people["Saiu"])
    lacking = client.get(f"{URL}/holerites", params={"mes": "2026-11"}).json()["sem_holerite"]
    assert [p["nome"].split()[0] for p in lacking] == ["Estagio", "Voltou"]  # a rescisão acerta os dias do último mês
    assert client.get(f"{URL}/holerites", params={"mes": "2026-12"}).json()["sem_holerite"] == []  # o mês ainda não acabou
    today(2027, 1, 8)
    assert "MARIA" in _alert(client, "Faltam holerites de dezembro de 2026")


def test_o_vinculo_diz_o_que_a_pessoa_tem(client):  # noqa: F811
    expected = {"Registrado": ["cpf", "salario", "ferias_desde"], "Diarista": [], "Estagiário": ["cpf", "ferias_desde"], "Prestador": [],
                "Sócio": ["cpf"]}
    for bond, missing in expected.items():
        person = _employee(client, nome=f"Pessoa {bond}", cpf="", salario=None, vinculo=bond)
        assert (person["vinculo"], person["falta"]) == (bond, missing)
    assert {p["funcionario"] for p in client.get(f"{URL}/ferias").json()["pessoas"]} == {"Pessoa Estagiário", "Pessoa Registrado"}
    assert [p["funcionario"] for p in client.get(f"{URL}/decimo", params={"ano": 2026}).json()["pessoas"]] == ["Pessoa Registrado"]
    old = _employee(client, nome="Sem Vínculo Escolhido", cpf="")  # como quem já estava no cadastro antes de o vínculo existir
    assert old["vinculo"] == "Registrado"
    _error(client.patch(f"{URL}/{old['id']}", json={"vinculo": "Amigo"}), 422, "vinculo_invalido")
    _error(client.patch(f"{URL}/{old['id']}", json={"afastado_ate": "2026-12-01"}), 422, "afastamento_invalido")

    client.patch(f"{URL}/{old['id']}", json={"nome": MARIA["name"], "vinculo": "Diarista"})
    assert any("o vínculo de" in note and "Diarista" in note for note in _read(client, _slip())[0]["avisos"])  # agora chegou um holerite


# --------------------------------------------------------------------------- férias


def test_ferias_que_nao_cabem_mais_no_prazo(client, today):  # noqa: F811
    _employee(client, admissao="2024-01-12", ferias_desde="2025-01-12")
    for day, status, start_by, double in (((2026, 9, 10), "A tirar", "2026-12-13", 0), ((2026, 12, 13), "Vence logo", "2026-12-13", 0),
                                          ((2026, 12, 28), "Parte em dobro", "2026-12-13", 16), ((2027, 1, 11), "Parte em dobro", "2026-12-13", 30),
                                          ((2027, 1, 12), "Vencida", "2026-12-13", 30)):
        today(*day)
        period = client.get(f"{URL}/ferias").json()["pessoas"][0]["periodos"][0]
        assert (period["limite"], period["situacao"], period["comecar_ate"], period["em_dobro"]) == ("2027-01-11", status, start_by, double), day
    today(2026, 12, 1)
    assert _alert(client, "Férias perto do prazo") == f"{MARIA['name']} (começar até 13/12/2026)"
    today(2026, 12, 28)
    assert _alert(client, "Férias que já não cabem no prazo") == f"{MARIA['name']} (16 dias em dobro se começar amanhã)"


def test_aviso_de_ferias_e_lembrado_uma_semana_antes(client, today):  # noqa: F811
    maria = _employee(client, ferias_desde="2025-03-10")
    ask = {"funcionario_id": maria["id"], "periodo_inicio": "2025-03-10", "data_inicio": "2027-02-01", "dias": 30}
    trip = client.post(f"{URL}/ferias", json=ask).json()["ferias"]
    assert client.get(f"{URL}/ferias").json()["agenda"][0]["aviso_ate"] == "2027-01-02"
    today(2026, 12, 25)
    assert not _alert(client, "Entregue o aviso de férias")
    today(2026, 12, 26)
    assert _alert(client, "Entregue o aviso de férias").startswith(f"{MARIA['name']} (até 02/01/2027)")
    today(2027, 1, 4)
    assert _alert(client, "Entregue o aviso de férias").startswith(f"{MARIA['name']} (era até 02/01/2027)")
    _error(client.post(f"{URL}/ferias/{trip['id']}/aviso", json={"data": "2027-01-05"}), 422, "data_futura")
    client.post(f"{URL}/ferias/{trip['id']}/aviso", json={"data": "2027-01-02"})
    assert not _alert(client, "Entregue o aviso de férias")
    client.patch(f"{URL}/ferias/{trip['id']}", json={"dias": 20})  # só mudou a quantidade de dias: o aviso continua entregue
    assert client.get(f"{URL}/ferias").json()["agenda"][0]["aviso_entregue"][:10] == "2027-01-02"
    client.patch(f"{URL}/ferias/{trip['id']}", json={"data_inicio": "2027-02-08"})
    assert client.get(f"{URL}/ferias").json()["agenda"][0]["aviso_entregue"] is None  # o que foi assinado tem a data antiga


def test_o_recesso_do_estagiario_nao_tem_terco_nem_prazo_em_dobro(client):  # noqa: F811
    ana = _employee(client, admissao="2024-01-12", ferias_desde="2025-01-12", vinculo="Estagiário", salario=1200)
    period = client.get(f"{URL}/ferias").json()["pessoas"][0]["periodos"][0]
    assert (period["situacao"], period["limite"], period["comecar_ate"], period["saldo"]) == ("A tirar", None, None, 30)
    answer = client.post(f"{URL}/ferias", json={"funcionario_id": ana["id"], "periodo_inicio": "2025-01-12", "data_inicio": "2026-12-31",
                                                "dias": 30}).json()
    assert (answer["estimativa"]["total"], answer["avisos"]) == (1200, [])
    assert client.get(f"{URL}/ferias").json()["agenda"][0]["aviso_ate"] is None
    assert not _alert(client, "Entregue o aviso de férias")


# --------------------------------------------------------------------------- folha, 13º de quem saiu, reajuste e salário mínimo


def test_a_folha_e_comparada_so_com_a_folha(client):  # noqa: F811
    _save(client, [_line(f) for f in _read(client, everyone(month="Outubro/2026"))])
    _save(client, [_line(f) for f in _read(client, everyone())])
    _save(client, [_line(_read(client, _slip(**THIRTEENTH_FIRST))[0])])  # em novembro também saiu a 1ª parcela do 13º
    assert client.get(f"{URL}/resumo").json()["folha"] == {
        "mes": "2026-11", "total": round(3 * NET, 2), "anterior": round(3 * NET, 2), "outros": [{"tipo": "13º salário", "valor": 3000}]}


def test_o_decimo_terceiro_de_quem_saiu_vem_da_rescisao_e_fica_fora_dos_totais(client):  # noqa: F811
    maria = _employee(client, desligamento="2026-09-10")
    _employee(client, nome=JOAO["name"], cpf=JOAO["cpf"], admissao="2025-01-02", salario=2400)
    before = client.get(f"{URL}/decimo", params={"ano": 2026}).json()
    gone = next(p for p in before["pessoas"] if p["funcionario_id"] == maria["id"])
    assert (gone["na_rescisao"], gone["estimado"], gone["total"]) == (True, True, 1540)  # sem a rescisão, 8/12 pelo salário
    _termination(client, maria)
    after = client.get(f"{URL}/decimo", params={"ano": 2026}).json()
    gone = next(p for p in after["pessoas"] if p["funcionario_id"] == maria["id"])
    assert (gone["estimado"], gone["avos"], gone["total"], gone["inss"]) == (False, 9, 1732.5, 131.6)
    assert [(p["situacao"], p["valor"]) for p in gone["parcelas"]] == [("Na rescisão", None), ("Na rescisão", 1600.9)]
    for year in (before, after):  # nos totais, só quem ainda tem parcela para receber
        assert (year["total"]["total"], year["total"]["pessoas"], year["total"]["na_rescisao"]) == (2400, 1, 1)


def test_reajuste_do_holerite_vai_para_o_cadastro_de_todos_de_uma_vez(client):  # noqa: F811
    _save(client, [_line(f) for f in _read(client, everyone(month="Outubro/2026"))])
    assert client.get(URL).json()["reajustes"] == []
    raised = pdf([two_copies(person, **NOVEMBER, **_raise(2425.5)) for person in (MARIA, JOAO)] + [two_copies(PEDRO, **NOVEMBER, **_raise(2000))])
    _save(client, [_line(f) for f in _read(client, raised)])
    waiting = client.get(URL).json()["reajustes"]
    assert [(r["nome"], r["de"], r["para"], r["mes"]) for r in waiting] == [(p["name"], 2310, 2425.5, "2026-11") for p in (JOAO, MARIA)]
    assert _alert(client, "2 salários mudaram no holerite").startswith(f"{JOAO['name']}, {MARIA['name']}.")  # para menos não é reajuste
    assert client.post(f"{URL}/salarios", json={"ids": [r["id"] for r in waiting]}).json() == {"alterados": 2}
    assert client.get(URL).json()["reajustes"] == []
    assert sorted(e["salario"] for e in client.get(URL).json()["funcionarios"]) == [2310, 2425.5, 2425.5]


def test_quem_ficou_abaixo_do_salario_minimo(client, today):  # noqa: F811
    _employee(client, salario=1700)
    _employee(client, nome="Estágio da Silva", cpf="", salario=900, vinculo="Estagiário")
    today(2026, 11, 20)
    assert not _alert(client, "1 salário abaixo do mínimo")  # o de 2026 é R$ 1.621,00
    today(2026, 12, 1)
    assert _alert(client, "1 salário abaixo do mínimo de 2027").startswith("É R$ 1.743,00")
    today(2027, 3, 1)
    assert MARIA["name"] in _alert(client, "1 salário abaixo do mínimo de 2027")
