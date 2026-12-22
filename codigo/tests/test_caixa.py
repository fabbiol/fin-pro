"""Caixa: entradas e saídas em dinheiro, períodos, relatórios, leitura do cupom, bot do caixa e aba Gastos."""

from datetime import date, datetime

import pytest

from app import contexto, servicos
from app.banco import BancoBoletos
from app.caixa import leitura, servico
from app.caixa.bot import BotCaixa
from app.fila_gravacao import FilaGravacao
from app.notificacoes import canais
from app.repositorio import RepositorioBoletos

CUPOM = """POSTO SAO JORGE LTDA
CNPJ: 12.345.678/0001-95 IE: 123456789
AV BRASIL, 100 - MIRASSOL SP
DOCUMENTO AUXILIAR DA NOTA FISCAL DE CONSUMIDOR ELETRONICA
001 GASOLINA COMUM 30,000 L 5,99 179,70
Qtde. total de itens 1
Valor total R$ 179,70
Desconto R$ 0,00
Valor a Pagar R$ 179,70
FORMA DE PAGAMENTO VALOR PAGO
Dinheiro 200,00
Troco R$ 20,30
Valor aprox. dos tributos R$ 45,00 (Lei 12.741)
Emissao: 21/09/2026 14:35:10
"""


@pytest.fixture(autouse=True)
def banco(tmp_path, monkeypatch):
    planilha = BancoBoletos(tmp_path / "boletos.db", tmp_path / "boletos.xlsx", tmp_path / "backups")
    planilha.garantir()
    fila = FilaGravacao(planilha, tmp_path / "fila.json")
    monkeypatch.setattr(contexto, "planilha", planilha)
    monkeypatch.setattr(contexto, "fila", fila)
    monkeypatch.setattr(contexto, "repositorio", RepositorioBoletos(planilha, fila))
    monkeypatch.setattr(contexto, "repositorio_pix", RepositorioBoletos(planilha, fila, "pix"))
    monkeypatch.setattr(contexto, "repositorio_caixa", RepositorioBoletos(planilha, fila, "caixa"))
    yield planilha
    planilha.parar()


def _saida(valor, dia, centro="Combustível e Veículos", local="Posto São Jorge", pessoa="Almir", descricao="gasolina"):
    return servico.lancar({"movimento": "Saída", "valor": valor, "data": dia, "centro_custo": centro, "local": local,
                           "pessoa": pessoa, "descricao": descricao}, "Fábio")


def _entrada(valor, dia, descricao="Pedido 7043 - brita"):
    return servico.lancar({"movimento": "Entrada", "valor": valor, "data": dia, "descricao": descricao}, "Fábio")


# --------------------------------------------------------------------------- períodos


def test_periodos_dia_semana_mes_e_ano():
    ref = date(2026, 9, 22)  # terça-feira
    assert servico.periodo("dia", ref)[:2] == (ref, ref)
    assert servico.periodo("semana", ref)[:2] == (date(2026, 9, 21), date(2026, 9, 27))
    assert servico.periodo("mes", ref)[:2] == (date(2026, 9, 1), date(2026, 9, 30))
    assert servico.periodo("ano", ref)[:2] == (date(2026, 1, 1), date(2026, 12, 31))
    assert servico.periodo("mes", date(2026, 12, 5))[1] == date(2026, 12, 31)
    assert servico.deslocar("mes", date(2026, 1, 15), -1) == date(2025, 12, 1)
    assert servico.deslocar("semana", ref, 1) == date(2026, 9, 29)
    with pytest.raises(servico.ErroCaixa):
        servico.periodo("hora", ref)


# --------------------------------------------------------------------------- lançamentos e resumo


def test_lanca_entrada_e_saida_e_valida():
    entrada = _entrada(500, date(2026, 9, 21))
    assert entrada["movimento"] == "Entrada" and entrada["status"] == "Confirmado" and entrada["lancado_por"] == "Fábio"
    saida = servico.lancar({"movimento": "saida", "valor": "45.9", "data": "2026-09-21"}, "Almir")
    assert saida["movimento"] == "Saída" and saida["valor"] == 45.9
    with pytest.raises(servico.ErroCaixa):
        servico.lancar({"movimento": "Entrada", "valor": 0})
    with pytest.raises(servico.ErroCaixa):
        servico.lancar({"movimento": "Talvez", "valor": 10})


def test_gasto_sem_o_nome_do_centro_e_recusado(banco):
    """Uma tela antiga aberta podia mandar o texto do item "+ Novo centro de custo…" no lugar do nome do centro."""
    with pytest.raises(servico.ErroCaixa, match="F5"):
        _saida(50, date(2026, 9, 21), centro="__novo__")
    certo = _saida(50, date(2026, 9, 21), centro="Obra Nova")
    with pytest.raises(servico.ErroCaixa, match="F5"):
        servico.atualizar(certo["id"], {"centro_custo": "__novo__"}, "Fábio")
    assert [r["centro_custo"] for r in servico.listar()] == ["Obra Nova"]
    nomes = {c["nome"] for c in banco.listar_centros()}
    assert "Obra Nova" in nomes and "__novo__" not in nomes


def test_resumo_do_periodo_com_saldo_e_onde_mais_se_gastou():
    _entrada(1000, date(2026, 8, 30))  # mês anterior: vira saldo inicial
    _entrada(500, date(2026, 9, 10))
    _entrada(300, date(2026, 9, 15), "Pedido 7120 - pedrisco")
    _saida(179.70, date(2026, 9, 21))
    _saida(120.30, date(2026, 9, 22), centro="Obras", local="Loja do Zé", pessoa="Bia", descricao="cimento")
    _saida(50, date(2026, 9, 22), local="Posto São Jorge")
    cancelada = _saida(999, date(2026, 9, 22))
    servico.cancelar(cancelada["id"], "Fábio")

    r = servico.resumo("mes", date(2026, 9, 22))
    assert r["periodo"]["rotulo"] == "setembro de 2026"
    assert r["entradas"] == {"total": 800.0, "quantidade": 2, "media": 400.0,
                             "maior": {"valor": 500.0, "descricao": "Pedido 7043 - brita", "data": date(2026, 9, 10)}}
    assert r["saidas"]["total"] == 350.0 and r["saidas"]["quantidade"] == 3  # a cancelada não conta
    assert r["saldo_periodo"] == 450.0
    assert r["saldo_inicial"] == 1000.0 and r["saldo_caixa"] == 1450.0
    assert [(c["nome"], c["total"]) for c in r["por_centro"]] == [("Combustível e Veículos", 229.7), ("Obras", 120.3)]
    assert r["por_local"][0] == {"nome": "Posto São Jorge", "total": 229.7, "quantidade": 2, "percentual": 65.6}
    assert {p["nome"] for p in r["por_pessoa"]} == {"Almir", "Bia"}
    assert len(r["serie"]) == 30 and next(s for s in r["serie"] if s["rotulo"] == "22/09")["saidas"] == 170.3


def test_filtro_por_dia_semana_e_ano():
    _saida(10, date(2026, 9, 20))  # domingo, semana anterior
    _saida(20, date(2026, 9, 21))
    _saida(30, date(2026, 9, 22))
    assert servico.resumo("dia", date(2026, 9, 22))["saidas"]["total"] == 30
    assert servico.resumo("semana", date(2026, 9, 22))["saidas"]["total"] == 50
    ano = servico.resumo("ano", date(2026, 9, 22))
    assert ano["saidas"]["total"] == 60 and len(ano["serie"]) == 12


# --------------------------------------------------------------------------- aba Gastos


def test_gastos_em_dinheiro_entram_na_analise_de_gastos():
    _saida(179.70, date(2026, 9, 21))
    _entrada(500, date(2026, 9, 21))  # entrada não é gasto
    analise = servicos.analise_gastos([], [], servico.saidas_para_gastos(), de=date(2026, 9, 1), ate=date(2026, 9, 30))
    assert analise["total"] == 179.7 and analise["total_dinheiro"] == 179.7
    assert analise["centros"][0]["centro"] == "Combustível e Veículos" and analise["centros"][0]["dinheiro"] == 179.7
    assert analise["maiores"][0]["nome"] == "Posto São Jorge"
    so_boletos = servicos.analise_gastos([], [], servico.saidas_para_gastos(), tipo="boleto")
    assert so_boletos["total"] == 0


def test_gastos_em_dinheiro_entram_no_fechamento_do_mes():
    from app import fechamento

    _saida(179.70, date(2026, 9, 21))
    f = fechamento.montar([], [], date(2026, 9, 1), caixa=servico.saidas_para_gastos())
    assert f["totais"]["pago"] == 179.7 and f["totais"]["dinheiro"] == 1
    assert f["pagos"][0]["tipo"] == "Dinheiro" and f["pagos"][0]["nome"] == "Posto São Jorge"


# --------------------------------------------------------------------------- leitura do cupom


def test_le_o_valor_a_pagar_e_nao_o_troco():
    lido = leitura.analisar_texto(CUPOM, hoje=date(2026, 9, 22))
    assert lido["valor"] == 179.70  # não 200,00 (dinheiro entregue) nem 20,30 (troco)
    assert lido["data"] == date(2026, 9, 21) and lido["hora"] == "14:35"
    assert lido["local"] == "POSTO SAO JORGE LTDA" and lido["cnpj"] == "12345678000195"


def test_recibo_simples_sem_rotulo():
    assert leitura.valor_total("Recibo\nRecebi de Prospera a quantia de R$ 85,00\nreferente a frete") == 85.0
    assert leitura.valor_total("sem valor nenhum") is None


# --------------------------------------------------------------------------- bot do caixa


class Telegram:
    """Telegram de mentira: guarda o que o bot mandou e entrega as mensagens que o teste quiser."""

    def __init__(self):
        self.enviadas = []
        self.fila = []

    def __call__(self, token, metodo, dados=None):
        if metodo == "getUpdates":
            fila, self.fila = self.fila, []
            return fila
        if metodo == "sendMessage":
            self.enviadas.append(dados)
        return {}

    def ultima(self):
        return self.enviadas[-1]

    def botoes(self):
        teclado = (self.ultima().get("reply_markup") or {}).get("inline_keyboard") or []
        return [b for linha in teclado for b in linha]


@pytest.fixture
def bot(tmp_path, monkeypatch):
    telegram = Telegram()
    monkeypatch.setattr("app.notificacoes.canais._telegram", telegram)
    monkeypatch.setattr("app.notificacoes.canais.baixar_arquivo_telegram", lambda token, file_id: f"foto {file_id}".encode())
    centros = ["Administrativo", "Combustível e Veículos", "Obras"]

    def criar_centro(nome, usuario):
        centros.append(nome)
        return nome

    caixa = BotCaixa(tmp_path / "caixa_bot.json",
                     lambda dados, nome: {"id": "a1", "nome": nome, "caminho": "arquivos/a1.jpg"},
                     lambda: {"111": "Almir", "222": "Fábio"},  # vindos dos bots de boletos e de notas
                     lambda: list(centros), criar_centro,
                     ler=lambda dados, nome: leitura.analisar_texto(CUPOM, hoje=date(2026, 9, 22)))
    caixa.configurar({"token": "123:abc", "ativo": True})
    caixa.telegram = telegram
    caixa.lista_centros = centros
    return caixa


def _foto(chat="111", arquivo="f1"):
    return {"update_id": 1, "message": {"chat": {"id": int(chat)}, "from": {"first_name": "Almir"},
                                        "photo": [{"file_id": arquivo, "file_size": 1000}]}}


def _texto(texto, chat="111"):
    return {"update_id": 2, "message": {"chat": {"id": int(chat)}, "from": {"first_name": "Almir"}, "text": texto}}


def _clique(dado, chat="111"):
    return {"update_id": 3, "callback_query": {"id": "cb", "data": dado,
                                               "message": {"message_id": 9, "chat": {"id": int(chat)}}}}


def _receber(bot, *atualizacoes):
    bot.telegram.fila = list(atualizacoes)
    bot.verificar()


def test_foto_do_cupom_vira_conversa_e_fica_pronta_para_revisar(bot):
    _receber(bot, _foto())
    pergunta = bot.telegram.ultima()["text"]
    assert "R$ 179,70" in pergunta and "Onde foi gasto?" in pergunta

    _receber(bot, _texto("gasolina da caminhonete"))
    assert "Qual o centro de custo?" in bot.telegram.ultima()["text"]
    botoes = bot.telegram.botoes()
    assert [b["text"] for b in botoes] == ["Administrativo", "Combustível e Veículos", "Obras",
                                            "➕ Cadastrar um novo centro de custo"]

    _receber(bot, _clique("cc:1"))
    assert "Anotado" in bot.telegram.ultima()["text"]
    item = bot.listar()[0]
    assert item["estado"] == "pendente" and bot.contagem() == 1
    assert item["dados"] == {"movimento": "Saída", "tipo": "Gasto", "valor": 179.7, "data": "2026-09-21", "hora": "14:35",
                             "descricao": "gasolina da caminhonete", "local": "POSTO SAO JORGE LTDA",
                             "centro_custo": "Combustível e Veículos", "pessoa": "Almir"}


def test_revisar_na_tela_lanca_no_caixa_com_o_comprovante(bot):
    _receber(bot, _foto(), _texto("gasolina"), _clique("cc:1"))
    item = bot.listar()[0]
    lancado = bot.confirmar(item["id"], {"valor": 180.0}, "Fábio")  # ajustou o valor na revisão
    assert lancado["estado"] == "lancado" and bot.contagem() == 0
    registro = contexto.repositorio_caixa.listar()[0]
    assert registro["valor"] == 180.0 and registro["movimento"] == "Saída"
    assert registro["centro_custo"] == "Combustível e Veículos" and registro["arquivo"] == "arquivos/a1.jpg"
    assert registro["lancado_por"] == "Fábio"


def test_cadastrar_um_centro_de_custo_novo_pelo_bot(bot):
    _receber(bot, _foto(), _texto("peças do trator"), _clique("cc:novo"))
    assert "nome do novo centro" in bot.telegram.ultima()["text"]
    _receber(bot, _texto("Manutenção de máquinas"))
    assert "Manutenção de máquinas" in bot.lista_centros
    assert bot.listar()[0]["dados"]["centro_custo"] == "Manutenção de máquinas"


def test_digitar_o_nome_do_centro_tambem_funciona(bot):
    _receber(bot, _foto(), _texto("cimento"), _texto("obras"))
    assert bot.listar()[0]["dados"]["centro_custo"] == "Obras"

    _receber(bot, _foto(arquivo="f2"), _texto("lanche"), _texto("Cozinha"))
    assert "Não achei" in bot.telegram.ultima()["text"]
    _receber(bot, _clique("cc:criar"))
    assert "Cozinha" in bot.lista_centros and bot.contagem() == 2


def test_com_muitos_centros_o_bot_avisa_que_da_para_digitar_o_nome(bot):
    """Só cabem 40 botões e os centros mais novos ficam no fim: a pergunta diz que há mais, em vez de esconder."""
    bot.lista_centros.extend(f"Obra {i}" for i in range(1, 51))
    _receber(bot, _foto(), _texto("cimento"))
    assert len(bot.telegram.botoes()) == 41 and "Há mais 13" in bot.telegram.ultima()["text"]
    _receber(bot, _texto("obra 50"))
    assert bot.listar()[0]["dados"]["centro_custo"] == "Obra 50"


def test_botao_de_uma_conversa_antiga_nao_responde_pela_atual(bot):
    _receber(bot, _foto(), _texto("gasolina"))
    antigo = next(b["callback_data"] for b in bot.telegram.botoes() if b["text"] == "Obras")
    _receber(bot, _foto(arquivo="f2"), _texto("lanche"))  # mandou outro cupom antes de escolher o centro do primeiro
    _receber(bot, _clique(antigo))  # tocou no botão da pergunta do primeiro
    assert {i["dados"]["descricao"]: i["dados"]["centro_custo"] for i in bot.listar()} == {"gasolina": "", "lanche": ""}


def test_comprovante_descartado_pode_ser_mandado_de_novo(bot):
    _receber(bot, _foto(), _texto("gasolina"), _clique("cc:1"))
    assert bot.descartar(bot.listar()[0]["id"])
    _receber(bot, _foto())
    assert "Onde foi gasto?" in bot.telegram.ultima()["text"]  # recebeu de novo e começou a conversa


def test_pergunta_o_valor_quando_nao_consegue_ler(bot):
    bot.ler = lambda dados, nome: {"valor": None, "local": ""}
    _receber(bot, _foto())
    assert "Qual foi o valor?" in bot.telegram.ultima()["text"]
    _receber(bot, _texto("quarenta"))
    assert "Não entendi o valor" in bot.telegram.ultima()["text"]
    _receber(bot, _texto("45,90"))
    assert "Onde foi gasto?" in bot.telegram.ultima()["text"]
    assert bot.listar()[0]["dados"]["valor"] == 45.9


def test_quem_nao_esta_nos_outros_bots_e_recusado(bot):
    _receber(bot, _foto(chat="999"))
    assert "Só usa quem já está cadastrado" in bot.telegram.ultima()["text"]
    assert bot.listar() == []


def test_cancelar_desiste_do_gasto(bot):
    _receber(bot, _foto(), _texto("/cancelar"))
    assert "cancelei" in bot.telegram.ultima()["text"]
    assert bot.listar() == []


def test_a_mesma_foto_nao_entra_duas_vezes(bot):
    _receber(bot, _foto())
    _receber(bot, _foto())
    assert "já tinha sido enviado" in bot.telegram.ultima()["text"]
    assert len(bot.listar()) == 1


# --------------------------------------------------------------------------- API


def test_api_do_caixa_e_gastos_em_dinheiro():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as cliente:
        criada = cliente.post("/api/caixa", json={"movimento": "Saída", "valor": 179.70, "data": "2026-09-21",
                                                  "descricao": "gasolina", "local": "Posto São Jorge",
                                                  "centro_custo": "Combustível e Veículos"})
        assert criada.status_code == 201, criada.text
        cliente.post("/api/caixa", json={"movimento": "Entrada", "valor": 500, "data": "2026-09-21",
                                         "descricao": "Pedido 7043"})
        assert cliente.post("/api/caixa", json={"movimento": "Entrada", "valor": 0}).status_code == 422

        resumo = cliente.get("/api/caixa?periodo=semana&data=2026-09-22").json()
        assert resumo["entradas"]["total"] == 500 and resumo["saidas"]["total"] == 179.7
        assert resumo["periodo"]["inicio"] == "2026-09-21" and resumo["saldo_periodo"] == 320.3

        excel = cliente.get("/api/caixa/relatorio/arquivo?periodo=mes&data=2026-09-22")
        assert excel.status_code == 200 and excel.content[:2] == b"PK"

        gastos = cliente.get("/api/gastos?tipo=dinheiro").json()
        assert gastos["total_dinheiro"] == 179.7 and gastos["total"] == 179.7
        centros = {c["nome"]: c for c in cliente.get("/api/centros").json()["centros"]}
        assert centros["Combustível e Veículos"]["dinheiro"] == 1

        id_ = criada.json()["id"]
        assert cliente.post(f"/api/caixa/{id_}/cancelar").json()["status"] == "Cancelado"
        assert cliente.get("/api/caixa?periodo=semana&data=2026-09-22").json()["saidas"]["total"] == 0
        assert cliente.get(f"/api/caixa/{id_}/historico").json()["eventos"][0]["acao"] == "Cancelamento"


def test_dois_cliques_em_lancar_lancam_uma_vez_so(bot, monkeypatch):
    import threading

    _receber(bot, _foto(), _texto("gasolina"), _clique("cc:1"))
    item = bot.listar()[0]
    gravando, liberar = threading.Event(), threading.Event()
    lancar = servico.lancar

    def lancar_devagar(*args, **kwargs):
        gravando.set()
        liberar.wait(5)
        return lancar(*args, **kwargs)

    monkeypatch.setattr(servico, "lancar", lancar_devagar)
    primeiro = threading.Thread(target=bot.confirmar, args=(item["id"], {}, "Fábio"))
    primeiro.start()
    assert gravando.wait(5)
    with pytest.raises(servico.ErroCaixa):  # o segundo clique chega enquanto o primeiro grava
        bot.confirmar(item["id"], {}, "Fábio")
    liberar.set()
    primeiro.join(5)
    with pytest.raises(servico.ErroCaixa):  # e depois de lançado também não lança de novo
        bot.confirmar(item["id"], {}, "Fábio")
    assert len(contexto.repositorio_caixa.listar()) == 1


# --------------------------------------------------------------------------- tipos: venda, reforço, gasto, depósito e retirada


def _lancar(movimento, tipo, valor, dia=date(2026, 9, 21), **extra):
    return servico.lancar({"movimento": movimento, "tipo": tipo, "valor": valor, "data": dia, **extra}, "Fábio")


def test_tipos_mexem_no_saldo_mas_so_venda_e_venda_e_so_gasto_e_gasto():
    _entrada(1850, date(2026, 9, 21))  # sem tipo: venda
    _lancar("Entrada", "reforço", 500, descricao="Saque no Bradesco")  # sem acento e abreviado também vale
    _saida(180.5, date(2026, 9, 21))  # sem tipo: gasto
    deposito = _lancar("Saída", "Depósito", 1000, descricao="Depósito no Bradesco", centro_custo="Administrativo")
    _lancar("Saída", "Retirada", 200, pessoa="Fábio", descricao="retirada do sócio")
    _lancar("Saída", "Retirada", 100, pessoa="Almir")

    assert deposito["tipo"] == "Depósito" and deposito["centro_custo"] == ""  # só o gasto tem centro de custo
    r = servico.resumo("dia", date(2026, 9, 21))
    t = {tipo: bloco["total"] for tipo, bloco in r["por_tipo"].items()}
    assert t == {"Venda": 1850, "Reforço de caixa": 500, "Gasto": 180.5, "Depósito": 1000, "Retirada": 300}
    assert r["vendas"]["total"] == 1850 and r["gastos"]["total"] == 180.5
    assert r["entradas"]["total"] == 2350 and r["saidas"]["total"] == 1480.5
    assert r["saldo_caixa"] == round(2350 - 1480.5, 2)
    assert [c["nome"] for c in r["por_centro"]] == ["Combustível e Veículos"]  # depósito não é gasto
    assert {x["tipo"] for x in r["lancamentos"]} == {"Venda", "Reforço de caixa", "Gasto", "Depósito", "Retirada"}
    # na análise de Gastos e no fechamento do mês, só o gasto
    assert [g["valor"] for g in servico.saidas_para_gastos()] == [180.5]


def test_tipo_tem_de_combinar_com_o_movimento_e_retirada_diz_quem():
    with pytest.raises(servico.ErroCaixa, match="Tipo inválido para uma entrada"):
        _lancar("Entrada", "Gasto", 10)
    with pytest.raises(servico.ErroCaixa, match="quem retirou ou para quê"):
        _lancar("Saída", "Retirada", 10)
    venda = _entrada(300, date(2026, 9, 21))
    assert venda["tipo"] == "Venda"
    # virou saída sem dizer o tipo: passa a ser gasto; depois, depósito
    assert servico.atualizar(venda["id"], {"movimento": "Saída"})["tipo"] == "Gasto"
    assert servico.atualizar(venda["id"], {"tipo": "depósito"})["tipo"] == "Depósito"
    with pytest.raises(servico.ErroCaixa, match="Tipo inválido para uma saída"):
        servico.atualizar(venda["id"], {"tipo": "Venda"})
    retirada = _lancar("Saída", "Retirada", 30, pessoa="Almir")
    with pytest.raises(servico.ErroCaixa, match="quem retirou"):  # apagar o nome na edição também não pode
        servico.atualizar(retirada["id"], {"pessoa": ""})


def test_lancamento_antigo_sem_tipo_vale_venda_ou_gasto(banco):
    banco.adicionar_lote([{"movimento": "Entrada", "valor": 100, "data": date(2026, 9, 21)},
                          {"movimento": "Saída", "valor": 40, "data": date(2026, 9, 21)}], "caixa")
    r = servico.resumo("dia", date(2026, 9, 21))
    assert r["vendas"]["total"] == 100 and r["gastos"]["total"] == 40


# --------------------------------------------------------------------------- contagem das cédulas e moedas


def test_contagem_soma_cedulas_e_moedas_e_compara_com_o_saldo():
    hoje = date.today()
    _entrada(500, hoje)
    _saida(42.25, hoje)  # o caixa devia ter R$ 457,75
    contagem = servico.contar({"c200": 2, "c50": 1, "c10": 1, "m50": 1, "m25": 1, "m5": 0, "pessoa": "Almir"}, "Fábio")
    assert contagem["valor"] == 460.75 and contagem["esperado"] == 457.75
    assert contagem["diferenca"] == 3.0 and contagem["situacao"] == "sobrou" and contagem["hora"]
    falta = servico.contar({"c200": 2, "c50": 1, "c5": 1, "m50": 1, "m25": 1})
    assert falta["valor"] == 455.75 and falta["diferenca"] == -2.0 and falta["situacao"] == "faltou"
    bateu = servico.contar({"c200": 2, "c50": 1, "c5": 1, "c2": 1, "m50": 1, "m25": 1})
    assert bateu["situacao"] == "bateu"

    r = servico.resumo("dia", hoje)
    assert [c["id"] for c in r["contagens"]][0] == bateu["id"] and len(r["contagens"]) == 3
    assert servico.cancelar_contagem(bateu["id"])["status"] == "Cancelada"
    assert [c["id"] for c in servico.contagens(hoje, hoje)] == [falta["id"], contagem["id"]]
    assert servico.saldo_ate(hoje) == 457.75  # contar não mexe no saldo


@pytest.mark.parametrize("dados, trecho", [
    ({"c100": -1}, "Quantidade fora do normal"), ({"m50": "dois"}, "Quantidade inválida"),
    ({"c10": 1, "data": "2999-01-01"}, "ainda não chegou"), ({"c10": 1, "hora": "25:00"}, "Hora inválida"),
])
def test_contagem_errada_e_recusada(dados, trecho):
    with pytest.raises(servico.ErroCaixa, match=trecho):
        servico.contar(dados)


# --------------------------------------------------------------------------- resumo do dia no Telegram


def test_texto_do_resumo_do_dia():
    dia = date(2026, 9, 21)
    _entrada(1850, dia)
    _lancar("Entrada", "Reforço de caixa", 500, dia, descricao="saque")
    _saida(180.5, dia, local="Restaurante")
    _lancar("Saída", "Depósito", 1000, dia, descricao="Bradesco")
    _lancar("Saída", "Retirada", 200, dia, pessoa="Fábio")
    texto = servico.texto_resumo_dia(dia)
    for trecho in ("Caixa de 21/09/2026 (seg)", "Vendas: <b>R$ 1.850,00</b> (1)", "Reforço de caixa: <b>R$ 500,00</b>",
                   "Gastos: <b>R$ 180,50</b> (1)", "Depósitos: <b>R$ 1.000,00</b>", "Retiradas: <b>R$ 200,00</b> (1) — Fábio",
                   "Saldo em caixa: R$ 969,50", "Ninguém contou o caixa", "Maiores gastos: Restaurante R$ 180,50"):
        assert trecho in texto, trecho
    servico.contar({"c200": 4, "c100": 1, "c50": 1, "c10": 1, "c5": 1, "m25": 1, "data": dia, "hora": "17:40"})
    assert "Contagem das 17:40: R$ 965,25 — ⚠️ faltaram R$ 4,25 (o sistema esperava R$ 969,50)" in servico.texto_resumo_dia(dia)


def test_resumo_diario_sai_uma_vez_depois_da_hora_e_tenta_de_novo_se_o_telegram_recusar(bot):
    with pytest.raises(ValueError, match="quem recebe"):
        bot.configurar({"resumo_diario": True})
    with pytest.raises(ValueError, match="Hora do resumo"):
        bot.configurar({"hora_resumo": "18h"})
    bot.configurar({"resumo_diario": True, "hora_resumo": "18:00", "destinos": ["111", "x", "222", "111"]})
    assert bot.config_publica()["destinos"] == ["111", "222"]
    _entrada(300, date(2026, 9, 21))

    assert bot.resumo_devido(datetime(2026, 9, 21, 17, 59)) is None
    assert bot.resumo_devido(datetime(2026, 9, 21, 18, 0)) == date(2026, 9, 21)
    assert bot.enviar_resumo(datetime(2026, 9, 21, 18, 0)) == 2
    assert {m["chat_id"] for m in bot.telegram.enviadas} == {"111", "222"}
    assert "Vendas: <b>R$ 300,00</b>" in bot.telegram.ultima()["text"]
    assert bot.enviar_resumo(datetime(2026, 9, 21, 22, 0)) == 0  # já foi hoje
    assert bot.resumo_devido(datetime(2026, 9, 22, 18, 30)) == date(2026, 9, 22)

    def recusar(token, metodo, dados=None):
        raise canais.ErroCanal("bot bloqueado")

    bot_telegram = canais._telegram
    canais._telegram = recusar
    try:
        assert bot.enviar_resumo(datetime(2026, 9, 22, 18, 30)) == 0
    finally:
        canais._telegram = bot_telegram
    assert bot.resumo_devido(datetime(2026, 9, 22, 18, 31)) == date(2026, 9, 22)  # continua devido
    assert bot.enviar_resumo(datetime(2026, 9, 22, 18, 31)) == 0  # mas espera 10 minutos para tentar de novo
    assert bot.enviar_resumo(datetime(2026, 9, 22, 18, 41)) == 2


def test_comando_resumo_mostra_o_dia(bot):
    _entrada(250, date.today())
    _receber(bot, _texto("/resumo"))
    texto = bot.telegram.ultima()["text"]
    assert "Vendas: <b>R$ 250,00</b>" in texto and "Saldo em caixa" in texto and "vendas R$ 250,00" in texto


def test_api_dos_tipos_da_contagem_e_do_resumo(bot, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    monkeypatch.setattr(contexto, "caixa_bot", bot)
    with TestClient(app) as cliente:
        deposito = cliente.post("/api/caixa", json={"movimento": "Saída", "tipo": "Depósito", "valor": 100,
                                                    "data": date.today().isoformat(), "descricao": "Bradesco"})
        assert deposito.status_code == 201 and deposito.json()["tipo"] == "Depósito"
        assert cliente.post("/api/caixa", json={"movimento": "Entrada", "tipo": "Gasto", "valor": 5}).status_code == 422
        cliente.post("/api/caixa", json={"movimento": "Entrada", "valor": 400, "data": date.today().isoformat()})

        contagem = cliente.post("/api/caixa/contagens", json={"c100": 3, "m50": 2, "pessoa": "Almir"})
        assert contagem.status_code == 201, contagem.text
        assert contagem.json()["valor"] == 301 and contagem.json()["diferenca"] == 1 and contagem.json()["situacao"] == "sobrou"
        assert cliente.post("/api/caixa/contagens", json={"c100": -2}).status_code == 422
        hoje = cliente.get("/api/caixa", params={"periodo": "dia"}).json()
        assert hoje["por_tipo"]["Depósito"]["total"] == 100 and hoje["contagens"][0]["valor"] == 301
        assert len(hoje["denominacoes"]) == 12 and hoje["denominacoes"][0] == {"chave": "c200", "rotulo": "R$ 200",
                                                                                "valor": 200, "moeda": False}
        assert cliente.get("/api/caixa/contagens").json()["contagens"][0]["pessoa"] == "Almir"
        cancelada = cliente.post(f"/api/caixa/contagens/{contagem.json()['id']}/cancelar")
        assert cancelada.json()["status"] == "Cancelada" and cliente.get("/api/caixa/contagens").json()["contagens"] == []

        assert cliente.post("/api/caixa/bot/resumo").status_code == 422  # ninguém escolhido para receber
        bot.configurar({"destinos": ["222"]})
        assert cliente.post("/api/caixa/bot/resumo").json() == {"enviados": 1}
        assert "Depósitos: <b>R$ 100,00</b>" in bot.telegram.ultima()["text"]
        excel = cliente.get("/api/caixa/relatorio/arquivo", params={"periodo": "dia"})
        assert excel.status_code == 200 and excel.content[:2] == b"PK"
