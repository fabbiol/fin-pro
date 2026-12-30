"""Feriados da cidade: o calendário que já vem pronto, a lista mudada na tela e os prazos que dependem deles."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from app import main
from app.employees import holidays
from app.employees import labor_rules as rules
from app.employees.base import EmployeeError

URL = "/api/funcionarios/feriados"


@pytest.fixture(autouse=True)
def stored(tmp_path, monkeypatch):
    """O arquivo dos feriados só do teste. Depois, voltam a valer os que já vêm no sistema."""
    monkeypatch.setattr(holidays, "PATH", tmp_path / "feriados.json")
    monkeypatch.setattr(rules, "city_holidays", rules.CITY_HOLIDAYS)


@pytest.mark.parametrize("day, name", [
    ("2027-02-27", "Falecimento do Padre Thiago Cheza"), ("2027-05-14", "Emancipação Política do Município"),
    ("2027-10-28", "Aniversário do Município"),
    ("2026-06-04", "Corpus Christi"), ("2027-05-27", "Corpus Christi"),  # muda com a Páscoa
    ("2027-11-20", "Consciência Negra"), ("2027-02-09", ""), ("2027-03-10", ""),  # Carnaval e ponto facultativo não são feriado
])
def test_o_calendario_da_cidade_ja_vem_pronto(day, name):
    assert rules.holiday(date.fromisoformat(day)) == name


@pytest.mark.parametrize("month, last", [
    ("2026-12", "2027-01-07"),  # 01/01 é feriado e 03/01 é domingo
    ("2027-01", "2027-02-05"),
    ("2027-04", "2027-05-07"),  # 01/05 é feriado num sábado
    ("2027-05", "2027-06-05"),  # o sábado conta
])
def test_o_salario_vence_no_quinto_dia_util(month, last):
    assert rules.salary_deadline(month) == date.fromisoformat(last)


def test_o_feriado_da_cidade_muda_o_quinto_dia_util_e_a_vespera(monkeypatch):
    monkeypatch.setattr(rules, "city_holidays", (("Padroeira", "02-03"), ("Aniversário", "05-28")))
    assert rules.salary_deadline("2027-01") == date(2027, 2, 6)  # sem o feriado seria 05/02
    assert rules.previous_business_day(date(2027, 5, 28)) == date(2027, 5, 27)
    assert rules.termination_deadline(date(2027, 5, 18)) == date(2027, 5, 27)  # o 10º dia cai no feriado: paga antes


def test_a_lista_mudada_na_tela_vale_na_hora_e_quando_o_sistema_abre():
    with TestClient(main.app, client=("127.0.0.1", 50000)) as client:
        year = client.get(URL, params={"ano": 2027}).json()
        assert [h["nome"] for h in year["feriados"] if h["da_cidade"]] == [
            "Falecimento do Padre Thiago Cheza", "Emancipação Política do Município", "Corpus Christi", "Aniversário do Município"]
        assert {m["nome"]: m["data"] for m in year["moveis"]} == {"Carnaval": "2027-02-09", "Corpus Christi": "2027-05-27"}

        chosen = [{"nome": "Dia da cidade", "quando": "10-28"}, {"nome": "Luto oficial", "quando": "2027-03-03"},
                  {"nome": "Natal da cidade", "quando": "12-25"}]
        assert client.put(URL, json={"feriados": chosen}).status_code == 200
        assert rules.holiday(date(2027, 10, 28)) == "Dia da cidade" and rules.holiday(date(2027, 5, 14)) == ""
        assert rules.holiday(date(2027, 3, 3)) == "Luto oficial" and rules.holiday(date(2028, 3, 3)) == ""  # uma vez só
        listed = client.get(URL, params={"ano": 2027}).json()["feriados"]
        assert [h["nome"] for h in listed if h["data"] == "2027-12-25"] == ["Natal"]  # o nacional não aparece duas vezes

    rules.city_holidays = rules.CITY_HOLIDAYS
    holidays.load()  # abriu de novo
    assert rules.holiday(date(2027, 10, 28)) == "Dia da cidade"
    holidays.PATH.write_text("estragado", encoding="utf-8")
    holidays.load()
    assert rules.city_holidays == rules.CITY_HOLIDAYS  # arquivo ilegível: valem os que já vêm no sistema


@pytest.mark.parametrize("items, code", [
    ([{"nome": "", "quando": "10-28"}], "nome_obrigatorio"),
    ([{"nome": "Aniversário", "quando": "02-30"}], "data_invalida"),
    ([{"nome": "Aniversário", "quando": "2027-02-29"}], "data_invalida"),
    ([{"nome": "Aniversário", "quando": "28/10"}], "data_invalida"),
    ([{"nome": "Um", "quando": "10-28"}, {"nome": "Outro", "quando": "10-28"}], "nome_obrigatorio"),
    ([{"nome": "Aniversário", "quando": "10-28"}, {"nome": "Outro nome", "quando": "10-28"}], "repetido"),
])
def test_feriado_errado_nao_e_guardado(items, code):
    with pytest.raises(EmployeeError) as error:
        holidays.save(items)
    assert error.value.codigo == code
    assert not holidays.PATH.exists() and rules.city_holidays == rules.CITY_HOLIDAYS
