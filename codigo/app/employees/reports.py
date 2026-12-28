"""Documentos da aba Funcionários: as planilhas para o contador, o demonstrativo das horas extras e o aviso de férias.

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
from ..caixa.servico import DIAS, MESES, moeda
from .base import as_day, duration
from .models import MONEY
from .registry import by_id

COLOR = "0F3D3E"
DATE_FORMAT = "dd/mm/yyyy"


def _day(value) -> str:
    day = as_day(value)
    return f"{day:%d/%m/%Y}" if day else ""


def _percent(value: float) -> str:
    return f"{value:g}%".replace(".", ",")


def _hour(value: float | None) -> str:
    """O valor da hora, com as 4 casas quando elas fazem diferença na conta (R$ 10,4762)."""
    if value is None:
        return ""
    return moeda(value) if round(value, 2) == value else f"R$ {value:.4f}".replace(".", ",")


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
    """A função de quem é o holerite ou a hora."""
    return people.get(record["funcionario_id"], {}).get("cargo") or ""


def payslips_xlsx(found: list[dict], description: str) -> bytes:
    """Os holerites do filtro da tela, um por linha."""
    names, people = ("proventos", "descontos", "valor", "inss", "irrf", "fgts"), by_id()
    columns = [("Mês", 20, ""), ("Funcionário", 38, ""), ("Função", 26, ""), ("Tipo", 16, ""), ("Parcela", 14, ""), ("Vencimentos", 15, MONEY),
               ("Descontos", 15, MONEY), ("Líquido", 15, MONEY), ("INSS", 13, MONEY), ("IRRF", 13, MONEY), ("FGTS do mês", 13, MONEY),
               ("Situação", 12, ""), ("Data prevista", 13, DATE_FORMAT), ("Pago em", 13, DATE_FORMAT), ("Centro de custo", 22, ""),
               ("Comprovante", 13, ""), ("Observações", 36, "")]
    lines = [[p["mes_nome"], p["funcionario"], _role(people, p), p["tipo"], p["parcela"] or "", *(p[name] for name in names), p["status"],
              as_day(p["vencimento"]), as_day(p["data_pagamento"]), p["centro_custo"], "Sim" if p["tem_comprovante"] else "Não",
              p["observacoes"] or ""] for p in found]
    workbook = Workbook()
    workbook.active.title = "Holerites"
    _sheet(workbook.active, "Holerites", f"{description} · gerado em {datetime.now():%d/%m/%Y %H:%M} pelo Fin Pro", columns, lines,
           {column: round(sum(p[name] or 0 for p in found), 2) for column, name in enumerate(names, start=6)})
    return _bytes(workbook)


def overtime_xlsx(month: dict) -> bytes:
    """As horas extras do mês para o contador: o total de cada pessoa por adicional e, na outra aba, cada dia lançado."""
    extras, people = sorted({a["adicional"] for p in month["pessoas"] for a in p["adicionais"]}), by_id()
    subtitle = f"Gerado em {datetime.now():%d/%m/%Y %H:%M} pelo Fin Pro · valores antes dos descontos"
    columns = [("Funcionário", 38, ""), ("CPF", 16, ""), ("Função", 26, ""), ("Dias", 8, "0"), ("Total de horas", 12, ""),
               *((f"Horas a {_percent(extra)}", 13, "") for extra in extras), ("Valor das horas", 16, MONEY),
               ("Descanso semanal (DSR)", 18, MONEY), ("Total", 16, MONEY)]
    lines = []
    for person in month["pessoas"]:
        by_extra = {a["adicional"]: a["horas"] for a in person["adicionais"]}
        lines.append([person["funcionario"], person["cpf"], _role(people, person), person["dias"], person["horas"],
                      *(by_extra.get(extra, "") for extra in extras), person["valor"], person["descanso"], person["total"]])
    workbook = Workbook()
    workbook.active.title = "Resumo"
    first, total = len(extras) + 6, month["total"]
    _sheet(workbook.active, f"Horas extras de {month['mes_nome']}", subtitle, columns, lines,
           {first: total["valor"], first + 1: total["descanso"], first + 2: total["total"]})
    daily = [("Data", 12, DATE_FORMAT), ("Dia", 26, ""), ("Funcionário", 38, ""), ("Horas", 10, ""), ("Minutos", 10, "0"),
             ("Adicional", 11, ""), ("Valor da hora", 14, '"R$" #,##0.00##'), ("Valor", 14, MONEY), ("Observações", 40, "")]
    entries = sorted(month["lancamentos"], key=lambda h: (h["funcionario"], h["data"]))
    _sheet(workbook.create_sheet("Dia a dia"), f"Horas extras de {month['mes_nome']}, dia a dia", subtitle, daily,
           [[h["data"], h["dia"] or DIAS[h["data"].weekday()], h["funcionario"], h["horas"], h["minutos"], _percent(h["adicional"]),
             h["valor_hora"], h["valor"], h["observacoes"] or ""] for h in entries],
           {5: total["minutos"], 8: total["valor"]})
    return _bytes(workbook)


# --------------------------------------------------------------------------- PDF


def _document(title: str, content) -> bytes:
    """Uma folha A4 com o estilo dos outros documentos do Fin Pro. ``content(p, table, space)`` devolve as partes da folha."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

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
    document.build([p(escape(title), "title"), Spacer(1, 4 * mm), *content(p, table, lambda size: Spacer(1, size * mm))],
                   onFirstPage=footer, onLaterPages=footer)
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


def overtime_pdf(month: dict, employee: dict, with_share: bool) -> bytes:
    """Demonstrativo das horas extras de uma pessoa no mês, para ela conferir e assinar. ``month``: o que ``overtime.of_month`` devolve."""
    person = next(p for p in month["pessoas"] if p["funcionario_id"] == employee["id"])
    entries = sorted((h for h in month["lancamentos"] if h["funcionario_id"] == employee["id"]), key=lambda h: (h["data"], h["id"]))

    def content(p, table, space) -> list:
        days = [["Data", "Dia", "Horas", "Adicional", "Valor da hora", "Valor", "Observação"],
                *([f"{h['data']:%d/%m/%Y}", h["dia"] or DIAS[h["data"].weekday()], h["horas"], _percent(h["adicional"]),
                   _hour(h["valor_hora"]), moeda(h["valor"]), h["observacoes"] or ""] for h in entries)]
        lines = [["Resumo", "Horas", "Valor"],
                 *([f"Horas extras a {_percent(a['adicional'])}", a["horas"], moeda(a["valor"])] for a in person["adicionais"])]
        if with_share:
            lines.append(["Descanso semanal (DSR)", "", moeda(person["descanso"])])
        lines.append(["Total antes dos descontos", duration(person["minutos"]), moeda(person["total"] if with_share else person["valor"])])
        return [p(_people(employee)), space(5), table(days, [22, 34, 16, 19, 25, 24, 34], right=(2, 3, 4, 5)), space(6),
                table(lines, [70, 25, 35], right=(1, 2), total=True), space(4),
                p("Valores antes do INSS e do imposto de renda. O valor oficial é o do holerite da contabilidade.", "small"), space(12),
                p("Conferi as horas acima. Data: ____/____/________"), space(12), p(_signature(employee["nome"]))]

    return _document(f"Horas extras de {month['mes_nome']}", content)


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
