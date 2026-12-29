"""O holerite assinado: separado do comprovante, reconhecido por pessoa num scan só e com a lista de quem ainda não assinou."""

import io
from datetime import date

import pypdfium2 as pdfium
import pytest
from openpyxl import load_workbook
from payslip_samples import JOAO, MARIA, everyone, pdf, two_copies
from PIL import Image, ImageDraw
from test_employees import NET, URL, _error, _finished, _line, _read, _save, client, system  # noqa: F401 - fixtures

from app import config, contexto, main


def _scan(data: bytes) -> bytes:
    """Cada página impressa, assinada à mão e escaneada um pouco torta: um PDF só de imagens."""
    sheets = []
    for number, page in enumerate(pdfium.PdfDocument(data)):
        sheet = page.render(scale=170 / 72).to_pil().convert("RGB")
        width, height = sheet.size
        points = [(width * (0.5 + step / 60), height * (0.44 + (step % 5) / 160)) for step in range(16)]
        ImageDraw.Draw(sheet).line(points, fill=(25, 35, 120), width=4)
        sheets.append(sheet.rotate(0.8 if number % 2 else -0.8, resample=Image.BICUBIC, fillcolor=(248, 248, 246)))
    output = io.BytesIO()
    sheets[0].save(output, "PDF", save_all=True, append_images=sheets[1:], resolution=170)
    return output.getvalue()


def _payslips(client, **filters) -> dict:  # noqa: F811
    return client.get(f"{URL}/holerites", params=filters).json()


def _by_name(client) -> dict[str, dict]:  # noqa: F811
    return {p["funcionario"].split()[0]: p for p in _payslips(client)["holerites"]}


@pytest.fixture
def paid(client) -> dict[str, dict]:  # noqa: F811
    """A folha de novembro das três pessoas, guardada e paga."""
    lines = [_line(found, pago=True, data="2026-12-05") for found in _read(client, everyone())]
    assert _save(client, lines).status_code == 201
    return _by_name(client)


def _signed(found: dict, **changes) -> dict:
    """A linha que a tela manda quando o arquivo é só o assinado de um holerite guardado: sem o valor nem o pagamento."""
    return {"rascunho": found["rascunho"], "funcionario_id": found["funcionario_id"], "competencia": found["competencia"], "tipo": found["tipo"],
            "parcela": found["parcela"], "assinado": True, **changes}


def test_o_scan_com_todos_os_assinados_se_separa_por_pessoa(client, paid):  # noqa: F811
    """Só o arquivo entra em cada holerite: o valor, o pagamento, o cadastro e o arquivo original não mudam."""
    people = client.get(URL).json()["funcionarios"]
    found = _read(client, _scan(everyone()))
    assert {p["funcionario_id"]: p["repetido"]["id"] for p in found} == {p["funcionario_id"]: p["id"] for p in paid.values()}
    assert not any(p["repetido"]["tem_assinado"] or p["avisos_pessoa"] for p in found)
    saved = _save(client, [_signed(p) for p in found])
    assert saved.status_code == 201, saved.text
    assert (saved.json()["assinados"], saved.json()["substituidos"], saved.json()["novos_funcionarios"]) == (3, 0, 0)
    now = _by_name(client)
    changed = {name for old, new in zip(paid.values(), now.values(), strict=True) for name in new if new[name] != old[name]}
    assert changed <= {"assinado", "assinado_nome", "tem_assinado", "data_alteracao"} and all(p["tem_assinado"] for p in now.values())
    assert client.get(URL).json()["funcionarios"] == people
    for payslip in now.values():
        opened = client.get(f"{URL}/holerites/{payslip['id']}/assinado")
        assert opened.status_code == 200 and len(pdfium.PdfDocument(opened.content)) == 1
        assert opened.content != client.get(f"{URL}/holerites/{payslip['id']}/arquivo").content


def test_o_assinado_de_um_holerite_que_nao_estava_guardado_entra_como_novo(client):  # noqa: F811
    found = _read(client, pdf([two_copies(MARIA)]))[0]
    saved = _save(client, [_line(found, assinado=True, pago=True, data="2026-12-05")]).json()
    payslip = saved["guardados"][0]
    assert (payslip["valor"], payslip["status"], payslip["tem_arquivo"], payslip["tem_assinado"], saved["assinados"]) == (NET, "Pago", True, True, 0)
    # o assinado sem valor só serve para quem já está guardado
    other = _read(client, pdf([two_copies(JOAO)]))[0]["rascunho"]
    line = _signed(found, rascunho=other, funcionario_id=payslip["funcionario_id"], competencia="2026-10")
    assert _error(_save(client, [line]), 422, "conferir_linhas")["linhas"][0]["codigo"] == "valor_invalido"


def test_quem_ja_tem_assinado_so_troca_se_a_pessoa_escolher(client, paid):  # noqa: F811
    data = pdf([two_copies(MARIA)])
    _save(client, [_signed(_read(client, data)[0])])
    before, found = _by_name(client)["MARIA"], _read(client, data)[0]
    assert found["repetido"]["tem_assinado"]
    problem = _error(_save(client, [_signed(found)]), 422, "conferir_linhas")["linhas"][0]
    assert (problem["codigo"], problem["repetido"]["id"]) == ("repetido", before["id"])
    assert _save(client, [_signed(found, substitui=before["id"])]).json()["assinados"] == 1
    after = _by_name(client)["MARIA"]
    assert after["assinado"] != before["assinado"] and after["arquivo"] == before["arquivo"]


def test_o_holerite_e_o_assinado_dele_no_mesmo_envio(client):  # noqa: F811
    """Dois iguais na lista: o segundo espera a pessoa escolher, e nada é guardado pela metade."""
    data = pdf([two_copies(MARIA)])
    first, second = _read(client, data)[0], _read(client, data)[0]
    problem = _error(_save(client, [_line(first), _line(second, assinado=True)]), 422, "conferir_linhas")["linhas"]
    assert [(p["indice"], p["codigo"]) for p in problem] == [(1, "repetido_na_lista")] and _payslips(client)["total"]["quantidade"] == 0
    stored = _save(client, [_line(first)]).json()["guardados"][0]
    second, third = {**second, "funcionario_id": stored["funcionario_id"]}, _read(client, data)[0]
    problem = _error(_save(client, [_signed(second), _signed(third)]), 422, "conferir_linhas")["linhas"]
    assert [(p["indice"], p["codigo"]) for p in problem] == [(1, "repetido_na_lista")]
    # um fica como outro holerite e o outro é o assinado do que já estava guardado
    assert _save(client, [_line(second, confirmado=True), _signed(third, substitui=stored["id"])]).status_code == 201
    assert sorted(p["tem_assinado"] for p in _payslips(client)["holerites"]) == [False, True]


def test_a_lista_de_quem_falta_assinar(client, paid):  # noqa: F811
    waiting = _payslips(client, mes="2026-11")["sem_assinatura"]
    assert [(p["nome"], p["tipos"], p["comprovante"]) for p in waiting] == [(p["funcionario"], ["Pagamento"], False) for p in paid.values()]
    maria = _by_name(client)["MARIA"]["id"]
    signed = _scan(pdf([two_copies(MARIA)]))
    client.post(f"{URL}/holerites/{maria}/assinado", files={"arquivo": ("maria.pdf", signed, "application/pdf")})
    found = _payslips(client, mes="2026-11", status="Falta assinar")
    assert [p["funcionario"] for p in found["holerites"]] == [p["nome"] for p in waiting if p["id"] != paid["MARIA"]["funcionario_id"]]
    assert _payslips(client, q="maria")["sem_assinatura"] == [], "numa busca, a lista enganaria"
    # o que ainda não foi pago não falta assinar
    joao = _by_name(client)["JOÃO"]["id"]
    client.patch(f"{URL}/holerites/{joao}", json={"pago": False})
    assert len(_payslips(client, mes="2026-11", status="Falta assinar")["holerites"]) == 1


def test_quem_paga_sempre_pelo_banco_nao_e_cobrado_da_assinatura(client, paid):  # noqa: F811
    """A lei aceita um ou outro: com o comprovante do depósito de todos, a tela só mostra a lista se alguém filtrar."""
    for payslip in paid.values():
        client.post(f"{URL}/holerites/{payslip['id']}/comprovante", files={"arquivo": ("pix.pdf", pdf([two_copies(MARIA)]), "application/pdf")})
    assert _payslips(client, mes="2026-11")["sem_assinatura"] == []
    assert len(_payslips(client, mes="2026-11", status="Falta assinar")["holerites"]) == 3
    # se alguém já assinou, a empresa usa a assinatura: a lista volta, e diz quem tem o comprovante
    signed = {"arquivo": ("m.pdf", pdf([two_copies(MARIA)]), "application/pdf")}
    client.post(f"{URL}/holerites/{paid['MARIA']['id']}/assinado", files=signed)
    assert [p["comprovante"] for p in _payslips(client, mes="2026-11")["sem_assinatura"]] == [True, True]


def test_anexar_abrir_e_tirar_o_assinado_de_um_holerite(client, paid):  # noqa: F811
    url = f"{URL}/holerites/{paid['MARIA']['id']}"
    _error(client.get(f"{url}/assinado"), 404, "arquivo_nao_encontrado")
    _error(client.post(f"{url}/assinado", files={"arquivo": ("nota.txt", b"texto", "text/plain")}), 422, "comprovante_invalido")
    signed = client.post(f"{url}/assinado", files={"arquivo": ("maria assinado.pdf", pdf([two_copies(MARIA)]), "application/pdf")}).json()
    assert (signed["assinado_nome"], signed["tem_assinado"], signed["tem_comprovante"]) == ("maria assinado.pdf", True, False)
    assert client.get(f"{url}/assinado").status_code == 200
    removed = client.delete(f"{url}/assinado").json()
    assert (removed["tem_assinado"], removed["tem_arquivo"], removed["valor"]) == (False, True, NET)
    assert client.delete(f"{url}/arquivo").status_code == 422, "o holerite só sai excluindo o holerite"


def test_a_limpeza_nao_apaga_o_assinado(client, paid, monkeypatch):  # noqa: F811
    found = _read(client, pdf([two_copies(MARIA)]))[0]
    _save(client, [_signed(found)])
    client.post(f"{URL}/holerites/descartar", json={"rascunhos": [found["rascunho"]]})
    monkeypatch.setattr(config, "DIAS_MANTER_ARQUIVOS_NAO_LANCADOS", -1)  # hoje mesmo, tudo o que ninguém usa é apagado
    loose = contexto.holerites.salvar(pdf([two_copies(JOAO)]), "solto.pdf")["id"]
    main._limpar_temporarios()
    assert contexto.holerites.visualizacao(loose) is None
    assert client.get(f"{URL}/holerites/{paid['MARIA']['id']}/assinado").status_code == 200


def test_o_excel_diz_quem_assinou(client, paid):  # noqa: F811
    signed = {"arquivo": ("m.pdf", pdf([two_copies(MARIA)]), "application/pdf")}
    client.post(f"{URL}/holerites/{paid['MARIA']['id']}/assinado", files=signed)
    sheet = load_workbook(io.BytesIO(client.get(f"{URL}/holerites/exportar").content)).worksheets[0]
    rows = [[cell.value for cell in row] for row in sheet.iter_rows()]
    header = next(row for row in rows if "Assinado" in row)
    column, name = header.index("Assinado"), header.index("Funcionário")
    assert {row[name]: row[column] for row in rows if row[column] in ("Sim", "Não")} == {
        p["funcionario"]: "Sim" if first == "MARIA" else "Não" for first, p in paid.items()}


def test_o_assinado_de_dezembro_nao_entra_no_de_novembro(client, paid):  # noqa: F811
    """O mês lido é outro: não há holerite igual guardado, e a tela avisa em vez de anexar no errado."""
    found = _finished(client, pdf([two_copies(MARIA, month="Dezembro/2026")]))["resultado"]["holerites"][0]
    assert found["repetido"] is None and found["competencia"] == "2026-12"
    line = _signed(found, substitui=paid["MARIA"]["id"])
    assert _error(_save(client, [line]), 422, "conferir_linhas")["linhas"][0]["codigo"] == "mudou"
    assert date.fromisoformat(paid["MARIA"]["data_pagamento"]) == date(2026, 12, 5)
