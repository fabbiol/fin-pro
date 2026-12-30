"""O Pix do salário e o comprovante que dá baixa no holerite: de quem é, de qual mês, e o que cada usuário vê."""

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient
from payslip_samples import JOAO, MARIA, PEDRO, classic_slip, pdf, two_copies
from receipt_samples import BANKS, receipt_text, receipts_pdf
from test_employees import (  # noqa: F401 - fixtures
    NET, TODAY, URL, _employee, _error, _finished, _line, _paid_with, _read, _save, accounts, client, system,
)
from test_payslip_inbox import _general, _joined, _pages

from app import contexto, entrada, main
from app.arquivos import RepositorioArquivos
from app.boleto.extrator import ErroLeitura
from app.pix import ler_copia_e_cola
from app.servico_leitura import processar_leitura


@pytest.fixture(autouse=True)
def inbox(client, tmp_path, monkeypatch):  # noqa: F811
    """A caixa de entrada de verdade, com as pastas só do teste e a baixa ligada."""
    monkeypatch.setattr(contexto, "arquivos", RepositorioArquivos(tmp_path / "arquivos"))
    box = entrada.CaixaEntrada(tmp_path / "entrada.json", main._ler_arquivo_recebido, contexto.arquivos.salvar, lambda: ("", []),
                               main._registrar_pagamento_recebido)
    monkeypatch.setattr(contexto, "caixa_entrada", box)
    return box


def _slip(client, person=MARIA, **options) -> dict:  # noqa: F811
    """O holerite de novembro da pessoa, guardado como a pagar."""
    saved = _save(client, [_line(_read(client, pdf([two_copies(person, **options)]))[0])])
    assert saved.status_code == 201, saved.text
    return saved.json()["guardados"][0]


def _telegram(inbox, *texts: str, name: str = "pix.pdf") -> tuple[dict, str]:
    """Manda pelo bot e devolve o item e a resposta. Se for só de funcionários, ela não pode ter nome nem valor."""
    item = inbox.receber(receipts_pdf(*texts), name, "telegram", "Fábio", usuario="Fábio (Telegram)")
    answer = inbox._mensagem_resposta(item)
    assert not any(secret in answer.split("\n\n")[-1] for secret in ("MARIA", "JOÃO", "2.277,27", "2277", name) if inbox.holerites())
    return item, answer


def _stored(client, id_: int) -> dict:  # noqa: F811
    return next(p for p in client.get(f"{URL}/holerites").json()["holerites"] if p["id"] == id_)


def _waiting(client) -> list[dict]:  # noqa: F811
    return [r["comprovante"] for r in client.get(f"{URL}/holerites").json()["recebidos"]]


# --------------------------------------------------------------------------- chave Pix e o Pix do holerite


def test_a_chave_pix_do_cadastro_e_conferida_e_guardada_sem_mascara(client):  # noqa: F811
    maria = _employee(client, pix_tipo="celular", pix_chave="(65) 99999-1234")
    assert (maria["pix_tipo"], maria["pix_chave"]) == ("celular", "+5565999991234")
    change = lambda **data: client.patch(f"{URL}/{maria['id']}", json=data)  # noqa: E731
    assert change(pix_chave=MARIA["cpf"]).json()["pix_tipo"] == "cpf_cnpj"  # sem dizer o tipo, ele é reconhecido
    assert "CPF inválido" in _error(change(pix_tipo="cpf_cnpj", pix_chave="111.111.111-11"), 422, "chave_pix_invalida")["mensagem"]
    assert "Não reconheci" in _error(change(pix_chave="maria"), 422, "chave_pix_invalida")["mensagem"]
    assert change(cargo="Gerente").json()["pix_chave"] == "52998224725"  # o que não veio não muda
    cleared = change(pix_chave="").json()
    assert (cleared["pix_tipo"], cleared["pix_chave"]) == ("", "")


def test_o_pix_do_holerite_vem_pronto_e_nao_e_lancado(client, monkeypatch):  # noqa: F811
    _paid_with(monkeypatch, {"recebedor": "Maria Exemplo dos Santos", "valor": 100, "tipo_chave": "email", "chave": "antiga@exemplo.com",
                             "data_pagamento": date(2026, 10, 5)})
    payslip = _slip(client)
    before = client.get(f"{URL}/holerites/{payslip['id']}/pix").json()
    assert before["chave"] == "" and before["sugestao"] == {"tipo_chave": "email", "chave": "antiga@exemplo.com"} and "copia_e_cola" not in before
    client.patch(f"{URL}/{payslip['funcionario_id']}", json={"pix_chave": "maria@exemplo.com"})
    ready = client.get(f"{URL}/holerites/{payslip['id']}/pix").json()
    code = ler_copia_e_cola(ready["copia_e_cola"])
    assert (ready["valor"], code["valor"], code["chave"]) == (NET, NET, "maria@exemplo.com") and ready["qrcode"].count("<svg") == 1
    assert len(contexto.repositorio_pix.listar()) == 1  # Pagamentos Pix, que todos veem, não muda


# --------------------------------------------------------------------------- o que chega sozinho


@pytest.mark.parametrize("bank", BANKS)
def test_o_comprovante_que_chega_da_baixa_no_holerite_certo(client, inbox, bank):  # noqa: F811
    payslip, other = _slip(client), _slip(client, JOAO)  # o mesmo valor, de outra pessoa
    item, answer = _telegram(inbox, receipt_text(bank))
    assert "dei baixa no holerite" in answer and item["estado"] == "pago"
    paid = _stored(client, payslip["id"])
    assert (paid["status"], paid["data_pagamento"][:10], paid["tem_comprovante"]) == ("Pago", "2026-12-07", True)
    assert _stored(client, other["id"])["status"] == "Pendente" and _waiting(client) == []
    file = client.get(f"{URL}/holerites/{payslip['id']}/comprovante")
    assert file.content == contexto.holerites.caminho_original(item["arquivo_id"]).read_bytes()
    assert _general() == [] and inbox.listar(incluir_concluidos=True) == []


def test_a_chave_pix_diz_de_quem_e_mesmo_com_outro_nome_no_banco(client, inbox):  # noqa: F811
    payslip = _slip(client)
    text = receipt_text(name="M E SANTOS SERVICOS", key="+55 (65) 99999-1234", cpf="***.111.222-**")
    item, _ = _telegram(inbox, text)
    assert item["tipo"] == "comprovante"  # ninguém do cadastro: segue para Ler boletos, como qualquer comprovante
    client.patch(f"{URL}/{payslip['funcionario_id']}", json={"pix_chave": "65999991234"})
    assert "dei baixa" in _telegram(inbox, text.replace("10h15", "10h16"))[1] and _stored(client, payslip["id"])["status"] == "Pago"


def test_na_duvida_espera_alguem_escolher(client, inbox):  # noqa: F811
    november = _slip(client)
    december = _slip(client, month="Outubro/2026")
    _, answer = _telegram(inbox, receipt_text(day="20/11/2026"))  # perto dos dois prazos: 07/11 e 05/12
    assert "escolher" in answer
    waiting = client.get(f"{URL}/holerites").json()["recebidos"][0]
    found = waiting["comprovante"]
    assert (found["valor"], found["data"][:10], found["pessoas"], found["sugerido"]) == (NET, "2026-11-20", [MARIA["name"]], None)
    assert [p["id"] for p in found["holerites"]] == [december["id"], november["id"]]  # o de prazo mais perto vem antes
    assert "comprovante espera conferência" in client.get(f"{URL}/resumo").json()["avisos"][0]["titulo"]

    settle = lambda payslip_id: client.post(f"{URL}/holerites/recebidos/registrar",  # noqa: E731
                                            json={"comprovantes": [{"id": waiting["id"], "holerite_id": payslip_id}]})
    assert settle(december["id"]).json()["holerites"][0]["status"] == "Pago"
    assert _waiting(client) == [] and _stored(client, november["id"])["status"] == "Pendente"
    _error(settle(november["id"]), 404, "comprovante_nao_encontrado")  # dois cliques


@pytest.mark.parametrize("change, reason", [
    ({"value": "2.000,00"}, "outro valor"), ({"day": "07/12/2025"}, "de outro ano"), ({"day": "30/12/2026"}, "dia que ainda não chegou")])
def test_nao_da_baixa_sozinho_se_algo_nao_bate(client, inbox, change, reason):  # noqa: F811
    payslip = _slip(client)
    _telegram(inbox, receipt_text(**change))
    found, = _waiting(client)
    assert found["sugerido"] is None and found["holerites"][0]["id"] == payslip["id"], reason
    assert _stored(client, payslip["id"])["status"] == "Pendente"


def test_agendamento_nao_paga(client, inbox):  # noqa: F811
    payslip = _slip(client)
    _, answer = _telegram(inbox, receipt_text().replace("foi realizada", "foi agendada"))
    assert "AGENDAMENTO" in answer and _waiting(client)[0]["agendado"] and _stored(client, payslip["id"])["status"] == "Pendente"


def test_o_holerite_pode_chegar_depois_do_comprovante(client, inbox):  # noqa: F811
    maria = _employee(client)
    _telegram(inbox, receipt_text())
    assert _waiting(client)[0]["holerites"] == []
    payslip = _slip(client)
    assert payslip["funcionario_id"] == maria["id"] and _waiting(client)[0]["sugerido"] == payslip["id"]


def test_o_holerite_ja_pago_so_ganha_o_comprovante(client, inbox):  # noqa: F811
    payslip = _slip(client)
    client.post(f"{URL}/holerites/pagar", json={"ids": [payslip["id"]], "data": "2026-12-04"})
    _telegram(inbox, receipt_text())
    assert (_stored(client, payslip["id"])["data_pagamento"][:10], _stored(client, payslip["id"])["tem_comprovante"]) == ("2026-12-04", True)
    # outra cópia do mesmo comprovante não troca nada
    _telegram(inbox, receipt_text("nubank"))
    found, = _waiting(client)
    assert found["repetido"] and found["sugerido"] is None


def test_um_pdf_com_varios_comprovantes_se_separa_por_pessoa(client, inbox):  # noqa: F811
    slips = [_slip(client, person) for person in (MARIA, JOAO)]
    _employee(client, nome=PEDRO["name"], cpf=PEDRO["cpf"])  # ainda sem holerite
    supplier = receipt_text(name="POSTO MODELO LTDA", value="350,00", cpf="98.765.432/0001-98", key="posto@exemplo.com")
    item, answer = _telegram(inbox, receipt_text(), supplier, receipt_text(name=JOAO["name"], key="joao@exemplo.com", cpf="***.444.777-**"),
                             receipt_text(name=PEDRO["name"], key="pedro@exemplo.com", cpf="***.456.789-**"))
    assert [_stored(client, p["id"])["status"] for p in slips] == ["Pago", "Pago"]
    assert [found["pessoas"] for found in _waiting(client)] == [[PEDRO["name"]]]
    # o do posto continua na lista de todos, sem os outros
    general, = _pages(contexto.arquivos.caminho_original(item["arquivo_id"]))
    assert "POSTO MODELO" in general and MARIA["name"] not in general and [i["id"] for i in inbox.listar()] == [item["id"]]
    supplier_part, employees_part = answer.split("\n\n")
    assert "350,00" in supplier_part and "3 comprovantes" in employees_part and "baixa em 2" in employees_part


def test_varios_comprovantes_so_de_funcionarios_dao_uma_resposta_so(client, inbox):  # noqa: F811
    _slip(client)
    _employee(client, nome=JOAO["name"], cpf=JOAO["cpf"])
    _, answer = _telegram(inbox, receipt_text(), receipt_text(name=JOAO["name"], cpf="***.444.777-**", key="joao@exemplo.com"))
    assert "2 comprovantes" in answer and "baixa em 1" in answer and "o holerite de 1" in answer


# --------------------------------------------------------------------------- quem vê o quê


def test_quem_nao_tem_acesso_nao_ve_o_comprovante_do_salario(client, inbox, accounts):  # noqa: F811
    client.post("/api/usuarios/entrar", json={"login": "fabio", "senha": "senha-do-dono"})
    _employee(client)
    item, _ = _telegram(inbox, receipt_text(), name="salario-maria.pdf")
    with TestClient(main.app, client=("192.168.0.50", 50000)) as phone:
        phone.post("/api/usuarios/entrar", json={"login": "almir", "senha": "almir-2026"})
        assert (phone.get("/api/entrada?concluidos=true").json()["itens"], phone.get("/api/entrada").json()["pendentes"]) == ([], 0)
        assert phone.get(f"/api/entrada/{item['id']}").status_code == phone.get(f"/api/arquivos/{item['arquivo_id']}").status_code == 404
        assert phone.post(f"/api/entrada/{item['id']}/registrar", json={"aba": "pix", "id": 1}).status_code == 409
        for path in ("registrar", f"{item['id']}/devolver"):
            assert phone.post(f"{URL}/holerites/recebidos/{path}", json={}).status_code == 403


def test_o_pix_ja_lancado_com_o_mesmo_valor_continua_na_lista_de_todos(client, inbox, monkeypatch):  # noqa: F811
    _employee(client)
    _paid_with(monkeypatch, {"recebedor": "Maria Exemplo dos Santos", "valor": NET, "status": "Pendente", "vencimento": date(2026, 12, 7),
                             "descricao": "Prestação de Serviço"})
    item, _ = _telegram(inbox, receipt_text())
    assert item["tipo"] == "comprovante" and item["resultado"]["comprovante"]["candidatos"][0]["aba"] == "pix" and inbox.holerites() == []


def test_o_que_nao_e_de_holerite_volta_para_ler_boletos(client, inbox):  # noqa: F811
    _employee(client)
    item, _ = _telegram(inbox, receipt_text(value="180,00"))
    assert client.post(f"{URL}/holerites/recebidos/{item['id']}/devolver").status_code == 204
    back, = client.get("/api/entrada").json()["itens"]
    assert (back["id"], back["tipo"], back["resumo"]["valor_pago"], back["candidatos"]) == (item["id"], "comprovante", 180.0, [])
    assert _waiting(client) == [] and client.get(f"/api/arquivos/{back['arquivo_id']}").status_code == 200
    assert contexto.holerites.meta(item["arquivo_id"]) is None and "texto_normalizado" not in json.dumps(back)
    _error(client.post(f"{URL}/holerites/recebidos/{item['id']}/devolver"), 404, "comprovante_nao_encontrado")


def test_o_comprovante_que_ja_estava_na_caixa_sai_da_vista_de_todos(client, inbox):  # noqa: F811
    payslip = _slip(client)
    old = contexto.arquivos.salvar(receipts_pdf(receipt_text()), "pix.pdf")
    inbox._estado["itens"] = [{"id": "antigo", "hash": "x", "origem": "telegram", "remetente": "X", "assunto": "", "nome_arquivo": "pix.pdf",
                               "recebido_em": "2026-12-28T10:00:00", "erro": None, "concluido_em": None, "leitura": 2, "tipo": "comprovante",
                               "estado": "pendente", "arquivo_id": old["id"], "resumo": {}, "resultado": {"comprovante": {"extraido": {}}}}]
    inbox.reler_antigos(contexto.arquivos.caminho_original, contexto.arquivos.remover)
    assert inbox.listar(incluir_concluidos=True) == [] and _general() == []
    assert _waiting(client)[0]["sugerido"] == payslip["id"] and _stored(client, payslip["id"])["status"] == "Pendente"  # a pessoa confirma


# --------------------------------------------------------------------------- o que é enviado nas telas


def test_na_aba_os_comprovantes_sao_reconhecidos_e_confirmados_juntos(client, inbox):  # noqa: F811
    slips = [_slip(client, person) for person in (MARIA, JOAO)]
    task = _finished(client, receipts_pdf(receipt_text(), receipt_text(name=JOAO["name"], cpf="***.444.777-**", key="joao@exemplo.com")))
    assert (task["resultado"]["comprovantes"], task["resultado"]["holerites"]) == (2, [])
    assert {_stored(client, p["id"])["status"] for p in slips} == {"Pendente"}  # aqui nada dá baixa sozinho
    received = client.get(f"{URL}/holerites").json()["recebidos"]
    assert {r["origem"] for r in received} == {"tela"} and {r["comprovante"]["sugerido"] for r in received} == {p["id"] for p in slips}
    body = {"comprovantes": [{"id": r["id"], "holerite_id": r["comprovante"]["sugerido"]} for r in received]}
    same = {"comprovantes": [{**r, "holerite_id": slips[0]["id"]} for r in body["comprovantes"]]}
    _error(client.post(f"{URL}/holerites/recebidos/registrar", json=same), 409, "ja_tem_comprovante")  # um holerite, dois comprovantes
    assert {_stored(client, p["id"])["status"] for p in slips} == {"Pendente"}  # todos ou nenhum
    assert client.post(f"{URL}/holerites/recebidos/registrar", json=body).status_code == 200
    assert [(_stored(client, p["id"])["status"], _stored(client, p["id"])["tem_comprovante"]) for p in slips] == [("Pago", True)] * 2


def test_holerite_e_comprovante_no_mesmo_arquivo(client):  # noqa: F811
    text = receipt_text()
    task = _finished(client, _joined(receipts_pdf(text), pdf([lambda c: classic_slip(c, MARIA)])))
    found, = task["resultado"]["holerites"]
    assert (found["nome"], found["paginas"], task["resultado"]["comprovantes"]) == (MARIA["name"], [1], 1)
    saved = _save(client, [_line(found)]).json()["guardados"][0]
    assert _waiting(client)[0]["sugerido"] == saved["id"]


def test_o_comprovante_anexado_no_holerite_da_baixa_com_o_dia_dele(client):  # noqa: F811
    def attach(payslip, data: bytes) -> dict:
        return client.post(f"{URL}/holerites/{payslip['id']}/comprovante", files={"arquivo": ("pix.pdf", data, "application/pdf")}).json()

    maria, joao = _slip(client), _slip(client, JOAO)
    scheduled = attach(maria, receipts_pdf(receipt_text().replace("foi realizada", "foi agendada")))
    assert (scheduled["status"], scheduled["tem_comprovante"], scheduled["comprovante"]["agendado"]) == ("Pendente", True, True)
    paid = attach(maria, receipts_pdf(receipt_text(value="2.000,00")))  # a pessoa escolheu o holerite: a tela só avisa do valor
    assert (paid["status"], paid["data_pagamento"][:10], paid["comprovante"]["valor"]) == ("Pago", "2026-12-07", 2000.0)
    assert attach(joao, b"%PDF-1.4 recibo")["data_pagamento"][:10] == str(TODAY)  # não deu para ler o dia


def test_em_ler_boletos_a_pessoa_e_avisada_de_onde_enviar(client):  # noqa: F811
    _employee(client)
    with pytest.raises(ErroLeitura, match="comprovante do pagamento de um funcionário. Envie na aba Funcionários"):
        processar_leitura(receipts_pdf(receipt_text()), "pix.pdf")
    assert _general() == [] and _waiting(client) == []
    other = processar_leitura(receipts_pdf(receipt_text(name="POSTO MODELO LTDA")), "posto.pdf")
    assert other["comprovante"]["extraido"]["valor_pago"] == NET
