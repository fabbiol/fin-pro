"""Contas da aba Funcionários: a diária da Prestação de Serviço, domingos e feriados, prazos, férias e 13º.

São contas puras (sem banco nem tela), para conferir e avisar. O valor oficial é sempre o do holerite da contabilidade.

De onde vêm as regras:

* **Prestação de Serviço**: é a conta da empresa. 8 horas valem 1 diária, e a diária é o salário do mês dividido por 26,
  com 50% a mais, em qualquer dia. O período fecha todo dia 20;
* **férias**: CLT, arts. 129 a 145, e 1/3 a mais (Constituição, art. 7º, XVII);
* **prazos**: salário até o 5º dia útil (CLT, art. 459, § 1º), férias 2 dias antes (art. 145) e rescisão em 10 dias (art. 477,
  § 6º). No 5º dia útil o sábado conta, e domingo e feriado não, inclusive o da cidade (IN 1/1989 do Ministério do Trabalho);
* **13º**: Leis 4.090/1962 e 4.749/1965; Decreto 10.854/2021, arts. 76 a 80. A 1ª parcela sai inteira; os descontos são
  todos na 2ª, sobre o 13º inteiro: o INSS (Portaria Interministerial MPS/MF 13/2026) e o imposto de renda (IN RFB
  1.500/2014, art. 13, com a tabela da Lei 15.191/2025 e a redução da Lei 15.270/2025). Os centavos são cortados, e não
  arredondados, em cada faixa (Manual do eSocial).

Os feriados são os nacionais e os da cidade (``CITY_HOLIDAYS``), que a pessoa pode mudar na tela (veja ``holidays``). Ponto
facultativo, como o Carnaval, não é feriado para a empresa.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from functools import lru_cache

SERVICE_DAY_MINUTES = 8 * 60  # Prestação de Serviço: quantos minutos valem 1 diária
CLOSING_DAY = 20  # o dia em que o período da Prestação de Serviço fecha
TWO_REST_DAYS_SINCE = date(2026, 12, 16)  # dois dias de descanso por semana (o segundo costuma ser o sábado)
FIXED_HOLIDAYS = {(1, 1): "Ano-Novo", (4, 21): "Tiradentes", (5, 1): "Dia do Trabalho", (9, 7): "Independência",
                  (10, 12): "Nossa Senhora Aparecida", (11, 2): "Finados", (11, 15): "Proclamação da República",
                  (12, 25): "Natal"}
# Feriados de Mirassol d'Oeste (MT): Leis municipais 695/2003, 1.554/2019 e 1.649/2021. O calendário sai todo ano em decreto; o
# de 2027 é o Decreto 5.429/2026. Quando: "MM-DD" todo ano, "AAAA-MM-DD" uma vez só, "pascoa+60" 60 dias depois da Páscoa.
CITY_HOLIDAYS = (("Falecimento do Padre Thiago Cheza", "02-27"), ("Emancipação Política do Município", "05-14"),
                 ("Corpus Christi", "pascoa+60"), ("Aniversário do Município", "10-28"))
FULL_VACATION = 30
THIRTEENTH_FIRST, THIRTEENTH_SECOND = (11, 30), (12, 20)  # prazos das duas parcelas do 13º
MINIMUM_WAGE = {2026: 1621.00, 2027: 1743.00}  # Decreto 13.219/2026: o de 2027 vale a partir de 1º de janeiro
# As tabelas de cada ano, para estimar os descontos do 13º. Um ano que ainda não está aqui usa a mais nova que houver.
TAX_TABLES = {2026: {
    "inss": (("1621.00", "7.5"), ("2902.84", "9"), ("4354.27", "12"), ("8475.55", "14")),  # até quanto vai a faixa e a alíquota dela
    # até quanto vai a base de cálculo, a alíquota e a parcela a deduzir
    "irrf": (("2428.80", "0", "0"), ("2826.65", "7.5", "182.16"), ("3751.05", "15", "394.16"), ("4664.68", "22.5", "675.49"),
             ("Infinity", "27.5", "908.73")),
    "simplified": "607.20",  # sai da base no lugar do INSS, quando é maior
    "reduction": ("5000", "7350", "978.62", "0.133145"),  # sem imposto até, com redução até, e a redução: 978,62 - 0,133145 x o 13º
}}


def money(value) -> float:
    """Arredonda para centavos como numa conta de papel (meio centavo sobe)."""
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def cut(value) -> float:
    """Corta o que passa dos centavos, sem arredondar: é como a contabilidade calcula os descontos e a metade do 13º."""
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_DOWN))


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


def holiday_date(when: str, year: int) -> date | None:
    """O dia de um feriado da cidade nesse ano. ``None`` = nesse ano não há (foi uma vez só, ou é 29/02)."""
    try:
        day = (_easter(year) + timedelta(days=int(when.removeprefix("pascoa"))) if when.startswith("pascoa")
               else date.fromisoformat(when if len(when) == 10 else f"{year}-{when}"))
    except ValueError:
        return None
    return day if day.year == year else None


@lru_cache(maxsize=64)
def national_holidays(year: int) -> dict[date, str]:
    days = {date(year, month, day): name for (month, day), name in FIXED_HOLIDAYS.items()}
    days[_easter(year) - timedelta(days=2)] = "Sexta-feira Santa"
    if year >= 2024:  # Lei 14.759/2023
        days[date(year, 11, 20)] = "Consciência Negra"
    return days


@lru_cache(maxsize=64)
def _city_days(year: int, registered: tuple) -> dict[date, str]:
    return {day: name for name, when in registered if (day := holiday_date(when, year))}


city_holidays: tuple[tuple[str, str], ...] = CITY_HOLIDAYS  # os que valem agora: ``holidays.load`` troca pelos da tela


def holiday(day: date) -> str:
    """O nome do feriado, nacional ou da cidade, ou "" num dia comum."""
    return national_holidays(day.year).get(day) or _city_days(day.year, city_holidays).get(day, "")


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


def days_between(first: date, last: date) -> list[date]:
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


def previous_business_day(day: date) -> date:
    """O próprio dia ou, se cair em fim de semana ou feriado, o dia útil anterior (o banco não paga nesses dias)."""
    while day.weekday() >= 5 or holiday(day):
        day -= timedelta(days=1)
    return day


def salary_deadline(month: str) -> date:
    """Último dia para pagar o salário do mês: o 5º dia útil do mês seguinte. O sábado conta; domingo e feriado, não."""
    day, left = month_bounds(month)[1], 5
    while left:
        day += timedelta(days=1)
        left -= day.weekday() != 6 and not holiday(day)
    return day


def termination_deadline(departure: date) -> date:
    """Último dia para pagar a rescisão: 10 dias depois da saída ou, se não for dia útil, o dia útil anterior."""
    return previous_business_day(departure + timedelta(days=10))


# --------------------------------------------------------------------------- Prestação de Serviço


def daily_rate(salary: float) -> float:
    """A diária de quem ganha esse salário: R$ 2.600,00 ÷ 26 = R$ 100,00; com 50% a mais, R$ 150,00."""
    return money(Decimal(str(salary)) * 3 / (26 * 2))


def rest_day_rate(daily: float) -> float:
    """A diária com 100% a mais, em vez de 50%: R$ 150,00 viram R$ 200,00."""
    return money(Decimal(str(daily)) * 4 / 3)


def service_days(minutes: float) -> float:
    """Quantas diárias dão as horas: 20h = 2,5."""
    return round(minutes / SERVICE_DAY_MINUTES, 4)


def service_value(minutes: float, daily: float) -> float:
    """Quanto valem as horas: 20h com a diária de R$ 150,00 = R$ 375,00."""
    return money(Decimal(str(minutes)) * Decimal(str(daily)) / SERVICE_DAY_MINUTES)


def period_of(day: date) -> str:
    """O período do dia, com o nome do mês em que fecha: de 21/10 a 20/11 é "2026-11"."""
    return f"{day if day.day <= CLOSING_DAY else add_months(day.replace(day=1), 1):%Y-%m}"


def period_bounds(period: str) -> tuple[date, date]:
    """Primeiro e último dia do período "AAAA-MM"."""
    last = date.fromisoformat(f"{period}-{CLOSING_DAY}")
    return add_months(last, -1) + timedelta(days=1), last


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


def minimum_wage(year: int) -> tuple[int, float]:
    """O salário mínimo do ano: ``(ano do valor, valor)``. Sem o do ano aqui, vale o mais novo que houver."""
    known = max((y for y in MINIMUM_WAGE if y <= year), default=min(MINIMUM_WAGE))
    return known, MINIMUM_WAGE[known]


def tax_year(year: int) -> int:
    """De que ano são as tabelas usadas nesse ano."""
    return max((known for known in TAX_TABLES if known <= year), default=min(TAX_TABLES))


def social_security(gross: float, year: int) -> float:
    """O INSS do 13º: cada faixa do valor paga a sua alíquota, até o teto."""
    value, start, total = Decimal(str(gross)), Decimal(0), Decimal(0)
    for limit, rate in TAX_TABLES[tax_year(year)]["inss"]:
        total += Decimal(str(cut(max(min(value, Decimal(limit)) - start, Decimal(0)) * Decimal(rate) / 100)))
        start = Decimal(limit)
    return float(total)


def income_tax(gross: float, contribution: float, year: int) -> float:
    """O imposto de renda do 13º, depois do INSS (``contribution``). Não considera dependentes nem pensão, que diminuem o imposto."""
    tables, value = TAX_TABLES[tax_year(year)], Decimal(str(gross))
    free, reduced, fixed, share = map(Decimal, tables["reduction"])
    if value <= free:
        return 0.0
    base = value - max(Decimal(str(contribution)), Decimal(tables["simplified"]))
    rate, deduction = next((Decimal(rate), Decimal(deduction)) for limit, rate, deduction in tables["irrf"] if base <= Decimal(limit))
    tax = base * rate / 100 - deduction - (fixed - share * value if value <= reduced else 0)
    return cut(max(tax, Decimal(0)))
