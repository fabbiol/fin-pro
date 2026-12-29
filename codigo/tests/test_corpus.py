"""Regressão sobre o corpus variado: PDFs de layouts diferentes, guias, carnê, scan e fotos de papel."""

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

import corpus as C
from app.boleto import extrator
from app.boleto.codigo import BANCARIO, formatar_linha
from app.boleto.extrator import _localizar_boletos, _ocr_pagina, _texto_pdf_util, ler_arquivo
from app.boleto.leitores import PaginaLida, abrir_imagem, motor_ocr
from app.boleto.ocr import MotorOCR
from app.boleto.texto import Segmento, normalizar


@pytest.fixture(scope="module")
def pasta(tmp_path_factory):
    return tmp_path_factory.mktemp("corpus")


def _ler(caminho: Path) -> list[dict]:
    resultado = ler_arquivo(caminho.read_bytes())
    return [{k: v["valor"] for k, v in b["campos"].items()} | {"_boleto": b} for b in resultado["boletos"]]


def _confere_codigo(campos: dict, esperado: dict):
    assert campos["linha_digitavel"] == formatar_linha(esperado["linha"])
    assert campos["vencimento"] == esperado["vencimento"].isoformat()
    assert Decimal(str(campos["valor"])) == esperado["valor"]


def test_bancario_com_rotulos_na_mesma_linha(pasta):
    esperado = C.bancario_rotulos_inline(pasta / "inline.pdf")
    (campos,) = _ler(pasta / "inline.pdf")
    _confere_codigo(campos, esperado)
    assert campos["beneficiario"] == esperado["beneficiario"]
    assert campos["documento_beneficiario"] == esperado["cnpj"]
    assert campos["numero_documento"] == esperado["documento"]


def test_conta_de_consumo_sem_rotulo_beneficiario(pasta):
    esperado = C.conta_de_energia(pasta / "energia.pdf")
    (campos,) = _ler(pasta / "energia.pdf")
    _confere_codigo(campos, esperado)
    assert esperado["beneficiario_contem"] in campos["beneficiario"]
    assert campos["documento_beneficiario"] == "07.047.251/0001-70"
    assert "004.512.887" in campos["numero_documento"]


def test_guia_das_beneficiario_e_orgao_arrecadador(pasta):
    esperado = C.guia_das(pasta / "das.pdf")
    (campos,) = _ler(pasta / "das.pdf")
    _confere_codigo(campos, esperado)
    assert "Simples Nacional" in campos["beneficiario"]
    assert "documento_beneficiario" not in campos  # o CNPJ impresso é do contribuinte
    assert campos["numero_documento"] == esperado["documento"]


def test_carne_com_tres_boletos_na_pagina(pasta):
    esperados = C.carne_tres_boletos(pasta / "carne.pdf")
    lidos = _ler(pasta / "carne.pdf")
    assert len(lidos) == 3
    for campos, esperado in zip(lidos, esperados):
        _confere_codigo(campos, esperado)
        assert campos["numero_documento"] == esperado["documento"]
        assert campos["beneficiario"] == esperado["beneficiario"]


def test_pdf_escaneado_sem_texto(pasta):
    esperado = C.bancario_rotulos_inline(pasta / "base_scan.pdf")
    C.pdf_escaneado(pasta / "base_scan.pdf", pasta / "escaneado.pdf")
    (campos,) = _ler(pasta / "escaneado.pdf")
    _confere_codigo(campos, esperado)
    assert "sorriso feliz" in normalizar(campos["beneficiario"])
    assert campos["numero_documento"] == esperado["documento"]


def test_pdf_escaneado_deitado(pasta, boleto_pdf):
    """Caso real: folha escaneada girada 90° dentro da página do PDF."""
    origem, linha = boleto_pdf
    C.pdf_escaneado(origem, pasta / "deitado.pdf", rotacao=90)
    (campos,) = _ler(pasta / "deitado.pdf")
    assert campos["linha_digitavel"] == formatar_linha(linha)
    assert "exemplo de servicos" in normalizar(campos["beneficiario"])
    assert campos["numero_documento"] == "NF-2026/0457"


def test_foto_de_papel_com_perspectiva(pasta, boleto_pdf):
    origem, linha = boleto_pdf
    C.foto_de_papel(origem, pasta / "foto.jpg")
    (campos,) = _ler(pasta / "foto.jpg")
    assert campos["linha_digitavel"] == formatar_linha(linha)
    assert "exemplo de servicos" in normalizar(campos["beneficiario"])
    assert campos["numero_documento"] == "NF-2026/0457"


def test_foto_de_conta_de_consumo(pasta):
    esperado = C.conta_de_energia(pasta / "energia2.pdf")
    C.foto_de_papel(pasta / "energia2.pdf", pasta / "foto_energia.jpg", angulo=-8)
    (campos,) = _ler(pasta / "foto_energia.jpg")
    _confere_codigo(campos, esperado)


def test_foto_de_papel_curvado_com_sombra(pasta, boleto_pdf):
    """A sombra não pode ser tomada pela mesa (cortava a folha), nem a curva misturar uma linha com a de baixo."""
    origem, linha = boleto_pdf
    C.foto_de_papel_curvado(origem, pasta / "curvado.jpg")
    (campos,) = _ler(pasta / "curvado.jpg")
    assert campos["linha_digitavel"] == formatar_linha(linha)
    assert "exemplo de servicos" in normalizar(campos["beneficiario"])
    assert campos["numero_documento"] == "NF-2026/0457"


def test_mesmo_boleto_em_duas_vias_e_um_so(pasta):
    esperado = C.bancario_rotulos_inline(pasta / "uma_via.pdf")
    C.duas_vias(pasta / "uma_via.pdf", pasta / "duas_vias.pdf")
    (campos,) = _ler(pasta / "duas_vias.pdf")
    _confere_codigo(campos, esperado)


def test_nota_fiscal_nao_e_boleto(pasta):
    """O nome com rótulo é de quem comprou: o beneficiário não pode ser a própria empresa."""
    C.nota_fiscal(pasta / "danfe.pdf")
    (campos,) = _ler(pasta / "danfe.pdf")
    assert campos["beneficiario"] == "VENDEDORA MODELO DE PECAS LTDA" and "documento_beneficiario" not in campos
    assert any("nota fiscal" in a["mensagem"] for a in campos["_boleto"]["alertas"])


def test_pdf_que_perdeu_os_acentos_e_lido_pela_imagem():
    texto = "Beneficiário MECÂNICA SÃO JOSÉ LTDA Vencimento 10/01/2027 Valor do documento 100,00"
    assert _texto_pdf_util(SimpleNamespace(texto=texto))
    assert not _texto_pdf_util(SimpleNamespace(texto=texto.replace("Â", "\x01")))
    assert _texto_pdf_util(SimpleNamespace(texto=texto + " docu\x02mento"))  # só o hífen da quebra de linha


def test_cada_boleto_do_carne_fica_com_a_sua_parte_da_pagina():
    """O código de barras de um fica colado no cabeçalho do seguinte."""
    def item(*ys):
        return {"resultado": SimpleNamespace(tipo=BANCARIO), "fonte": "texto", "ys": list(ys)}

    primeiro, segundo, terceiro = _localizar_boletos({"c": item(520, 740), "a": item(20, 240), "b": item(270, 490)}, largura=595)
    assert [i["faixa"] for i in (primeiro, segundo, terceiro)] == [(20, 240), (270, 490), (520, 740)]
    assert primeiro["limites"][0] < 20 and 240 < primeiro["limites"][1] <= 270
    assert 240 <= segundo["limites"][0] < 270 and 490 < segundo["limites"][1] <= 520
    assert 490 <= terceiro["limites"][0] < 520 and 740 < terceiro["limites"][1]


def test_so_desvira_as_linhas_quando_a_leitura_sai_ruim():
    """A biblioteca gira 180° algumas linhas de uma página em pé: o nome do beneficiário e a linha digitável sumiam."""
    certo, lixo = ("AUTO POSTO AVENIDA LTDA " * 8, 0.97), ("oeue op sp oe sode n u soy " * 8, 0.55)

    def motor(em_pe):
        def ler(rgb, use_det, use_cls, use_rec):
            chamadas.append(use_cls)
            texto, confianca = lixo if em_pe == use_cls else certo
            return SimpleNamespace(boxes=[[[0, 0], [90, 0], [90, 9], [0, 9]]], txts=(texto,), scores=(confianca,))
        return ler

    ocr = MotorOCR()
    ocr._tipo = "latino"
    for em_pe, esperadas in ((True, [False]), (False, [False, True])):
        chamadas = []
        ocr._motor = motor(em_pe)
        ((texto, *_),) = ocr._reconhecer_bruto(np.zeros((9, 90, 3), np.uint8), desvirar=True)
        assert texto == certo[0].strip() and chamadas == esperadas


@pytest.mark.parametrize("giro", [90, 180, 270])
def test_foto_virada_e_girada_inteira(monkeypatch, giro):
    """Sem código de barras para orientar. Virando só as linhas, as posições ficavam invertidas: o pagador era lido como beneficiário."""
    marca = (255, 0, 0)
    folha = Image.new("RGB", (600, 800))
    folha.putpixel((599, 0), marca)

    def reconhecer(imagem, pagina=0, desvirar=True):
        assert not desvirar
        largura, altura = imagem.size
        if largura > altura:  # deitada: o OCR lê, mas devolve cada linha na vertical, e nada fica no lugar
            return [Segmento("PAGAVEL EM QUALQUER BANCO", x, 10, x + 20, 590, confianca=0.93) for x in range(10, 700, 60)]
        confianca = 0.95 if imagem.getpixel((599, 0)) == marca else 0.6
        return [Segmento("PAGAVEL EM QUALQUER BANCO", 10, y, 590, y + 20, confianca=confianca) for y in range(10, 700, 60)]

    monkeypatch.setattr(extrator, "motor_ocr", SimpleNamespace(reconhecer=reconhecer))
    pagina = PaginaLida(0, 0, 0, imagem=folha.rotate(giro, expand=True))
    _ocr_pagina(pagina, tentar_rotacoes=True)
    assert pagina.imagem.size == (600, 800) and pagina.imagem.getpixel((599, 0)) == marca


@pytest.mark.parametrize("na_foto,na_plana,vale", [(True, False, "foto"), (True, True, "plana"), (False, False, "plana")])
def test_aplainar_a_folha_nao_perde_o_codigo(monkeypatch, na_foto, na_plana, vale):
    """Onde há pouco texto para medir a curva do papel, a linha digitável pode sair pior do que estava."""
    linha = "00190.00009 02873.160002 00004.555173 1 16910000025990"
    foto, plana = Image.new("RGB", (600, 800)), Image.new("RGB", (600, 900))

    def reconhecer(imagem, *_, **__):
        codigo = linha if (na_foto if imagem is foto else na_plana) else "00190.0009 023.10002"
        return [Segmento("PAGAVEL EM QUALQUER BANCO " * 12, 10, 10, 590, 30, confianca=0.99),
                Segmento(codigo, 10, 700, 590, 720, confianca=0.99)]

    monkeypatch.setattr(extrator, "motor_ocr", SimpleNamespace(reconhecer=reconhecer, reler=lambda *_: ""))
    monkeypatch.setattr(extrator, "medir_curvatura", lambda _: SimpleNamespace(variacao=0.2, desvio=None))
    monkeypatch.setattr(extrator, "achatar", lambda *_: plana)
    pagina = PaginaLida(0, 600, 800, imagem=foto)
    _ocr_pagina(pagina, tentar_rotacoes=False)
    assert pagina.imagem is {"foto": foto, "plana": plana}[vale]


def test_reler_um_trecho_nao_desliga_a_deteccao_do_ocr(pasta, boleto_pdf):
    """A biblioteca guarda as opções da última chamada: sem cuidado, a página seguinte sairia vazia."""
    C.foto_de_papel(boleto_pdf[0], pasta / "releitura.jpg", semente=11)
    imagem = abrir_imagem((pasta / "releitura.jpg").read_bytes())
    trechos = motor_ocr.reconhecer(imagem)
    maior = max(trechos, key=lambda s: s.x1 - s.x0)
    assert motor_ocr.reler(imagem, maior, 1.3)
    assert len(motor_ocr.reconhecer(imagem.rotate(1))) > 10
