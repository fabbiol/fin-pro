// Funcionários · Holerites: a lista por mês, o pagamento, o comprovante e a correção. O envio e a conferência ficam em reading.js.
import { api } from "../../api.js";
import { carregarCentros, opcoesCentro, tratarNovoCentro } from "../../centros.js";
import { icone } from "../../icons.js";
import { brl, confirmar, dataBR, dataHoraBR, debounce, esc, hojeISO, numeroBR, parseValor, toast } from "../../ui.js";
import { ORIGENS } from "../leitura/estado.js";
import { payrollHtml } from "./changes.js";
import * as pix from "./pix.js";
import * as reading from "./reading.js";
import {
  API, busy, cardLink, count, currentMonth, empty, formModal, isMonth, kindOf, kindOptions, kindValue, loadPeople, moneyField, monthName, notice,
  options, PAGE, PAID, PAYMENT, paymentFields, paymentStatus, PENDING, peopleOptions, personCell, readPayment, shortMonth, summaryItem, THIRTEENTH, typeTag,
  UNSIGNED, uploadButton, view,
} from "./state.js";

// period: "2026-11", "2026", "" (todos) ou null (ainda não escolhido) · part: uma das parcelas do 13º
const filters = { period: null, kind: "", part: "", status: "", q: "" };
const selected = new Set(); // holerites marcados para pagar, corrigir ou excluir juntos
let checkOpen = null; // o quadro do que mudou na folha: aberto ou fechado pela pessoa. Sem escolha, abre enquanto há o que pagar
const shown = new Map(); // os holerites que estão na tela (nesta lista ou na ficha de uma pessoa), pelo número
let data = null;

const query = () => ({
  mes: filters.period?.length === 7 ? filters.period : "", ano: filters.period?.length === 4 ? filters.period : "",
  tipo: filters.kind, parcela: filters.part, status: filters.status, q: filters.q.trim(),
});
/** Guarda os holerites que vão para a tela, para os botões de cada linha acharem o seu. */
export function remember(payslips) {
  shown.clear();
  payslips.forEach((p) => shown.set(p.id, p));
}
const payslipOf = (id) => shown.get(Number(id));
const periodName = () => (!filters.period ? "todos os meses" : filters.period.length === 4 ? filters.period : monthName(filters.period));
export const describe = (p) => `${p.tipo}${p.parcela ? ` (${p.parcela.toLowerCase()})` : ""} de ${p.mes_nome}`;

export function open(params) {
  if (!["mes", "ano", "tipo", "status"].some((name) => params.has(name))) return;
  Object.assign(filters, {
    period: isMonth(params.get("mes")) ? params.get("mes") : params.get("ano") || "", kind: params.get("tipo") || "", part: params.get("parcela") || "",
    status: params.get("status") || "", q: "",
  });
  selected.clear();
}

export async function load() {
  await loadPeople();
  if (reading.pending()) return reading.paint;
  const first = filters.period === null;
  if (first) filters.period = currentMonth();
  data = await api.get(`${API}/holerites`, query());
  if (first && !data.holerites.length) { // sem holerite neste mês: começa pelo mês mais novo que tem
    filters.period = data.meses[0] || "";
    if (data.meses.length) data = await api.get(`${API}/holerites`, query());
  }
  remember(data.holerites);
  return paint;
}

// ------------------------------------------------------------------ desenho

const receivedPayslips = () => data.recebidos.filter((item) => !item.comprovante);
const receivedReceipts = () => data.recebidos.filter((item) => item.comprovante);
const suggested = () => receivedReceipts().filter((item) => item.comprovante.sugerido);

/** O que chegou por e-mail ou Telegram e os comprovantes enviados aqui: cada um espera alguém conferir. */
function receivedHtml() {
  if (!data.recebidos.length) return "";
  const [slips, sure] = [receivedPayslips().length, suggested().length];
  return `<section class="card caixa-entrada">
    <header class="caixa-cabecalho"><h3>${icone("caixa", 18)} Para conferir <span class="chip info">${data.recebidos.length}</span></h3>
      <span class="sutil">Só quem tem acesso a Funcionários vê estes arquivos.</span><span class="espaco"></span>
      ${slips > 1 ? `<button class="btn btn-sm btn-primario" data-acao="conferir-recebidos">${icone("olho", 14)} Conferir os ${slips} holerites</button>` : ""}
      ${sure > 1 ? `<button class="btn btn-sm btn-primario" data-acao="registrar-recebidos">${icone("check", 14)} Dar baixa nos ${sure} encontrados</button>` : ""}</header>
    <ul class="caixa-lista">${data.recebidos.map((item) => (item.comprovante ? receiptHtml(item) : waitingHtml(item))).join("")}</ul></section>`;
}

function waitingRow(item, title, about, buttons, extra = "") {
  const [image, origin] = ORIGENS[item.origem] || ["arquivo", item.origem];
  const from = [`${origin}${item.origem === "tela" ? " por" : " de"} ${item.remetente || "remetente desconhecido"}`, item.assunto && `“${item.assunto}”`, dataHoraBR(item.recebido_em)];
  return `<li data-recebido="${esc(item.id)}"><span class="caixa-origem" title="${esc(origin)}">${icone(image, 16)}</span>
    <div class="caixa-info"><strong>${title}</strong>${about}<span class="sutil">${esc(from.filter(Boolean).join(" · "))}</span>${extra}</div>
    <div class="caixa-acoes">
      <a class="btn btn-sm btn-fantasma" href="${API}/holerites/rascunhos/${esc(item.arquivo_id)}" target="_blank" rel="noopener">${icone("arquivo", 14)} Abrir</a>
      ${buttons}
      <button class="btn-icone perigo" data-acao="descartar-recebido" data-id="${esc(item.id)}" title="Descartar"
        aria-label="Descartar ${esc(item.nome_arquivo)}">${icone("lixeira", 16)}</button></div></li>`;
}

const waitingHtml = (item) => waitingRow(item, esc(item.nome_arquivo), "",
  `<button class="btn btn-sm btn-primario" data-acao="conferir-recebidos" data-id="${esc(item.id)}">${icone("olho", 14)} Conferir</button>`);

/** Um comprovante e de qual holerite ele pode ser. O sugerido já vem escolhido. */
function receiptHtml(item) {
  const r = item.comprovante;
  const who = r.pessoas.length ? r.pessoas.join(" ou ") : r.beneficiario;
  const id = `rh-recebido-${esc(item.id)}`;
  const choice = r.holerites.length ? `<div class="campo rh-escolha"><label for="${id}">Qual holerite ele pagou?</label>
      <select id="${id}" class="input input-sm" data-mudar="escolher-holerite">${options([["", "Escolha o holerite"], ...r.holerites.map((p) => [p.id,
    `${p.funcionario} · ${describe(p)} · ${brl(p.valor)}${p.status === PAID ? " · já pago" : ""}`])], r.sugerido)}</select></div>` : "";
  return waitingRow(item, `Comprovante de ${r.valor === null ? "valor não lido" : brl(r.valor)}${r.data ? ` em ${dataBR(r.data)}` : ""}`,
    `<span>${who ? `para ${esc(who)}` : "não li quem recebeu"}</span>`,
    `${r.holerites.length ? `<button class="btn btn-sm btn-primario" data-acao="registrar-recebido" data-id="${esc(item.id)}" ${r.sugerido ? "" : "disabled"}>${icone("check", 14)} Dar baixa</button>` : ""}
      <button class="btn btn-sm btn-fantasma" data-acao="devolver-recebido" data-id="${esc(item.id)}" title="Mandar para Ler boletos, onde ficam os outros comprovantes">Não é de holerite</button>`,
    `${choice}<span class="rh-falta" data-aviso>${esc(receiptWarning(r, r.sugerido))}</span>`);
}

/** O que a pessoa precisa saber antes de dar baixa no holerite `chosen` com este comprovante. */
function receiptWarning(r, chosen) {
  const payslip = r.holerites.find((p) => p.id === Number(chosen));
  if (r.agendado) return `É um agendamento${r.data ? ` para ${dataBR(r.data)}` : ""}. Dê baixa só depois que o pagamento sair.`;
  if (r.repetido) return "O holerite com este valor já tem comprovante. Se for o mesmo pagamento, descarte este.";
  if (payslip && r.valor !== null && Math.abs(payslip.valor - r.valor) >= 0.01) return `O valor é diferente: este holerite é de ${brl(payslip.valor)}.`;
  if (payslip || !r.pessoas.length) return "";
  if (!r.holerites.length) return "O holerite desta pessoa ainda não está aqui. Envie o holerite e volte para dar baixa.";
  return r.holerites.some((p) => p.valor === r.valor) ? "Não achei com certeza. Escolha o holerite." : "Nenhum holerite desta pessoa tem este valor. Confira antes de escolher.";
}

const settle = (button, pairs) => busy(button, async () => {
  const { holerites: paid } = await api.post(`${API}/holerites/recebidos/registrar`, { comprovantes: pairs });
  toast(`${count(paid.length, "holerite pago", "holerites pagos")}, com o comprovante guardado.`, "ok");
  await view.redraw();
});
const chosenFor = (item) => Number(view.root.querySelector(`#rh-recebido-${CSS.escape(item.id)}`)?.value || 0);

function paint(target) {
  if (!data.meses.length) {
    target.innerHTML = `${receivedHtml()}<section class="card">${empty("arquivo", "Envie os holerites",
      `Pode ser o PDF da contabilidade com todo mundo junto, um arquivo de cada pessoa ou uma foto. O Fin Pro separa por pessoa, lê o nome,
      o mês e os valores, e você confere antes de guardar. Quem ainda não está no cadastro entra sozinho. Os comprovantes do pagamento
      também podem ser enviados aqui.`,
      `<div class="linha-botoes">${uploadButton()}</div><p class="sutil">Também dá para arrastar os arquivos para esta tela.</p>`)}</section>`;
    return;
  }
  const years = [...new Set(data.meses.map((m) => m.slice(0, 4)))];
  const months = [...new Set([...data.meses, ...(filters.period?.length === 7 ? [filters.period] : [])])].sort().reverse();
  target.innerHTML = `${receivedHtml()}
    <section class="card barra-filtros">
      <div class="filtros-linha">
        <label class="busca">${icone("busca", 16)}<input id="rh-busca" class="input" type="search" value="${esc(filters.q)}" autocomplete="off"
          placeholder="Buscar nome ou função" aria-label="Buscar pelo nome ou pela função" data-digitar="buscar-holerite"></label>
        <select id="rh-periodo" class="input input-sm rh-curto" aria-label="Mês ou ano" data-mudar="periodo-holerites">
          <option value="">Todos os meses</option>
          <optgroup label="Mês">${options(months.map((m) => [m, monthName(m)]), filters.period)}</optgroup>
          <optgroup label="Ano inteiro">${options(years.map((y) => [y, `Ano de ${y}`]), filters.period)}</optgroup></select>
        <select id="rh-situacao" class="input input-sm rh-curto" aria-label="Situação" data-mudar="situacao-holerites">
          ${options([["", "Todas as situações"], [PENDING, "A pagar"], [PAID, "Pagos"], [UNSIGNED, UNSIGNED]], filters.status)}</select>
        ${uploadButton("Enviar assinados", "btn", "enviar-assinados")}
        ${uploadButton()}
      </div>
    </section>
    <div id="rh-lista">${resultHtml()}</div>`;
}

function paintResult() {
  const box = view.root?.querySelector("#rh-lista");
  if (box) box.innerHTML = resultHtml();
}

function resultHtml() {
  const chips = (action, chosen, all, groups) => `<div class="chips-situacao rh-tipos">${
    [["", all, groups.reduce((sum, [, , total]) => sum + total, 0)], ...groups].map(([value, label, total]) => `<button data-acao="${action}"
      class="chip-filtro ${chosen === value ? "ativo" : ""}" data-valor="${esc(value)}" aria-pressed="${chosen === value}">${esc(label)} (${total})</button>`).join("")}</div>`;
  const late = data.atrasados;
  return `
    ${chips("tipo-holerites", filters.kind, "Todos", data.por_tipo.map((t) => [t.tipo, t.tipo, t.quantidade]))}
    ${filters.kind === THIRTEENTH ? chips("parcela-holerites", filters.part, "Todas as parcelas", data.por_parcela.map((i) => [i.parcela, i.parcela, i.quantidade])) : ""}
    <section class="resumo-lista rh-quatro">
      ${summaryItem("Total líquido", brl(data.total.valor), count(data.total.quantidade, "holerite", "holerites"))}
      ${summaryItem("Pago", brl(data.pagos.valor), count(data.pagos.quantidade, "holerite", "holerites"), "ok")}
      ${summaryItem("A pagar", brl(data.a_pagar.valor), count(data.a_pagar.quantidade, "holerite", "holerites"))}
      ${summaryItem("Atrasado", brl(late.valor), count(late.quantidade, "holerite", "holerites"), late.quantidade ? "erro" : "")}
    </section>
    ${data.sem_holerite.length ? `<div class="rh-espaco">${notice("aviso", `<strong>Ainda sem holerite de pagamento em ${esc(periodName())}:</strong>
      ${data.sem_holerite.map((p) => cardLink(p.id, p.nome)).join(", ")}. Quem não é registrado ou ficou afastado: informe no <a href="${PAGE}?aba=cadastro">Cadastro</a>.`)}</div>` : ""}
    ${data.sem_assinatura.length ? `<div class="rh-espaco">${notice("info", `<strong>Ainda sem o holerite assinado em ${esc(periodName())}:</strong>
      ${data.sem_assinatura.map((p) => {
    const about = [p.tipos.every((kind) => kind === PAYMENT) ? "" : p.tipos.join(" e "), p.comprovante ? "tem o comprovante" : ""].filter(Boolean);
    return `${cardLink(p.id, p.nome)}${about.length ? ` (${esc(about.join(", "))})` : ""}`;
  }).join(", ")}.
      Pela lei, a prova do pagamento é o holerite assinado ou o comprovante do depósito na conta da pessoa.
      <button class="btn btn-sm" data-acao="ver-sem-assinatura">Ver só estes</button>`)}</div>` : ""}
    ${data.mudancas ? payrollHtml(data.mudancas, checkOpen ?? data.mudancas.a_pagar) : ""}
    <section class="card tabela-card">
      <div class="acoes-lote" id="rh-lote" ${selected.size ? "" : "hidden"}>${batchHtml()}</div>
      ${data.holerites.length ? `<div class="tabela-wrap">${tableHtml()}</div>
        <div class="rh-rodape-tabela"><span class="sutil">Os holerites entram em Gastos somados, no centro de custo, sem o nome de ninguém.</span>
          <a class="btn btn-sm btn-fantasma" href="${exportUrl()}">${icone("planilha", 15)} Excel</a></div>`
      : empty("busca", "Nenhum holerite com estes filtros", `Nada encontrado em ${esc(periodName())}.`,
        `<button class="btn" data-acao="limpar-filtros-holerites">Ver todos</button>`)}
    </section>`;
}

const exportUrl = () => `${API}/holerites/exportar?${new URLSearchParams(Object.entries(query()).filter(([, value]) => value))}`;

const total = (payslips) => payslips.reduce((sum, p) => sum + p.valor, 0);
const chosenOnes = () => data.holerites.filter((p) => selected.has(p.id));

function batchHtml() {
  const chosen = chosenOnes();
  return `<span>${count(chosen.length, "marcado", "marcados")} · ${brl(total(chosen))}</span>
    ${chosen.length < data.holerites.length ? `<button class="btn btn-sm" data-acao="marcar-todos-holerites">Marcar todos (${data.holerites.length})</button>` : ""}
    <button class="btn btn-sm" data-acao="desmarcar-holerites">Desmarcar</button><span class="espaco"></span>
    <button class="btn btn-sm" data-acao="mudar-tipo-holerites">${icone("editar", 14)} Mudar tipo ou parcela</button>
    <button class="btn btn-sm rh-excluir" data-acao="excluir-holerites">${icone("lixeira", 14)} Excluir</button>
    ${chosen.some((p) => p.status === PENDING) ? `<button class="btn btn-sm btn-primario" data-acao="pagar-holerites">${icone("check", 15)} Marcar como pagos</button>` : ""}`;
}

function tableHtml() {
  return `<table class="tabela"><thead><tr>
    <th class="col-check"><input type="checkbox" data-mudar="marcar-holerites" value="todos" aria-label="Marcar todos"
      ${data.holerites.every((p) => selected.has(p.id)) ? "checked" : ""}></th>
    <th>Funcionário</th><th>Tipo</th><th>Mês</th><th class="num">Líquido</th><th>Situação</th><th>Arquivos</th><th class="col-acoes">Ações</th></tr></thead>
    <tbody>${data.holerites.map((p) => rowHtml(p)).join("")}</tbody></table>`;
}

/** Uma linha da lista. Na ficha da pessoa (`card`) saem o nome e a caixa de marcar. */
export function rowHtml(p, { card = false } = {}) {
  const proof = (field, label, image, hint) => (p[`tem_${field}`]
    ? `<span><a class="btn btn-sm btn-fantasma" href="${file}/${field}" target="_blank" rel="noopener">${icone(image, 14)} ${label}</a>
        <button class="btn-icone perigo rh-mini" data-acao="tirar-arquivo" data-id="${p.id}" data-campo="${field}" title="Tirar o ${label.toLowerCase()}"
          aria-label="Tirar o ${label.toLowerCase()} de ${esc(p.funcionario)}">${icone("x", 13)}</button></span>`
    : `<label class="btn btn-sm btn-fantasma" tabindex="0" role="button" data-teclar="abrir-arquivos" title="${hint}">${icone("mais", 14)} ${label}
        <input type="file" accept="application/pdf,image/*,.heic,.heif" data-mudar="anexar-arquivo" data-id="${p.id}" data-campo="${field}" hidden></label>`);
  const file = `${API}/holerites/${p.id}`;
  return `<tr class="${selected.has(p.id) && !card ? "selecionado" : ""}">
    ${card ? "" : `<td class="col-check"><input type="checkbox" data-mudar="marcar-holerites" value="${p.id}" ${selected.has(p.id) ? "checked" : ""}
      aria-label="Marcar o holerite de ${esc(p.funcionario)}"></td>
    <td data-rotulo="Funcionário">${personCell(p.funcionario_id, p.funcionario)}${p.observacoes ? `<div class="sutil">${esc(p.observacoes)}</div>` : ""}</td>`}
    <td data-rotulo="Tipo">${typeTag(p.tipo, p.parcela)}</td>
    <td data-rotulo="Mês">${shortMonth(p.competencia)}</td>
    <td class="num" data-rotulo="Líquido">${brl(p.valor)}${p.proventos ? `<div class="sutil">bruto ${numeroBR(p.proventos)}</div>` : ""}</td>
    <td data-rotulo="Situação">${paymentStatus(p)}</td>
    <td data-rotulo="Arquivos"><div class="rh-arquivos">
      ${p.tem_arquivo ? `<a class="btn btn-sm btn-fantasma" href="${file}/arquivo" target="_blank" rel="noopener">${icone("arquivo", 14)} Holerite</a>` : ""}
      ${proof("comprovante", "Comprovante", "clipe", `Guardar o comprovante do Pix ou do depósito${p.status === PAID ? "" : " e dar baixa"}`)}
      ${proof("assinado", "Assinado", "check", "Guardar o holerite assinado pela pessoa")}</div></td>
    <td class="col-acoes">
      ${p.status === PENDING && p.valor ? `<button class="btn-icone" data-acao="pix-do-holerite" data-id="${p.id}" title="Pagar com Pix" aria-label="Pagar ${esc(p.funcionario)} com Pix">${icone("pix", 16)}</button>` : ""}
      ${p.status === PENDING ? `<button class="btn-icone ok" data-acao="pagar-holerite" data-id="${p.id}" title="Marcar como pago" aria-label="Marcar como pago">${icone("check", 16)}</button>` : ""}
      <button class="btn-icone" data-acao="editar-holerite" data-id="${p.id}" title="Corrigir" aria-label="Corrigir">${icone("editar", 16)}</button>
      <button class="btn-icone perigo" data-acao="excluir-holerite" data-id="${p.id}" title="Excluir" aria-label="Excluir">${icone("lixeira", 16)}</button></td></tr>`;
}

// ------------------------------------------------------------------ ações

/** Busca de novo só a lista: o campo de busca continua com a pessoa. */
let asked = 0;
async function refresh() {
  const mine = ++asked;
  await busy(null, async () => {
    const fresh = await api.get(`${API}/holerites`, query());
    if (mine !== asked) return;
    data = fresh;
    remember(data.holerites);
    paintResult();
  });
}
const searchSoon = debounce(refresh, 300);

function pay(payslips) {
  const one = payslips.length === 1 ? payslips[0] : null;
  formModal({
    titulo: one ? "Marcar como pago" : `Marcar ${payslips.length} holerites como pagos`,
    corpo: `<p>${one ? `${esc(one.funcionario)} · ${esc(describe(one))}` : count(payslips.length, "holerite", "holerites")} · <strong>${brl(total(payslips))}</strong></p>
      <div class="campo"><label for="rh-dia-pago">Dia em que foi pago</label>
      <input id="rh-dia-pago" name="data" type="date" class="input" max="${hojeISO()}" value="${hojeISO()}" autofocus></div>`,
    salvar: "Marcar como pago",
    onSave: async (form) => {
      const day = form.elements.data.value;
      if (!day) throw new Error("Informe o dia em que foi pago.");
      const result = await api.post(`${API}/holerites/pagar`, { ids: payslips.map((p) => p.id), data: day });
      selected.clear();
      toast(`${count(result.pagos, "holerite marcado", "holerites marcados")} como pago${result.pagos === 1 ? "" : "s"}.`, "ok");
      await view.redraw();
    },
  });
}

/** Exclui um ou vários holerites, depois de dizer quais são. */
export async function removePayslips(payslips, button) {
  const one = payslips.length === 1 ? payslips[0] : null;
  const kinds = [...new Set(payslips.map(describe))];
  const paid = payslips.filter((p) => p.status === PAID).length;
  const what = one ? `${one.funcionario} · ${describe(one)}` : `${payslips.length} holerites${kinds.length === 1 ? ` · ${kinds[0]}` : ""}`;
  const already = one ? `, pago em ${dataBR(one.data_pagamento)}` : `, ${paid === payslips.length ? "todos já pagos" : count(paid, "já pago", "já pagos")}`;
  const ok = await confirmar({
    titulo: one ? "Excluir holerite" : `Excluir ${payslips.length} holerites`, perigo: true, textoConfirmar: one ? "Excluir" : `Excluir os ${payslips.length}`,
    mensagem: `${what} · ${brl(total(payslips))}${paid ? already : ""}. ${one ? "Ele sai" : "Eles saem"} da lista, dos Gastos e do Fechamento do mês. ${
      one ? "A pessoa continua" : "As pessoas continuam"} no cadastro.`,
  });
  if (!ok) return;
  await busy(button, async () => {
    const { excluidos } = await api.post(`${API}/holerites/excluir`, { ids: payslips.map((p) => p.id) });
    selected.clear();
    toast(`${count(excluidos, "holerite excluído", "holerites excluídos")}.`, "ok");
    await view.redraw();
  });
}

/** Grava; se ficar igual a outro holerite guardado, pergunta antes. Devolve false se a pessoa desistir. */
async function unlessRepeated(send, question) {
  try {
    await send({});
  } catch (erro) {
    if (erro.codigo !== "repetido") throw erro;
    if (!await confirmar({ titulo: "Holerite repetido", ...question(erro) })) return false;
    await send({ confirmado: true });
  }
  return true;
}

/** Muda o tipo, a parcela do 13º ou o mês de vários holerites de uma vez. */
export function changeKind(payslips) {
  const same = payslips.every((p) => kindValue(p) === kindValue(payslips[0]));
  formModal({
    titulo: "Mudar tipo ou parcela",
    corpo: `<p>${payslips.length === 1 ? `${esc(payslips[0].funcionario)} · ${esc(describe(payslips[0]))}` : `Vale para os ${payslips.length} holerites.`}</p>
      <div class="grade-campos"><div class="campo"><label for="rh-novo-tipo">Tipo</label><select id="rh-novo-tipo" name="tipo" class="input" autofocus>${
        kindOptions(same ? kindValue(payslips[0]) : "", "Não mudar")}</select></div>
      <div class="campo"><label for="rh-novo-mes">Mês</label><input id="rh-novo-mes" name="competencia" type="month" class="input">
        <small class="sutil">Em branco, o mês não muda.</small></div></div>`,
    salvar: "Mudar",
    onSave: async (form) => {
      const { tipo, competencia } = form.elements;
      const body = { ids: payslips.map((p) => p.id), ...(tipo.value ? kindOf(tipo.value) : {}), ...(competencia.value ? { competencia: competencia.value } : {}) };
      let changed = 0;
      const done = await unlessRepeated(async (extra) => { changed = (await api.post(`${API}/holerites/tipo`, { ...body, ...extra })).alterados; },
        (erro) => ({ mensagem: `${erro.message} Mudar mesmo assim?`, textoConfirmar: "Mudar mesmo assim" }));
      if (!done) return false;
      if (filters.kind && body.tipo) Object.assign(filters, { kind: body.tipo, part: filters.part && body.parcela }); // a lista continua mostrando os que mudaram
      if (filters.period?.length === 7 && body.competencia) filters.period = body.competencia;
      selected.clear();
      toast(changed ? `${count(changed, "holerite mudado", "holerites mudados")}.` : "Nada mudou: já estava assim.", changed ? "ok" : "info");
      await view.redraw();
      return true;
    },
  });
}

async function edit(payslip) {
  const centers = await carregarCentros().catch(() => []);
  formModal({
    titulo: "Corrigir holerite",
    tamanho: "lg",
    extra: payslip.tem_arquivo ? `<a class="btn btn-fantasma" href="${API}/holerites/${payslip.id}/arquivo" target="_blank" rel="noopener">${icone("arquivo", 15)} Ver o arquivo</a>
      <span class="espaco"></span>` : "",
    corpo: `<div class="grade-campos">
      <div class="campo col-2"><label for="rh-pessoa">Funcionário</label><select id="rh-pessoa" name="funcionario_id" class="input">${peopleOptions(payslip.funcionario_id)}</select></div>
      <div class="campo"><label for="rh-tipo">Tipo</label><select id="rh-tipo" name="tipo" class="input">${kindOptions(kindValue(payslip))}</select></div>
      <div class="campo"><label for="rh-mes">Mês</label><input id="rh-mes" name="competencia" type="month" class="input" value="${esc(payslip.competencia)}"></div>
      ${moneyField("valor", "Valor líquido", numeroBR(payslip.valor), { required: true })}
      ${moneyField("proventos", "Total de vencimentos", numeroBR(payslip.proventos))}
      ${moneyField("descontos", "Total de descontos", numeroBR(payslip.descontos))}
      ${moneyField("salario_base", "Salário base", numeroBR(payslip.salario_base))}
      ${moneyField("inss", "INSS", numeroBR(payslip.inss))}
      ${moneyField("irrf", "Imposto de renda", numeroBR(payslip.irrf))}
      ${moneyField("fgts", "FGTS do mês", numeroBR(payslip.fgts))}
      <div class="campo"><label for="rh-centro">Centro de custo</label><select id="rh-centro" name="centro_custo" class="input" data-centro-select>
        ${opcoesCentro(centers, payslip.centro_custo)}</select></div>
      <div class="campo col-2"><label for="rh-obs">Observações</label><input id="rh-obs" name="observacoes" class="input" maxlength="500" autocomplete="off" value="${esc(payslip.observacoes || "")}"></div>
      <div class="col-2">${paymentFields("rh-pago-um", { pago: payslip.status === PAID, data: (payslip.data_pagamento || payslip.vencimento || "").slice(0, 10) })}</div>
      ${payslip.itens?.length ? `<details class="col-2"><summary>Itens do holerite (${payslip.itens.length})</summary>${reading.itemsTable(payslip.itens)}</details>` : ""}
    </div>`,
    onReady: (form) => {
      let center = payslip.centro_custo || "";
      form.elements.centro_custo.addEventListener("change", async (e) => { center = await tratarNovoCentro(e.target, center); });
    },
    onSave: async (form) => {
      const field = form.elements;
      if (!field.funcionario_id.value) throw new Error("Escolha o funcionário.");
      if (!field.competencia.value) throw new Error("Informe o mês a que o holerite se refere.");
      const amounts = Object.fromEntries(["valor", "proventos", "descontos", "salario_base", "inss", "irrf", "fgts"]
        .map((name) => [name, parseValor(field[name].value)]));
      if (amounts.valor === null) throw new Error("Informe o valor líquido.");
      if (Object.values(amounts).some(Number.isNaN)) throw new Error("Confira os valores. Use só números, como 1.234,56.");
      const body = {
        funcionario_id: Number(field.funcionario_id.value), ...kindOf(field.tipo.value), competencia: field.competencia.value, ...amounts, centro_custo: field.centro_custo.value,
        observacoes: field.observacoes.value, ...readPayment(form),
      };
      const done = await unlessRepeated((extra) => api.patch(`${API}/holerites/${payslip.id}`, { ...body, ...extra }),
        (erro) => ({ mensagem: `${erro.message} O outro é de ${brl(erro.detalhe.repetido.valor)}. Ficar com os dois?`, textoConfirmar: "Ficar com os dois" }));
      if (!done) return false;
      toast("Holerite corrigido.", "ok");
      await view.redraw();
      return true;
    },
  });
}

/** O que dizer quando o arquivo de um holerite foi guardado. O comprovante também dá baixa, com o dia que foi lido nele. */
function attached({ valor, data_pagamento: day, comprovante }, field) {
  if (field === "assinado") toast("Holerite assinado guardado.", "ok");
  else if (comprovante.valor !== null && Math.abs(comprovante.valor - valor) >= 0.01) {
    toast(`Comprovante guardado, mas confira: ele é de ${brl(comprovante.valor)} e o holerite é de ${brl(valor)}.`, "erro", { duracao: 9000 });
  } else toast(comprovante.agendado ? "Comprovante guardado. Como é um agendamento, o holerite continua a pagar." : `Comprovante guardado. Pago em ${dataBR(day)}.`, "ok");
}

export const actions = {
  "ver-folha": (button) => {
    checkOpen = button.getAttribute("aria-expanded") !== "true";
    paintResult();
    view.root.querySelector("[data-acao=ver-folha]").focus();
  },
  "conferir-recebidos": (button) => reading.receiveStored(receivedPayslips().filter((item) => !button.dataset.id || item.id === button.dataset.id)),
  "escolher-holerite": (select) => {
    const row = select.closest("[data-recebido]");
    const { comprovante } = data.recebidos.find((item) => item.id === row.dataset.recebido);
    row.querySelector("[data-acao=registrar-recebido]").disabled = !select.value;
    row.querySelector("[data-aviso]").textContent = receiptWarning(comprovante, select.value);
  },
  "registrar-recebido": (button) => settle(button, [{ id: button.dataset.id, holerite_id: chosenFor({ id: button.dataset.id }) }]),
  "registrar-recebidos": (button) => {
    const pairs = suggested().map((item) => ({ id: item.id, holerite_id: chosenFor(item) })).filter((pair) => pair.holerite_id);
    return pairs.length ? settle(button, pairs) : undefined;
  },
  "devolver-recebido": async (button) => {
    const ok = await confirmar({
      titulo: "Não é de holerite?", mensagem: "O comprovante vai para Ler boletos, onde todos os usuários podem ver.", textoConfirmar: "Mandar para Ler boletos",
    });
    if (!ok) return;
    await busy(button, async () => {
      await api.post(`${API}/holerites/recebidos/${button.dataset.id}/devolver`);
      toast("O comprovante está em Ler boletos, para conferir.", "ok");
      await view.redraw();
    });
  },
  "descartar-recebido": async (button) => {
    const item = data.recebidos.find((received) => received.id === button.dataset.id);
    const ok = await confirmar({
      titulo: item.comprovante ? "Descartar o comprovante?" : "Descartar o holerite recebido?", mensagem: `${item.nome_arquivo} sai desta lista e não é guardado.`,
      textoConfirmar: "Descartar", perigo: true,
    });
    if (!ok) return;
    await busy(button, async () => {
      await api.post(`${API}/holerites/recebidos/descartar`, { rascunhos: [item.id] });
      await view.redraw();
    });
  },
  "buscar-holerite": (input) => {
    filters.q = input.value;
    selected.clear();
    searchSoon();
  },
  "periodo-holerites": (select) => {
    Object.assign(filters, { period: select.value, kind: "", part: "" });
    selected.clear();
    refresh();
  },
  "situacao-holerites": (select) => {
    filters.status = select.value;
    selected.clear();
    refresh();
  },
  "ver-sem-assinatura": () => {
    filters.status = UNSIGNED;
    selected.clear();
    view.redraw();
  },
  "tipo-holerites": (button) => {
    Object.assign(filters, { kind: button.dataset.valor, part: "" });
    selected.clear();
    refresh();
  },
  "parcela-holerites": (button) => {
    filters.part = button.dataset.valor;
    selected.clear();
    refresh();
  },
  "limpar-filtros-holerites": () => {
    Object.assign(filters, { period: "", kind: "", part: "", status: "", q: "" });
    view.redraw();
  },
  "marcar-holerites": (input) => {
    const chosen = input.value === "todos" ? data.holerites.map((p) => p.id) : [Number(input.value)];
    chosen.forEach((id) => (input.checked ? selected.add(id) : selected.delete(id)));
    const { value } = input;
    paintResult();
    view.root.querySelector(`#rh-lista input[data-mudar=marcar-holerites][value="${value}"]`)?.focus();
  },
  "marcar-todos-holerites": () => {
    data.holerites.forEach((p) => selected.add(p.id));
    paintResult();
  },
  "desmarcar-holerites": () => {
    selected.clear();
    paintResult();
  },
  "mudar-tipo-holerites": () => changeKind(chosenOnes()),
  "excluir-holerites": (button) => removePayslips(chosenOnes(), button),
  "pagar-holerites": () => pay(chosenOnes().filter((p) => p.status === PENDING)),
  "pagar-holerite": (button) => pay([payslipOf(button.dataset.id)]),
  "pix-do-holerite": (button) => pix.open(button, payslipOf(button.dataset.id), describe),
  "editar-holerite": (button) => busy(button, () => edit(payslipOf(button.dataset.id))),
  "excluir-holerite": (button) => removePayslips([payslipOf(button.dataset.id)], button),
  "anexar-arquivo": async (input) => {
    const { id, campo: field } = input.dataset;
    const file = input.files[0];
    input.value = "";
    if (!file) return;
    const label = input.closest("label");
    label.classList.add("rh-ocupado");
    await busy(null, async () => {
      attached(await api.enviarPara(`${API}/holerites/${id}/${field}`, file), field);
      await view.redraw();
    });
    label.classList.remove("rh-ocupado");
  },
  "tirar-arquivo": async (button) => {
    const p = payslipOf(button.dataset.id);
    const { campo: field } = button.dataset;
    const ok = await confirmar({
      titulo: `Tirar o ${field}`, mensagem: `O holerite de ${p.funcionario} fica sem o ${field}. Você pode anexar outro depois.`, textoConfirmar: "Tirar", perigo: true,
    });
    if (!ok) return;
    await busy(button, async () => {
      await api.del(`${API}/holerites/${p.id}/${field}`);
      await view.redraw();
    });
  },
};
