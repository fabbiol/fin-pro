"""Regras do caixa: lançamentos, períodos (dia, semana, mês e ano), relatórios e a contagem das cédulas e moedas.

Cada lançamento tem um **tipo**. Entrada: **Venda** (digitada ou vinda da Operações) ou **Reforço de caixa** (dinheiro
sacado no banco para o caixa). Saída: **Gasto**, **Depósito** (no banco) ou **Retirada** (com quem retirou ou para quê).
Todos mexem no saldo do caixa, mas só a venda é venda e só o gasto é gasto (o que vai para a análise de Gastos).
Lançamentos antigos, sem tipo, valem como Venda (entrada) ou Gasto (saída).
"""

from __future__ import annotations

import re
import threading
import unicodedata
from datetime import date, datetime, timedelta

from .. import contexto as ctx
from .. import cost_center
from ..arquivos import RepositorioArquivos
from ..planilha import DENOMINACOES_CAIXA, MOVIMENTOS_CAIXA
from ..repositorio import RepositorioBoletos

PERIODOS = ("dia", "semana", "mes", "ano")
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
         "novembro", "dezembro"]
DIAS = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]
SEM_CENTRO = "Sem centro de custo"
VENDA, REFORCO, GASTO, DEPOSITO, RETIRADA = "Venda", "Reforço de caixa", "Gasto", "Depósito", "Retirada"
TIPOS = {"Entrada": (VENDA, REFORCO), "Saída": (GASTO, DEPOSITO, RETIRADA)}  # o primeiro é o padrão
MAX_CEDULAS = 100_000  # por valor, na contagem (evita um número digitado errado virar milhões)
OPERACOES = "Operações"  # quem aparece como "Lançado por" nas vendas que chegam da Operações
_lock = threading.Lock()  # a mesma venda da Operações chegando duas vezes não vira dois lançamentos


class ErroCaixa(ValueError):
    """Erro de regra (mensagem já pronta para a pessoa ler)."""


def moeda(valor) -> str:
    return "R$ " + f"{float(valor or 0):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _normal(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", sem_acento).strip().lower()


def _data(valor) -> date | None:
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    if isinstance(valor, str) and valor.strip():
        try:
            return date.fromisoformat(valor[:10])
        except ValueError:
            return None
    return None


def repositorio():
    return ctx.repositorio_caixa


def tipo_de(registro: dict) -> str:
    """O tipo do lançamento; os antigos, sem tipo, valem como Venda (entrada) ou Gasto (saída)."""
    tipos = TIPOS.get(registro.get("movimento"), ())
    return registro.get("tipo") if registro.get("tipo") in tipos else (tipos[0] if tipos else "")


def eh_gasto(registro: dict) -> bool:
    return registro.get("movimento") == "Saída" and tipo_de(registro) == GASTO


# --------------------------------------------------------------------------- períodos


def periodo(tipo: str, referencia: date | None = None) -> tuple[date, date, str]:
    """Primeiro e último dia do período e o nome dele (ex.: "semana de 21/09 a 27/09/2026")."""
    ref = referencia or date.today()
    if tipo == "dia":
        return ref, ref, f"{ref:%d/%m/%Y} ({DIAS[ref.weekday()]})"
    if tipo == "semana":
        inicio = ref - timedelta(days=ref.weekday())
        fim = inicio + timedelta(days=6)
        return inicio, fim, f"semana de {inicio:%d/%m} a {fim:%d/%m/%Y}"
    if tipo == "ano":
        return date(ref.year, 1, 1), date(ref.year, 12, 31), str(ref.year)
    if tipo == "mes":
        inicio = ref.replace(day=1)
        seguinte = date(ref.year + (ref.month == 12), ref.month % 12 + 1, 1)
        return inicio, seguinte - timedelta(days=1), f"{MESES[ref.month - 1]} de {ref.year}"
    raise ErroCaixa("Período inválido: use dia, semana, mês ou ano.")


def deslocar(tipo: str, referencia: date, passos: int) -> date:
    """Data de referência do período anterior (passos < 0) ou seguinte (passos > 0)."""
    if tipo == "dia":
        return referencia + timedelta(days=passos)
    if tipo == "semana":
        return referencia + timedelta(weeks=passos)
    if tipo == "ano":
        return referencia.replace(year=referencia.year + passos, month=1, day=1)
    total = referencia.year * 12 + referencia.month - 1 + passos
    return date(total // 12, total % 12 + 1, 1)


# --------------------------------------------------------------------------- lançamentos


def listar(inicio: date | None = None, fim: date | None = None, movimento: str = "",
           incluir_cancelados: bool = False) -> list[dict]:
    saida = []
    for r in repositorio().listar():
        if not incluir_cancelados and r.get("status") == "Cancelado":
            continue
        quando = _data(r.get("data"))
        if (inicio and (not quando or quando < inicio)) or (fim and (not quando or quando > fim)):
            continue
        if movimento and r.get("movimento") != movimento:
            continue
        saida.append(r)
    return sorted(saida, key=lambda r: (_data(r.get("data")) or date.min, r.get("hora") or "", r["id"]), reverse=True)


def _tipo(texto, movimento: str) -> str:
    """O tipo escrito pela pessoa (sem ligar para acento ou maiúscula), conferido com o movimento."""
    tipos = TIPOS[movimento]
    achado = next((t for t in tipos if _normal(t) == _normal(texto) or _normal(t).startswith(_normal(texto) + " ")), None)
    if not achado:
        raise ErroCaixa(f"Tipo inválido para uma {'entrada' if movimento == 'Entrada' else 'saída'}: use "
                        f"{', '.join(tipos[:-1])} ou {tipos[-1]}.")
    return achado


def _limpar(dados: dict, novo: bool, atual: dict | None = None) -> dict:
    """``atual``: o lançamento que está sendo editado (para conferir o tipo com o movimento que ele já tem)."""
    limpos = {k: v for k, v in dados.items() if k in repositorio().planilha.abas["caixa"].editaveis}
    limpos.pop("origem_id", None)  # só a integração com a Operações marca a venda que veio de lá
    if novo or "movimento" in limpos:
        movimento = str(limpos.get("movimento") or "").strip().capitalize()
        movimento = "Saída" if movimento in ("Saida", "Saída") else movimento
        if movimento not in MOVIMENTOS_CAIXA:
            raise ErroCaixa("Escolha se é uma entrada ou uma saída do caixa.")
        limpos["movimento"] = movimento
    movimento = limpos.get("movimento") or (atual or {}).get("movimento")
    if movimento in TIPOS and (novo or "tipo" in limpos or "movimento" in limpos):
        if str(limpos.get("tipo") or "").strip():
            limpos["tipo"] = _tipo(limpos["tipo"], movimento)
        else:  # sem tipo: mantém o que já tinha, se combina com o movimento; senão, o padrão (Venda ou Gasto)
            limpos["tipo"] = tipo_de({"movimento": movimento, "tipo": (atual or {}).get("tipo")})
        if limpos["tipo"] != GASTO:
            limpos["centro_custo"] = ""  # só o gasto tem centro de custo (depósito e retirada não são gasto)
    if novo or "valor" in limpos:
        try:
            valor = round(float(limpos.get("valor") or 0), 2)
        except (TypeError, ValueError):
            valor = 0
        if valor <= 0:
            raise ErroCaixa("Informe o valor.")
        limpos["valor"] = valor
    if novo:
        limpos["data"] = _data(limpos.get("data")) or date.today()
        limpos.setdefault("status", "Confirmado")
    elif "data" in limpos:
        limpos["data"] = _data(limpos["data"]) or date.today()
    for campo, tamanho in (("descricao", 200), ("local", 120), ("centro_custo", 60), ("pessoa", 60),
                           ("observacoes", 300), ("hora", 5)):
        if campo in limpos:
            limpos[campo] = re.sub(r"\s+", " ", str(limpos[campo] or "")).strip()[:tamanho]
    if cost_center.is_marker(limpos.get("centro_custo")):
        raise ErroCaixa(cost_center.NOT_CHOSEN)
    final = {**(atual or {}), **limpos}  # como o lançamento fica depois de gravar (na edição, junto do que já tinha)
    if final.get("movimento") == "Saída" and tipo_de(final) == RETIRADA and not (final.get("pessoa") or final.get("descricao")):
        raise ErroCaixa("Na retirada, informe quem retirou ou para quê (ex.: retirada do sócio).")
    return limpos


def lancar(dados: dict, usuario: str = "", arquivo: dict | None = None) -> dict:
    limpos = _limpar(dados, novo=True)
    if arquivo:
        limpos.update(arquivo=arquivo.get("caminho") or "", arquivo_nome=arquivo.get("nome") or "")
    registro, _ = repositorio().adicionar(limpos, usuario=usuario)
    return registro


def atualizar(id_: int, dados: dict, usuario: str = "") -> dict:
    atual = repositorio().obter(int(id_))
    registro, _ = repositorio().atualizar(int(id_), _limpar(dados, novo=False, atual=atual), usuario=usuario)
    return registro


def cancelar(id_: int, usuario: str = "") -> dict:
    registro, _ = repositorio().atualizar(int(id_), {"status": "Cancelado"}, usuario=usuario)
    return registro


# --------------------------------------------------------------------------- resumo e relatórios


def _soma(lista: list[dict]) -> float:
    return round(sum(float(r.get("valor") or 0) for r in lista), 2)


def _bloco(lista: list[dict]) -> dict:
    total = _soma(lista)
    maior = max(lista, key=lambda r: float(r.get("valor") or 0)) if lista else None
    return {"total": total, "quantidade": len(lista), "media": round(total / len(lista), 2) if lista else 0.0,
            "maior": ({"valor": maior.get("valor"), "descricao": maior.get("descricao") or maior.get("local") or "",
                       "data": maior.get("data")} if maior else None)}


def saldo_ate(dia: date) -> float:
    """Quanto deveria haver no caixa ao fim do dia (todas as entradas menos todas as saídas até lá)."""
    ate = listar(fim=dia)
    return round(_soma([r for r in ate if r.get("movimento") == "Entrada"])
                 - _soma([r for r in ate if r.get("movimento") == "Saída"]), 2)


def _agrupar(lista: list[dict], chave) -> list[dict]:
    grupos: dict[str, dict] = {}
    for r in lista:
        nome = chave(r)
        item = grupos.setdefault(_normal(nome), {"nome": nome, "total": 0.0, "quantidade": 0})
        item["total"] += float(r.get("valor") or 0)
        item["quantidade"] += 1
    total = sum(g["total"] for g in grupos.values())
    saida = sorted(grupos.values(), key=lambda g: g["total"], reverse=True)
    for g in saida:
        g["total"] = round(g["total"], 2)
        g["percentual"] = round(g["total"] / total * 100, 1) if total else 0.0
    return saida


def _serie(lista: list[dict], tipo: str, inicio: date, fim: date) -> list[dict]:
    """Entradas e saídas por dia (dia, semana e mês) ou por mês (ano), com os períodos vazios também."""
    por_mes = tipo == "ano"
    baldes: dict[date, dict] = {}
    atual = inicio
    while atual <= fim:
        chave = atual.replace(day=1) if por_mes else atual
        if chave not in baldes:
            rotulo = f"{MESES[chave.month - 1][:3]}" if por_mes else f"{chave:%d/%m}"
            baldes[chave] = {"data": chave, "rotulo": rotulo, "entradas": 0.0, "saidas": 0.0}
        atual += timedelta(days=1)
    for r in lista:
        quando = _data(r.get("data"))
        if not quando:
            continue
        chave = quando.replace(day=1) if por_mes else quando
        if chave in baldes:
            baldes[chave]["entradas" if r.get("movimento") == "Entrada" else "saidas"] += float(r.get("valor") or 0)
    return [{**b, "entradas": round(b["entradas"], 2), "saidas": round(b["saidas"], 2)} for b in baldes.values()]


def resumo(tipo: str = "mes", referencia: date | None = None) -> dict:
    """Tudo o que a tela do caixa mostra para um período: totais (também por tipo), saldo, onde mais se gastou, a
    evolução e as contagens do caixa."""
    inicio, fim, rotulo = periodo(tipo, referencia)
    lista = listar(inicio, fim)
    entradas = [r for r in lista if r.get("movimento") == "Entrada"]
    saidas = [r for r in lista if r.get("movimento") == "Saída"]
    gastos = [r for r in saidas if eh_gasto(r)]
    anterior_inicio, anterior_fim, _ = periodo(tipo, deslocar(tipo, inicio, -1))
    anteriores = listar(anterior_inicio, anterior_fim, "Saída")
    por_tipo = {t: _bloco([r for r in lista if r.get("movimento") == movimento and tipo_de(r) == t])
                for movimento, tipos in TIPOS.items() for t in tipos}
    return {
        "periodo": {"tipo": tipo, "inicio": inicio, "fim": fim, "rotulo": rotulo,
                    "anterior": deslocar(tipo, inicio, -1), "seguinte": deslocar(tipo, inicio, 1)},
        "entradas": _bloco(entradas),
        "saidas": _bloco(saidas),
        "por_tipo": por_tipo,
        "vendas": por_tipo[VENDA],
        "gastos": por_tipo[GASTO],
        "saldo_periodo": round(_soma(entradas) - _soma(saidas), 2),
        "saldo_caixa": saldo_ate(fim),
        "saldo_inicial": saldo_ate(inicio - timedelta(days=1)),
        "saidas_periodo_anterior": _soma(anteriores),
        "gastos_periodo_anterior": _soma([r for r in anteriores if eh_gasto(r)]),
        "por_centro": _agrupar(gastos, lambda r: (r.get("centro_custo") or "").strip() or SEM_CENTRO),
        "por_local": _agrupar(gastos, lambda r: (r.get("local") or r.get("descricao") or "Não informado").strip())[:10],
        "por_pessoa": _agrupar(gastos, lambda r: (r.get("pessoa") or r.get("lancado_por") or "Não informado").strip()),
        "retiradas_por_pessoa": _agrupar([r for r in saidas if tipo_de(r) == RETIRADA],
                                         lambda r: (r.get("pessoa") or r.get("descricao") or "Não informado").strip()),
        "entradas_por_pedido": _agrupar([r for r in entradas if tipo_de(r) == VENDA],
                                        lambda r: (r.get("descricao") or "Não informado").strip())[:10],
        "serie": _serie(lista, tipo, inicio, fim),
        "lancamentos": [{**r, "tipo": tipo_de(r)} for r in lista],
        "contagens": contagens(inicio, fim),
        "denominacoes": [{"chave": chave, "rotulo": rotulo, "valor": valor, "moeda": chave.startswith("m")}
                         for chave, rotulo, valor in DENOMINACOES_CAIXA],
    }


def saidas_para_gastos() -> list[dict]:
    """Gastos do caixa no formato da análise de gastos (dinheiro já gasto: conta como pago na data da saída).
    Depósito e retirada tiram dinheiro do caixa, mas não são gasto."""
    saida = []
    for r in repositorio().listar():
        if not eh_gasto(r) or r.get("status") == "Cancelado":
            continue
        saida.append({
            "id": r["id"], "valor": r.get("valor"), "centro_custo": r.get("centro_custo") or "",
            "status": "Pago", "vencimento": r.get("data"), "data_pagamento": r.get("data"),
            "data_lancamento": r.get("data_lancamento"),
            "beneficiario": r.get("local") or r.get("descricao") or "Caixa (dinheiro)",
            "descricao": r.get("descricao") or "", "numero_documento": r.get("descricao") or "",
            "comprovante": r.get("arquivo") or "", "comprovante_nome": r.get("arquivo_nome") or "",
            "pago_por": r.get("pessoa") or r.get("lancado_por") or "", "valor_pago": r.get("valor"),
        })
    return saida


# --------------------------------------------------------------------------- contagem das cédulas e moedas


def repositorio_contagens():
    """As contagens ficam no mesmo banco do caixa (aba Contagem do Caixa da planilha)."""
    caixa = repositorio()
    return RepositorioBoletos(caixa.planilha, caixa.fila, "contagens")


def _quantidade(valor, rotulo: str) -> int:
    if valor in (None, ""):
        return 0
    try:
        quantidade = int(str(valor).strip())
    except ValueError:
        raise ErroCaixa(f"Quantidade inválida em {rotulo}: use um número inteiro (0, 1, 2…).") from None
    if not 0 <= quantidade <= MAX_CEDULAS:
        raise ErroCaixa(f"Quantidade fora do normal em {rotulo}. Confira a contagem.")
    return quantidade


def _contagem_publica(registro: dict) -> dict:
    diferenca = float(registro.get("diferenca") or 0)
    situacao = "bateu" if abs(diferenca) < 0.005 else "sobrou" if diferenca > 0 else "faltou"
    return {**registro, "situacao": situacao}


def contar(dados: dict, usuario: str = "") -> dict:
    """Grava a contagem do caixa: quantas cédulas e moedas de cada valor havia, o total, o que o caixa devia ter (o
    saldo do sistema até o dia da contagem) e a diferença — positiva, sobrou; negativa, faltou."""
    quantidades = {chave: _quantidade(dados.get(chave), f"{'cédulas' if chave.startswith('c') else 'moedas'} de {rotulo}")
                   for chave, rotulo, _ in DENOMINACOES_CAIXA}
    total = round(sum(quantidades[chave] * valor for chave, _, valor in DENOMINACOES_CAIXA), 2)
    agora = datetime.now()
    dia = _data(dados.get("data")) or agora.date()
    if dia > agora.date():
        raise ErroCaixa("A contagem não pode ser de um dia que ainda não chegou.")
    hora = str(dados.get("hora") or "").strip()
    if hora and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", hora):
        raise ErroCaixa("Hora inválida: use HH:MM.")
    hora = hora or (agora.strftime("%H:%M") if dia == agora.date() else "")
    esperado = saldo_ate(dia)
    registro, _ = repositorio_contagens().adicionar({
        **quantidades, "data": dia, "hora": hora, "valor": total, "esperado": esperado,
        "diferenca": round(total - esperado, 2), "status": "Confirmada",
        "pessoa": re.sub(r"\s+", " ", str(dados.get("pessoa") or "")).strip()[:60],
        "observacoes": re.sub(r"\s+", " ", str(dados.get("observacoes") or "")).strip()[:300],
    }, usuario=usuario)
    return _contagem_publica(registro)


def cancelar_contagem(id_: int, usuario: str = "") -> dict:
    """Contagem feita errado: sai dos resumos, mas continua na planilha e no histórico."""
    registro, _ = repositorio_contagens().atualizar(int(id_), {"status": "Cancelada"}, usuario=usuario)
    return _contagem_publica(registro)


def contagens(inicio: date | None = None, fim: date | None = None) -> list[dict]:
    """Contagens do período (sem as canceladas), da mais nova para a mais antiga."""
    saida = []
    for r in repositorio_contagens().listar():
        quando = _data(r.get("data"))
        if r.get("status") == "Cancelada" or (inicio and (not quando or quando < inicio)) or \
                (fim and (not quando or quando > fim)):
            continue
        saida.append(_contagem_publica(r))
    return sorted(saida, key=lambda r: (_data(r.get("data")) or date.min, r.get("hora") or "", r["id"]), reverse=True)


# --------------------------------------------------------------------------- vendas em dinheiro da Operações


def registrar_venda_da_operacoes(origem_id: int, valor: float | None, *, nota: str, pedido: str = "", empresa: str = "",
                                 material: str = "", emitida_em: str = "", arquivo: dict | None = None
                                 ) -> tuple[dict | None, str]:
    """A venda paga em dinheiro que a Operações mandou (a nota toda ou só a parte em dinheiro) vira uma Venda no caixa.

    A mesma ordem chegando de novo atualiza a venda, nunca duplica (e reativa a que tinha sido cancelada: a Operações
    manda o que vale). Se a nota chegar de novo sem a parte em dinheiro, a venda é cancelada.
    Devolve ``(registro, situacao)``: "criada", "atualizada", "cancelada" ou "" (nada a fazer).
    """
    with _lock:
        existente = next((r for r in repositorio().listar() if r.get("origem_id") == origem_id), None)
        if not valor or valor <= 0:
            if existente and existente.get("status") != "Cancelado":
                registro, _ = repositorio().atualizar(existente["id"], {
                    "status": "Cancelado", "observacoes": "A Operações mandou a nota de novo sem a parte em dinheiro."},
                    usuario=OPERACOES)
                return registro, "cancelada"
            return None, ""
        emitida = str(emitida_em or "")
        dia = _data(emitida) or date.today()
        hora = emitida[11:16] if re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}(:\d{2})?", emitida) else ""
        partes = (f"Venda NF {nota}", f"pedido {pedido}" if pedido else "", material)
        dados = {"movimento": "Entrada", "tipo": VENDA, "valor": round(float(valor), 2), "data": dia, "hora": hora,
                 "descricao": " · ".join(p for p in partes if p)[:200], "pessoa": (empresa or "")[:60],
                 "origem_id": origem_id, "status": "Confirmado"}
        if arquivo:
            dados.update(arquivo=arquivo.get("caminho") or "", arquivo_nome=arquivo.get("nome") or "")
        if existente:
            anterior = RepositorioArquivos.id_de_caminho(existente.get("arquivo")) if arquivo else None
            registro, _ = repositorio().atualizar(existente["id"], dados, usuario=OPERACOES)
            if anterior and anterior != RepositorioArquivos.id_de_caminho(registro.get("arquivo")):
                ctx.arquivos.remover(anterior)  # o PDF trocado não fica perdido na pasta de arquivos
            return registro, "atualizada"
        registro, _ = repositorio().adicionar(dados, usuario=OPERACOES)
        return registro, "criada"


# --------------------------------------------------------------------------- resumo do dia (Telegram)


def _notas_por_transferencia(dia: date) -> tuple[float, int]:
    """Notas da Operações por Pix ou TED/DOC emitidas no dia (só a parte em Pix/TED: a parte em dinheiro já é venda
    no caixa). Não passam pelo caixa, mas são venda do dia."""
    try:
        from ..transferencias.servico import a_receber

        notas = [r for r in ctx.transferencias.listar() if str(r.get("emitida_em") or "")[:10] == dia.isoformat()]
        return round(sum(float(a_receber(r) or 0) for r in notas), 2), len(notas)
    except Exception:
        return 0.0, 0


def texto_resumo_dia(dia: date | None = None) -> str:
    """O resumo do caixa de um dia para o Telegram (HTML): vendas, reforço, gastos, depósitos, retiradas, o saldo e
    a contagem (bateu, sobrou ou faltou)."""
    from html import escape

    dia = dia or date.today()
    r = resumo("dia", dia)
    t = r["por_tipo"]

    def total(tipo: str) -> str:
        quantidade = t[tipo]["quantidade"]
        return f"<b>{moeda(t[tipo]['total'])}</b>" + (f" ({quantidade})" if quantidade else "")

    linhas = [f"<b>📊 Caixa de {escape(r['periodo']['rotulo'])}</b>", "", f"💵 Vendas: {total(VENDA)}"]
    if t[REFORCO]["total"]:
        linhas.append(f"➕ Reforço de caixa: {total(REFORCO)}")
    linhas.append(f"🧾 Gastos: {total(GASTO)}")
    if t[DEPOSITO]["total"]:
        linhas.append(f"🏦 Depósitos: {total(DEPOSITO)}")
    if t[RETIRADA]["total"]:
        retiradas = [x for x in r["lancamentos"] if x["movimento"] == "Saída" and x["tipo"] == RETIRADA]
        quem = _agrupar(retiradas, lambda x: (x.get("pessoa") or x.get("descricao") or "sem nome").strip())
        linhas.append(f"👤 Retiradas: {total(RETIRADA)} — "
                      + " · ".join(f"{escape(g['nome'])} {moeda(g['total'])}" for g in quem[:4]))
    linhas += ["", f"<b>Saldo em caixa: {moeda(r['saldo_caixa'])}</b>"]
    contagem = r["contagens"][0] if r["contagens"] else None
    if not contagem:
        linhas.append("🔢 Ninguém contou o caixa neste dia.")
    else:
        quando = f" das {contagem['hora']}" if contagem.get("hora") else ""
        diferenca = abs(float(contagem.get("diferenca") or 0))
        if contagem["situacao"] == "bateu":
            fim = "bateu com o sistema ✅"
        elif contagem["situacao"] == "sobrou":
            fim = f"sobraram {moeda(diferenca)} (o sistema esperava {moeda(contagem.get('esperado'))})"
        else:
            fim = f"⚠️ faltaram {moeda(diferenca)} (o sistema esperava {moeda(contagem.get('esperado'))})"
        linhas.append(f"🔢 Contagem{quando}: {moeda(contagem.get('valor'))} — {fim}")
    if r["por_local"]:
        linhas += ["", "Maiores gastos: " + " · ".join(f"{escape(g['nome'])} {moeda(g['total'])}" for g in r["por_local"][:3])]
    valor_pix, notas_pix = _notas_por_transferencia(dia)
    if notas_pix:
        linhas.append(f"📲 Notas por Pix/TED do dia (Transferências): {moeda(valor_pix)} em {notas_pix} nota(s) — "
                      "não passam pelo caixa.")
    return "\n".join(linhas)
