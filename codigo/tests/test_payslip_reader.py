"""Leitura dos holerites: PDF com todos, folha com duas vias, recibo tradicional, foto e página escaneada deitada."""

import io

import pypdfium2 as pdfium
import pytest
from payslip_samples import (
    COMPANY, COMPANY_CNPJ, HEIGHT, JOAO, MARIA, PEDRO, SALARY_ITEMS, THIRTEENTH_FINAL, THIRTEENTH_FIRST, classic_slip, everyone, pdf, slip,
    two_copies, vacation_slip)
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


def test_recibo_do_13_sem_cpf_traz_a_pessoa_e_os_descontos():
    """Só o código, o nome e a função. As datas do afastamento, na linha dos totais, não são mais um desconto."""
    note = "Saída-> 02/03/2026 Retorno-> 16/03/2026 Motivo->"
    first, final = (reader.read(everyone(note=note, **model)) for model in (THIRTEENTH_FIRST, THIRTEENTH_FINAL))
    for drafts, month, installment in ((first, "2026-11", "1ª parcela"), (final, "2026-12", "2ª parcela")):
        assert [(d.data["nome"], d.data["codigo"], d.data["cargo"], d.data["cpf"]) for d in drafts] == [
            (p["name"], p["code"], p["role"], "") for p in (MARIA, JOAO, PEDRO)]  # e as duas vias continuam um holerite só
        assert {(d.data["tipo"], d.data["competencia"], d.data["parcela"]) for d in drafts} == {("13º salário", month, installment)}
    values = [[d.data[name] for name in ("proventos", "descontos", "inss", "irrf", "valor")] for d in (first[0], final[0])]
    assert values == [[3000.0, 0, None, None, 3000.0], [6000.0, 4026.6, 641.5, 385.1, 1973.4]]
    assert [i["descricao"] for i in final[0].data["itens"]] == ["13o. SALARIO", "13o. SALARIO (1a. PARCELA)", "INSS", "IRRF"]


def test_recibo_do_13_so_com_o_ano_usa_o_mes_da_parcela():
    """O mês sai da parcela e vai marcado como suposto: se a pessoa trocar a parcela na tela, o mês troca junto."""
    found = [reader.read(everyone([MARIA], **{**model, "month": month}))[0].data
             for model in (THIRTEENTH_FIRST, THIRTEENTH_FINAL) for month in ("2026", "Outubro/2026")]
    assert [(d["competencia"], d["mes_suposto"]) for d in found] == [("2026-11", True), ("2026-10", False), ("2026-12", True), ("2026-10", False)]
    without = reader.read(everyone([MARIA], **{**THIRTEENTH_FIRST, "month": ""}))[0].data
    assert (without["admissao"], without["competencia"], without["mes_suposto"]) == ("2024-03-10", "", False)  # o ano da admissão não serve


def test_recibo_do_13_em_que_o_codigo_nao_foi_lido():
    """Na foto, o número do código pode sumir: a pessoa é a da linha logo acima da tabela, e não a empresa."""
    branch = {**MARIA, "department": "PEDREIRA EXEMPLO (MATRIZ)"}
    found = reader.read(pdf([two_copies({**person, "code": ""}, **THIRTEENTH_FINAL) for person in (MARIA, branch)]))
    assert [(d.data["nome"], d.data["cargo"], d.data["codigo"], d.pages) for d in found] == [(MARIA["name"], MARIA["role"], "", [0, 1])]


@pytest.mark.parametrize("title", ["13º salário", "13o. salário", "i3° salário", "l3º salário", "139 salário", "décimo terceiro"])
def test_o_titulo_do_13_mal_lido_na_foto(title):
    assert reader._kind(reader.normalizar(f"Recibo de pagamento - Parcela final {title}")) == ("13º salário", "2ª parcela")


def test_foto_do_recibo_do_13():
    found = reader.read(_photo(pdf([two_copies(JOAO, **THIRTEENTH_FINAL)]), 1.2))
    assert [(reader.plain(d.data["nome"]), d.data["tipo"], d.data["parcela"], d.data["inss"], d.data["irrf"], d.data["valor"]) for d in found] == [
        ("joao modelo de souza", "13º salário", "2ª parcela", 641.5, 385.1, 1973.4)]


def test_nome_do_cadastro_e_achado_em_um_modelo_desconhecido():
    def receipt(*names):
        def draw(c):
            for n, text in enumerate(("RECIBO DE PAGAMENTO", "Novembro/2026", "Declaro que recebi o salário deste mês.", *names,
                                      "Valor Líquido 2.277,27")):
                c.drawString(60, 760 - 24 * n, text)
        return pdf([draw])
    known = ["Maria Exemplo dos Santos", "Maria", "João Modelo de Souza"]
    found = [reader.read(receipt(*names), known=known)[0].data["nome"] for names in (
        ("MARIA EXEMPLO DOS SANTOS",), ("MARIA EXEMPLO DOS SANTOS", "JOAO MODELO DE SOUZA"), ("OUTRA PESSOA QUALQUER",))]
    assert found == ["Maria Exemplo dos Santos", "", ""]  # com dois nomes não dá para saber de quem é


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
