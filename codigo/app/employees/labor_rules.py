"""Regras trabalhistas da aba Funcionários: valor da hora, horas extras, domingos e feriados, férias e 13º.

São contas puras (sem banco nem tela), para conferir e avisar. O valor oficial é sempre o do holerite da contabilidade.

De onde vêm as regras:

* **horas por semana e valor da hora**: Constituição, art. 7º, XIII; CLT, art. 64; EC 141/2026; Decreto 13.173/2026, art. 5º;
  Portaria MTE 2.041/2026, art. 10. O salário do mês é dividido por 220 até 15/12/2026 (44 h por semana), por 210 a partir de
  16/12/2026 (42 h) e por 200 a partir de 16/12/2027 (40 h). Contrato com menos horas usa o próprio divisor (36 h = 180);
* **horas extras**: mínimo de 50% (Constituição, art. 7º, XVI) e no máximo 2 h por dia (CLT, art. 59). Domingo e feriado
  trabalhados sem folga para compensar valem em dobro (Lei 605/1949, art. 9º; Súmula 146 do TST);
* **descanso semanal sobre as horas extras**: 1/6 do valor das horas (Portaria 2.041/2026, art. 11, § 7º). Antes de
  16/12/2026, o valor das horas dividido pelos dias úteis do mês, vezes os domingos e feriados (Lei 605/1949, art. 7º);
* **férias**: CLT, arts. 129 a 145, e 1/3 a mais (Constituição, art. 7º, XVII);
* **13º**: Leis 4.090/1962 e 4.749/1965; Decreto 10.854/2021, arts. 76 a 80.

Feriados municipais e estaduais, Carnaval e Corpus Christi não entram na conta: quem lança digita o adicional do dia.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache

# A partir de cada data, o máximo de horas por semana. O salário do mês paga 5 vezes esse número (44 h -> 220 h).
WEEKLY_LIMITS = ((date(2027, 12, 16), 40), (date(2026, 12, 16), 42), (date.min, 44))
TWO_REST_DAYS_SINCE = date(2026, 12, 16)  # dois dias de descanso por semana (o segundo costuma ser o sábado)
WEEKDAY_EXTRA, REST_DAY_EXTRA = 50, 100
MAX_EXTRA_MINUTES_PER_DAY = 120
FIXED_HOLIDAYS = {(1, 1): "Ano-Novo", (4, 21): "Tiradentes", (5, 1): "Dia do Trabalho", (9, 7): "Independência",
                  (10, 12): "Nossa Senhora Aparecida", (11, 2): "Finados", (11, 15): "Proclamação da República",
                  (12, 25): "Natal"}
FULL_VACATION = 30
THIRTEENTH_FIRST, THIRTEENTH_SECOND = (11, 30), (12, 20)  # prazos das duas parcelas do 13º


def money(value) -> float:
    """Arredonda para centavos como numa conta de papel (meio centavo sobe)."""
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


# --------------------------------------------------------------------------- calendário


def _easter(year: int) -> date:
    """Domingo de Páscoa (cálculo de Meeus/Jones/Butcher)."""
    a, (b, c) = year % 19, divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    week = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * week) // 451
    month, day = divmod(h + week - 7 * m + 114, 31)
    return date(year, month, day + 1)


@lru_cache(maxsize=64)
def _holidays(year: int) -> dict[date, str]:
    days = {date(year, month, day): name for (month, day), name in FIXED_HOLIDAYS.items()}
    days[_easter(year) - timedelta(days=2)] = "Sexta-feira Santa"
    if year >= 2024:  # Lei 14.759/2023
        days[date(year, 11, 20)] = "Consciência Negra"
    return days


def holiday(day: date) -> str:
    """O nome do feriado nacional, ou "" num dia comum."""
    return _holidays(day.year).get(day, "")


def is_rest_day(day: date) -> bool:
    return day.weekday() == 6 or bool(holiday(day))


def day_note(day: date) -> str:
    """O que aquele dia tem de especial para quem lança as horas ("" = dia comum)."""
    name = holiday(day)
    if name:
        return f"Feriado: {name}"
    return "Domingo" if day.weekday() == 6 else "Sábado" if day.weekday() == 5 else ""


def suggested_extra(day: date) -> int:
    """O adicional mais comum para o dia: só uma sugestão, quem decide é o financeiro."""
    return REST_DAY_EXTRA if is_rest_day(day) else WEEKDAY_EXTRA


def month_bounds(month: str) -> tuple[date, date]:
    """Primeiro e último dia do mês "AAAA-MM"."""
    first = date.fromisoformat(f"{month}-01")
    return first, add_months(first, 1) - timedelta(days=1)


def add_months(day: date, months: int) -> date:
    """O mesmo dia, meses depois. Sem esse dia no mês, vale o primeiro dia do mês seguinte (Lei 810/1949, art. 3º)."""
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    try:
        return date(year, month + 1, day.day)
    except ValueError:
        return date(year + (month + 1) // 12, (month + 1) % 12 + 1, 1)


def previous_business_day(day: date) -> date:
    """O próprio dia ou, se cair em fim de semana ou feriado, o dia útil anterior (o banco não paga nesses dias)."""
    while day.weekday() >= 5 or holiday(day):
        day -= timedelta(days=1)
    return day


# --------------------------------------------------------------------------- horas extras


def weekly_limit(day: date) -> int:
    return next(hours for since, hours in WEEKLY_LIMITS if day >= since)


def monthly_hours(weekly_hours: float | None, day: date) -> float:
    """Por quantas horas dividir o salário do mês para achar o valor da hora (vale o divisor menor, melhor para a pessoa)."""
    limit = weekly_limit(day)
    return min(weekly_hours or limit, limit) * 5


def hour_value(salary: float, weekly_hours: float | None, day: date) -> float:
    """Valor da hora normal, com 4 casas para o total do mês não perder centavos."""
    return round(salary / monthly_hours(weekly_hours, day), 4)


def overtime_value(minutes: float, hour: float, extra: float) -> float:
    """Quanto valem as horas com o adicional: 2h30 de R$ 10,00 com 50% = R$ 37,50."""
    return money(Decimal(str(minutes)) / 60 * Decimal(str(hour)) * (1 + Decimal(str(extra)) / 100))


def rest_share(entries: list[tuple[date, float]]) -> float:
    """Descanso semanal sobre as horas extras de um mês. ``entries``: ``[(dia, valor), ...]``."""
    total = Decimal(0)
    for day, value in entries:
        amount = Decimal(str(value))
        if day >= TWO_REST_DAYS_SINCE:
            total += amount / 6
        else:
            first, last = month_bounds(f"{day:%Y-%m}")
            days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
            resting = sum(1 for d in days if is_rest_day(d))
            total += amount / (len(days) - resting) * resting
    return money(total)


# --------------------------------------------------------------------------- férias


def vacation_days(absences: int) -> int:
    """Dias de férias a que a pessoa tem direito, conforme as faltas sem justificativa no período (CLT, art. 130)."""
    for limit, days in ((5, 30), (14, 24), (23, 18), (32, 12)):
        if absences <= limit:
            return days
    return 0


def period_start(admission: date, index: int) -> date:
    """O começo do período aquisitivo de número ``index`` (0 = o primeiro, na admissão)."""
    return add_months(admission, 12 * index)


def acquisition_periods(admission: date, until: date) -> list[tuple[date, date, date]]:
    """Os períodos começados até ``until``: ``[(início, fim, último dia para tirar as férias), ...]``."""
    periods = []
    index = 0
    while period_start(admission, index) <= until:
        periods.append((period_start(admission, index), period_start(admission, index + 1) - timedelta(days=1),
                        period_start(admission, index + 2) - timedelta(days=1)))
        index += 1
    return periods


def worked_twelfths(start: date, until: date) -> int:
    """Quantos 1/12 já foram ganhos no período: cada mês completo e o que sobrar com 15 dias ou mais (CLT, art. 146)."""
    months = 0
    while months < 12 and add_months(start, months + 1) - timedelta(days=1) <= until:
        months += 1
    left = (until - add_months(start, months)).days + 1
    return min(12, months + (1 if left > 14 else 0))


def bad_vacation_start(day: date) -> str:
    """Por que as férias não podem (ou não devem) começar nesse dia. "" = dia bom."""
    two_rest_days = day >= TWO_REST_DAYS_SINCE

    def rest_name(d: date) -> str:
        return holiday(d) or ("domingo" if d.weekday() == 6 else "sábado" if d.weekday() == 5 and two_rest_days else "")

    today = rest_name(day) or ("sábado" if day.weekday() == 5 else "")
    if today:
        return f"as férias não devem começar em dia de descanso ({today})"
    for days in (1, 2):
        name = rest_name(day + timedelta(days=days))
        if name:
            return f"as férias não podem começar nos 2 dias antes de feriado ou descanso ({name})"
    return ""


# --------------------------------------------------------------------------- 13º salário


def thirteenth_twelfths(admission: date | None, departure: date | None, year: int) -> int:
    """Quantos 1/12 do 13º no ano: conta o mês com 15 dias de trabalho ou mais (Lei 4.090/1962, art. 1º, § 2º)."""
    twelfths = 0
    for month in range(1, 13):
        first, last = month_bounds(f"{year}-{month:02d}")
        start, end = max(first, admission or first), min(last, departure or last)
        if (end - start).days + 1 >= 15:
            twelfths += 1
    return twelfths


def thirteenth_deadline(year: int, installment: int) -> date:
    """Último dia para pagar a parcela, já antecipado quando cai em fim de semana ou feriado."""
    month, day = THIRTEENTH_FIRST if installment == 1 else THIRTEENTH_SECOND
    return previous_business_day(date(year, month, day))
