"""Leitura dos holerites: PDF com todos, folha com duas vias, recibo tradicional, foto e página escaneada deitada."""

import io

import pypdfium2 as pdfium
import pytest
from payslip_samples import (
    COMPANY, COMPANY_CNPJ, HEIGHT, JOAO, MARIA, PEDRO, SALARY_ITEMS, classic_slip, everyone, pdf, slip, two_copies, vacation_slip)
from PIL import Image

from app.boleto import leitores
from app.employees import payslip_reader as reader


def _photo(data: bytes, angle: float = 0, kind: str = "JPEG") -> bytes:
    """A primeira página do PDF como foto (``JPEG``) ou como folha escaneada (``PDF``), girada."""
    document = pdfium.PdfDocument(data)
    image = document[0].render(scale=2.2).to_pil().convert("RGB").rotate(angle, expand=True, fillcolor=(228, 226, 220),
                                                                       resample=Image.Resampling.BICUBIC)
    document.close()
    output = io.BytesIO()
    image.save(output, kind)
    return output.getvalue()


def _text(data: bytes) -> str:
    pages, _ = leitores.ler_pdf(data)
    return " ".join(segment.texto for page in pages for segment in page.segmentos)


def test_pdf_com_todos_vira_um_holerite_por_pessoa():
    data = everyone()
    drafts = reader.read(data)
    assert [d.data["nome"] for d in drafts] == [p["name"] for p in (MARIA, JOAO, PEDRO)]
    maria = drafts[0].data
    assert {k: maria[k] for k in ("tipo", "competencia", "cpf", "codigo", "departamento", "admissao", "empregador", "empregador_cnpj")} == {
        "tipo": "Pagamento", "competencia": "2026-11", "cpf": MARIA["cpf"], "codigo": "12", "departamento": "ADMINISTRATIVO",
        "admissao": "2024-03-10", "empregador": COMPANY, "empregador_cnpj": COMPANY_CNPJ}
    # as duas vias da folha são o mesmo holerite: nada em dobro
    assert (maria["proventos"], maria["descontos"], maria["valor"], maria["salario_base"]) == (2502.5, 225.23, 2277.27, 2310.0)
    assert [(i["descricao"], i["referencia"], i["vencimento"], i["desconto"]) for i in maria["itens"]] == [
        (name, reference, plus, minus) for _, name, reference, plus, minus in SALARY_ITEMS]
    assert maria["inss"] == 225.23 and maria["fgts"] == 200.2

    parts = reader.split(data, drafts)
    assert [PEDRO["name"] in _text(part) for part in parts] == [False, False, True]
    assert MARIA["name"] not in _text(parts[2])  # cada um só com a própria página


def test_recibo_tradicional_e_decimo_terceiro():
    drafts = reader.read(pdf([lambda c: classic_slip(c, MARIA), lambda c: classic_slip(
        c, JOAO, title="RECIBO DE 13º SALÁRIO 2ª PARCELA", month="DEZEMBRO DE 2026")]))
    first, second = (d.data for d in drafts)
    assert (first["nome"], first["tipo"], first["competencia"], first["valor"]) == (MARIA["name"], "Pagamento", "2026-11", 2277.27)
    assert (first["codigo"], first["cargo"], first["admissao"]) == ("12", MARIA["role"], "2024-03-10")
    assert (second["nome"], second["tipo"], second["parcela"], second["competencia"]) == (JOAO["name"], "13º salário", "2ª parcela", "2026-12")


def test_recibo_de_ferias_traz_o_periodo_e_os_dias_vendidos():
    data = reader.read(vacation_slip())[0].data
    assert data["tipo"] == "Férias" and data["valor"] == 2663.15
    assert (data["periodo_inicio"], data["periodo_fim"]) == ("2025-03-10", "2026-03-09")
    assert (data["data_inicio"], data["data_fim"], data["dias_vendidos"]) == ("2027-01-04", "2027-01-23", 10)
    assert data["data_pagamento"] == "2026-12-30"


def test_duas_pessoas_na_mesma_folha_viram_dois_recortes():
    """Um não pode ver o salário do outro: o recorte é uma imagem, sem o texto da outra pessoa escondido no arquivo."""
    data = pdf([lambda c: (slip(c, HEIGHT - 30, MARIA), slip(c, HEIGHT / 2 - 20, JOAO, salary=3000.0,
                                                             items=[("0001", "SALARIO EMPREGADO", "30 Dias", 3000.0, None)]))])
    drafts = reader.read(data)
    assert [(d.data["nome"], d.data["valor"]) for d in drafts] == [(MARIA["name"], 2277.27), (JOAO["name"], 3000.0)]
    parts = reader.split(data, drafts)
    assert all(part.startswith(b"%PDF") and part != data and b"529.982" not in part for part in parts)
    again = reader.read(parts[1])  # o recorte continua legível, e só tem o João
    assert [(d.data["nome"], d.data["cpf"], d.data["valor"]) for d in again] == [(JOAO["name"], JOAO["cpf"], 3000.0)]


@pytest.mark.parametrize("angle, kind", [(1.5, "JPEG"), (90, "PDF")], ids=["foto torta", "escaneado deitado"])
def test_foto_torta_e_folha_escaneada_deitada(angle, kind):
    drafts = reader.read(_photo(pdf([two_copies(JOAO)]), angle, kind))
    assert len(drafts) == 1
    found = drafts[0].data
    assert (found["cpf"], found["tipo"], found["competencia"]) == (JOAO["cpf"], "Pagamento", "2026-11")
    assert (found["valor"], found["proventos"], found["descontos"]) == (2277.27, 2502.5, 225.23)


@pytest.mark.parametrize("data", [b"", b"isto nao e um arquivo", pdf([two_copies(MARIA)], password="segredo"), pdf([lambda c: None])],
                         ids=["vazio", "lixo", "com senha", "em branco"])
def test_arquivo_que_nao_abre_tem_mensagem_clara(data):
    with pytest.raises(reader.PayslipError) as problem:
        reader.read(data)
    assert len(str(problem.value)) > 20 and "Error" not in str(problem.value)
