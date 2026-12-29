"""Holerites inventados para os testes, em PDF: nomes, CPFs, empresa e valores de mentira.

``slip`` desenha o modelo de duas vias por folha; ``classic_slip`` o recibo tradicional, com o código e o nome em colunas.
"""

from __future__ import annotations

import io

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

WIDTH, HEIGHT = A4
COMPANY, COMPANY_CNPJ = "EMPRESA MODELO INDUSTRIA E COMERCIO LTDA", "12.345.678/0001-95"
MARIA = {"code": "12", "name": "MARIA EXEMPLO DOS SANTOS", "role": "AUXILIAR ADMINISTRATIV", "cpf": "529.982.247-25", "admission": "10/03/2024",
         "department": "ADMINISTRATIVO"}
JOAO = {"code": "7", "name": "JOÃO MODELO DE SOUZA", "role": "OPERADOR DE MAQUINAS", "cpf": "111.444.777-35", "admission": "02/01/2025",
        "department": "PRODUCAO"}
PEDRO = {"code": "31", "name": "PEDRO TESTE PEREIRA", "role": "MOTORISTA", "cpf": "123.456.789-09", "admission": "15/06/2026",
         "department": "TRANSPORTE"}
SALARY_ITEMS = [("0001", "SALARIO EMPREGADO", "30 Dias", 2310.00, None), ("0150", "HORAS EXTRAS 50%", "10,00", 165.00, None),
                ("0151", "DSR S/ HORAS EXTRAS", "", 27.50, None), ("9001", "INSS", "9.00 %", None, 225.23)]
# O 13º de quem ganha R$ 6.000,00, com as tabelas de 2026. Estes recibos não trazem o CPF.
THIRTEENTH_FIRST = {"title": "Recibo de pagamento - Adiantamento 13º salário", "month": "Novembro/2026", "salary": 6000.00, "cpf": False,
                    "items": [("20001", "13o. SALARIO (1a. PARCELA)", "1º", 3000.00, None)]}
THIRTEENTH_FINAL = {"title": "Recibo de pagamento - Parcela final 13º salário", "month": "Dezembro/2026", "salary": 6000.00, "cpf": False,
                    "items": [("20002", "13o. SALARIO", "12 Avos", 6000.00, None), ("20001", "13o. SALARIO (1a. PARCELA)", "1º", None, 3000.00),
                              ("90001", "INSS", "10.69 %", None, 641.50), ("90002", "IRRF", "27.5 %", None, 385.10)]}


def brl(value: float | None) -> str:
    return "" if value is None else f"{value:,.2f}".replace(",", "§").replace(".", ",").replace("§", ".")


def _totals(items) -> tuple[float, float]:
    return round(sum(i[3] or 0 for i in items), 2), round(sum(i[4] or 0 for i in items), 2)


def slip(c, top: float, person: dict, *, title="Recibo de Pagamento Mensal", month="Novembro/2026", items=SALARY_ITEMS, extra=(),
         salary=2310.00, net_line=True, cpf=True, note="") -> None:
    """Uma via do holerite, com o alto em ``top``. ``note``: o aviso de afastamento, que sai na mesma linha dos totais."""
    income, discounts = _totals(items)
    y = top

    def line(step=12):
        nonlocal y
        y -= step

    c.setFont("Helvetica-Bold", 10)
    c.drawCentredString(WIDTH / 2, y, title)
    c.setFont("Helvetica", 8)
    line()
    c.drawString(21, y, COMPANY)
    c.drawString(275, y, month)
    c.drawString(409, y, f"Adm: {person['admission']}")
    line()
    c.drawString(21, y, COMPANY_CNPJ)
    c.drawString(275, y, "Departamento:")
    c.drawString(348, y, person["department"])
    line()
    c.drawString(21, y, "RUA DAS PEDRAS, 100")
    c.drawString(275, y, "CIDADE MODELO-MT")
    line()
    c.drawString(22, y, person["code"])
    c.drawString(49, y, f"{person['name']} ({person['role']})" + (f" - CPF: {person['cpf']}" if cpf else ""))
    for text in extra:
        line()
        c.drawString(21, y, text)
    line(14)
    c.drawString(20, y, "Cod.   Descrição")
    c.drawString(242, y, "Referência")
    c.drawRightString(398, y, "Vencimentos")
    c.drawRightString(495, y, "Descontos")
    for code, name, reference, plus, minus in items:
        line(11)
        c.drawString(23, y, code)
        c.drawString(65, y, name)
        c.drawRightString(307, y, reference)
        c.drawRightString(392, y, brl(plus))
        c.drawRightString(496, y, brl(minus))
    if not net_line:
        return
    line(16)
    c.drawString(21, y, note)
    c.drawRightString(392, y, brl(income))
    c.drawRightString(496, y, brl(discounts))
    line(14)
    c.drawString(345, y, "Líquido......:")
    c.drawRightString(496, y, brl(round(income - discounts, 2)))
    line(14)
    for x, label in ((21, "Salário Base"), (120, "Sal. Cont. INSS"), (220, "Base Calc. FGTS"), (320, "FGTS do Mês"), (420, "Base Calc. IRRF")):
        c.drawString(x, y, label)
    line(11)
    for x, value in ((21, salary), (120, income), (220, income), (320, round(income * 0.08, 2)), (420, round(income - discounts, 2))):
        c.drawString(x, y, brl(value))


def classic_slip(c, person: dict, *, title="RECIBO DE PAGAMENTO DE SALÁRIO", month="NOVEMBRO DE 2026", items=SALARY_ITEMS, salary=2310.00) -> None:
    """O recibo tradicional: rótulos pequenos com o valor embaixo e os totais com nome."""
    income, discounts = _totals(items)
    c.setFont("Helvetica", 9)
    c.drawString(30, 800, f"{COMPANY}  CNPJ: {COMPANY_CNPJ}")
    c.drawRightString(560, 800, title)
    c.drawRightString(560, 786, month)
    c.setFont("Helvetica", 7)
    for x, label in ((30, "Código"), (80, "Nome do Funcionário"), (330, "CBO"), (400, "Função"), (500, "Admissão")):
        c.drawString(x, 765, label)
    c.setFont("Helvetica", 9)
    for x, value in ((30, person["code"]), (80, person["name"]), (330, "4110"), (400, person["role"]), (500, person["admission"])):
        c.drawString(x, 753, value)
    c.setFont("Helvetica", 7)
    for x, label in ((30, "Cód."), (80, "Descrição"), (300, "Referência"), (390, "Vencimentos"), (490, "Descontos")):
        c.drawString(x, 730, label)
    c.setFont("Helvetica", 9)
    y = 716
    for code, name, reference, plus, minus in items:
        c.drawString(30, y, code)
        c.drawString(80, y, name)
        c.drawRightString(345, y, reference)
        c.drawRightString(445, y, brl(plus))
        c.drawRightString(545, y, brl(minus))
        y -= 13
    c.setFont("Helvetica", 7)
    c.drawString(390, 480, "Total de Vencimentos")
    c.drawString(490, 480, "Total de Descontos")
    c.setFont("Helvetica", 9)
    c.drawRightString(445, 468, brl(income))
    c.drawRightString(545, 468, brl(discounts))
    c.drawString(390, 448, "Valor Líquido")
    c.drawRightString(545, 448, brl(round(income - discounts, 2)))
    c.setFont("Helvetica", 7)
    for x, label in ((30, "Salário Base"), (120, "Sal. Contr. INSS"), (215, "Base Cálc. FGTS"), (310, "F.G.T.S. do Mês"), (400, "Base Cálc. IRRF"),
                     (490, "Faixa IRRF")):
        c.drawString(x, 430, label)
    c.setFont("Helvetica", 9)
    for x, value in ((30, salary), (120, income), (215, income), (310, round(income * 0.08, 2)), (400, round(income - discounts, 2)), (490, 0.0)):
        c.drawString(x, 418, brl(value))


def pdf(draw_pages, size=A4, password: str = "") -> bytes:
    """``draw_pages``: uma função por página, que recebe o canvas."""
    output = io.BytesIO()
    c = canvas.Canvas(output, pagesize=size, encrypt=password or None)
    for draw in draw_pages:
        draw(c)
        c.showPage()
    c.save()
    return output.getvalue()


def two_copies(person: dict, **options):
    """Folha com as duas vias do mesmo holerite (a da empresa e a do funcionário)."""
    def draw(c):
        slip(c, HEIGHT - 30, person, **options)
        slip(c, HEIGHT / 2 - 20, person, **options)
    return draw


def everyone(people=(MARIA, JOAO, PEDRO), **options) -> bytes:
    """O PDF que a contabilidade manda: uma folha para cada funcionário."""
    return pdf([two_copies(person, **options) for person in people])


def vacation_slip(person: dict = MARIA) -> bytes:
    return pdf([two_copies(person, title="Recibo de Férias", month="", salary=2310.00, extra=(
        "Período Aquisitivo: 10/03/2025 a 09/03/2026", "Período de Gozo: 04/01/2027 a 23/01/2027", "Abono Pecuniário: 10 dias",
        "Data do Pagamento: 30/12/2026"), items=[("0100", "FERIAS", "20 Dias", 1540.00, None), ("0101", "1/3 DE FERIAS", "", 513.33, None),
                                                 ("0105", "ABONO PECUNIARIO", "10 Dias", 770.00, None), ("9001", "INSS", "7,50 %", None, 160.18)])])
