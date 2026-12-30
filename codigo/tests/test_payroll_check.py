"""Conferir a folha: o que mudou em cada holerite desde o do mês anterior, quem entrou e quem saiu."""

import pytest
from payslip_samples import JOAO, MARIA, PEDRO, SALARY_ITEMS, everyone
from test_employees import URL, _employee, _line, _read, _save, accounts, client, system  # noqa: F401 - fixtures

from app.employees.payroll_check import compare

VALE = ("9050", "VALE", "", None, 900.00)
FALTAS = ("9010", "FALTAS NAO JUSTIFICADAS", "2 Dias", None, 154.00)


def _payslip(items, salary: float = 2310.0) -> dict:
    """Um holerite com estes itens: ``(descrição, vencimento, desconto)``."""
    lines = [{"descricao": name, "referencia": "", "vencimento": plus, "desconto": minus} for name, plus, minus in items]
    income, discounts = sum(i[1] or 0 for i in items), sum(i[2] or 0 for i in items)
    return {"salario_base": salary, "proventos": income, "descontos": discounts, "valor": round(income - discounts, 2), "itens": lines}


def _kinds(changes: list[dict]) -> list[tuple]:
    return [(c["tipo"], c["item"], c["de"], c["para"]) for c in changes]


def _payroll(client, *files: bytes) -> None:  # noqa: F811
    """Lê e guarda os holerites destes arquivos."""
    answer = _save(client, [_line(found) for data in files for found in _read(client, data)])
    assert answer.status_code == 201, answer.text


def _month(client, month: str = "2026-11", **filters) -> dict | None:  # noqa: F811
    return client.get(f"{URL}/holerites", params={"mes": month, **filters}).json()["mudancas"]


BASE = [("SALARIO EMPREGADO", 2310.0, None), ("INSS", None, 225.23)]


@pytest.mark.parametrize(("items", "salary", "expected"), [
    (BASE, 2310.0, []),
    ([*BASE, ("VALE", None, 900.0)], 2310.0, [("Desconto novo", "VALE", None, 900.0)]),
    ([*BASE, ("TARIFA", None, 4.5)], 2310.0, []),  # poucos reais não aparecem
    # o reajuste explica o salário e o INSS, que sobem na mesma proporção
    ([("SALARIO EMPREGADO", 2541.0, None), ("INSS", None, 247.75)], 2541.0, [("Salário base", "", 2310.0, 2541.0)]),
    ([("SALARIO EMPREGADO", 2310.0, None), ("INSS", None, 425.23)], 2310.0, [("Desconto maior", "INSS", 225.23, 425.23)]),
    ([("SALARIO EMPREGADO", 1155.0, None), ("INSS", None, 112.62)], 2310.0, [("Vencimento menor", "SALARIO EMPREGADO", 2310.0, 1155.0)]),
    ([*BASE, ("HORAS EXTRAS 50%", 165.0, None)], 2310.0, [("Vencimento novo", "HORAS EXTRAS 50%", None, 165.0)]),
])
def test_o_que_mudou_de_um_holerite_para_o_outro(items, salary, expected):
    assert _kinds(compare(_payslip(items, salary), _payslip(BASE))) == expected


def test_o_mesmo_item_escrito_de_outro_jeito_nao_e_novidade():
    loan = [*BASE, ("EMPRESTIMO CONSIGNADO 3/10", None, 200.0), ("PLANO DE SAUDE", None, 120.0)]
    later = [*BASE, ("EMPRESTIMO CONSIGNADO 4/10", None, 200.0), ("PLANO OE SAUDE", None, 120.0)]  # a parcela anda, e a foto troca uma letra
    assert compare(_payslip(later), _payslip(loan)) == []
    overtime, holiday = [*BASE, ("HORAS EXTRAS 50%", 165.0, None)], [*BASE, ("HORAS EXTRAS 100%", 165.0, None)]
    assert _kinds(compare(_payslip(holiday), _payslip(overtime))) == [
        ("Vencimento novo", "HORAS EXTRAS 100%", None, 165.0), ("Sem o vencimento", "HORAS EXTRAS 50%", 165.0, None)]


def test_o_que_pede_atencao_e_o_que_a_pessoa_deixa_de_receber():
    now = _payslip([*BASE, ("FALTAS", None, 5.0), ("PLANO DE SAUDE", None, 90.0), ("HORAS EXTRAS 50%", 165.0, None)], 2200.0)
    marks = {c["tipo"]: c["atencao"] for c in compare(now, _payslip([*BASE, ("PLANO DE SAUDE", None, 120.0)]))}
    assert marks == {"Salário base": True, "Falta ou atraso": True, "Desconto menor": False, "Vencimento novo": False}


def test_sem_todos_os_itens_lidos_compara_os_totais():
    now, before = _payslip([*BASE, ("VALE", None, 900.0)]), _payslip(BASE)
    now["itens"].pop()  # a foto não mostrou a linha do vale
    assert _kinds(compare(now, before)) == [("Total de descontos", "", 225.23, 1125.23)]
    now.update(descontos=None)
    assert _kinds(compare(now, before)) == [("Valor líquido", "", 2084.77, 1184.77)]


def test_a_leitura_mostra_o_desconto_novo_antes_de_guardar(client):  # noqa: F811
    _payroll(client, everyone([MARIA, JOAO], month="Outubro/2026"))
    [maria], [joao] = _read(client, everyone([MARIA], items=[*SALARY_ITEMS, VALE])), _read(client, everyone([JOAO]))
    assert _kinds(maria["mudancas"]) == [("Desconto novo", "VALE", None, 900.0)] and maria["mudancas"][0]["atencao"]
    assert maria["comparado_com"] == "outubro de 2026" and joao["mudancas"] == []


def test_a_folha_do_mes_mostra_quem_mudou_quem_entrou_e_quem_saiu(client):  # noqa: F811
    assert _month(client) is None
    _payroll(client, everyone([MARIA, JOAO, PEDRO], month="Outubro/2026"))
    assert _month(client, "2026-10") is None  # é a primeira folha: não há com o que comparar
    people = {p["nome"]: p for p in client.get(URL).json()["funcionarios"]}
    pedro = people[PEDRO["name"]]
    assert client.patch(f"{URL}/{pedro['id']}", json={"situacao": "Desligado", "desligamento": "2026-11-10"}).status_code == 200
    luiza = {**PEDRO, "name": "LUIZA AMOSTRA NOVA", "cpf": "935.411.347-80", "code": "44", "admission": "03/11/2026"}
    _payroll(client, everyone([MARIA], items=[*SALARY_ITEMS, VALE, FALTAS]), everyone([JOAO]), everyone([luiza]))
    check = _month(client)
    assert [(p["funcionario"], p["de"], p["para"], [c["tipo"] for c in p["mudancas"]]) for p in check["mudaram"]] == [
        (MARIA["name"], 2277.27, 1223.27, ["Desconto novo", "Falta ou atraso"])]
    assert [(p["funcionario"], p["motivo"]) for p in check["entraram"]] == [("LUIZA AMOSTRA NOVA", "entrou em 03/11/2026")]
    assert [(p["funcionario"], p["motivo"]) for p in check["sairam"]] == [(PEDRO["name"], "saiu em 10/11/2026")]
    assert (check["quantidade"], check["quantidade_anterior"], check["anterior_nome"], check["a_pagar"]) == (3, 3, "outubro de 2026", True)
    assert _month(client, status="Pendente") == check and _month(client, q="maria") is None and _month(client, tipo="Férias") is None


def test_compara_com_o_ultimo_holerite_da_pessoa(client):  # noqa: F811
    """Quem ficou um mês sem holerite, ou de férias, é comparado com o último que tem, e a tela diz de quando ele é."""
    maria = _employee(client)
    _payroll(client, everyone([MARIA], month="Setembro/2026"), everyone([JOAO], month="Setembro/2026"), everyone([JOAO], month="Outubro/2026"))
    trip = {"funcionario_id": maria["id"], "periodo_inicio": "2025-03-10", "data_inicio": "2026-11-16", "dias": 15}
    assert client.post(f"{URL}/ferias", json=trip).status_code == 201
    _payroll(client, everyone([MARIA], items=[("0001", "SALARIO EMPREGADO", "15 Dias", 1155.0, None)]))
    check = _month(client)
    assert check["anterior_nome"] == "outubro de 2026" and [p["funcionario"] for p in check["sairam"]] == [JOAO["name"]]
    assert check["mudaram"][0]["desde"] == "setembro de 2026" and check["mudaram"][0]["ferias"] == "2026-11-16"
