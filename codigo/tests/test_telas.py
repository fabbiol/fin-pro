"""Testes das telas no navegador (Playwright + Edge já instalado no Windows).

Sobem o sistema numa porta livre, com dados temporários, e conferem os caminhos principais:
abrir todas as telas sem erro no console, ler um boleto, dar baixa por comprovante e ver o fechamento.

Se o Playwright ou o Edge não estiverem disponíveis, os testes são pulados (o restante da suíte continua valendo).
"""

import os
import socket
import subprocess
import sys
import tempfile
import time
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
TOKEN_OPERACOES = "token-dos-testes-de-tela"  # a Operações manda as notas das Transferências com este token
pytest.importorskip("playwright", reason="Playwright não instalado")
from playwright.sync_api import sync_playwright  # noqa: E402

from gerar_boleto_exemplo import gerar_pdf  # noqa: E402


def _porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def sistema():
    """Sobe o Fin Pro com uma pasta de dados vazia e devolve (url, pasta)."""
    pasta = Path(tempfile.mkdtemp(prefix="leitor-telas-"))
    porta = _porta_livre()
    ambiente = {**os.environ, "LEITOR_DADOS_DIR": str(pasta), "LEITOR_PORT": str(porta),
                "LEITOR_NOTIFICACOES_AUTOMATICAS": "0", "LEITOR_BACKUP_AUTOMATICO": "0", "LEITOR_ABRIR_NAVEGADOR": "0",
                "OPERACOES_TOKEN": TOKEN_OPERACOES}
    processo = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(porta)],
                                cwd=RAIZ, env=ambiente, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{porta}"
    for _ in range(120):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", porta)) == 0:
                break
        time.sleep(0.5)
    else:
        processo.terminate()
        pytest.fail("o servidor não subiu")
    yield url, pasta
    processo.terminate()
    processo.wait(timeout=30)


@pytest.fixture(scope="module")
def pagina(sistema):
    url, _ = sistema
    try:
        navegador = sync_playwright().start()
    except Exception as exc:  # pragma: no cover
        pytest.skip(f"Playwright indisponível: {exc}")
    try:
        edge = navegador.chromium.launch(channel="msedge")
    except Exception as exc:  # pragma: no cover
        navegador.stop()
        pytest.skip(f"Microsoft Edge indisponível: {exc}")
    pagina = edge.new_page(viewport={"width": 1400, "height": 1000})
    pagina.erros = []
    pagina.on("console", lambda m: pagina.erros.append(m.text) if m.type == "error" else None)
    pagina.on("pageerror", lambda e: pagina.erros.append(str(e)))
    pagina.goto(url, wait_until="networkidle")
    yield pagina
    edge.close()
    navegador.stop()


def _texto(pagina, seletor: str) -> str:
    """Texto da tela com o espaço fixo do "R$ 1,00" trocado por espaço normal (facilita as comparações)."""
    return pagina.inner_text(seletor).replace(" ", " ")


def _ir(pagina, rota: str):
    pagina.evaluate("(r) => { location.hash = r; }", f"#/{rota}")
    pagina.wait_for_timeout(900)


def test_todas_as_telas_abrem_sem_erro(pagina):
    telas = {
        "painel": "Nenhum boleto lançado ainda", "ler": "Arraste os boletos", "boletos": "Exportar", "pix": "Novo pagamento Pix",
        "gastos": "Análise de gastos", "notificacoes": "Avisos de vencimento", "config?aba=geral": "Recursos de leitura",
        "config?aba=usuarios": "Usuários do escritório", "config?aba=integracoes": "Backup fora do computador",
        "config?aba=saude": "Banco de dados e planilha", "empresas?aba=fechamentos": "Falta receber",
        "empresas?aba=cheques": "Em carteira", "empresas?aba=bot": "Bot de notas fiscais",
        "comprovantes": "Baixar comprovantes", "comprovantes?tipo=cheque": "Pagos sem comprovante",
        "caixa": "Saldo em caixa", "caixa?aba=relatorios": "Onde mais se gastou", "caixa?aba=conferencia": "Nada para revisar",
        "caixa?aba=bot": "Bot do caixa",
        "diesel": "Saldo do diesel", "diesel?aba=maquinas": "Nenhuma máquina cadastrada",
        "diesel?aba=relatorios": "Relatório semanal", "diesel?aba=conferencia": "Nada para conferir",
        "diesel?aba=bot": "Quem escolhe a máquina", "transferencias": "Valor somado",
        "funcionarios": "Comece enviando os holerites", "funcionarios?aba=holerites": "Envie os holerites",
        "funcionarios?aba=ferias": "Nenhum funcionário no cadastro", "funcionarios?aba=decimo": "Ninguém no cadastro em",
        "funcionarios?aba=horas": "Cadastre os funcionários primeiro", "funcionarios?aba=cadastro": "Ninguém no cadastro ainda",
    }
    for rota, texto in telas.items():
        _ir(pagina, rota)
        assert texto in _texto(pagina, "#view"), f"a tela {rota} não mostrou “{texto}”"
    assert not pagina.erros, pagina.erros


def test_ler_boleto_lancar_e_dar_baixa_por_comprovante(pagina, sistema, tmp_path_factory):
    from app.boleto.codigo import formatar_linha
    from test_comprovante import ITAU, _pdf

    url, _ = sistema
    pasta = tmp_path_factory.mktemp("arquivos")
    vencimento = date.today() - timedelta(days=3)
    caminho = pasta / "boleto.pdf"
    linha = gerar_pdf(caminho, beneficiario="CLA AUTO PECAS MIRASSOL LTDA", cnpj="12.345.678/0001-95", documento="NF-1",
                      vencimento=vencimento, valor=Decimal("270.35"))

    _ir(pagina, "ler")
    pagina.set_input_files("#entrada-arquivos", str(caminho))
    pagina.wait_for_selector("[data-acao=lancar]", timeout=60_000)
    assert pagina.locator("[data-campo=beneficiario]").first.input_value() == "CLA AUTO PECAS MIRASSOL LTDA"
    pagina.click("[data-acao=lancar]")
    pagina.wait_for_selector("text=Lançado na planilha", timeout=20_000)

    comprovante = pasta / "comprovante.pdf"
    texto = ITAU.replace("R$ 5,40", "R$ 8,10").replace("R$ 275,75", "R$ 278,45").format(
        linha=formatar_linha(linha), vencimento=f"{vencimento:%d/%m/%Y}", pagamento=f"{date.today():%d/%m/%Y}")
    comprovante.write_bytes(_pdf(texto))
    pagina.set_input_files("#entrada-arquivos", str(comprovante))
    pagina.wait_for_selector("text=Pagamento registrado", timeout=60_000)
    assert "juros/multa R$ 8,10" in _texto(pagina, "#lista-fila")

    _ir(pagina, "boletos")
    linhas = _texto(pagina, "#tabela")
    assert "CLA AUTO PECAS" in linhas and "Pago" in linhas

    _ir(pagina, f"gastos?aba=fechamento")
    pagina.wait_for_selector("text=Juros e multas", timeout=20_000)
    resumo = _texto(pagina, "#f-resultado")
    assert "R$ 278,45" in resumo and "R$ 8,10" in resumo
    assert not pagina.erros, pagina.erros


def test_painel_mostra_previsao_e_vencidos(pagina):
    pagina.evaluate("""async () => {
      const venc = new Date(Date.now() - 5 * 86400000).toISOString().slice(0, 10);
      await fetch("/api/boletos", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ beneficiario: "Fornecedor Atrasado", valor: 1500, vencimento: venc, ignorar_validacao: true }) });
      await fetch("/api/pix", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tipo_chave: "email", chave: "a@b.com", valor: 250, recebedor: "Pix Atrasado", vencimento: venc }) });
    }""")
    _ir(pagina, "boletos")
    _ir(pagina, "painel")
    texto = _texto(pagina, "#view")
    assert "Previsão de saídas" in texto and "Vencidos (2)" in texto and "Pix Atrasado" in texto
    assert "1 boleto e 1 Pix em atraso" in texto and "R$ 1.750,00" in texto
    pagina.click(".prev-linha.atraso")
    pagina.wait_for_selector(".modal", timeout=10_000)
    assert "Fornecedor Atrasado" in _texto(pagina, ".modal")
    pagina.keyboard.press("Escape")
    assert not pagina.erros, pagina.erros


def test_empresas_importa_o_print_do_fechamento_e_da_baixa(pagina, sistema, tmp_path_factory):
    """Parte 5 do módulo Empresas: começar a operar com o fechamento que já estava em andamento."""
    from test_empresas_bot import _pdf
    from test_empresas_leitura import PRINT_FECHAMENTO

    pagina.evaluate("""async () => {
      await fetch("/api/empresas", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ nome: "Imapal", cnpj: "12.345.678/0001-95" }) });
      await fetch("/api/empresas/config", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ minha_empresa: { nome: "Prospera Industria E Serviços LTDA", cnpj: "03.880.985/0001-85" } }) });
    }""")
    caminho = tmp_path_factory.mktemp("empresas") / "print-fechamento.pdf"
    caminho.write_bytes(_pdf(PRINT_FECHAMENTO))

    _ir(pagina, "empresas?aba=conferencia")
    pagina.set_input_files("#emp-arquivo", str(caminho))
    pagina.wait_for_selector("text=Importar fechamento já em andamento", timeout=60_000)
    assert "R$ 9.528,00" in _texto(pagina, ".modal")
    pagina.select_option(".modal #if-empresa", "Imapal")
    pagina.click(".modal [data-salvar]")
    pagina.wait_for_selector("text=linha(s) importada(s)", timeout=20_000)

    pagina.wait_for_selector(".tabela-fechamento", timeout=20_000)  # abre sozinho no fechamento importado
    fechamento = _texto(pagina, "#emp-fechamento")
    assert "Prospera Industria E Serviços LTDA 03.880.985/0001-85" in fechamento
    assert "agosto de 2026" in fechamento
    assert "Fechamento Imapal" in fechamento and "6859" in fechamento and "Brita 01" in fechamento
    assert "R$ 9.528,00" in fechamento

    # comprovante de Pix recebido: baixa automática da NF citada
    pagina.evaluate("""async () => {
      await fetch("/api/recebimentos", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ empresa: "Imapal", forma: "Pix", valor: 1905.6, notas: "6859" }) });
    }""")
    _ir(pagina, "empresas?aba=notas")  # sai e volta para a tela desenhar de novo
    _ir(pagina, "empresas?aba=fechamentos&empresa=1&competencia=2026-08")
    pagina.wait_for_selector(".tabela-fechamento", timeout=20_000)
    resumo = _texto(pagina, ".fechamento-resumo")
    assert "R$ 1.905,60" in resumo and "R$ 7.622,40" in resumo  # já recebido e o que falta
    assert not pagina.erros, pagina.erros


def test_transferencias_junta_a_nota_que_chegou_depois(pagina, tmp_path_factory):
    """O cliente pagou duas notas de uma vez, mas a segunda chegou depois de o pagamento estar ligado à primeira."""
    from test_transferencias import _pdf_texto

    comprovante = tmp_path_factory.mktemp("transferencias") / "comprovante.pdf"
    comprovante.write_bytes(_pdf_texto("Comprovante de transferência\nPix enviado\n24/11/2026 - 08:40:12\nValor\nR$ 2.000,00\n"
                                       "ID da transação: E00000000202611240840s0000000001"))
    enviar = """async ([origem, nota, valor, token]) => {
      const dados = new FormData();
      Object.entries({ origem_id: origem, nota, valor, empresa: "Construtora Exemplo Ltda", documento: "98765432000110",
                       forma: "pix", emitida_em: "2026-11-24 09:00:00" }).forEach(([k, v]) => dados.append(k, v));
      const resposta = await fetch("/api/integracao/operacoes/notas", { method: "POST", body: dados,
                                                                       headers: { Authorization: `Bearer ${token}` } });
      return resposta.status;
    }"""
    nota_aguardando = 'input[data-marcar]:not([data-marcar="todos"])'
    assert pagina.evaluate(enviar, ["7001", "7400", "1200.00", TOKEN_OPERACOES]) == 201
    _ir(pagina, "painel")  # sai e volta para a tela desenhar de novo
    _ir(pagina, "transferencias")
    pagina.check(nota_aguardando)
    pagina.click("[data-acao=ligar]")
    pagina.set_input_files(".modal [data-lp-arquivo]", str(comprovante))
    pagina.wait_for_selector(".modal [data-lp-conta] .alerta", timeout=60_000)
    assert "pagou a mais" in _texto(pagina, ".modal [data-lp-conta]")
    pagina.click(".modal [data-lp-confirmar]")
    pagina.wait_for_selector("text=Pagamento ligado", timeout=20_000)

    # a segunda nota chega depois: entra no mesmo pagamento, sem ligar o comprovante de novo
    assert pagina.evaluate(enviar, ["7002", "7401", "800.00", TOKEN_OPERACOES]) == 201
    _ir(pagina, "painel")
    _ir(pagina, "transferencias")
    pagina.check(nota_aguardando)
    pagina.click("[data-acao=juntar]")
    pagina.wait_for_selector(".modal .jp-opcao", timeout=20_000)
    assert "Sobra R$ 800,00 · bate" in _texto(pagina, ".modal .jp-opcao")
    pagina.check(".modal .jp-opcao input")
    assert "bate com o valor pago (R$ 2.000,00)" in _texto(pagina, ".modal [data-jp-conta]")
    pagina.click(".modal [data-jp-confirmar]")
    pagina.wait_for_selector("text=juntada ao pagamento", timeout=20_000)
    pagina.wait_for_selector("text=Junto com a nota 7401", timeout=20_000)
    tabela = _texto(pagina, "#t-tabela")
    assert "Junto com a nota 7400" in tabela and "Aguardando pagamento" not in tabela
    assert not pagina.erros, pagina.erros


def test_caixa_mostra_os_tipos_e_conta_as_cedulas_e_moedas(pagina):
    """Venda e depósito aparecem separados nos cartões; a contagem compara com o saldo e mostra a falta."""
    pagina.evaluate("""async (hoje) => {
      for (const corpo of [{ movimento: "Entrada", tipo: "Venda", valor: 640, descricao: "Pedido 7522", data: hoje },
                           { movimento: "Saída", tipo: "Depósito", valor: 100, descricao: "Bradesco", data: hoje }])
        await fetch("/api/caixa", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo) });
    }""", date.today().isoformat())
    _ir(pagina, "painel")
    _ir(pagina, "caixa?aba=movimento")
    pagina.click('[data-periodo="dia"]')
    pagina.wait_for_selector(".caixa-contagem", timeout=20_000)
    cartoes = _texto(pagina, ".caixa-kpis")
    assert "vendas R$ 640,00" in cartoes and "depósitos R$ 100,00" in cartoes
    pagina.click('[data-acao="contar-caixa"]')
    pagina.fill('.modal [name="c100"]', "5")
    pagina.fill('.modal [name="m50"]', "4")  # R$ 502,00 contados; o sistema espera R$ 540,00
    pagina.wait_for_function("() => /espera/.test(document.querySelector('.modal [data-ct-conta]').textContent)")
    assert "faltam R$ 38,00" in _texto(pagina, ".modal [data-ct-conta]")
    pagina.click(".modal [data-salvar]")
    pagina.wait_for_selector("text=Contagem salva", timeout=20_000)
    pagina.wait_for_selector(".caixa-contagem .chip.erro", timeout=20_000)
    assert "faltaram R$ 38,00" in _texto(pagina, ".caixa-contagem")
    assert not pagina.erros, pagina.erros


def _opcoes(pagina, seletor: str) -> list[str]:
    return [texto.strip() for texto in pagina.locator(f"{seletor} option").all_inner_texts()]


def test_centro_de_custo_criado_no_caixa_fica_no_lancamento(pagina):
    """O campo do Caixa ficava em "+ Novo centro de custo…" e o gasto era gravado sem o nome do centro."""
    _ir(pagina, "painel")
    _ir(pagina, "caixa?aba=movimento")
    pagina.click('[data-acao="nova-saida"]')
    pagina.select_option("#cx-centro", "__novo__")
    pagina.fill("#pedir-texto", "Britador Novo")
    pagina.locator(".modal").last.locator("[data-confirmar]").click()
    pagina.wait_for_function("() => document.querySelector('#cx-centro').value === 'Britador Novo'", timeout=20_000)
    pagina.fill("#cx-valor", "50,00")
    pagina.fill("#cx-descricao", "Correia")
    pagina.click(".modal [data-salvar]")
    pagina.wait_for_selector("#caixa-conteudo .tag-centro:has-text('Britador Novo')", timeout=20_000)
    _ir(pagina, "gastos?aba=centros")
    centros = _texto(pagina, "#gastos-conteudo")
    assert "Britador Novo" in centros and "__novo__" not in centros
    assert not pagina.erros, pagina.erros


def test_centro_de_custo_criado_em_outro_aparelho_aparece_sem_atualizar_a_pagina(pagina, sistema):
    """Criado no celular, por outra pessoa ou pelo bot: aparece ao voltar para a janela e ao abrir cada tela."""
    url, _ = sistema
    campo = "#pix-formulario select[name=centro_custo]"
    _ir(pagina, "pix")
    pagina.select_option(campo, "Obras")
    pagina.fill("#pix-formulario [name=recebedor]", "João Frete")
    assert pagina.request.post(f"{url}/api/centros", data={"nome": "Obra do Celular"}).status == 201
    assert "Obra do Celular" not in _opcoes(pagina, campo)
    pagina.evaluate("window.dispatchEvent(new Event('focus'))")  # voltou para a janela, com o formulário já aberto
    pagina.wait_for_function("(c) => [...document.querySelector(c).options].some((o) => o.value === 'Obra do Celular')",
                             arg=campo, timeout=20_000)
    assert "Obra do Celular" in _opcoes(pagina, "#p-centro")
    assert pagina.input_value(campo) == "Obras" and pagina.input_value("#pix-formulario [name=recebedor]") == "João Frete"

    assert pagina.request.post(f"{url}/api/centros", data={"nome": "Obra do Bot"}).status == 201
    for rota, seletor in (("boletos", "#f-centro"), ("comprovantes", "#c-centro"), ("pix", campo)):
        _ir(pagina, rota)
        assert "Obra do Bot" in _opcoes(pagina, seletor), f"não apareceu em {rota}"
    assert not pagina.erros, pagina.erros


def test_funcionarios_le_a_folha_guarda_e_marca_o_pagamento(pagina, tmp_path_factory):
    """Um PDF com três pessoas: cada uma vira um holerite, entra no cadastro e só o total, sem nomes, vai para Gastos."""
    from app.employees.base import month_name
    from payslip_samples import JOAO, MARIA, PEDRO, THIRTEENTH_FINAL, THIRTEENTH_FIRST, everyone

    hoje = date.today()
    arquivo = tmp_path_factory.mktemp("holerites") / "folha.pdf"
    arquivo.write_bytes(everyone([MARIA, JOAO, PEDRO], month=month_name(f"{hoje:%Y-%m}").replace(" de ", "/").capitalize()))
    _ir(pagina, "funcionarios?aba=holerites")
    pagina.set_input_files("[data-mudar=enviar-holerites]", str(arquivo))
    pagina.wait_for_selector("[data-rascunho]", timeout=60_000)
    assert "3 holerites · R$ 6.831,81" in _texto(pagina, "#rh-total-rascunhos")
    pagina.click("#rh-guardar")
    pagina.wait_for_selector("#rh-lista tbody tr", timeout=20_000)
    assert pagina.locator("#rh-lista tbody tr").count() == 3
    lista = _texto(pagina, "#rh-lista")
    assert all(pessoa["role"] in lista for pessoa in (MARIA, JOAO, PEDRO))  # a função, embaixo do nome

    pagina.locator("[data-acao=pagar-holerite]").first.click()
    pagina.fill("#rh-dia-pago", hoje.isoformat())
    pagina.click(".modal [data-salvar]")
    pagina.wait_for_selector("#rh-lista tbody .chip.ok", timeout=20_000)
    _ir(pagina, "funcionarios?aba=cadastro")
    cadastro = _texto(pagina, "#rh-cadastro")
    assert all(pessoa["name"] in cadastro and pessoa["cpf"] in cadastro for pessoa in (MARIA, JOAO, PEDRO))

    # os recibos do 13º não trazem o CPF: a pessoa vem pelo nome, e a tela mostra a conta como no papel
    ano = hoje.year - 1  # em janeiro, novembro e dezembro deste ano ainda estão longe, e o sistema recusa holerite desses meses
    recibos = {"adiantamento.pdf": (THIRTEENTH_FIRST, "Novembro"), "final.pdf": (THIRTEENTH_FINAL, "Dezembro")}
    for nome, (modelo, mes) in recibos.items():
        (arquivo.parent / nome).write_bytes(everyone([MARIA], **{**modelo, "month": f"{mes}/{ano}"}))
    _ir(pagina, "funcionarios?aba=holerites")
    pagina.set_input_files("[data-mudar=enviar-holerites]", [str(arquivo.parent / nome) for nome in recibos])
    pagina.wait_for_function("document.querySelectorAll('[data-rascunho]').length === 2", timeout=60_000)
    assert pagina.locator("[data-rascunho] [data-campo=person] option:checked").all_inner_texts() == [f"{MARIA['name']} · {MARIA['role']}"] * 2
    pagina.click("#rh-guardar")
    pagina.wait_for_selector(".toast >> text=2 holerites guardados", timeout=20_000)
    _ir(pagina, f"funcionarios?aba=decimo&ano={ano}")
    conta = _texto(pagina, f"#view tbody tr:has-text('{MARIA['name']}')")
    assert all(valor in conta for valor in ("R$ 6.000,00\nno holerite", "R$ 3.000,00", "R$ 641,50", "R$ 385,10", "R$ 1.973,40"))
    assert pagina.locator(f"#view tbody tr:has-text('{JOAO['name']}') .rh-estimado").count() == 5  # ainda sem o holerite do 13º

    _ir(pagina, "gastos?aba=analise")
    gastos = _texto(pagina, "#view")
    assert "Folha de pagamento" in gastos and not any(pessoa["name"] in gastos for pessoa in (MARIA, JOAO, PEDRO))
    assert not pagina.erros, pagina.erros


def test_funcionarios_prestacao_de_servico_e_ferias(pagina, sistema):
    """A planilha das horas e o resumo com a diária, até o Pix no centro de custo próprio; as férias mostram os prazos antes de marcar."""
    url, _ = sistema
    hoje = date.today()
    fecha = (hoje if hoje.day > 20 else hoje.replace(day=1) - timedelta(days=1)).replace(day=20)  # o fim do último período fechado
    vespera = fecha - timedelta(days=1)
    pessoa = pagina.request.post(f"{url}/api/funcionarios", data={
        "nome": "Tereza Inventada Nunes", "cargo": "Motorista", "admissao": f"{hoje - timedelta(days=800)}", "salario": 2600,
    }).json()["id"]
    linha, resumo = f".rh-grade tr[data-id='{pessoa}']", f"#rh-resumo tr:has(#rh-diaria-{pessoa})"
    _ir(pagina, f"funcionarios?aba=horas&dia=hoje&pessoa={pessoa}")
    assert pagina.evaluate("document.activeElement.id") == f"rh-{pessoa}|{hoje}"  # pronto para digitar as horas de hoje

    _ir(pagina, f"funcionarios?aba=horas&mes={fecha:%Y-%m}")
    assert "Tereza Inventada Nunes\nMotorista" in _texto(pagina, linha)
    pagina.click(f"[id='rh-{pessoa}|{vespera}']")
    pagina.keyboard.type("1.30")  # como se anota no papel: o ponto separa os minutos
    pagina.keyboard.press("ArrowRight")
    assert pagina.input_value(f"[id='rh-{pessoa}|{vespera}']") == "1,5"
    pagina.keyboard.type("14:30")
    assert (_texto(pagina, f"{linha} .soma"), _texto(pagina, f"{linha} .dias")) == ("16", "2")  # 16 horas ÷ 8 = 2 dias
    assert (_texto(pagina, f"#rh-conta-{pessoa}"), _texto(pagina, f"#rh-total-{pessoa}")) == ("pelo salário", "R$ 300,00")  # 2.600 ÷ 26 + 50%
    pagina.fill("[data-digitar=motivo-da-celula]", "Feriado")
    pagina.click(f"[id='rh-{pessoa}|{vespera}']")
    pagina.keyboard.type("1,5")
    pagina.click(f"#rh-diaria-{pessoa}")  # da célula direto para o resumo: o clique não se perde
    pagina.keyboard.type("163,37")
    assert _texto(pagina, f"#rh-total-{pessoa}") == "R$ 326,74"
    assert "3 mudanças para guardar" in _texto(pagina, "#rh-guardar")
    pagina.click("[data-acao=guardar-planilha]")
    pagina.wait_for_selector(".toast >> text=Planilha guardada", timeout=20_000)
    pagina.wait_for_selector(f"{resumo} >> text=Falta pagar", timeout=20_000)
    guardado = pagina.request.get(f"{url}/api/funcionarios/horas?mes={fecha:%Y-%m}").json()["lancamentos"]
    assert [(h["data"], h["minutos"], h["diaria"], h["observacoes"]) for h in guardado] == [
        (f"{vespera}", 90, 163.37, ""), (f"{fecha}", 870, 163.37, "Feriado")]

    pagina.click(f"{resumo} [data-acao=pix-do-servico]")
    janela = pagina.locator(".modal")
    assert (janela.locator("[name=valor]").input_value(), janela.locator("[name=centro_custo]").input_value()) == ("326,74", "Prestação de Serviço")
    janela.locator("[data-tipo=email]").click()
    janela.locator("[name=chave]").fill("tereza@exemplo.com")
    janela.locator("[type=submit]").click()
    pagina.wait_for_selector(f"{resumo} >> text=Pix lançado", timeout=20_000)
    assert pagina.locator("[data-acao=pix-do-servico]").count() == 0
    _ir(pagina, "gastos?aba=analise")
    assert "Prestação de Serviço" in _texto(pagina, "#view")
    _ir(pagina, "funcionarios?aba=cadastro")
    assert "R$ 163,37" in _texto(pagina, "#rh-cadastro")  # a diária digitada fica para os próximos períodos

    _ir(pagina, "funcionarios?aba=ferias")
    pergunta = f"form[data-enviar=informar-ferias][data-id='{pessoa}']"
    pagina.select_option(f"{pergunta} select", index=1)
    pagina.click(f"{pergunta} button")
    pagina.wait_for_selector(pergunta, state="detached", timeout=20_000)
    pagina.locator(f"[data-acao=marcar-ferias][data-pessoa='{pessoa}']").first.click()
    pagina.fill("#rh-f-inicio", (hoje + timedelta(days=60)).isoformat())
    pagina.wait_for_selector("#rh-f-conta .rh-datas", timeout=20_000)
    assert "Pagar até" in _texto(pagina, "#rh-f-conta") and "1/3 a mais" in _texto(pagina, "#rh-f-conta")
    pagina.click(".modal [data-salvar]")
    pagina.wait_for_selector("text=Férias marcadas. Pague até", timeout=20_000)
    # A função aparece nas férias marcadas e nas férias de cada pessoa (a lista é redesenhada depois do aviso)
    pagina.wait_for_function("() => document.querySelector('#view').innerText.split('Motorista').length === 3", timeout=20_000)
    _ir(pagina, "funcionarios?aba=decimo")
    assert "Motorista" in _texto(pagina, "#view")
    assert not pagina.erros, pagina.erros


def test_funcionarios_tira_holerites_e_escolhe_a_parcela(pagina, tmp_path_factory):
    """Os dois arquivos do 13º, com três pessoas cada: tirar antes de guardar, dizer a parcela de todos, mudar depois e excluir de uma vez."""
    from payslip_samples import THIRTEENTH_FINAL, THIRTEENTH_FIRST, everyone

    ano = date.today().year - 2  # longe dos holerites dos outros testes
    pessoas = [{"code": f"9{i}", "name": nome, "role": "AJUDANTE", "cpf": "", "admission": f"05/01/{ano}", "department": "PRODUCAO"}
               for i, nome in enumerate(("ANA EXEMPLO PINHEIRO", "BRUNO MODELO TAVARES", "CARLA TESTE MOREIRA"))]
    pasta = tmp_path_factory.mktemp("decimo")
    for nome, modelo, mes in (("primeira.pdf", THIRTEENTH_FIRST, "Novembro"), ("final.pdf", THIRTEENTH_FINAL, "Dezembro")):
        (pasta / nome).write_bytes(everyone(pessoas, **{**modelo, "month": f"{mes}/{ano}"}))
    rascunhos = pagina.locator("[data-rascunho]")

    def tipos() -> list[str]:
        return rascunhos.locator("select[data-campo=tipo] >> option:checked").all_inner_texts()

    _ir(pagina, "funcionarios?aba=holerites")
    pagina.set_input_files("[data-mudar=enviar-holerites]", [str(pasta / "primeira.pdf"), str(pasta / "final.pdf")])
    pagina.wait_for_function("document.querySelectorAll('[data-rascunho]').length === 6", timeout=60_000)
    assert sorted(tipos()) == ["13º salário · 1ª parcela"] * 3 + ["13º salário · 2ª parcela"] * 3
    pagina.locator("[data-grupo]", has_text="primeira.pdf").locator("[data-acao=tirar-grupo]").click()
    pagina.click(".modal .btn-perigo")
    pagina.wait_for_function("document.querySelectorAll('[data-rascunho]').length === 3", timeout=20_000)
    pagina.locator("[data-grupo] select[data-campo=tipo]").select_option(label="13º salário · parcela única")
    assert tipos() == ["13º salário · parcela única"] * 3
    rascunhos.filter(has_text="CARLA").locator("[data-acao=tirar-rascunho]").click()
    pagina.wait_for_function("document.querySelectorAll('[data-rascunho]').length === 2", timeout=20_000)
    pagina.click("#rh-guardar")
    pagina.wait_for_selector(".toast >> text=2 holerites guardados", timeout=20_000)

    _ir(pagina, f"funcionarios?aba=decimo&ano={ano}")
    assert "Parcela única\n2 holerites" in _texto(pagina, ".rh-guardados")
    pagina.click("[data-acao=mudar-parcela]")
    pagina.select_option("#rh-novo-tipo", label="13º salário · 2ª parcela")
    pagina.click(".modal [data-salvar]")
    pagina.wait_for_selector(".rh-guardados [data-parcela='2ª parcela']", timeout=20_000)

    pagina.set_viewport_size({"width": 1024, "height": 800})  # numa janela estreita a lixeira ficava fora da vista
    pagina.click(".rh-guardados >> text=Ver")
    pagina.wait_for_selector("#rh-lista [data-acao=excluir-holerite]", timeout=20_000)
    lixeira = pagina.locator("#rh-lista [data-acao=excluir-holerite]").first.bounding_box()
    tabela = pagina.locator("#rh-lista .tabela-wrap").bounding_box()
    assert lixeira["x"] + lixeira["width"] <= tabela["x"] + tabela["width"]
    pagina.set_viewport_size({"width": 1400, "height": 1000})
    pagina.check("#rh-lista thead input")
    pagina.click("[data-acao=excluir-holerites]")
    assert "2 holerites · 13º salário (2ª parcela)" in _texto(pagina, ".modal")
    pagina.click(".modal .btn-perigo")
    pagina.wait_for_selector(".toast >> text=2 holerites excluídos", timeout=20_000)
    _ir(pagina, f"funcionarios?aba=decimo&ano={ano}")
    assert pagina.locator(".rh-guardados").count() == 0
    assert not pagina.erros, pagina.erros
