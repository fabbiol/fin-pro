// Funcionários · Vales: o dinheiro adiantado a cada pessoa, em quantas parcelas volta, o que a contabilidade precisa descontar na próxima
// folha e o que o holerite não descontou.
import { api } from "../../api.js";
import { icone } from "../../icons.js";
import { brl, confirmar, copiar, dataBR, esc, hojeISO, numeroBR, parseValor, toast } from "../../ui.js";
import {
  API, busy, cardLink, count, empty, formModal, isMonth, loadPeople, moneyField, monthName, notice, PAGE, peopleOptions, personCell, personOf, shiftMonth, shortMonth,
  summaryItem, view,
} from "./state.js";

const CLOSED = "Quitado";
const MISSED = ["Não descontado", "Descontou só parte"];
const STATUS = { "Descontado": "ok", "A descontar": "info", "Não descontado": "erro", "Descontou só parte": "aviso", "Conferir no holerite": "aviso", [CLOSED]: "apagado" };
let data = null;
let showClosed = false; // mostrar também os quitados

export async function load() {
  [data] = await Promise.all([api.get(`${API}/vales`), loadPeople()]);
  return paint;
}

const entryOf = (id) => data.vales.find((v) => v.id === Number(id));
const chip = (status) => `<span class="chip ${STATUS[status]}">${esc(status)}</span>`;

// ------------------------------------------------------------------ desenho

function paint(target) {
  const open = data.vales.filter((v) => v.situacao !== CLOSED);
  const { proxima_folha: next } = data;
  if (!data.vales.length && !data.sem_vale.length) {
    target.innerHTML = `<section class="card">${empty("carteira", "Nenhum vale lançado", "Lance o dinheiro adiantado a cada pessoa. O Fin Pro divide em parcelas e confere no holerite se a contabilidade descontou.",
      `<button class="btn btn-primario" data-acao="novo-vale">${icone("mais", 16)} Lançar vale</button>`)}</section>`;
    return;
  }
  const missed = open.filter((v) => MISSED.includes(v.situacao));
  const shown = showClosed ? data.vales : open;
  target.innerHTML = `
    <section class="resumo-lista">
      ${summaryItem("Falta descontar", brl(data.falta), open.length ? count(open.length, "vale em aberto", "vales em aberto") : "tudo quitado")}
      ${summaryItem(next?.mes ? `Na folha de ${monthName(next.mes)}` : "Na próxima folha", brl(next?.total || 0), next ? "peça para a contabilidade descontar" : "nada para descontar")}
      ${summaryItem("Não descontados no holerite", String(missed.length), missed.length ? "o holerite chegou sem o desconto" : "", missed.length ? "erro" : "")}</section>
    ${next ? nextHtml(next) : ""}
    ${data.sem_vale.length ? unknownHtml() : ""}
    <section class="card tabela-card"><div class="card-cabecalho rh-cabecalho"><h3>${icone("carteira", 17)} Vales e empréstimos</h3>
      <div class="linha-botoes">${data.vales.length > open.length ? `<label class="rh-marcar"><input type="checkbox" data-mudar="mostrar-quitados" ${showClosed ? "checked" : ""}>
        Mostrar os quitados (${data.vales.length - open.length})</label>` : ""}
        <button class="btn btn-sm btn-primario" data-acao="novo-vale">${icone("mais", 15)} Lançar vale</button></div></div>
      ${shown.length ? `<div class="tabela-wrap">${tableHtml(shown)}</div>` : `<div class="card-corpo sutil">Nenhum vale em aberto.</div>`}</section>`;
}

const partOf = ({ numero, parcelas }) => (parcelas > 1 ? `parcela ${numero} de ${parcelas}, ` : "");

/** O que pedir para a contabilidade descontar, com um botão que copia a lista para mandar por mensagem. */
const nextHtml = (next) => `<section class="card tabela-card"><div class="card-cabecalho rh-cabecalho"><h3>${icone("lista", 17)} Para descontar na ${next.mes ? `folha de ${esc(monthName(next.mes))}` : "próxima folha"}</h3>
    <button class="btn btn-sm" data-acao="copiar-vales">${icone("copiar", 14)} Copiar a lista</button></div>
  <ul class="rh-lista">${next.itens.map((i) => `<li><span>${cardLink(i.funcionario_id, i.funcionario)}
    <span class="sutil">${partOf(i)}vale de ${dataBR(i.data)}</span>${i.atrasada_de ? ` <span class="rh-falta">não veio no holerite de ${esc(monthName(i.atrasada_de))}</span>` : ""}</span>
    <strong>${brl(i.valor)}</strong></li>`).join("")}</ul></section>`;

const unknownHtml = () => `<section class="card tabela-card"><div class="card-cabecalho rh-cabecalho"><h3>${icone("alerta", 17)} Descontos sem vale lançado</h3></div>
  <ul class="rh-lista">${data.sem_vale.map((u) => `<li><span>${cardLink(u.funcionario_id, u.funcionario)} <span class="sutil">no holerite de ${esc(monthName(u.mes))}</span></span>
    <strong>${brl(u.valor)}</strong><button class="btn btn-sm" data-acao="novo-vale" data-pessoa="${u.funcionario_id}" data-mes="${u.mes}" data-valor="${u.valor}"
      aria-label="Lançar o vale de ${esc(u.funcionario)}">${icone("mais", 14)} Lançar o vale</button></li>`).join("")}</ul>
  <div class="rh-rodape-tabela"><span class="sutil">O holerite descontou um vale ou adiantamento que não está aqui. Confira se a pessoa recebeu mesmo esse dinheiro.</span></div></section>`;

function partsHtml(v) {
  const done = v.descontos.filter((p) => p.situacao === "Descontado").length;
  if (v.parcelas === 1) return `de uma vez<div class="sutil">no holerite de ${esc(shortMonth(v.descontos[0].em[0] || v.descontos[0].mes))}</div>`;
  return `${v.parcelas} vezes de ${brl(v.descontos[0].valor)}<div class="sutil">${done ? `${done} de ${v.parcelas} ${done === 1 ? "descontada" : "descontadas"}` : `a partir de ${esc(shortMonth(v.primeiro_mes))}`}</div>
    <details class="rh-mais"><summary>Ver as parcelas</summary><ul class="rh-parcelas">${v.descontos.map((p) => `<li>${esc(shortMonth(p.mes))} <span>${brl(p.valor)}</span> ${chip(p.situacao)}</li>`).join("")}</ul></details>`;
}

const actionsHtml = (v) => (v.holerite_id ? `<a class="btn btn-sm btn-fantasma" href="${PAGE}?aba=holerites&mes=${v.primeiro_mes}&tipo=Adiantamento">${icone("arquivo", 14)} Ver o recibo</a>` : `
  ${v.quitado_em ? `<button class="btn btn-sm btn-fantasma" data-acao="reabrir-vale" data-id="${v.id}">${icone("desfazer", 14)} Reabrir</button>`
    : v.falta ? `<button class="btn btn-sm" data-acao="quitar-vale" data-id="${v.id}" title="Dar como quitado">${icone("check", 14)} Quitar</button>` : ""}
  <button class="btn-icone" data-acao="editar-vale" data-id="${v.id}" title="Mudar" aria-label="Mudar o vale de ${esc(v.funcionario)}">${icone("editar", 16)}</button>
  <button class="btn-icone perigo" data-acao="excluir-vale" data-id="${v.id}" title="Excluir" aria-label="Excluir o vale de ${esc(v.funcionario)}">${icone("lixeira", 16)}</button>`);

/** Onde o dinheiro conta em Gastos, quando não é por aqui. */
const placeHtml = (v) => (v.pago_em ? `<div class="sutil">pago por ${v.pago_em.onde === "Pix" ? "Pix" : "dinheiro do Caixa"}</div>` : v.ja_lancado ? `<div class="sutil">já está em Pix ou no Caixa</div>` : "");

const tableHtml = (list, card = false) => `<table class="tabela rh-sem-marcar"><thead><tr>${card ? "" : "<th>Funcionário</th>"}<th>Entregue em</th><th class="num">Valor</th><th>Desconto</th><th class="num">Falta</th>
    <th>Situação</th><th class="col-acoes">Ações</th></tr></thead><tbody>${list.map((v) => `<tr>
  ${card ? "" : `<td data-rotulo="Funcionário">${personCell(v.funcionario_id, v.funcionario)}</td>`}
  <td data-rotulo="Entregue em">${dataBR(v.data)}${v.observacoes ? `<div class="sutil">${esc(v.observacoes)}</div>` : ""}${placeHtml(v)}</td>
  <td class="num" data-rotulo="Valor"><strong>${brl(v.valor)}</strong></td><td data-rotulo="Desconto">${partsHtml(v)}</td>
  <td class="num" data-rotulo="Falta">${v.falta ? brl(v.falta) : "—"}</td>
  <td data-rotulo="Situação">${chip(v.situacao)}${v.quitado_em ? `<div class="sutil rh-junto">em ${dataBR(v.quitado_em)}</div>` : ""}</td>
  <td class="col-acoes">${actionsHtml(v)}</td></tr>`).join("")}</tbody></table>`;

/** Os vales de uma pessoa, para a ficha dela. */
export function sectionHtml(personId) {
  const mine = data.vales.filter((v) => v.funcionario_id === personId);
  return `<section class="card tabela-card"><div class="card-cabecalho rh-cabecalho"><h3>${icone("carteira", 17)} Vales e empréstimos</h3>
      <button class="btn btn-sm" data-acao="novo-vale" data-pessoa="${personId}">${icone("mais", 15)} Lançar vale</button></div>
    ${mine.length ? `<div class="tabela-wrap">${tableHtml(mine, true)}</div>` : `<div class="card-corpo sutil">Nenhum vale lançado.</div>`}</section>`;
}

// ------------------------------------------------------------------ lançar e mudar

/** O mês do primeiro desconto: o do dia do vale ou, se o holerite dele já chegou, o seguinte. */
function firstMonth(personId, day) {
  const last = data.ultimo_holerite[personId];
  const month = (day || hojeISO()).slice(0, 7);
  return last && last >= month ? shiftMonth(last, 1) : month;
}

/** Formulário do vale. `start`: o que já vem preenchido (pessoa, valor e mês de um desconto sem vale). `entry`: o vale a mudar. */
function edit({ start = {}, entry = null } = {}) {
  const v = entry || { funcionario_id: Number(start.pessoa) || "", valor: Number(start.valor) || null, primeiro_mes: start.mes || "", data: start.mes ? "" : hojeISO(), parcelas: 1 };
  formModal({
    titulo: entry ? `Vale de ${entry.funcionario}` : "Lançar vale",
    tamanho: "lg",
    salvar: entry ? "Salvar" : "Lançar vale",
    corpo: `<div class="grade-campos">
      <div class="campo col-2"><label for="rh-v-pessoa">Funcionário *</label><select id="rh-v-pessoa" name="person" class="input" autofocus>${peopleOptions(v.funcionario_id)}</select></div>
      <div class="campo"><label for="rh-v-dia">Dia em que recebeu o dinheiro *</label><input id="rh-v-dia" name="day" type="date" class="input" max="${hojeISO()}" value="${esc(v.data)}"></div>
      ${moneyField("valor", "Valor", numeroBR(v.valor), { required: true })}
      <div class="campo"><label for="rh-v-parcelas">Descontar em quantos holerites</label><input id="rh-v-parcelas" name="parts" class="input" inputmode="numeric" maxlength="2" value="${v.parcelas}"></div>
      <div class="campo"><label for="rh-v-mes">Primeiro desconto no holerite de</label><input id="rh-v-mes" name="month" type="month" class="input" value="${esc(v.primeiro_mes)}"></div>
      <div class="campo col-2"><label for="rh-v-motivo">Motivo</label><input id="rh-v-motivo" name="note" class="input" maxlength="300" autocomplete="off" value="${esc(v.observacoes || "")}"></div></div>
      <label class="rh-marcar"><input type="checkbox" name="elsewhere" ${v.ja_lancado || v.pago_em ? "checked" : ""}> Este dinheiro já está em Pagamentos Pix ou no Caixa. Marque para não contar duas vezes em Gastos.</label>
      <div id="rh-v-conta" class="rh-conta" aria-live="polite"></div>`,
    onReady: (form) => prepare(form, Boolean(v.primeiro_mes)),
    onSave: (form) => save(form, entry),
  });
}

/** Liga os campos: o mês acompanha a pessoa e o dia até alguém mudar o mês, e as parcelas aparecem a cada mudança. */
function prepare(form, chosen) {
  const field = form.elements;
  let mine = chosen; // a pessoa já escolheu o mês
  const refresh = () => {
    if (!mine) field.month.value = firstMonth(field.person.value, field.day.value);
    form.querySelector("#rh-v-conta").innerHTML = accountHtml(form);
  };
  field.month.addEventListener("input", () => { mine = true; });
  form.addEventListener("input", refresh);
  refresh();
}

function read(form) {
  const field = form.elements;
  const text = field.parts.value.trim();
  return { funcionario_id: Number(field.person.value) || null, data: field.day.value || null, valor: parseValor(field.valor.value), parcelas: /^\d+$/.test(text) ? Number(text) : NaN,
    primeiro_mes: field.month.value, observacoes: field.note.value, ja_lancado: field.elsewhere.checked };
}

/** Como fica o desconto, antes de gravar. A diferença dos centavos vai na última parcela, como no servidor. */
function accountHtml(form) {
  const { funcionario_id: id, valor: value, parcelas: parts, primeiro_mes: month } = read(form);
  const bond = personOf(id)?.vinculo;
  const noPayslip = ["Diarista", "Prestador"].includes(bond) ? notice("info", `${esc(bond)} não tem holerite. Quando descontar do pagamento, clique em “Quitar”.`) : "";
  if (!(value > 0) || !(parts >= 1) || !isMonth(month)) return noPayslip;
  const cents = Math.round(value * 100);
  const each = Math.floor(cents / parts);
  const last = cents - each * (parts - 1);
  const plan = parts === 1 ? `${brl(value)} no holerite de <strong>${esc(monthName(month))}</strong>`
    : `${parts} parcelas de <strong>${brl(each / 100)}</strong>${last === each ? "" : ` (a última, de ${brl(last / 100)})`}, de ${esc(monthName(month))} a ${esc(monthName(shiftMonth(month, parts - 1)))}`;
  return `${noPayslip}<p>Desconto: ${plan}.</p>`;
}

async function save(form, entry) {
  const body = read(form);
  if (!body.funcionario_id) throw new Error("Escolha o funcionário.");
  if (!body.data) throw new Error("Informe o dia em que a pessoa recebeu o dinheiro.");
  if (!(body.valor > 0)) throw new Error("Informe o valor do vale.");
  if (!(body.parcelas >= 1)) throw new Error("Informe em quantos holerites o vale é descontado, só com números.");
  if (!isMonth(body.primeiro_mes)) throw new Error("Escolha o mês do primeiro desconto.");
  const send = (extra = {}) => (entry ? api.patch(`${API}/vales/${entry.id}`, { ...body, ...extra }) : api.post(`${API}/vales`, { ...body, ...extra }));
  try {
    await send();
  } catch (erro) {
    if (erro.codigo !== "repetido") throw erro;
    if (!await confirmar({ titulo: "Este vale já foi lançado?", mensagem: `${erro.message} É outro vale?`, textoConfirmar: "É outro, lançar" })) return false;
    await send({ confirmado: true });
  }
  toast(entry ? "Vale alterado." : "Vale lançado.", "ok");
  await view.redraw();
  return true;
}

const change = (button, body, message) => busy(button, async () => {
  await api.patch(`${API}/vales/${button.dataset.id}`, body);
  toast(message, "ok");
  await view.redraw();
});

export const actions = {
  "novo-vale": (button) => edit({ start: button.dataset }),
  "editar-vale": (button) => edit({ entry: entryOf(button.dataset.id) }),
  "mostrar-quitados": (box) => {
    showClosed = box.checked;
    view.redraw();
  },
  "quitar-vale": (button) => {
    const v = entryOf(button.dataset.id);
    formModal({
      titulo: "Dar o vale como quitado",
      salvar: "Dar como quitado",
      corpo: `<p>${esc(v.funcionario)} · faltam ${brl(v.falta)} do vale de ${dataBR(v.data)}.</p>
        <p class="sutil">Use quando a pessoa devolveu o dinheiro, quando foi descontado em outro pagamento ou quando vocês combinaram não descontar mais.</p>
        <div class="campo"><label for="rh-dia-quitado">Dia do acerto</label><input id="rh-dia-quitado" name="data" type="date" class="input" min="${esc(v.data)}" max="${hojeISO()}" value="${hojeISO()}" autofocus></div>`,
      onSave: async (form) => {
        if (!form.elements.data.value) throw new Error("Informe o dia do acerto.");
        await api.patch(`${API}/vales/${v.id}`, { quitado_em: form.elements.data.value });
        toast("Vale quitado.", "ok");
        await view.redraw();
      },
    });
  },
  "reabrir-vale": (button) => change(button, { quitado_em: null }, "Vale reaberto."),
  "excluir-vale": async (button) => {
    const v = entryOf(button.dataset.id);
    const ok = await confirmar({ titulo: "Excluir vale", mensagem: `${v.funcionario}: ${brl(v.valor)}, entregue em ${dataBR(v.data)}. Ele sai também de Gastos.`, textoConfirmar: "Excluir", perigo: true });
    if (!ok) return;
    await busy(button, async () => {
      await api.del(`${API}/vales/${v.id}`);
      toast("Vale excluído.", "ok");
      await view.redraw();
    });
  },
  "copiar-vales": () => {
    const { mes: month, itens: items, total } = data.proxima_folha;
    const lines = items.map((i) => `- ${i.funcionario}: ${brl(i.valor)} (${partOf(i)}vale de ${dataBR(i.data)}${i.atrasada_de ? `, não descontado em ${monthName(i.atrasada_de)}` : ""})`);
    copiar([`Vales para descontar na ${month ? `folha de ${monthName(month)}` : "próxima folha"}:`, ...lines, `Total: ${brl(total)}`].join("\n"), "Lista copiada. Cole na mensagem para a contabilidade.");
  },
};
