// Caixa · movimento do período: totais, lançamentos (com o tipo), a contagem das cédulas e moedas e o formulário de
// entrada/saída. Entrada: Venda ou Reforço de caixa. Saída: Gasto, Depósito ou Retirada (só o gasto é gasto).
import { api } from "../../api.js";
import { NOVO_CENTRO, carregarCentros, invalidarCentros, opcoesCentro, tratarNovoCentro } from "../../centros.js";
import { icone } from "../../icons.js";
import { abrirModal, brl, confirmar, dataBR, dataHoraBR, esc, hojeISO, mensagemErro, numeroBR, parseValor, toast, urlArquivo } from "../../ui.js";
import { tela } from "./estado.js";

export const TIPOS = { Entrada: ["Venda", "Reforço de caixa"], Saída: ["Gasto", "Depósito", "Retirada"] };
const TEXTOS = {  // rótulos do formulário conforme o tipo
  Venda: { descricao: "O que foi vendido", exemplo: "Ex.: Pedido 7043 - 12 m³ de brita", pessoa: "Quem pagou" },
  "Reforço de caixa": { descricao: "De onde veio o dinheiro", exemplo: "Ex.: saque no Bradesco", pessoa: "Quem trouxe" },
  Gasto: { descricao: "O que foi comprado", exemplo: "Ex.: gasolina da caminhonete", pessoa: "Quem gastou" },
  Depósito: { descricao: "Onde foi depositado", exemplo: "Ex.: conta do Bradesco", pessoa: "Quem depositou" },
  Retirada: { descricao: "Para quê", exemplo: "Ex.: retirada do sócio", pessoa: "Quem retirou" },
};
const CLASSE_TIPO = { Venda: "ok", "Reforço de caixa": "ok", Gasto: "erro", Depósito: "info", Retirada: "aviso" };
const NOME_TIPO = { Venda: "a venda", "Reforço de caixa": "o reforço de caixa", Gasto: "o gasto", Depósito: "o depósito", Retirada: "a retirada" };
const tipoDe = (r) => (TIPOS[r.movimento] || []).includes(r.tipo) ? r.tipo : (TIPOS[r.movimento] || [""])[0];
const partes = (pares) => pares.filter(([, v]) => v).map(([nome, v]) => `${nome} ${brl(v)}`).join(" · ");

export function htmlKpis(d) {
  const total = (tipo) => d.por_tipo?.[tipo]?.total || 0;
  const entradas = partes([["vendas", total("Venda")], ["reforço", total("Reforço de caixa")]]);
  const saidas = partes([["gastos", total("Gasto")], ["depósitos", total("Depósito")], ["retiradas", total("Retirada")]]);
  return `<section class="resumo-lista caixa-kpis">
    <div class="resumo-item ok"><span>Entradas</span><strong>${brl(d.entradas.total)}</strong>
      <small class="sutil">${entradas || `${d.entradas.quantidade} lançamento(s)`}</small></div>
    <div class="resumo-item erro"><span>Saídas</span><strong>${brl(d.saidas.total)}</strong>
      <small class="sutil">${saidas || `${d.saidas.quantidade} lançamento(s)`}</small></div>
    <div class="resumo-item ${d.saldo_periodo < 0 ? "erro" : "ok"}"><span>Saldo do período</span>
      <strong>${brl(d.saldo_periodo)}</strong><small class="sutil">entradas − saídas</small></div>
    <div class="resumo-item"><span>Saldo em caixa</span><strong>${brl(d.saldo_caixa)}</strong>
      <small class="sutil">no fim do período (começou com ${brl(d.saldo_inicial)})</small></div>
  </section>`;
}

// ------------------------------------------------------------------ contagem das cédulas e moedas

const SITUACAO = { bateu: ["ok", "Bateu"], sobrou: ["info", "Sobrou"], faltou: ["erro", "Faltou"] };

function textoContagem(c) {
  const diferenca = Math.abs(Number(c.diferenca || 0));
  if (c.situacao === "bateu") return "bateu com o sistema";
  return `${c.situacao === "sobrou" ? "sobraram" : "faltaram"} ${brl(diferenca)} (o sistema esperava ${brl(c.esperado)})`;
}

function htmlContagem(d) {
  const lista = d.contagens || [];
  const ultima = lista[0];
  const vazio = d.periodo.tipo === "dia" ? "Ninguém contou o caixa neste dia." : "Nenhuma contagem neste período.";
  return `<section class="card caixa-contagem">
    <div class="caixa-contagem-topo">
      <span class="caixa-contagem-icone">${icone("caixa", 20)}</span>
      <div class="caixa-contagem-texto"><strong>Contagem do caixa</strong>
        ${ultima ? `<span><span class="chip ${SITUACAO[ultima.situacao][0]}">${SITUACAO[ultima.situacao][1]}</span>
            ${brl(ultima.valor)} em ${dataBR(ultima.data)}${ultima.hora ? ` às ${esc(ultima.hora)}` : ""} — ${textoContagem(ultima)}
            ${ultima.pessoa ? `<small class="por-quem">contado por ${esc(ultima.pessoa)}</small>` : ""}</span>`
          : `<span class="sutil">${vazio} Conte as cédulas e moedas da gaveta e compare com o saldo do sistema.</span>`}</div>
      <button class="btn btn-sm ${ultima ? "" : "btn-primario"}" data-acao="contar-caixa">${icone("caixa", 15)} ${ultima ? "Contar de novo" : "Contar o caixa"}</button>
    </div>
    ${lista.length ? `<details class="caixa-contagens"><summary>${lista.length === 1 ? "Ver a contagem" : `Ver as ${lista.length} contagens`}</summary>
      <ul class="lista-mini">${lista.map((c) => `<li><div class="info">
          <div class="titulo"><span class="chip ${SITUACAO[c.situacao][0]}">${SITUACAO[c.situacao][1]}</span>
            ${dataBR(c.data)}${c.hora ? ` ${esc(c.hora)}` : ""} · ${brl(c.valor)}</div>
          <div class="sutil">${textoContagem(c)}${c.pessoa ? ` · ${esc(c.pessoa)}` : ""}${c.observacoes ? ` · ${esc(c.observacoes)}` : ""}</div></div>
        <button class="btn-icone perigo" data-acao="cancelar-contagem" data-id="${c.id}" title="Cancelar esta contagem"
          aria-label="Cancelar a contagem de ${dataBR(c.data)}">${icone("lixeira", 15)}</button></li>`).join("")}</ul></details>` : ""}
  </section>`;
}

/** Janela de contar o caixa: quantas cédulas e moedas de cada valor, o total na hora e a comparação com o sistema. */
export async function formularioContagem() {
  const denominacoes = tela.dados?.denominacoes || [];
  let dia = tela.periodo === "dia" && tela.data <= hojeISO() ? tela.data : hojeISO();
  let esperado = null;
  const linha = (d) => `<label class="caixa-cedula"><span>${esc(d.rotulo)}</span>
      <input class="input num" name="${d.chave}" type="number" min="0" max="100000" step="1" inputmode="numeric" placeholder="0"
        aria-label="Quantas ${d.moeda ? "moedas" : "cédulas"} de ${esc(d.rotulo)}">
      <small class="sutil" data-subtotal="${d.chave}">—</small></label>`;
  const { el, fechar } = abrirModal({
    titulo: "Contar o caixa",
    tamanho: "lg",
    corpo: `<form data-form-contagem autocomplete="off">
      <p class="sutil">Digite quantas cédulas e moedas de cada valor há na gaveta. O total é comparado com o saldo que o
        sistema espera para o dia (entradas − saídas).</p>
      <div class="caixa-cedulas">
        <fieldset><legend>${icone("carteira", 15)} Cédulas</legend>${denominacoes.filter((d) => !d.moeda).map(linha).join("")}</fieldset>
        <fieldset><legend>${icone("caixa", 15)} Moedas</legend>${denominacoes.filter((d) => d.moeda).map(linha).join("")}</fieldset>
      </div>
      <div class="grade-campos">
        <div class="campo"><label for="ct-data">Dia da contagem</label>
          <input id="ct-data" name="data" type="date" class="input" value="${esc(dia)}" max="${hojeISO()}"></div>
        <div class="campo"><label for="ct-pessoa">Quem contou</label>
          <input id="ct-pessoa" name="pessoa" class="input" maxlength="60"></div>
        <div class="campo col-2"><label for="ct-obs">Observação (opcional)</label>
          <input id="ct-obs" name="observacoes" class="input" maxlength="300"></div>
      </div>
      <div data-ct-conta aria-live="polite"></div>
    </form>`,
    rodape: `<button class="btn btn-fantasma" data-fechar>Cancelar</button>
             <button class="btn btn-primario" data-salvar>${icone("check", 16)} Salvar contagem</button>`,
  });
  const formulario = el.querySelector("[data-form-contagem]");
  const total = () => Math.round(denominacoes.reduce((s, d) => s + (Number(formulario.elements[d.chave].value) || 0) * d.valor, 0) * 100) / 100;
  const desenharConta = () => {
    denominacoes.forEach((d) => {
      const q = Number(formulario.elements[d.chave].value) || 0;
      el.querySelector(`[data-subtotal="${d.chave}"]`).textContent = q ? brl(q * d.valor) : "—";
    });
    const contado = total();
    const alvo = el.querySelector("[data-ct-conta]");
    if (esperado === null) {
      alvo.innerHTML = `<div class="alerta info">${icone("info", 16)}<div>Total contado: <strong>${brl(contado)}</strong></div></div>`;
      return;
    }
    const diferenca = Math.round((contado - esperado) * 100) / 100;
    alvo.innerHTML = diferenca === 0
      ? `<div class="alerta ok">${icone("ok", 16)}<div>Total contado: <strong>${brl(contado)}</strong> — bate com o sistema (${brl(esperado)}).</div></div>`
      : `<div class="alerta ${diferenca > 0 ? "info" : "erro"}">${icone("alerta", 16)}<div>Total contado: <strong>${brl(contado)}</strong>.
          O sistema espera ${brl(esperado)}: <strong>${diferenca > 0 ? "sobram" : "faltam"} ${brl(Math.abs(diferenca))}</strong>.</div></div>`;
  };
  const carregarEsperado = async () => {
    esperado = null;
    desenharConta();
    try {
      esperado = (await api.get(`/api/caixa?periodo=dia&data=${dia}`)).saldo_caixa;
    } catch {
      esperado = null;
    }
    if (document.body.contains(el)) desenharConta();
  };
  formulario.addEventListener("input", (e) => {
    if (e.target.name === "data") {
      dia = e.target.value || hojeISO();
      carregarEsperado();
    } else {
      desenharConta();
    }
  });
  const salvar = async (evento) => {
    evento?.preventDefault();
    const dados = Object.fromEntries(new FormData(formulario));
    const corpo = { data: dados.data || hojeISO(), pessoa: dados.pessoa.trim(), observacoes: dados.observacoes.trim() };
    for (const d of denominacoes) {
      const q = String(dados[d.chave] || "").trim();
      if (q && !/^\d{1,6}$/.test(q)) { toast(`Quantidade inválida em ${d.rotulo}.`, "aviso"); formulario.elements[d.chave].focus(); return; }
      corpo[d.chave] = Number(q || 0);
    }
    const botao = el.querySelector("[data-salvar]");
    botao.disabled = true;
    try {
      const c = await api.post("/api/caixa/contagens", corpo);
      fechar(true);
      toast(`Contagem salva: ${brl(c.valor)} — ${textoContagem(c)}.`, c.situacao === "faltou" ? "aviso" : "ok", { duracao: 7000 });
      window.dispatchEvent(new Event("caixa:atualizar"));
    } catch (erro) {
      toast(mensagemErro(erro), "erro", { duracao: 6000 });
      botao.disabled = false;
    }
  };
  formulario.addEventListener("submit", salvar);
  el.querySelector("[data-salvar]").addEventListener("click", salvar);
  carregarEsperado();
}

export async function cancelarContagem(id) {
  if (!await confirmar({ titulo: "Cancelar contagem",
                         mensagem: "Cancelar esta contagem? Ela sai dos resumos, mas continua na planilha e no histórico.",
                         textoConfirmar: "Cancelar contagem", perigo: true })) return;
  try {
    await api.post(`/api/caixa/contagens/${id}/cancelar`, {});
    toast("Contagem cancelada.", "ok");
    window.dispatchEvent(new Event("caixa:atualizar"));
  } catch (erro) {
    toast(mensagemErro(erro), "erro");
  }
}

// ------------------------------------------------------------------ lançamentos

export function htmlMovimento(d) {
  const filtro = tela.filtro;
  const lista = (d.lancamentos || []).filter((r) => !filtro || r.movimento === filtro);
  return `${htmlKpis(d)}
    ${htmlContagem(d)}
    <section class="card tabela-card">
      <div class="caixa-filtro">
        <div class="alternar-modo" role="tablist" aria-label="Mostrar">
          ${[["", "Tudo"], ["Entrada", "Entradas"], ["Saída", "Saídas"]].map(([valor, rotulo]) =>
            `<button role="tab" data-filtro-caixa="${valor}" class="${filtro === valor ? "ativo" : ""}">${rotulo}</button>`).join("")}
        </div>
        <span class="sutil">${lista.length} lançamento(s) em ${esc(d.periodo.rotulo)}</span>
      </div>
      <div class="tabela-wrap">${lista.length ? tabela(lista) : `<div class="vazio">
        <div class="vazio-icone">${icone("caixa", 26)}</div><h3>Nada no caixa neste período</h3>
        <p>Lance uma entrada ou uma saída acima, ou mande a foto do cupom para o bot do caixa.</p></div>`}</div>
    </section>`;
}

function tabela(lista) {
  return `<table class="tabela">
    <thead><tr><th>Data</th><th></th><th class="num">Valor</th><th>O que foi pedido / comprado</th><th>Onde</th>
      <th>Centro de custo</th><th>Quem</th><th class="col-acoes"></th></tr></thead>
    <tbody>${lista.map((r) => `<tr>
      <td>${dataBR(r.data)}${r.hora ? ` <small class="sutil">${esc(r.hora)}</small>` : ""}</td>
      <td><span class="chip ${CLASSE_TIPO[tipoDe(r)] || ""}" title="${r.movimento === "Entrada" ? "Entrada" : "Saída"}">${esc(tipoDe(r))}</span></td>
      <td class="num ${r.movimento === "Entrada" ? "valor-entrada" : "valor-saida"}">${r.movimento === "Entrada" ? "+" : "−"} ${brl(r.valor)}</td>
      <td>${esc(r.descricao || "")}</td><td>${esc(r.local || "")}</td>
      <td>${r.centro_custo ? `<span class="tag-centro">${icone("etiqueta", 11)}${esc(r.centro_custo)}</span>` : ""}</td>
      <td>${esc(r.pessoa || "")}${r.lancado_por ? `<small class="por-quem">lançado por ${esc(r.lancado_por)}</small>` : ""}</td>
      <td class="col-acoes">
        ${r.arquivo ? `<a class="btn-icone" href="${urlArquivo(r.arquivo)}" target="_blank" rel="noopener" title="Ver comprovante">${icone("clipe", 15)}</a>` : ""}
        <button class="btn-icone" data-acao="historico-caixa" data-id="${r.id}" title="Histórico">${icone("relogio", 15)}</button>
        <button class="btn-icone" data-acao="editar-caixa" data-id="${r.id}" title="Editar">${icone("editar", 15)}</button>
        <button class="btn-icone perigo" data-acao="cancelar-caixa" data-id="${r.id}" title="Cancelar lançamento">${icone("lixeira", 15)}</button>
      </td></tr>`).join("")}</tbody></table>`;
}

// ------------------------------------------------------------------ formulário

/** ``registro``: lançamento a editar (ou os dados já lidos de um comprovante). ``enviar(corpo)`` substitui o POST. */
export async function formularioLancamento(registro = null, movimentoInicial = "Saída", enviar = null) {
  const r = registro || {};
  const edicao = Boolean(r.id);
  let movimento = r.movimento || movimentoInicial;
  let tipo = tipoDe({ movimento, tipo: r.tipo });
  const centros = await carregarCentros().catch(() => []);
  const botoesTipo = () => TIPOS[movimento].map((t) => `<button type="button" data-tipo="${esc(t)}"
    class="${t === tipo ? "ativo" : ""}" aria-pressed="${t === tipo}">${esc(t)}</button>`).join("");
  const { el, fechar } = abrirModal({
    titulo: edicao ? "Editar lançamento do caixa" : enviar ? "Revisar e lançar no caixa" : "Novo lançamento no caixa",
    corpo: `<form class="grade-campos" data-form-caixa>
      <div class="campo col-2"><div class="alternar-modo" role="tablist" aria-label="Entrada ou saída">
        <button type="button" data-movimento="Entrada" class="${movimento === "Entrada" ? "ativo" : ""}">${icone("mais", 14)} Entrada</button>
        <button type="button" data-movimento="Saída" class="${movimento === "Saída" ? "ativo" : ""}">${icone("desfazer", 14)} Saída</button>
      </div></div>
      <div class="campo col-2"><span class="rotulo-campo">Tipo</span>
        <div class="alternar-modo caixa-tipos" role="group" aria-label="Tipo do lançamento" data-tipos>${botoesTipo()}</div></div>
      <div class="campo"><label for="cx-valor">Valor</label>
        <input id="cx-valor" name="valor" class="input" inputmode="decimal" value="${r.valor ? numeroBR(r.valor) : ""}" required autofocus></div>
      <div class="campo"><label for="cx-data">Data</label>
        <input id="cx-data" name="data" type="date" class="input" value="${esc(String(r.data || hojeISO()).slice(0, 10))}"></div>
      <div class="campo col-2"><label for="cx-descricao" data-rotulo-descricao>${TEXTOS[tipo].descricao}</label>
        <input id="cx-descricao" name="descricao" class="input" value="${esc(r.descricao || "")}" maxlength="200"
          placeholder="${esc(TEXTOS[tipo].exemplo)}"></div>
      <div class="campo" data-so-gasto ${tipo === "Gasto" ? "" : "hidden"}><label for="cx-local">Onde foi gasto</label>
        <input id="cx-local" name="local" class="input" value="${esc(r.local || "")}" maxlength="120" placeholder="Loja, posto, fornecedor…"></div>
      <div class="campo" data-so-gasto ${tipo === "Gasto" ? "" : "hidden"}><label for="cx-centro">Centro de custo</label>
        <select id="cx-centro" name="centro_custo" class="input">${opcoesCentro(centros, r.centro_custo || "")}</select></div>
      <div class="campo"><label for="cx-pessoa" data-rotulo-pessoa>${TEXTOS[tipo].pessoa}</label>
        <input id="cx-pessoa" name="pessoa" class="input" value="${esc(r.pessoa || "")}" maxlength="60"></div>
      <div class="campo"><label for="cx-hora">Hora</label>
        <input id="cx-hora" name="hora" type="time" class="input" value="${esc(r.hora || "")}"></div>
      <div class="campo col-2"><label for="cx-obs">Observações</label>
        <input id="cx-obs" name="observacoes" class="input" value="${esc(r.observacoes || "")}" maxlength="300"></div>
    </form>`,
    rodape: `<button class="btn btn-fantasma" data-fechar>Cancelar</button>
             <button class="btn btn-primario" data-salvar>${icone("check", 16)} ${edicao ? "Salvar" : "Lançar no caixa"}</button>`,
  });

  const formulario = el.querySelector("[data-form-caixa]");
  const mostrarTipo = () => {  // rótulos e campos do tipo escolhido (só o gasto tem onde e centro de custo)
    el.querySelector("[data-tipos]").innerHTML = botoesTipo();
    el.querySelectorAll("[data-so-gasto]").forEach((c) => { c.hidden = tipo !== "Gasto"; });
    el.querySelector("[data-rotulo-descricao]").textContent = TEXTOS[tipo].descricao;
    el.querySelector("#cx-descricao").placeholder = TEXTOS[tipo].exemplo;
    el.querySelector("[data-rotulo-pessoa]").textContent = TEXTOS[tipo].pessoa;
  };
  el.querySelectorAll("[data-movimento]").forEach((botao) => botao.addEventListener("click", () => {
    movimento = botao.dataset.movimento;
    tipo = TIPOS[movimento][0];
    el.querySelectorAll("[data-movimento]").forEach((b) => b.classList.toggle("ativo", b === botao));
    mostrarTipo();
  }));
  el.querySelector("[data-tipos]").addEventListener("click", (e) => {
    const botao = e.target.closest("[data-tipo]");
    if (!botao) return;
    tipo = botao.dataset.tipo;
    mostrarTipo();
  });
  const select = el.querySelector("#cx-centro");
  let anterior = select.value;
  select.addEventListener("change", async () => {
    if (select.value === NOVO_CENTRO) {
      anterior = await tratarNovoCentro(select, anterior);
      invalidarCentros();
    } else {
      anterior = select.value;
    }
  });

  const salvar = async (evento) => {
    evento?.preventDefault();
    const dados = Object.fromEntries(new FormData(formulario));
    const corpo = { ...dados, movimento, tipo, valor: parseValor(dados.valor) };
    if (tipo !== "Gasto") Object.assign(corpo, { local: "", centro_custo: "" });
    if (!corpo.valor) {
      toast("Informe o valor.", "aviso");
      return;
    }
    if (tipo === "Retirada" && !corpo.pessoa?.trim() && !corpo.descricao?.trim()) {
      toast("Na retirada, informe quem retirou ou para quê.", "aviso");
      el.querySelector("#cx-pessoa").focus();
      return;
    }
    const limpo = Object.fromEntries(Object.entries(corpo).filter(([k, v]) => v !== "" || ["local", "centro_custo"].includes(k)));
    try {
      if (enviar) await enviar(limpo);
      else if (edicao) await api.put(`/api/caixa/${r.id}`, limpo);
      else await api.post("/api/caixa", limpo);
      toast(edicao ? "Lançamento atualizado."
        : `${tipo} de ${brl(corpo.valor)} ${["Venda", "Retirada"].includes(tipo) ? "lançada" : "lançado"} no caixa.`, "ok");
      fechar(true);
      window.dispatchEvent(new Event("caixa:atualizar"));
    } catch (erro) {
      toast(mensagemErro(erro), "erro", { duracao: 6000 });
    }
  };
  formulario.addEventListener("submit", salvar);
  el.querySelector("[data-salvar]").addEventListener("click", salvar);
}

export async function editarLancamento(id) {
  const registro = (tela.dados?.lancamentos || []).find((r) => r.id === Number(id));
  if (registro) formularioLancamento(registro);
}

export async function cancelarLancamento(id) {
  const registro = (tela.dados?.lancamentos || []).find((r) => r.id === Number(id));
  if (!registro) return;
  if (!await confirmar({ titulo: "Cancelar lançamento",
                         mensagem: `Cancelar ${NOME_TIPO[tipoDe(registro)] || "o lançamento"} de ${brl(registro.valor)}? Sai dos totais, mas continua no histórico.`,
                         textoConfirmar: "Cancelar lançamento", perigo: true })) return;
  try {
    await api.post(`/api/caixa/${id}/cancelar`, {});
    toast("Lançamento cancelado.", "ok");
    window.dispatchEvent(new Event("caixa:atualizar"));
  } catch (erro) {
    toast(mensagemErro(erro), "erro");
  }
}

export async function historicoLancamento(id) {
  let eventos = [];
  try {
    eventos = (await api.get(`/api/caixa/${id}/historico`)).eventos;
  } catch (erro) {
    toast(mensagemErro(erro), "erro");
    return;
  }
  abrirModal({
    titulo: "Histórico do lançamento",
    corpo: eventos.length ? `<ul class="lista-mini">${eventos.map((e) => `<li><div class="info">
        <div class="titulo">${esc(e.acao)} · ${dataHoraBR(e.quando)}</div>
        <div class="sutil">${esc(e.usuario || "")}${e.detalhes ? ` · ${esc(e.detalhes)}` : ""}</div></div></li>`).join("")}</ul>`
      : `<p class="sutil">Sem histórico.</p>`,
    rodape: `<button class="btn" data-fechar>Fechar</button>`,
  });
}
