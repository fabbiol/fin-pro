"""Regras trabalhistas da aba Funcionários. Os resultados esperados foram calculados à mão, com o calendário na frente."""

from datetime import date

import pytest

from app.employees import labor_rules as rules


def test_pascoa_e_feriados_nacionais():
    assert [rules.holiday(date(*d)) for d in ((2024, 3, 29), (2025, 4, 18), (2026, 4, 3), (2027, 3, 26))] == ["Sexta-feira Santa"] * 4
    assert rules.holiday(date(2026, 11, 20)) == "Consciência Negra"
    assert rules.holiday(date(2023, 11, 20)) == ""  # só virou feriado nacional em 2024
    assert rules.day_note(date(2026, 12, 25)) == "Feriado: Natal"
    assert [rules.day_note(date(2026, 12, d)) for d in (19, 20, 21)] == ["Sábado", "Domingo", ""]
    assert [rules.suggested_extra(date(2026, 12, d)) for d in (19, 20, 21, 25)] == [50, 100, 50, 100]


@pytest.mark.parametrize("day, months, expected", [
    ((2026, 1, 31), 1, (2026, 3, 1)), ((2024, 2, 29), 12, (2025, 3, 1)), ((2024, 2, 29), 48, (2028, 2, 29)),
    ((2026, 12, 31), 2, (2027, 3, 1)), ((2026, 10, 31), 1, (2026, 12, 1)), ((2026, 11, 15), 2, (2027, 1, 15))])
def test_somar_meses_quando_o_dia_nao_existe(day, months, expected):
    assert rules.add_months(date(*day), months) == date(*expected)


def test_o_divisor_do_salario_muda_com_a_reducao_da_jornada():
    """EC 141/2026: 44 h por semana até 15/12/2026, 42 h a partir do dia 16 e 40 h um ano depois."""
    days = [date(2026, 12, 15), date(2026, 12, 16), date(2027, 12, 15), date(2027, 12, 16)]
    assert [rules.monthly_hours(None, day) for day in days] == [220, 210, 210, 200]
    assert rules.monthly_hours(36, days[0]) == rules.monthly_hours(36, days[-1]) == 180  # contrato menor usa o próprio divisor
    assert rules.monthly_hours(44, days[1]) == 210  # contrato antigo de 44 h: vale o máximo novo
    assert rules.hour_value(2200, None, days[0]) == 10.0
    assert rules.hour_value(2200, None, days[1]) == 10.4762


def test_valor_das_horas_extras_arredonda_como_no_papel():
    assert rules.overtime_value(150, 10, 50) == 37.5
    assert rules.overtime_value(60, 10.4762, 100) == 20.95
    assert rules.overtime_value(90, 10, 0) == 15
    assert (rules.money(1.005), rules.money(2.675)) == (1.01, 2.68)  # round() daria 1.0 e 2.67


def test_descanso_semanal_sobre_as_horas_extras():
    assert rules.rest_share([(date(2026, 12, 17), 60)]) == 10  # 1/6
    # novembro de 2026: 5 domingos + Finados (seg.) + Consciência Negra (sex.) = 7 dias de descanso e 23 úteis
    assert rules.rest_share([(date(2026, 11, 5), 230)]) == 70
    assert rules.rest_share([]) == 0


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
