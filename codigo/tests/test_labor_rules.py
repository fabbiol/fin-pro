"""Regras trabalhistas da aba Funcionários. Os resultados esperados foram calculados à mão, com o calendário na frente."""

from datetime import date

import pytest

from app.employees import labor_rules as rules


def test_pascoa_e_feriados_nacionais():
    assert [rules.holiday(date(*d)) for d in ((2024, 3, 29), (2025, 4, 18), (2026, 4, 3), (2027, 3, 26))] == ["Sexta-feira Santa"] * 4
    assert rules.holiday(date(2026, 11, 20)) == "Consciência Negra"
    assert rules.holiday(date(2023, 11, 20)) == ""  # só virou feriado nacional em 2024
    assert [rules.holiday(date(2026, 12, d)) for d in (25, 26)] == ["Natal", ""]


@pytest.mark.parametrize("day, months, expected", [
    ((2026, 1, 31), 1, (2026, 3, 1)), ((2024, 2, 29), 12, (2025, 3, 1)), ((2024, 2, 29), 48, (2028, 2, 29)),
    ((2026, 12, 31), 2, (2027, 3, 1)), ((2026, 10, 31), 1, (2026, 12, 1)), ((2026, 11, 15), 2, (2027, 1, 15))])
def test_somar_meses_quando_o_dia_nao_existe(day, months, expected):
    assert rules.add_months(date(*day), months) == date(*expected)


def test_a_diaria_e_o_salario_dividido_por_26_com_50_por_cento():
    assert [rules.daily_rate(salary) for salary in (2600, 1300, 2000)] == [150, 75, 115.38]
    assert rules.daily_rate(1690.13) == 97.51  # 97,5075 no papel


def test_oito_horas_valem_uma_diaria():
    assert [rules.service_days(minutes) for minutes in (480, 90, 1200, 1050)] == [1, 0.1875, 2.5, 2.1875]
    assert rules.service_value(1200, 150) == 375
    assert rules.service_value(90, 150) == 28.13  # 28,125: meio centavo sobe (round() daria 28,12)
    assert rules.service_value(1050.0, 115.38) == 252.39  # os minutos que voltam do Excel são números com vírgula
    assert (rules.money(1.005), rules.money(2.675)) == (1.01, 2.68)  # round() daria 1.0 e 2.67


@pytest.mark.parametrize("day, period", [
    ((2026, 10, 20), "2026-10"), ((2026, 10, 21), "2026-11"), ((2026, 10, 31), "2026-11"), ((2026, 11, 20), "2026-11"),
    ((2026, 12, 21), "2027-01"), ((2027, 1, 20), "2027-01"), ((2027, 1, 31), "2027-02")])
def test_o_periodo_fecha_todo_dia_20(day, period):
    assert rules.period_of(date(*day)) == period
    first, last = rules.period_bounds(period)
    assert (first.day, last.day) == (21, 20) and first <= date(*day) <= last


def test_dias_de_ferias_conforme_as_faltas():
    assert [rules.vacation_days(n) for n in (0, 5, 6, 14, 15, 23, 24, 32, 33)] == [30, 30, 24, 24, 18, 18, 12, 12, 0]


def test_periodos_de_ferias_de_quem_entrou_em_29_de_fevereiro():
    periods = rules.acquisition_periods(date(2024, 2, 29), date(2026, 12, 28))
    assert [p[0] for p in periods] == [date(2024, 2, 29), date(2025, 3, 1), date(2026, 3, 1)]
    assert periods[0][1:] == (date(2025, 2, 28), date(2026, 2, 28))  # fim do período e prazo para tirar
    assert rules.worked_twelfths(date(2026, 1, 10), date(2026, 1, 23)) == 0
    assert rules.worked_twelfths(date(2026, 1, 10), date(2026, 1, 24)) == 1  # 15 dias já contam
    assert rules.worked_twelfths(date(2026, 1, 10), date(2027, 1, 9)) == 12


@pytest.mark.parametrize("day, reason", [
    ((2027, 1, 4), ""), ((2027, 1, 6), ""), ((2027, 1, 7), "sábado"), ((2027, 1, 8), "sábado"), ((2027, 1, 9), "sábado"),
    ((2027, 1, 10), "domingo"), ((2026, 11, 5), ""), ((2026, 11, 6), "domingo"), ((2026, 12, 30), "Ano-Novo")])
def test_dia_ruim_para_comecar_as_ferias(day, reason):
    """Desde 16/12/2026 são dois dias de descanso por semana: a quinta também cai nos 2 dias antes do descanso."""
    found = rules.bad_vacation_start(date(*day))
    assert (reason in found) if reason else found == ""


def test_avos_e_prazos_do_decimo_terceiro():
    assert rules.thirteenth_twelfths(date(2026, 3, 18), None, 2026) == 9  # só 14 dias em março
    assert rules.thirteenth_twelfths(date(2026, 3, 17), None, 2026) == 10
    assert rules.thirteenth_twelfths(None, date(2026, 6, 14), 2026) == 5
    assert rules.thirteenth_twelfths(date(2027, 1, 5), None, 2026) == 0
    # 20/12/2026 é domingo e 30/11/2025 também: o prazo vem para o dia útil anterior
    assert rules.thirteenth_deadline(2026, 1) == date(2026, 11, 30)
    assert rules.thirteenth_deadline(2026, 2) == date(2026, 12, 18)
    assert rules.thirteenth_deadline(2025, 1) == date(2025, 11, 28)


# 7,5% até 1.621,00 (121,57) + 9% até 2.902,84 (115,36) + 12% até 4.354,27 (174,17) + 14% até 8.475,55 (576,97), sempre cortando os centavos
@pytest.mark.parametrize("gross, expected", [
    (0, 0), (0.01, 0), (1621, 121.57), (2400, 191.68), (2902.84, 236.93), (4354.27, 411.10), (6000, 641.50), (8475.55, 988.07), (12000, 988.07)])
def test_inss_por_faixas_ate_o_teto(gross, expected):
    assert rules.social_security(gross, 2026) == expected


@pytest.mark.parametrize("gross, expected", [
    (2400, 0), (5000, 0), (5000.01, 0),  # até 5.000 não paga, e logo acima a redução cobre quase tudo
    (6000, 385.10),  # (6.000 - 641,50) x 27,5% - 908,73 - (978,62 - 0,133145 x 6.000) = 385,1075
    (7350, 884.12), (7350.01, 884.13),  # a redução acaba aqui
    (12000, 2119.55)])
def test_imposto_de_renda_do_decimo_terceiro(gross, expected):
    assert rules.income_tax(gross, rules.social_security(gross, 2026), 2026) == expected


def test_a_primeira_parcela_corta_o_meio_centavo_e_o_ano_sem_tabela_usa_a_mais_nova():
    assert [rules.cut(value) for value in (1690.13 / 2, 0.29, 1000)] == [845.06, 0.29, 1000]
    newest = max(rules.TAX_TABLES)
    assert (rules.tax_year(newest + 3), rules.tax_year(1990)) == (newest, min(rules.TAX_TABLES))
