"""Banco de dados SQLite com a planilha Excel gerada automaticamente (e edições do Excel trazidas de volta)."""

import sqlite3
from datetime import date

import pytest

from app.banco import USUARIO_EXCEL, BancoBoletos
from app.planilha import PlanilhaBloqueadaError, PlanilhaBoletos, RegistroNaoEncontrado


@pytest.fixture
def planilha_antiga(tmp_path):
    p = PlanilhaBoletos(tmp_path / "boletos.xlsx", tmp_path / "backups")
    p.adicionar({"beneficiario": "Energisa", "valor": 487.32, "vencimento": date(2026, 9, 25), "centro_custo": "Energia"}, usuario="Ana")
    p.adicionar({"beneficiario": "Papelaria", "valor": 100, "status": "Pago", "data_pagamento": date(2026, 9, 1)}, usuario="Ana")
    p.adicionar({"recebedor": "João Frete", "tipo_chave": "email", "chave": "joao@frete.com", "valor": 250.5}, "pix", "Bia")
    p.atualizar(1, {"observacoes": "conta de setembro"}, usuario="Ana")
    return p


def test_primeira_abertura_importa_a_planilha_existente(tmp_path, planilha_antiga):
    banco = BancoBoletos(tmp_path / "boletos.db", planilha_antiga.caminho, tmp_path / "backups")
    assert banco.vazio and banco.migrar() and not banco.vazio
    for aba in ("boletos", "pix"):
        assert banco.listar(aba) == planilha_antiga.listar(aba)
    assert banco.obter(1)["observacoes"] == "conta de setembro" and banco.obter(2)["pago_por"] == "Ana"
    eventos = banco.historico_do_registro(1, "boletos")
    assert [(e["acao"], e["usuario"]) for e in eventos] == [("Edição", "Ana"), ("Lançamento", "Ana")]
    assert banco.historico_do_registro(1, "pix")[0]["acao"] == "Lançamento"
    assert "Energia" in {c["nome"] for c in banco.listar_centros()}
    assert banco.migrar() is False  # não importa duas vezes


def test_grava_no_banco_e_gera_a_planilha(tmp_path, planilha_antiga):
    banco = BancoBoletos(tmp_path / "boletos.db", planilha_antiga.caminho, tmp_path / "backups")
    banco.migrar()
    novo = banco.adicionar({"beneficiario": "Aluguel", "valor": 2000, "vencimento": date(2026, 10, 5), "centro_custo": "Sede"}, usuario="Fábio")
    assert novo["id"] == 3 and novo["lancado_por"] == "Fábio"
    pago = banco.atualizar(3, {"status": "Pago", "data_pagamento": date(2026, 10, 4), "valor_pago": 2000.0}, usuario="Almir")
    assert pago["pago_por"] == "Almir" and banco.exportacao["pendente"]
    banco.excluir(2, usuario="Fábio")
    with pytest.raises(RegistroNaoEncontrado):
        banco.obter(2)
    assert banco.adicionar({"beneficiario": "Depois da exclusão", "valor": 1})["id"] == 4
    assert "Sede" in {c["nome"] for c in banco.listar_centros()}

    assert banco.exportar() and not banco.exportacao["pendente"]
    lida = PlanilhaBoletos(planilha_antiga.caminho)
    assert [(r["id"], r["beneficiario"], r["status"], r["valor_pago"]) for r in lida.listar()] == [
        (1, "Energisa", "Pendente", None), (3, "Aluguel", "Pago", 2000.0), (4, "Depois da exclusão", "Pendente", None)]
    assert lida.listar("pix")[0]["recebedor"] == "João Frete"
    assert [e["acao"] for e in lida.historico_do_registro(3, "boletos")] == ["Pagamento", "Lançamento"]

    banco.salvar_centro("Sede Nova", nome_anterior="Sede", usuario="Fábio")
    assert banco.obter(3)["centro_custo"] == "Sede Nova"

    copia = tmp_path / "copia.db"
    banco.copiar_banco(copia)
    assert sqlite3.connect(copia).execute("SELECT COUNT(*) FROM registros").fetchone()[0] == 4


def test_planilha_aberta_no_excel_nao_trava_lancamentos(tmp_path, planilha_antiga, monkeypatch):
    banco = BancoBoletos(tmp_path / "boletos.db", planilha_antiga.caminho)
    banco.migrar()

    def aberta():
        raise PlanilhaBloqueadaError("aberta no Excel")

    monkeypatch.setattr(banco.excel, "_verificar_gravavel", aberta)
    registro = banco.adicionar({"beneficiario": "Com Excel aberto", "valor": 5})
    assert registro["id"] == 3  # gravado na hora, com ID definitivo
    assert banco.exportar() is False and banco.exportacao["excel_aberto"] and banco.exportacao["pendente"]
    monkeypatch.undo()
    assert banco.exportar() and not banco.exportacao["excel_aberto"]
    assert any(r["beneficiario"] == "Com Excel aberto" for r in PlanilhaBoletos(planilha_antiga.caminho).listar())


def test_edicao_no_excel_volta_para_o_sistema_sem_desfazer_o_que_o_sistema_gravou(tmp_path, planilha_antiga):
    banco = BancoBoletos(tmp_path / "boletos.db", planilha_antiga.caminho)
    banco.migrar()
    banco.exportar()

    # Enquanto a planilha estava aberta, o bot registrou o pagamento do boleto 1 no sistema...
    banco.atualizar(1, {"status": "Pago", "data_pagamento": date(2026, 9, 20)}, usuario="Almir (Telegram)")
    # ...e alguém mudou no Excel o centro de custo do boleto 1 e a observação do Pix 1, e salvou
    excel = PlanilhaBoletos(planilha_antiga.caminho)
    excel.atualizar(1, {"centro_custo": "Administrativo"})
    excel.atualizar(1, {"observacoes": "pago em dinheiro"}, "pix")

    assert banco.importar_edicoes_do_excel() == 2
    boleto = banco.obter(1)
    assert (boleto["centro_custo"], boleto["status"], boleto["pago_por"]) == ("Administrativo", "Pago", "Almir (Telegram)")
    assert banco.obter(1, "pix")["observacoes"] == "pago em dinheiro"
    assert banco.historico_do_registro(1, "boletos")[0]["usuario"] == USUARIO_EXCEL
    assert banco.importar_edicoes_do_excel() == 0  # o mesmo arquivo não é importado de novo


def _abrir_excel(caminho):
    from openpyxl import load_workbook
    return load_workbook(caminho)


def test_coluna_renomeada_ou_apagada_no_excel_nao_apaga_os_dados(tmp_path, planilha_antiga):
    banco = BancoBoletos(tmp_path / "boletos.db", planilha_antiga.caminho)
    banco.migrar()
    banco.exportar()
    wb = _abrir_excel(planilha_antiga.caminho)
    ws = wb["Boletos"]
    titulos = [c.value for c in ws[1]]
    ws.cell(row=1, column=titulos.index("Valor (R$)") + 1, value="Valor")  # renomeou a coluna
    ws.delete_cols(titulos.index("Status") + 1)  # apagou a coluna
    titulos = [c.value for c in ws[1]]
    ws.cell(row=2, column=titulos.index("Observações") + 1, value="editado no Excel")
    wb.save(planilha_antiga.caminho)

    assert banco.importar_edicoes_do_excel() == 1  # só a observação
    assert [(r["valor"], r["status"]) for r in banco.listar()] == [(487.32, "Pendente"), (100.0, "Pago")]
    assert banco.obter(1)["observacoes"] == "editado no Excel"


def test_planilha_que_nao_abre_nao_e_substituida(tmp_path, planilha_antiga):
    banco = BancoBoletos(tmp_path / "boletos.db", planilha_antiga.caminho)
    banco.migrar()
    banco.exportar()
    planilha_antiga.caminho.write_bytes(b"isto nao e uma planilha")

    assert banco.importar_edicoes_do_excel() == -1
    assert banco.exportar() is False and banco.exportacao["erro"] and banco.exportacao["pendente"]
    assert planilha_antiga.caminho.read_bytes() == b"isto nao e uma planilha"  # as edições da pessoa ficam
    planilha_antiga.caminho.unlink()
    assert banco.exportar() and banco.exportacao["erro"] is None


def test_excel_aberto_nem_monta_a_planilha(tmp_path, planilha_antiga, monkeypatch):
    banco = BancoBoletos(tmp_path / "boletos.db", planilha_antiga.caminho)
    banco.migrar()
    montou = []

    def aberta():
        raise PlanilhaBloqueadaError("aberta no Excel")

    monkeypatch.setattr(banco.excel, "_verificar_gravavel", aberta)
    monkeypatch.setattr(banco, "_montar_planilha", lambda: montou.append(1))
    assert banco.exportar() is False and banco.exportacao["excel_aberto"] and montou == []


def test_historico_formata_a_linha_certa(tmp_path, planilha_antiga):
    banco = BancoBoletos(tmp_path / "boletos.db", planilha_antiga.caminho)
    banco.migrar()
    for n in range(3):
        banco.atualizar(1, {"observacoes": f"nota {n}"}, usuario="Ana")
    banco.exportar()
    ws = _abrir_excel(planilha_antiga.caminho)["Histórico"]
    for linha in range(2, ws.max_row + 1):
        assert ws.cell(row=linha, column=1).number_format == "dd/mm/yyyy hh:mm"
        assert ws.cell(row=linha, column=6).number_format == '"R$" #,##0.00'


def test_lancamento_que_ficou_sem_o_nome_do_centro_passa_para_a_classificar(tmp_path):
    """Até dez/2026, criar um centro pelo formulário do Caixa gravava "__novo__" no lançamento: ao abrir, o sistema arruma."""
    caminhos = (tmp_path / "boletos.db", tmp_path / "boletos.xlsx", tmp_path / "backups")
    banco = BancoBoletos(*caminhos)
    banco.garantir()
    gasto = {"movimento": "Saída", "tipo": "Gasto", "valor": 50, "data": date(2026, 12, 10)}
    banco.salvar_centro("Obra Nova", usuario="Fábio")
    errado = banco.adicionar({**gasto, "centro_custo": "__novo__"}, "caixa", "Fábio")
    certo = banco.adicionar({**gasto, "centro_custo": "Obra Nova"}, "caixa", "Fábio")
    assert "__novo__" in {c["nome"] for c in banco.listar_centros()}  # como ficou nos dados de quem usou o Caixa

    reaberto = BancoBoletos(*caminhos)
    reaberto.garantir()
    centros = {c["nome"]: c for c in reaberto.listar_centros()}
    assert "__novo__" not in centros and "abra e escolha o certo" in centros["A classificar"]["descricao"]
    assert reaberto.obter(errado["id"], "caixa")["centro_custo"] == "A classificar"
    assert reaberto.obter(certo["id"], "caixa")["centro_custo"] == "Obra Nova"  # os certos não mudam
    evento = reaberto.historico_do_registro(errado["id"], "caixa")[0]
    assert (evento["acao"], evento["usuario"]) == ("Edição", "Fin Pro") and "__novo__ → A classificar" in evento["detalhes"]

    historico = reaberto.contagens()["historico"]
    reaberto.garantir()  # só acontece uma vez
    assert reaberto.contagens()["historico"] == historico


def test_falha_no_conserto_do_centro_nao_impede_o_sistema_de_abrir(tmp_path, monkeypatch):
    banco = BancoBoletos(tmp_path / "boletos.db", tmp_path / "boletos.xlsx", tmp_path / "backups")
    banco.garantir()
    registro = banco.adicionar({"movimento": "Saída", "valor": 50, "centro_custo": "__novo__"}, "caixa", "Fábio")

    def falhar(_operacoes):
        raise sqlite3.OperationalError("disk I/O error")

    with monkeypatch.context() as falha:
        falha.setattr(banco, "aplicar_lote", falhar)
        banco.garantir()
    assert banco.obter(registro["id"], "caixa")["centro_custo"] == "__novo__"  # nada pela metade: fica para a próxima vez
    banco.garantir()
    assert banco.obter(registro["id"], "caixa")["centro_custo"] == "A classificar"


def test_centro_sem_nome_que_nenhum_lancamento_usa_so_sai_da_lista(tmp_path):
    banco = BancoBoletos(tmp_path / "boletos.db", tmp_path / "boletos.xlsx", tmp_path / "backups")
    banco.garantir()
    registro = banco.adicionar({"movimento": "Saída", "valor": 50, "centro_custo": "__novo__"}, "caixa", "Fábio")
    banco.atualizar(registro["id"], {"centro_custo": "Obras"}, "caixa", "Fábio")  # a pessoa já tinha escolhido o certo
    banco.garantir()
    assert not {c["nome"] for c in banco.listar_centros()} & {"__novo__", "A classificar"}
    assert banco.obter(registro["id"], "caixa")["centro_custo"] == "Obras"
