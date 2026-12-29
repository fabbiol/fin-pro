from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.boleto.codigo import formatar_linha
from app.boleto.texto import (
    Segmento,
    agrupar_linhas,
    emitente_da_nota,
    encontrar_codigos,
    extrair_beneficiario,
    extrair_campos,
    extrair_cpf_cnpj,
    extrair_data,
    extrair_documento,
    extrair_valor,
    medir_curvatura,
    nivelar,
    segmentar_palavras,
)
from gerar_boleto_exemplo import montar_codigo


def test_extratores_basicos():
    assert extrair_data("Vencimento 05/11/2026") == date(2026, 11, 5)
    assert extrair_data("31/02/2026") is None
    assert extrair_valor("R$ 12.345,67") == Decimal("12345.67")
    assert extrair_valor("0,00") is None
    assert extrair_cpf_cnpj("CNPJ 12345678000195") == "12.345.678/0001-95"
    assert extrair_documento("10/10/2026 NF-123/A") == "NF-123/A"
    assert extrair_beneficiario("Agência/Código do Beneficiário") is None
    assert extrair_beneficiario("ACME LTDA - CNPJ: 12.345.678/0001-95") == "ACME LTDA"


def test_limpeza_do_beneficiario_casos_reais():
    assert extrair_beneficiario(
        "CLA AUTO PECAS MIRASSOL LTDA - 45262202000140 - AV. PRESIDENTE TANCREDO NEVES, 4543 - MIRASSOL D OESTE"
    ) == "CLA AUTO PECAS MIRASSOL LTDA"
    assert extrair_beneficiario("HIPER JN-COMERCIO DE MATERIAIS P/CONSTRUCAO LTDA. CNPJ/CPF: 02.359.273/0001-52") \
        == "HIPER JN-COMERCIO DE MATERIAIS P/CONSTRUCAO LTDA"
    assert extrair_beneficiario("AVENIDA PRESIDENTE TANCREDO NEVES AO LADO DO POSTO MIRASSOL II") is None
    assert extrair_beneficiario("RODOVIA BR-070 - LADO PAR 1474 SANTO ANTONIO") is None
    assert extrair_beneficiario("LOJA BOA VISTA LTDA Agência/Código do Beneficiário") == "LOJA BOA VISTA LTDA"
    assert extrair_beneficiario("COMLUC COMERCIO DE LUBRIFICANTES E COMBUSTIVEIS LTDA") \
        == "COMLUC COMERCIO DE LUBRIFICANTES E COMBUSTIVEIS LTDA"


def test_frases_com_a_palavra_beneficiario_nao_viram_nome():
    assert extrair_beneficiario("Qualquer dúvida sobre este boleto, contate o beneficiário") is None
    assert extrair_beneficiario("Após o vencimento cobrar multa de 2%") is None
    assert extrair_beneficiario("(-) Desconto/Abatimento") is None


def test_nome_em_duas_linhas_e_instrucoes_com_beneficiario():
    segmentos = [
        _seg("Beneficiário", 40, 70, 90, 78),
        _seg("COMLUC COMERCIO DE LUBRIFICANTES E", 40, 80, 220, 90),
        _seg("COMBUSTIVEIS LTDA", 40, 91, 130, 101),
        _seg("Instruções (Texto de Responsabilidade do Beneficiário)", 40, 200, 300, 208),
        _seg("(-) Desconto/Abatimento", 430, 200, 520, 208),
        _seg("Após o vencimento cobrar multa de 2%", 40, 210, 260, 220),
    ]
    campos = extrair_campos(segmentos, "\n".join(s.texto for s in segmentos), altura_pagina=842)
    assert campos["beneficiario"].valor == "COMLUC COMERCIO DE LUBRIFICANTES E COMBUSTIVEIS LTDA"


def test_datas_por_extenso_ligaduras_e_guias():
    from app.boleto.texto import corrigir_ligaduras, identificar_guia

    assert extrair_data("Vencimento: 10 de outubro de 2026") == date(2026, 10, 10)
    assert extrair_data("VENC 05/NOV/2026") == date(2026, 11, 5)
    assert corrigir_ligaduras("Beneﬁciário") == "Beneficiário"
    assert "Simples Nacional" in identificar_guia("DOCUMENTO DE ARRECADAÇÃO DO SIMPLES NACIONAL")
    assert identificar_guia("DARF - Documento de Arrecadação de Receitas Federais").startswith("Receita Federal")
    assert identificar_guia("Conta de água - Saneamento") is None


def test_linha_com_ruido_de_ocr():
    texto = "Pague até o vencimento\n0O19O.50095 40144.816069 06809.350314 3 37370000000100\n"
    codigos = encontrar_codigos(texto, date(2008, 1, 1))
    assert len(codigos) == 1 and codigos[0].resultado.valido


def test_segmentacao_de_ocr_sem_espacos():
    assert segmentar_palavras("EMPRESAEXEMPLODESERVICOSLTDA") == "EMPRESA EXEMPLO DE SERVICOS LTDA"
    assert segmentar_palavras("BANDEIRANTESCOMERCIOLTDA") == "BANDEIRANTES COMERCIO LTDA"
    assert segmentar_palavras("Empresa Normal Ltda") == "Empresa Normal Ltda"
    assert segmentar_palavras("MESA") == "MESA"
    # Sobrenome que termina em "do/da" e "E" que é da palavra de trás
    assert segmentar_palavras("PRADOTRANSPORTES") == "PRADO TRANSPORTES"
    assert segmentar_palavras("MATERIAISELETRICOS") == "MATERIAIS ELETRICOS"
    assert segmentar_palavras("COMERCIOESERVICOS") == "COMERCIO E SERVICOS"
    # Palavras inteiras que contêm outra
    for palavra in ("AGROPECUARIA", "ASSISTENCIA", "CREDITORIOS", "HOSPITALARES", "AUTOMOTIVA", "CONSULTORES", "EMPRESARIAL", "ATIVIDADES"):
        assert segmentar_palavras(palavra) == palavra


def _seg(texto, x0, y0, x1, y1):
    return Segmento(texto, x0, y0, x1, y1)


def test_campos_por_posicao_rotulo_acima_e_valor_a_direita():
    segmentos = [
        _seg("Beneficiário", 40, 70, 90, 78),
        _seg("LOJA DO BAIRRO LTDA", 40, 80, 200, 90),
        _seg("Vencimento", 430, 70, 470, 78),
        _seg("15/12/2026", 510, 80, 560, 90),  # alinhado à direita
        _seg("Nº do Documento", 40, 100, 110, 108),
        _seg("000123-4", 40, 110, 90, 120),
        _seg("Valor do Documento", 430, 100, 500, 108),
        _seg("89,90", 530, 110, 560, 120),
    ]
    campos = extrair_campos(segmentos, "\n".join(s.texto for s in segmentos), altura_pagina=842)
    assert campos["beneficiario"].valor == "LOJA DO BAIRRO LTDA"
    assert campos["vencimento"].valor == date(2026, 12, 15)
    assert campos["numero_documento"].valor == "000123-4"
    assert campos["valor"].valor == Decimal("89.90")


# --------------------------------------------------------------------------- código


@pytest.mark.parametrize("cabecalho, banco, livre", [
    ("BB | 001-9 |", "001", "0000002873160000000123417"),
    ("SICOOB | 756-0 |", "756", "1432102123456700100000000"),
    ("inter | 077-9 |", "077", "0001112123456789012345678"),
])
def test_numero_do_banco_ao_lado_da_linha_digitavel_nao_muda_o_codigo(cabecalho, banco, livre):
    """Em 1 de cada 4 vencimentos, "001-9" + o começo da linha digitável passavam por um código de 44 dígitos."""
    for dias in range(120):
        barras, linha = montar_codigo(banco, date(2026, 11, 1) + timedelta(days=dias), Decimal("150.00"), livre)
        achados = encontrar_codigos(f"{cabecalho} {formatar_linha(linha)}", date(2026, 12, 1))
        assert [c.resultado.codigo_barras for c in achados] == [barras]


def test_codigo_de_44_digitos_so_vale_como_numero_a_parte():
    barras, _ = montar_codigo("237", date(2026, 12, 15), Decimal("150.00"), "3381090000123456701234567")
    hoje = date(2026, 12, 1)
    assert [c.resultado.codigo_barras for c in encontrar_codigos(f"Código: {barras}", hoje)] == [barras]
    assert encontrar_codigos(f"7{barras}3", hoje) == []


# --------------------------------------------------------------------------- campos


def _campos(segmentos, **opcoes):
    return extrair_campos(segmentos, "\n".join(s.texto for s in segmentos), altura_pagina=842, **opcoes)


def test_ate_o_vencimento_nao_e_rotulo_de_data():
    """O rótulo "Vencimento" não saiu legível: a data do documento não pode passar por vencimento."""
    campos = _campos([
        _seg("PAGÁVEL EM QUALQUER BANCO ATÉ O VENCIMENTO", 40, 110, 300, 120),
        _seg("AUTO ELETRICA IRMAOS PRADO LTDA", 40, 126, 260, 136),
        _seg("29/12/2026", 40, 142, 90, 152),
    ])
    assert "vencimento" not in campos
    assert "vencimento" not in extrair_campos([], "PAGÁVEL EM QUALQUER BANCO ATÉ O VENCIMENTO\n29/12/2026")
    assert extrair_campos([], "PAGÁVEL ATÉ O VENCIMENTO 10/01/2027\n29/12/2026")["vencimento"].valor == date(2027, 1, 10)


def test_sobras_de_rotulos_nao_viram_nome():
    for texto in ("CNPJ/CPF/Endereço", "Agência / Código", "N° do Doc", "Data", "DUP 7741/B", "Descrição: Serviços prestados no mês",
                  "Fone (65) 3222-1000", "BENEFICIARI0"):
        assert extrair_beneficiario(texto) is None, texto


def test_nome_de_empresa_que_tem_palavra_de_rotulo_de_endereco_ou_de_contato():
    nomes = ("MORADA COMERCIO DE PECAS LTDA", "VALORIZA AGRO LTDA", "ALFA DISTRIBUIDORA DE TITULOS E VALORES MOBILIARIOS S.A.",
             "AGENCIA DE VIAGENS ROTA SUL LTDA", "DELTA PROCESSAMENTO DE DADOS LTDA", "AUTO POSTO AVENIDA LTDA", "SUPERMERCADO DA PRACA LTDA",
             "AUTO POSTO BR-163 LTDA", "LOJA DO CELULAR LTDA", "PEDREIRA 2 IRMAOS LTDA", "DOCES 3 IRMAOS LTDA", "VIA S.A.", "JOAQUIM AMORA EXEMPLO")
    for nome in nomes:
        certo = nome.rstrip(".")
        assert extrair_beneficiario(nome) == certo
        assert extrair_beneficiario(f"{nome} - CNPJ: 11.222.333/0001-81 - AV. BRASIL, 100") == certo
        assert extrair_beneficiario(f"{nome} Agência/Código do Beneficiário") == certo
    for texto in ("Sacador/Avalista: ACME LTDA", "Agência/Código ACME LTDA", "Local de pagamento: BANCO MODELO S.A.", "Av. Brasil, 100 - ACME LTDA",
                  "Valor do documento ACME LTDA", "COBRAR MULTA DE 2% ACME LTDA"):
        assert extrair_beneficiario(texto) is None, texto


def test_dado_de_outra_coisa_nao_vira_campo_do_boleto():
    """Fatura anterior, CNPJ do cabeçalho e células de valor: leituras de fotos ruins que entravam no lugar errado."""
    fatura = [_seg("Fatura anterior: vencimento 13/12/2026 - PAGA", 40, 100, 400, 110),
              _seg("PAGÁVEL EM QUALQUER BANCO ATÉ O VENCIMENTO", 40, 400, 400, 410), _seg("14/01/2027", 500, 400, 580, 410)]
    texto = "\n".join("  ".join(s.texto for s in linha) for linha in agrupar_linhas(fatura))
    assert extrair_campos(fatura, texto)["vencimento"].valor == date(2027, 1, 14)

    assert extrair_documento("CNPJ 12.312.3120000-n - Insc. Est. 13.000.111-2") is None
    assert extrair_documento("4587/1 CNPJ 11.222.333/0001-81") == "4587/1"

    for lido in ("(+) Outros Acréscimos", "(e) Mors / Multe", "i-) Valior Cobrido", "Vencimaerito"):
        assert extrair_beneficiario(lido) is None, lido
    # "Instruções (texto de responsabilidade do beneficiário)" com letras trocadas não é o rótulo do nome
    instrucoes = [_seg("Inemuções de responsabidade do BENEFICIARIO. Quslquer", 40, 600, 400, 610), _seg("ALMOXARIFADO CENTRAL", 40, 614, 300, 624)]
    assert "beneficiario" not in extrair_campos(instrucoes, "")


def test_quem_vendeu_na_nota_fiscal():
    comprador = [_seg("DESTINATÁRIO/REMETENTE", 40, 200, 200, 208), _seg("COMPRADORA EXEMPLO LTDA", 40, 220, 200, 230)]
    canhoto = _seg("RECEBEMOS DE VENDEDORA MODELO LTDA OS PRODUTOS CONSTANTES DA NOTA FISCAL", 40, 20, 500, 28)
    assert emitente_da_nota([*comprador, canhoto]) == "VENDEDORA MODELO LTDA"
    assert emitente_da_nota(comprador) is None


def test_nome_sem_o_que_vem_grudado_nele():
    # O OCR errou a pontuação do CNPJ; a agência é da coluna ao lado
    assert extrair_beneficiario("POSTO DE MOLAS SAO JORGE LTDA - CNP.J: 66.777.8880001-81") == "POSTO DE MOLAS SAO JORGE LTDA"
    assert extrair_beneficiario("AGROPECAS SERRA AZUL LTDA 1234-5/0012345-6") == "AGROPECAS SERRA AZUL LTDA"
    assert extrair_beneficiario("Razão Social: OFICINA DO TRATOR LTDA Fone: (65) 3222-1000") == "OFICINA DO TRATOR LTDA"


def test_cnpj_com_pontuacao_errada_so_vale_com_os_verificadores_certos():
    assert extrair_cpf_cnpj("CNPJ: 11.222.333 0001 81") == "11.222.333/0001-81"
    assert extrair_cpf_cnpj("CNPJ: 11.222.333 0001 82") is None


def test_nome_quebrado_em_duas_linhas_nao_se_mistura_com_o_quadro_de_baixo():
    def nome(distancia, texto):
        return _campos([_seg("Beneficiário", 40, 70, 90, 78), _seg("TRANSPORTADORA VALE DO SOL", 40, 80, 220, 90),
                        _seg(texto, 40, 80 + distancia, 220, 90 + distancia)])["beneficiario"].valor

    assert nome(11, "COMERCIO DE PECAS LTDA") == "TRANSPORTADORA VALE DO SOL COMERCIO DE PECAS LTDA"
    assert nome(16, "PEDREIRA MODELO LTDA") == "TRANSPORTADORA VALE DO SOL"  # quem paga, com o rótulo ilegível


def test_quem_paga_nunca_vira_beneficiario():
    campos = _campos([
        _seg("Beneficiário", 40, 70, 90, 78),
        _seg("Pagador", 40, 100, 80, 108),
        _seg("PEDREIRA MODELO LTDA - CNPJ: 99.888.777/0001-00", 40, 110, 280, 120),
    ])
    assert "beneficiario" not in campos and "documento_beneficiario" not in campos


def test_rotulos_ilegiveis_usa_a_posicao_na_ficha():
    """Foto de longe: as letras miúdas dos rótulos não saem, os valores sim. A ficha de compensação é padronizada."""
    campos = _campos([
        _seg("PAGÁVEL EM QUALQUER BANCO", 40, 130, 220, 140),
        _seg("AUTO ELETRICA IRMAOS PRADO LTDA", 40, 155, 260, 165),
        _seg("26/12/2026", 40, 180, 90, 190),
        _seg("65401/002", 140, 180, 190, 190),
        _seg("DM", 240, 180, 255, 190),
        _seg("PEDREIRA MODELO LTDA", 40, 330, 180, 340),
    ], faixa=(100, 400))
    assert campos["beneficiario"].valor == "AUTO ELETRICA IRMAOS PRADO LTDA"
    assert campos["numero_documento"].valor == "65401/002"
    assert campos["beneficiario"].confianca < 0.8  # a tela pede para conferir


# --------------------------------------------------------------------------- papel torto


def _folha_torta(inclinacao):
    """Dez linhas de um boleto inclinado: o fim de uma linha fica na altura do começo da seguinte."""
    segmentos = []
    for i in range(10):
        for x in (0, 500):
            y = 100 + i * 20 + inclinacao * x
            segmentos.append(Segmento(f"linha {i}", x, y, x + 300, y + 12 + abs(inclinacao) * 300, inclinacao=inclinacao))
    return segmentos


def test_papel_torto_nao_mistura_as_linhas():
    linhas = agrupar_linhas(nivelar(_folha_torta(0.04)))
    assert [[s.texto for s in linha] for linha in linhas] == [[f"linha {i}"] * 2 for i in range(10)]


def test_curvatura_so_aparece_em_papel_curvado():
    torta = _folha_torta(0.04)
    assert medir_curvatura(torta).variacao < 0.001
    for s in torta:  # um lado sobe e o outro desce, como numa folha que ficou arqueada
        s.inclinacao = 0.05 if s.x0 == 0 else -0.05
    assert medir_curvatura(torta).variacao > 0.09
