"""Leitura de um arquivo enviado (boletos, ou Pix quando não há boleto), usada pela tela e pela caixa de entrada."""

from __future__ import annotations

import logging
import re

from . import config, ia, servicos
from .boleto.extrator import ErroLeitura, ler_arquivo, mesclar_ia
from .boleto.leitores import DocumentoPDF
from .boleto.texto import normalizar
from . import contexto as ctx
from .employees import payslip_reader
from .pix import ler_pix_de_arquivo

log = logging.getLogger("leitor_boletos")

# o nome do arquivo diz que é holerite, para quando não dá para abrir (PDF com senha)
RE_NOME_DE_HOLERITE = re.compile(r"holerite|contra.?cheque|folha.?(?:de.?)?pag|recibo.*(?:salar|13|decimo|ferias)|rescis")


def pix_existente(pix: dict) -> dict | None:
    """Pix já lançado com o mesmo Copia e Cola (ou mesma chave + identificador TXID)."""
    copia = pix.get("copia_e_cola")
    txid = pix.get("txid")
    for registro in ctx.repositorio_pix.listar():
        if registro.get("status") == "Cancelado":
            continue
        if copia and registro.get("copia_e_cola") == copia:
            return registro
        if txid and registro.get("txid") == txid and registro.get("chave") == pix.get("chave"):
            return registro
    return None


def com_duplicado(pix: dict) -> dict:
    existente = pix_existente(pix)
    return {**pix, "duplicado": servicos.serializar_pix(existente) if existente else None}


def _ler_pix(dados: bytes, nome: str) -> list[dict]:
    try:
        return [com_duplicado(p) for p in ler_pix_de_arquivo(dados, max_paginas=config.MAX_PAGINAS_PDF)]
    except Exception:
        log.exception("Falha ao procurar QR code Pix em %s", nome)
        return []


def _separar_holerites(dados: bytes, nome: str, resultado: dict) -> tuple[bytes, bytes]:
    """``(o que é para pagar, o que é da aba Funcionários)``. Cada parte pode vir vazia.

    O holerite mostra o salário, e o que vai para a pasta geral e para a tela Ler boletos é visto por qualquer usuário. Num PDF
    com holerites e guias juntos, só a página que tem um boleto ou um Pix é para pagar.
    """
    textos = resultado.pop("textos")
    holerites = {i for i, texto in enumerate(textos) if payslip_reader.is_payslip(texto)}
    if not holerites:
        return dados, b""
    boletos = [b for b in resultado["boletos"] if b["pagina"] not in holerites and (b.get("codigo") or {}).get("codigo_barras")]
    achados = boletos or [p for p in (_ler_pix(dados, nome) if resultado["paginas"] > 1 else []) if p["pagina"] not in holerites]
    resultado.update(boletos=boletos, pix=[] if boletos else achados)
    if not achados:
        return b"", dados
    documento = DocumentoPDF(dados)
    paginas = sorted({achado["pagina"] for achado in achados})
    outras = [i for i in range(documento.total) if i not in paginas]
    documento.fechar()
    for achado in achados:
        achado["pagina"] = paginas.index(achado["pagina"])
    resultado["texto"] = "\n".join(textos[i] for i in paginas)
    a_pagar, folha = payslip_reader.split(dados, [payslip_reader.Draft({}, paginas), payslip_reader.Draft({}, outras)])
    return a_pagar, folha


def processar_leitura(dados: bytes, nome: str, ao_progresso=None, guardar_holerite=None) -> dict:
    """Lê o arquivo, guarda o original e (se configurado) completa com IA. Lança ErroLeitura.

    ``guardar_holerite(dados, nome)`` guarda na aba Funcionários o holerite que chegou por e-mail ou Telegram e devolve o id do
    arquivo, que vem em ``resultado["holerite"]``. Sem isso (a tela Ler boletos), a pessoa é avisada de onde enviar.
    """
    try:
        resultado = ler_arquivo(dados, planilha=ctx.repositorio, max_paginas=config.MAX_PAGINAS_PDF, ao_progresso=ao_progresso)
    except ErroLeitura:
        if guardar_holerite and RE_NOME_DE_HOLERITE.search(normalizar(nome)):
            return {"boletos": [], "pix": [], "holerite": guardar_holerite(dados, nome)}
        raise
    dados, folha = _separar_holerites(dados, nome, resultado)
    if folha and guardar_holerite:
        resultado["holerite"] = guardar_holerite(folha, nome)
        if not dados:
            return {"boletos": [], "pix": [], "holerite": resultado["holerite"]}
        resultado["avisos"].append("Os holerites que vieram no mesmo arquivo estão na aba Funcionários, em Holerites.")
    elif not dados:
        raise ErroLeitura("Este arquivo é um holerite, e não um boleto. Envie na aba Funcionários, em Holerites: lá, só quem tem "
                          "acesso vê os salários.")
    elif folha:
        resultado["avisos"].append("Este arquivo também tem holerites, que não ficaram guardados aqui. Envie na aba Funcionários, "
                                   "em Holerites.")
    meta = ctx.arquivos.salvar(dados, nome or "arquivo")
    resultado.setdefault("pix", [])

    # Comprovante de pagamento: não é um boleto a lançar, e sim o pagamento de um lançamento que já existe
    from .servico_comprovante import analisar_resultado

    analise = analisar_resultado(resultado)
    resultado.pop("texto", None)
    if analise:
        resultado.update(comprovante=analise, boletos_do_comprovante=resultado["boletos"], boletos=[], arquivo=meta)
        return resultado

    if not resultado["boletos"] and not resultado["pix"]:
        # Sem boleto: pode ser uma cobrança por Pix (QR code ou "Pix Copia e Cola" no documento)
        resultado["pix"] = _ler_pix(dados, nome)

    if config.IA_AUTOMATICA and ia.disponivel() and not resultado["pix"]:
        alvos = [(i, b) for i, b in enumerate(resultado["boletos"]) if b["confianca"] < 0.8] or (
            [(None, {"campos": {}, "pagina": 0})] if not resultado["boletos"] else []
        )
        for indice, boleto in alvos:
            try:
                dados_ia = ia.extrair(dados, boleto["pagina"])
            except ia.ErroIA as exc:
                resultado["avisos"].append(f"IA: {exc}")
                break
            novo = mesclar_ia(boleto["campos"], dados_ia, planilha=ctx.repositorio, pagina=boleto["pagina"])
            novo["ia_usada"] = True
            if indice is None:
                resultado["boletos"].append(novo)
            else:
                resultado["boletos"][indice] = novo

    resultado["arquivo"] = meta
    return resultado
