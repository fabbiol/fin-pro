"""Documentos da aba Funcionários: as planilhas, o recibo da Prestação de Serviço e o aviso de férias.

Só desenham: os dados chegam prontos de ``overtime``, ``payslips`` e ``vacation``.
"""

from __future__ import annotations

import io
from datetime import date, datetime
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .. import contexto as ctx
from ..caixa.servico import MESES, moeda
from . import labor_rules as rules
from .base import as_day, hours_text, number
from .models import MONEY
from .registry import by_id

COLOR = "0F3D3E"
DATE_FORMAT, DAYS_FORMAT = "dd/mm/yyyy", "0.0###"
WEEKDAYS = ("Segunda-feira", "Terça-feira", "Quarta-feira", "Quinta-feira", "Sexta-feira", "Sábado", "Domingo")


def _day(value) -> str:
    day = as_day(value)
    return f"{day:%d/%m/%Y}" if day else ""


def _weekday(day: date) -> str:
    return " · ".join(filter(None, (WEEKDAYS[day.weekday()], rules.holiday(day))))


def employer_of(employee: dict) -> tuple[str, str]:
    """Nome e CNPJ de quem emprega: o do holerite da pessoa ou, sem ele, o da empresa das Configurações."""
    if employee.get("empregador"):
        return employee["empregador"], employee.get("empregador_cnpj") or ""
    own = ctx.empresas_config.minha_empresa
    return own.get("nome") or "", own.get("cnpj") or ""


# --------------------------------------------------------------------------- Excel


def _sheet(ws, title: str, subtitle: str, columns: list[tuple[str, int, str]], lines: list[list], total: dict[int, float]) -> None:
    """Uma aba com título, cabeçalho, linhas e total. ``columns``: ``[(título, largura, formato), ...]``; ``total``: ``{coluna: soma}``."""
    ws["A1"], ws["A2"] = title, subtitle
    ws["A1"].font, ws["A2"].font = Font(bold=True, size=14, color=COLOR), Font(italic=True, color="666666")
    for column, (name, width, _) in enumerate(columns, start=1):
        cell = ws.cell(row=4, column=column, value=name)
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor=COLOR)
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(column)].width = width
    for row, line in enumerate(lines, start=5):
        for column, value in enumerate(line, start=1):
            cell = ws.cell(row=row, column=column, value=None if value == "" else value)
            if isinstance(value, str):
                cell.data_type = "s"  # texto que começa com "=" não vira fórmula
            elif columns[column - 1][2]:
                cell.number_format = columns[column - 1][2]
    if lines:
        row = len(lines) + 5
        ws.cell(row=row, column=1, value="Total").font = Font(bold=True)
        for column, value in total.items():
            cell = ws.cell(row=row, column=column, value=value)
            cell.font, cell.number_format = Font(bold=True), columns[column - 1][2]
    ws.freeze_panes = "A5"


def _bytes(workbook: Workbook) -> bytes:
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _role(people: dict[int, dict], record: dict) -> str:
    """A função de quem é o holerite ou a Prestação de Serviço."""
    return people.get(record["funcionario_id"], {}).get("cargo") or ""


def payslips_xlsx(found: list[dict], description: str) -> bytes:
    """Os holerites do filtro da tela, um por linha."""
    names, people = ("proventos", "descontos", "valor", "inss", "irrf", "fgts"), by_id()
    columns = [("Mês", 20, ""), ("Funcionário", 38, ""), ("Função", 26, ""), ("Tipo", 16, ""), ("Parcela", 14, ""), ("Vencimentos", 15, MONEY),
               ("Descontos", 15, MONEY), ("Líquido", 15, MONEY), ("INSS", 13, MONEY), ("IRRF", 13, MONEY), ("FGTS do mês", 13, MONEY),
               ("Situação", 12, ""), ("Data prevista", 13, DATE_FORMAT), ("Pago em", 13, DATE_FORMAT), ("Centro de custo", 22, ""),
               ("Comprovante", 13, ""), ("Assinado", 11, ""), ("Observações", 36, "")]
    lines = [[p["mes_nome"], p["funcionario"], _role(people, p), p["tipo"], p["parcela"] or "", *(p[name] for name in names), p["status"],
              as_day(p["vencimento"]), as_day(p["data_pagamento"]), p["centro_custo"],
              *("Sim" if p[name] else "Não" for name in ("tem_comprovante", "tem_assinado")), p["observacoes"] or ""] for p in found]
    workbook = Workbook()
    workbook.active.title = "Holerites"
    _sheet(workbook.active, "Holerites", f"{description} · gerado em {datetime.now():%d/%m/%Y %H:%M} pelo Fin Pro", columns, lines,
           {column: round(sum(p[name] or 0 for p in found), 2) for column, name in enumerate(names, start=6)})
    return _bytes(workbook)


def service_xlsx(period: dict) -> bytes:
    """A Prestação de Serviço do período como na planilha da empresa: o resumo e as horas de cada pessoa em cada dia."""
    def paid(payment: dict) -> str:
        texts = {"pago": f"Pago em {_day(payment['data'])} ({payment['onde']})", "lancado": f"Pix lançado para {_day(payment['data'])}",
                 "falta": "Falta pagar", "aberto": "Período em aberto"}
        gap = payment["diferenca"]
        return texts[payment["situacao"]] + (f" · {moeda(abs(gap))} a {'menos' if gap > 0 else 'mais'}" if gap else "")

    people, total = by_id(), period["total"]
    title = f"prestação de serviço / {period['nome']}".upper()
    subtitle = (f"De {_day(period['inicio'])} a {_day(period['fim'])} · 8 horas = 1 dia trabalhado · "
                f"gerado em {datetime.now():%d/%m/%Y %H:%M} pelo Fin Pro")
    extra = any(part["adicional"] == 100 for person in period["pessoas"] for part in person["partes"])  # sem folga paga, fica igual à da empresa
    columns = [("Nº", 6, "0"), ("Nome", 38, ""), ("Dias trabalhados", 13, DAYS_FORMAT), ("Valor da diária", 15, MONEY), ("Total", 16, MONEY),
               *([("Adicional", 11, '0"%"')] if extra else []), ("Função", 26, ""), ("Pagamento", 40, "")]
    lines = [[position, person["funcionario"], part["diarias"], part["diaria"] or "falta o valor", part["valor"],
              *([part["adicional"]] if extra else []), _role(people, person), paid(person["pagamento"])]
             for position, person in enumerate(period["pessoas"], start=1) for part in person["partes"]]
    workbook = Workbook()
    workbook.active.title = "Resumo"
    _sheet(workbook.active, f"RESUMO {title}", subtitle, columns, lines, {3: total["diarias"], 5: total["total"]})

    def hours(minutes: int) -> float:
        return round(minutes / 60, 4)

    days = sorted({h["data"] for h in period["lancamentos"]})
    cells = {(h["funcionario_id"], h["data"]): hours(h["minutos"]) for h in period["lancamentos"]}
    grid = [("Nome", 38, ""), *((f"{day:%d}/{MESES[day.month - 1][:3]}", 8, "") for day in days), ("Soma total", 11, ""),
            ("Conversão para dias", 13, DAYS_FORMAT)]
    _sheet(workbook.create_sheet("Horas"), f"HORAS {title}", subtitle, grid,
           [[p["funcionario"], *(cells.get((p["funcionario_id"], day)) for day in days), hours(p["minutos"]), p["diarias"]]
            for p in period["pessoas"]], {len(days) + 2: hours(total["minutos"]), len(days) + 3: total["diarias"]})
    workbook["Horas"].freeze_panes = "B5"
    return _bytes(workbook)


# --------------------------------------------------------------------------- PDF


def _document(title: str, *contents) -> bytes:
    """Folhas A4 com o estilo dos outros documentos do Fin Pro. Cada ``content(p, table, space)`` devolve as partes de uma folha."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    color, normal = colors.HexColor(f"#{COLOR}"), getSampleStyleSheet()["Normal"]
    styles = {"title": ParagraphStyle("title", parent=normal, fontName="Helvetica-Bold", fontSize=16, leading=20, textColor=color),
              "text": ParagraphStyle("text", parent=normal, fontSize=10, leading=15),
              "small": ParagraphStyle("small", parent=normal, fontSize=8, leading=11, textColor=colors.HexColor("#555555")),
              "cell": ParagraphStyle("cell", parent=normal, fontSize=8.5, leading=11)}

    def p(value: str, style: str = "text") -> Paragraph:
        return Paragraph(value, styles[style])

    def table(lines: list[list], widths: list[int], right: tuple[int, ...] = (), total: bool = False) -> Table:
        body = [[p(escape(value), "cell") if isinstance(value, str) and len(value) > 20 else value for value in line] for line in lines[1:]]
        drawn = Table([lines[0], *body], colWidths=[w * mm for w in widths], repeatRows=1, hAlign="LEFT")
        style = [("BACKGROUND", (0, 0), (-1, 0), color), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                 ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 8.5), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                 ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#D5DDE0")), *(("ALIGN", (c, 0), (c, -1), "RIGHT") for c in right)]
        if total:
            style += [("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"), ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#E7F0F0"))]
        drawn.setStyle(TableStyle(style))
        return drawn

    def footer(canvas, doc) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#888888"))
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Feito pelo Fin Pro em {datetime.now():%d/%m/%Y} · página {doc.page}")
        canvas.restoreState()

    buffer = io.BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=18 * mm,
                                 title=title, author="Fin Pro")
    parts = []
    for content in contents:
        parts += [p(escape(title), "title"), Spacer(1, 4 * mm), *content(p, table, lambda size: Spacer(1, size * mm)), PageBreak()]
    document.build(parts, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()


def _people(employee: dict) -> str:
    """O cabeçalho com quem emprega e quem trabalha."""
    company, cnpj = employer_of(employee)
    who = [f"CPF {employee['cpf']}" if employee.get("cpf") else "", f"Função: {employee['cargo']}" if employee.get("cargo") else ""]
    lines = [f"<b>Empresa:</b> {escape(company)}{f' · CNPJ {escape(cnpj)}' if cnpj else ''}" if company else "",
             f"<b>Funcionário:</b> {' · '.join(escape(part) for part in (employee['nome'], *who) if part)}"]
    return "<br/>".join(line for line in lines if line)


def _signature(name: str) -> str:
    return f"_______________________________________<br/>{escape(name)}"


def service_pdf(period: dict, employees: list[dict]) -> bytes:
    """O recibo da Prestação de Serviço, uma folha por pessoa, para ela conferir e assinar. ``period``: o de ``overtime.of_period``."""
    dates = f"de {_day(period['inicio'])} a {_day(period['fim'])}"

    def hours(minutes: int) -> str:  # "1,5 (1h30)": quem assina confere sem precisar converter
        whole, left = divmod(minutes, 60)
        return f"{hours_text(minutes)} ({whole}h{left:02d})" if left else hours_text(minutes)

    def receipt(employee: dict):
        person = next(p for p in period["pessoas"] if p["funcionario_id"] == employee["id"])
        entries = sorted((h for h in period["lancamentos"] if h["funcionario_id"] == employee["id"]), key=lambda h: (h["data"], h["id"]))

        def content(p, table, space) -> list:
            days = [["Data", "Dia", "Horas", "Motivo"],
                    *([f"{h['data']:%d/%m/%Y}", _weekday(h["data"]), hours(h["minutos"]),
                       " · ".join(filter(None, [h["observacoes"], "com 100%" if h["adicional"] == 100 else ""]))] for h in entries)]
            count = [["Soma das horas", "Dias trabalhados (horas ÷ 8)", "Valor da diária", "Total"],
                     *([hours(part["minutos"]), number(part["diarias"]),
                        f"{moeda(part['diaria'])}{' (100%)' if part['adicional'] == 100 else ''}" if part["diaria"] else "falta o valor",
                        moeda(part["valor"]) if part["diaria"] else ""] for part in person["partes"])]
            if len(person["partes"]) > 1:
                count.append([hours(person["minutos"]), number(person["diarias"]), "", moeda(person["total"])])
            cpf = f" · CPF {employee['cpf']}" if employee.get("cpf") else ""
            return [p(_people(employee)), p(f"<b>Período:</b> {escape(period['nome'])}, {dates}"), space(5),
                    table(days, [26, 52, 28, 68], right=(2,)), space(6), table(count, [34, 52, 44, 44], right=(0, 1, 2, 3), total=True), space(10),
                    p(f"Recebi <b>{moeda(person['total'])}</b> pela prestação de serviço {dates}, conforme os dias acima."), space(10),
                    p("Data: ____/____/________"), space(12), p(_signature(f"{employee['nome']}{cpf}"))]

        return content

    return _document("Recibo de prestação de serviço", *(receipt(employee) for employee in employees))


def vacation_notice_pdf(employee: dict, vacation: dict, pay_until: date) -> bytes:
    """Aviso de férias, que a pessoa assina com pelo menos 30 dias de antecedência (CLT, art. 135)."""
    start, end, sold = as_day(vacation["data_inicio"]), as_day(vacation["data_fim"]), vacation.get("dias_vendidos") or 0
    today = date.today()

    def content(p, table, space) -> list:
        sale = f" Além delas, <b>{sold} dia{'s' if sold > 1 else ''}</b> de férias serão pagos em dinheiro (abono)." if sold else ""
        back = date.fromordinal(end.toordinal() + 1)
        return [p(_people(employee)), space(8),
                p(f"Avisamos que as suas férias do período de {_day(vacation['periodo_inicio'])} a {_day(vacation['periodo_fim'])} serão de "
                  f"<b>{_day(start)}</b> a <b>{_day(end)}</b>, num total de <b>{vacation['dias']} dias</b>, com volta ao trabalho em "
                  f"<b>{_day(back)}</b>.{sale}"), space(4),
                p(f"O pagamento das férias, com 1/3 a mais, será feito até <b>{_day(pay_until)}</b>."), space(4),
                p("Este aviso segue os artigos 134, 135, 143 e 145 da CLT."), space(10),
                p(f"Data deste aviso: {today.day} de {MESES[today.month - 1]} de {today.year}"), space(16),
                p(_signature(employer_of(employee)[0] or "Empresa")), space(14),
                p("Recebi este aviso em ____/____/________"), space(12), p(_signature(employee["nome"]))]

    return _document("Aviso de férias", content)
