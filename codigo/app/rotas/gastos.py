"""Centros de custo e análise de gastos (boletos, Pix, dinheiro do caixa e a folha de pagamento)."""

from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from .. import acesso, cost_center, fechamento, servicos
from ..arquivos import RepositorioArquivos
from ..caixa.servico import eh_gasto
from .. import contexto as ctx
from ..employees import overview as payroll, registry
from .comum import XLSX, anexo, autor, erro

router = APIRouter()


class CentroEntrada(BaseModel):
    nome: str = Field(..., min_length=1, max_length=60)
    descricao: str = Field("", max_length=200)
    ativo: bool = True


class CentroEdicao(CentroEntrada):
    nome_anterior: str = Field(..., min_length=1, max_length=60)


@router.get("/api/centros")
def listar_centros(request: Request):
    uso: dict[str, dict] = {}
    origens = [("boletos", ctx.repositorio.listar()), ("pix", ctx.repositorio_pix.listar()), ("dinheiro", ctx.repositorio_caixa.listar())]
    if acesso.pode(request, "gastos"):  # esta lista aparece para todos na hora de lançar; a soma da folha, só para quem vê os Gastos
        origens.append(("folha", payroll.for_spending()))
    for origem, registros in origens:
        for r in registros:
            if r.get("status") == "Cancelado" or (origem == "dinheiro" and not eh_gasto(r)):
                continue
            for nome, parte in cost_center.allocate(r.get("centro_custo"), float(r.get("valor") or 0)):
                if not nome:
                    continue
                item = uso.setdefault(nome.lower(), {"nome": nome, "boletos": 0, "pix": 0, "dinheiro": 0, "folha": 0, "total": 0.0})
                item[origem] += r["quantidade"] if origem == "folha" else 1
                item["total"] += parte
    centros = ctx.planilha.listar_centros()
    conhecidos = {c["nome"].lower() for c in centros}
    centros += [{"nome": u["nome"], "descricao": "", "ativo": True} for chave, u in uso.items() if chave not in conhecidos]
    saida = []
    for centro in centros:
        u = uso.get(centro["nome"].lower(), {})
        saida.append({**centro, **{chave: u.get(chave, 0) for chave in ("boletos", "pix", "dinheiro", "folha")},
                      "total": round(u.get("total", 0.0), 2)})
    saida.sort(key=lambda c: (not c["ativo"], c["nome"].lower()))
    return {"centros": saida}


@router.post("/api/centros", status_code=201)
def criar_centro(entrada: CentroEntrada, request: Request):
    try:
        return ctx.planilha.salvar_centro(entrada.nome, entrada.descricao, entrada.ativo, usuario=autor(request))
    except ValueError as exc:
        raise erro(422, "centro_invalido", str(exc)) from exc


@router.put("/api/centros")
def editar_centro(entrada: CentroEdicao, request: Request):
    try:
        centro = ctx.planilha.salvar_centro(entrada.nome, entrada.descricao, entrada.ativo, nome_anterior=entrada.nome_anterior,
                                            usuario=autor(request))
    except ValueError as exc:
        raise erro(422, "centro_invalido", str(exc)) from exc
    registry.rename_center(entrada.nome_anterior.strip(), centro["nome"], autor(request))  # funcionários e holerites ficam em outro banco
    return centro


CampoDataGastos = Literal["vencimento", "data_pagamento", "data_lancamento"]
ROTULO_TIPO = {"todos": "boletos, Pix, dinheiro e folha", "boleto": "somente boletos", "pix": "somente Pix",
               "dinheiro": "somente dinheiro (caixa)", "folha": "somente a folha de pagamento"}
ROTULO_CAMPO_DATA = {"vencimento": "vencimento", "data_pagamento": "pagamento", "data_lancamento": "lançamento"}


@router.get("/api/gastos")
def analise_gastos(
    de: date | None = None,
    ate: date | None = None,
    campo_data: CampoDataGastos = "vencimento",
    situacao: Literal["todos", "pagos", "pendentes"] = "todos",
    tipo: Literal["todos", "boleto", "pix", "dinheiro", "folha"] = "todos",
):
    from ..caixa.servico import saidas_para_gastos

    return servicos.analise_gastos(ctx.repositorio.listar(), ctx.repositorio_pix.listar(), saidas_para_gastos(), payroll.for_spending(),
                                   de=de, ate=ate, campo_data=campo_data, situacao_filtro=situacao, tipo=tipo)


@router.get("/api/gastos/exportar")
def exportar_gastos(
    de: date | None = None,
    ate: date | None = None,
    campo_data: CampoDataGastos = "vencimento",
    situacao: Literal["todos", "pagos", "pendentes"] = "todos",
    tipo: Literal["todos", "boleto", "pix", "dinheiro", "folha"] = "todos",
):
    analise = analise_gastos(de, ate, campo_data, situacao, tipo)
    periodo = (f"{de:%d/%m/%Y} a {ate:%d/%m/%Y}" if de and ate else f"desde {de:%d/%m/%Y}" if de
               else f"até {ate:%d/%m/%Y}" if ate else "todo o período")
    descricao = (f"{periodo} (data de {ROTULO_CAMPO_DATA[campo_data]}) · "
                 f"{ROTULO_TIPO[tipo]} · "
                 f"{ {'todos': 'pagos e pendentes', 'pagos': 'somente pagos', 'pendentes': 'somente pendentes'}[situacao] }")
    return anexo(servicos.gerar_xlsx_analise(analise, descricao), XLSX, f"gastos-{date.today():%Y-%m-%d}.xlsx")


# --------------------------------------------------------------------------- fechamento do mês (para o contador)

BaseFechamento = Literal["vencimento", "pagamento"]


def _fechamento(mes: str | None, base: str) -> dict:
    try:
        inicio = fechamento.ler_mes(mes)
    except ValueError as exc:
        raise erro(422, "mes_invalido", str(exc)) from exc
    from ..caixa.servico import saidas_para_gastos

    return fechamento.montar(ctx.repositorio.listar(), ctx.repositorio_pix.listar(), inicio, base,
                             caixa=saidas_para_gastos(), folha=payroll.for_spending())


@router.get("/api/relatorios/fechamento")
def fechamento_do_mes(mes: str | None = None, base: BaseFechamento = "vencimento"):
    return _fechamento(mes, base)


@router.get("/api/relatorios/fechamento/arquivo")
def baixar_fechamento(mes: str | None = None, base: BaseFechamento = "vencimento",
                      formato: Literal["xlsx", "pdf", "zip"] = "pdf"):
    dados = _fechamento(mes, base)
    nome = f"fechamento-{dados['mes']}{'-pagamentos' if base == 'pagamento' else ''}"
    if formato == "xlsx":
        return anexo(fechamento.gerar_xlsx(dados), XLSX, f"{nome}.xlsx")
    if formato == "pdf":
        return anexo(fechamento.gerar_pdf(dados), "application/pdf", f"{nome}.pdf")

    def comprovante(item: dict):
        return ctx.arquivos.caminho_original(RepositorioArquivos.id_de_caminho(item["comprovante"]) or "")

    return anexo(fechamento.gerar_zip(dados, comprovante), "application/zip", f"{nome}.zip")
