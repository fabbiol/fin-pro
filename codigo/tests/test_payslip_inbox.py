"""O holerite que chega por e-mail ou Telegram, ou que é enviado em Ler boletos por engano: só quem tem acesso a Funcionários vê."""

import io

import corpus
import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient
from payslip_samples import JOAO, MARIA, classic_slip, pdf, two_copies
from test_employees import URL, _finished, _line, _read, _save, accounts, client, system  # noqa: F401 - fixtures

from app import contexto, entrada, main
from app.arquivos import RepositorioArquivos
from app.boleto.extrator import ErroLeitura, ler_arquivo
from app.employees.payslip_reader import is_payslip
from app.servico_leitura import processar_leitura


@pytest.fixture
def inbox(client, tmp_path, monkeypatch):  # noqa: F811
    """A caixa de entrada de verdade, com as pastas só do teste."""
    monkeypatch.setattr(contexto, "arquivos", RepositorioArquivos(tmp_path / "arquivos"))
    box = entrada.CaixaEntrada(tmp_path / "entrada.json", main._ler_arquivo_recebido, contexto.arquivos.salvar, lambda: ("", []))
    monkeypatch.setattr(contexto, "caixa_entrada", box)
    return box


def _slip() -> bytes:
    return pdf([lambda c: classic_slip(c, MARIA)])


def _joined(*files: bytes) -> bytes:
    document = pdfium.PdfDocument.new()
    for file in files:
        document.import_pages(pdfium.PdfDocument(file))
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def _pages(path) -> list[str]:
    return [page.get_textpage().get_text_range() for page in pdfium.PdfDocument(path.read_bytes())]


def _general() -> list:
    return list(contexto.arquivos.pasta.glob("*.json")) if contexto.arquivos.pasta.exists() else []


@pytest.fixture(scope="module")
def boleto(tmp_path_factory):
    path = tmp_path_factory.mktemp("boleto") / "boleto.pdf"
    corpus.bancario_rotulos_inline(path)
    return path.read_bytes()


def test_holerite_recebido_so_aparece_para_quem_tem_acesso(client, inbox, accounts):  # noqa: F811
    item = inbox.receber(_slip(), "holerite-maria.pdf", "telegram", "Contador", "Holerite de novembro")
    assert "Funcionários" in inbox._mensagem_resposta(item) and MARIA["name"] not in str(inbox._estado["itens"])
    assert _general() == [] and inbox.arquivos_em_uso() == {item["arquivo_id"]}
    with TestClient(main.app, client=("192.168.0.50", 50000)) as phone:
        phone.post("/api/usuarios/entrar", json={"login": "almir", "senha": "almir-2026"})
        for query in ("", "?concluidos=true"):
            answer = phone.get(f"/api/entrada{query}")
            assert (answer.json()["itens"], answer.json()["pendentes"]) == ([], 0) and "holerite-maria" not in answer.text
        assert phone.get(f"/api/entrada/{item['id']}").status_code == 404
        assert phone.post("/api/entrada/descartar", json={"ids": [item["id"]]}).json()["descartados"] == 0
        assert phone.get(f"/api/arquivos/{item['arquivo_id']}").status_code == 404
        for path in (f"/holerites/rascunhos/{item['arquivo_id']}", "/holerites"):
            assert phone.get(f"{URL}{path}").status_code == 403
        assert phone.post(f"{URL}/holerites/recebidos/{item['id']}/ler").status_code == 403

    client.post("/api/usuarios/entrar", json={"login": "fabio", "senha": "senha-do-dono"})
    assert client.get(f"{URL}/resumo").json()["avisos"][0]["titulo"] == "Chegou um holerite"
    assert [r["nome_arquivo"] for r in client.get(f"{URL}/holerites").json()["recebidos"]] == ["holerite-maria.pdf"]


def test_holerite_recebido_e_conferido_e_guardado_como_os_outros(client, inbox):  # noqa: F811
    item = inbox.receber(pdf([two_copies(MARIA)]), "folha.pdf", "email", "Contador")
    task = client.post(f"{URL}/holerites/recebidos/{item['id']}/ler").json()
    while task["status"] not in ("concluida", "erro"):
        task = client.get(f"{URL}/holerites/ler/{task['id']}").json()
    found = task["resultado"]["holerites"][0]
    assert found["nome"] == MARIA["name"] and len(client.get(f"{URL}/holerites").json()["recebidos"]) == 1  # ler não tira da espera
    assert _save(client, [_line(found, recebido=item["id"])]).status_code == 201
    assert client.get(f"{URL}/holerites").json()["recebidos"] == []
    assert client.post(f"{URL}/holerites/recebidos/{item['id']}/ler").status_code == 404

    other = inbox.receber(_slip(), "outra.pdf", "email", "Contador")
    assert client.post(f"{URL}/holerites/recebidos/descartar", json={"rascunhos": [other["id"]]}).json() == {"descartados": 1}
    assert client.get(f"{URL}/holerites").json()["recebidos"] == []


def test_boleto_e_holerites_no_mesmo_arquivo_se_separam(inbox, boleto):
    item = inbox.receber(_joined(_slip(), boleto, pdf([two_copies(JOAO)])), "documentos.pdf", "email", "Contador")
    general, = _pages(contexto.arquivos.caminho_original(item["arquivo_id"]))
    assert item["resumo"]["boletos"] == 1 and item["resultado"]["boletos"][0]["pagina"] == 0 and MARIA["name"] not in general
    private, = inbox.holerites()
    kept = _pages(contexto.holerites.caminho_original(private["arquivo_id"]))
    assert len(kept) == 2 and MARIA["name"] in kept[0] and JOAO["name"] in kept[1]


def test_holerite_enviado_em_ler_boletos_nao_e_guardado(client, inbox, boleto):  # noqa: F811
    with pytest.raises(ErroLeitura, match="Funcionários"):
        processar_leitura(_slip(), "holerite.pdf")
    assert _general() == []
    mixed = processar_leitura(_joined(boleto, _slip()), "tudo.pdf")
    assert len(mixed["boletos"]) == 1 and "também tem holerites" in mixed["avisos"][-1] and "textos" not in mixed
    assert len(_pages(contexto.arquivos.caminho_original(mixed["arquivo"]["id"]))) == 1 and inbox.holerites() == []


def test_holerite_com_senha_e_reconhecido_pelo_nome_do_arquivo(inbox):
    locked = pdf([two_copies(MARIA)], password="123")
    item = inbox.receber(locked, "Holerite Maria 11-2026.pdf", "email", "Contador")
    assert item["tipo"] == "holerite" and _general() == []


def test_foto_que_o_leitor_nao_entendeu_sai_da_vista_de_todos_num_clique(client, inbox, monkeypatch):  # noqa: F811
    monkeypatch.setattr(inbox, "processar", lambda dados, nome: {"boletos": [], "pix": [], "arquivo": contexto.arquivos.salvar(dados, nome)})
    item = inbox.receber(b"foto ruim", "foto.jpg", "telegram", "Contador")
    assert item["estado"] == "erro" and len(_general()) == 1
    assert client.post(f"/api/entrada/{item['id']}/holerite").json() == {"pendentes": 0}
    assert _general() == [] and [i["nome_arquivo"] for i in inbox.holerites()] == ["foto.jpg"]
    assert client.post(f"/api/entrada/{item['id']}/holerite").status_code == 404


def test_holerite_que_ja_estava_na_caixa_sai_da_pasta_geral(inbox, boleto):
    old = {"origem": "telegram", "remetente": "X", "assunto": "", "recebido_em": "2026-12-28T10:00:00", "erro": None, "concluido_em": None,
           "leitura": 2, "resultado": {"boletos": [{}]}, "resumo": {"boletos": 1, "valor": 2277.27}}
    files = {name: contexto.arquivos.salvar(data, f"{name}.pdf")["id"] for name, data in
             (("esperando", _slip()), ("descartado", pdf([two_copies(JOAO)])), ("boleto", boleto))}
    inbox._estado["itens"] = [{**old, "id": name, "hash": name, "nome_arquivo": f"{name}.pdf", "arquivo_id": id_,
                               "estado": "pendente" if name == "esperando" else "descartado"} for name, id_ in files.items()]
    inbox.reler_antigos(contexto.arquivos.caminho_original, contexto.arquivos.remover)
    assert [i["id"] for i in inbox.listar(incluir_concluidos=True)] == ["boleto"] and inbox.obter("boleto")["estado"] == "descartado"
    assert [i["id"] for i in inbox.holerites()] == ["esperando"]  # o descartado não volta
    assert [name for name, id_ in files.items() if contexto.arquivos.meta(id_)] == ["boleto"]


def test_quem_lancou_o_boleto_durante_a_releitura_nao_perde_o_arquivo(inbox, boleto, monkeypatch):
    file_id = contexto.arquivos.salvar(_joined(_slip(), boleto), "documentos.pdf")["id"]
    inbox._estado["itens"] = [{"id": "misto", "hash": "x", "origem": "email", "remetente": "X", "assunto": "", "nome_arquivo": "documentos.pdf",
                               "recebido_em": "2026-12-28T10:00:00", "erro": None, "concluido_em": None, "leitura": 2, "estado": "pendente",
                               "arquivo_id": file_id, "resumo": {}, "resultado": {"boletos": [{}]}}]
    read = inbox.processar
    monkeypatch.setattr(inbox, "processar", lambda data, name: (inbox.marcar_lancados({file_id}), read(data, name))[1])
    inbox.reler_antigos(contexto.arquivos.caminho_original, contexto.arquivos.remover)
    launched, = inbox.listar(incluir_concluidos=True)
    assert (launched["estado"], launched["arquivo_id"]) == ("lancado", file_id) and contexto.arquivos.caminho_original(file_id)
    assert len(inbox.holerites()) == 1  # e o holerite foi para a aba do mesmo jeito


def test_boleto_guia_conta_e_nota_nao_sao_holerite(tmp_path):
    for name in ("bancario_rotulos_inline", "nota_fiscal", "conta_de_energia", "guia_das", "carne_tres_boletos"):
        getattr(corpus, name)(tmp_path / "x.pdf")
        assert not any(map(is_payslip, ler_arquivo((tmp_path / "x.pdf").read_bytes())["textos"])), name
