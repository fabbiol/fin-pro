// Funcionários · Prestação de Serviço, como na planilha da empresa: uma linha para cada pessoa e uma coluna para cada dia, a soma das
// horas convertida em dias (÷ 8) e, embaixo, o resumo com o valor da diária e o total de cada um.
import { api } from "../../api.js";
import { pode } from "../../estado.js";
import { icone } from "../../icons.js";
import { brl, confirmar, dataBR, esc, hojeISO, MESES, numeroBR, parseValor, toast } from "../../ui.js";
import { abrirFormularioPix } from "../pix/formulario.js";
import {
  API, busy, cellText, count, currentPeriod, duration, empty, formModal, hoursText, isMonth, loadPeople, minutesIn, monthNav, notice,
  optionLabel, PAGE, personCell, personOf, REGISTERED, serviceDays, servicePayment, shiftDay, shiftMonth, view, weekday,
} from "./state.js";

const DAY_MINUTES = 24 * 60;
const SERVICE_MINUTES = 8 * 60; // 8 horas = 1 dia trabalhado
const REASONS = ["Almoço", "Depois do expediente", "Sábado", "Domingo", "Feriado"];
const USUAL = 50; // o adicional, em %: o de todo dia, que já está no valor da diária
const REST_DAY = 100; // e o do dia de folga, quando a pessoa não folga outro dia
const NOTHING = { minutes: 0, reason: "", daily: null, extra: USUAL };

let period = currentPeriod(); // o período aberto na tela
let today = period; // o período de hoje, quando esta seção foi aberta pela última vez
let wanted = {}; // o que o endereço ou um botão pediu para abrir: { period, person, last }
let data = null; // o período, como veio do servidor
let owed = null; // o período anterior, quando ainda falta pagar alguém dele
let days = []; // as colunas: os dias do período que já chegaram
let team = []; // as linhas: quem aparece na planilha
let saved = new Map(); // "pessoa|dia": { minutes, reason, daily, extra }, o que está guardado
const typed = new Map(); // "pessoa|dia": { minutes, reason, daily, extra, text, problem }, o que mudou na tela e ainda não foi guardado
const dailies = new Map(); // pessoa: o texto digitado em "Valor da diária" que ainda não foi guardado
let selected = ""; // a célula de que a linha de detalhes fala
let drawnSummary = ""; // o resumo como foi desenhado pela última vez

const keyOf = (person, day) => `${person}|${day}`;
const personIn = (key) => Number(key.split("|")[0]);
const dayIn = (key) => key.split("|")[1];
const inputOf = (key) => document.getElementById(`rh-${key}`);
const keyFrom = (input) => input.id.slice("rh-".length);
const cellOf = (key) => typed.get(key) || saved.get(key) || NOTHING;
const pending = () => typed.size + dailies.size;
const isWrong = ({ minutes }) => Number.isNaN(minutes) || minutes > DAY_MINUTES;

/** Anota o que mudou numa célula. Se ela voltou a ser como está guardada, deixa de ser uma mudança. */
function change(key, fields) {
  const before = saved.get(key) || NOTHING;
  const now = { ...cellOf(key), problem: "", ...fields };
  if (now.minutes === before.minutes && (!now.minutes || (now.reason === before.reason && now.extra === before.extra))) typed.delete(key);
  else typed.set(key, now);
}

// ------------------------------------------------------------------ a conta

const totalOf = (id) => data.pessoas.find((p) => p.funcionario_id === id);
/** A diária guardada: a que já está nas horas do período ou, sem horas, a do cadastro. */
const savedDaily = (id) => totalOf(id)?.diaria || personOf(id).diaria || null;
const dailyOf = (id) => (dailies.has(id) ? parseValor(dailies.get(id)) || null : savedDaily(id));

/** A diária em centavos. No dia de folga pago com 100%, R$ 150,00 viram R$ 200,00. */
const rateOf = (daily, extra) => (extra === REST_DAY ? Math.round((Math.round(daily * 100) * 4) / 3) : Math.round(daily * 100));
const sumOf = (list, name) => list.reduce((sum, item) => sum + item[name], 0);

/** A conta de uma pessoa com o que está na tela, igual à do servidor: horas ÷ 8 × diária, com meio centavo para cima. */
function accountOf(id) {
  const found = new Map(); // só há mais de uma parte quando a diária mudou no meio do período ou um dia vale 100%
  days.forEach((day) => {
    const { minutes, extra, daily: own } = cellOf(keyOf(id, day));
    if (!minutes) return;
    const daily = (!dailies.has(id) && own) || dailyOf(id);
    const part = found.get(`${daily} ${extra}`) || { rate: rateOf(daily, extra), extra, minutes: 0 };
    part.minutes += minutes;
    found.set(`${daily} ${extra}`, part);
  });
  const parts = [...found.values()];
  return { id, parts, minutes: sumOf(parts, "minutes"), total: parts.reduce((sum, { rate, minutes }) => sum + Math.round((minutes * rate) / SERVICE_MINUTES), 0) / 100 };
}

const accounts = () => team.map(accountOf).filter(({ minutes }) => minutes);
const daysText = (minutes) => serviceDays(minutes / SERVICE_MINUTES);

// ------------------------------------------------------------------ abrir um período

export function open(params) {
  const month = params.get("mes");
  wanted = { period: isMonth(month) && month <= currentPeriod() ? month : "", person: Number(params.get("pessoa")), last: params.get("dia") === "hoje" };
  if (wanted.last || (!wanted.period && today !== currentPeriod())) wanted.period = currentPeriod(); // pediram hoje, ou o período virou com o sistema aberto
  today = currentPeriod();
}

const mayLeave = () => !pending() || confirmar({
  titulo: "A planilha não foi guardada", mensagem: "Você mudou a planilha e ainda não guardou. Trocar de período agora e perder o que foi digitado?",
  textoConfirmar: "Trocar e perder", perigo: true,
});

export async function load() {
  const goal = wanted;
  if (goal.period && goal.period !== period && !await mayLeave()) goal.period = "";
  const next = goal.period || period;
  const [fresh, before] = await Promise.all([
    api.get(`${API}/horas`, { mes: next }), next === currentPeriod() ? api.get(`${API}/horas`, { mes: shiftMonth(next, -1) }) : null, loadPeople(),
  ]);
  return (target) => { // só a resposta mais nova chega aqui: a de um clique anterior não troca o que está na tela
    if (wanted === goal) wanted = {};
    const old = next === period ? target.querySelector(".rh-grade") : null; // no mesmo período, a planilha continua rolada onde estava
    const scroll = old && { left: old.scrollLeft, top: old.scrollTop };
    arrive(next, fresh, before?.total.sem_pagamento ? before : null, goal.person);
    paint(target, scroll, goal);
  };
}

function arrive(next, fresh, before, person) {
  if (next !== period) {
    typed.clear();
    dailies.clear();
    team = [];
    selected = "";
  }
  [period, data, owed] = [next, fresh, before];
  days = [];
  for (let day = data.inicio; day <= data.fim && day <= hojeISO(); day = shiftDay(day, 1)) days.push(day);
  saved = new Map(data.lancamentos.map((h) => [keyOf(h.funcionario_id, h.data), { minutes: h.minutos, reason: h.observacoes || "", daily: h.diaria, extra: h.adicional }]));
  team = [...new Set([...team, ...data.equipe, person])].filter((id) => personOf(id)); // quem já estava na tela continua, mesmo sem horas
  if (!personOf(personIn(selected))) selected = "";
  dailies.forEach((text, id) => { if (!personOf(id)) dailies.delete(id); });
  typed.forEach((cell, key) => { // o que já ficou igual ao guardado deixa de ser mudança
    if (personOf(personIn(key))) change(key, { ...cell, daily: saved.get(key)?.daily || null });
    else typed.delete(key);
  });
}

// ------------------------------------------------------------------ desenho

function paint(target, scroll, goal) {
  if (!view.people.length) {
    target.innerHTML = `<section class="card">${empty("relogio", "Cadastre os funcionários primeiro",
      "Para lançar as horas é preciso ter o nome de cada pessoa. Enviando os holerites, o cadastro se faz sozinho.",
      `<div class="linha-botoes"><a class="btn btn-primario" href="${PAGE}?aba=holerites">Enviar holerites</a>
        <a class="btn" href="${PAGE}?aba=cadastro">Cadastrar à mão</a></div>`)}</section>`;
    return;
  }
  drawnSummary = summaryHtml();
  target.innerHTML = `${periodHtml()}<section class="card tabela-card" id="rh-planilha">${sheetHtml()}</section>
    <section class="card tabela-card" id="rh-resumo">${drawnSummary}</section>
    <div class="card rh-barra" id="rh-guardar" hidden><strong role="status"></strong><span class="espaco"></span>
      <button type="button" class="btn btn-fantasma" data-acao="desfazer-planilha">Desfazer</button>
      <button type="button" class="btn btn-primario" data-acao="guardar-planilha">${icone("check", 16)} Guardar</button></div>`;
  paintPending();
  const grid = target.querySelector(".rh-grade");
  if (!grid) return;
  [grid, target.querySelector("#rh-resumo")].forEach((part) => {
    part.addEventListener("keydown", moveCell);
    part.addEventListener("focusin", selectCell);
    part.addEventListener("mousedown", clickAgain);
  });
  if (scroll) grid.scrollTo(scroll);
  else if (!data.fechado) grid.querySelector("thead .soma").previousElementSibling.scrollIntoView({ inline: "end", block: "nearest" }); // o dia de hoje
  paintDetail();
  const row = goal.person ? grid.querySelector(`tr[data-id="${goal.person}"]`) : goal.last && grid.querySelector("tbody tr");
  if (row) startCell(row)?.focus();
}

const periodHtml = () => `<section class="card barra-filtros caixa-periodo">
    ${monthNav(period, "periodo-do-servico", { name: data.nome, now: currentPeriod(), unit: "período", last: currentPeriod() })}
    <span class="sutil">${dataBR(data.inicio)} a ${dataBR(data.fim)}</span>
    <span class="chip ${data.fechado ? "apagado" : "info"}">${data.fechado ? "Fechado" : `Fecha em ${dataBR(data.fim)}`}</span><span class="espaco"></span>
    ${data.total.pessoas ? `<a class="btn btn-sm btn-fantasma" data-acao="so-com-tudo-guardado" href="${API}/horas/exportar?mes=${period}" title="O resumo e as horas de cada dia">${icone("planilha", 15)} Excel</a>
      <a class="btn btn-sm btn-fantasma" data-acao="so-com-tudo-guardado" target="_blank" rel="noopener" href="${API}/horas/recibo?mes=${period}" title="O recibo de todos, uma folha para cada pessoa">${icone("arquivo", 15)} Recibos</a>` : ""}</section>
  ${owed ? `<div class="rh-espaco">${notice("aviso", `Falta pagar ${count(owed.total.sem_pagamento, "pessoa", "pessoas")} do período de ${esc(owed.nome)}: <strong>${brl(owed.total.falta)}</strong>.
    <button type="button" class="btn btn-sm" data-acao="periodo-do-servico" data-mes="${owed.mes}">Ver o período</button>`)}</div>` : ""}`;

/** "2026-10-21" vira "21/out", como no alto da planilha da empresa. */
const dayLabel = (day) => `${day.slice(8)}/${MESES[Number(day.slice(5, 7)) - 1]}`;
const weekdayName = (day) => [weekday(day), data.feriados[day]].filter(Boolean).join(", ");
const isRest = (day) => Boolean(data.feriados[day]) || ["sábado", "domingo"].includes(weekday(day));
/** O dia de descanso pela lei: domingo e feriado e, desde que são duas folgas por semana, talvez o sábado. */
const restKind = (day) => (data.feriados[day] || weekday(day) === "domingo" ? "folga" : weekday(day) === "sábado" && day >= data.duas_folgas_desde ? "sabado" : "");
const wasHere = (p, first, last) => (!p.admissao || p.admissao <= last) && (!p.desligamento || p.desligamento >= first);

function sheetHtml() {
  const title = `<div class="card-cabecalho rh-cabecalho"><h3>${icone("relogio", 17)} Horas de cada dia</h3>${addPersonHtml()}</div>`;
  if (!team.length) return `${title}${empty("usuarios", "Ninguém trabalhava na empresa neste período", "Se alguém trabalhava, confira a data de admissão em Cadastro.")}`;
  const header = (day) => `<th scope="col" class="${isRest(day) ? "folga" : ""} ${day === hojeISO() ? "hoje" : ""}" title="${esc(weekdayName(day))}">${
    dayLabel(day)}<small>${day === hojeISO() ? "hoje" : weekday(day).slice(0, 3)}</small></th>`;
  return `${title}<div class="rh-celula"><p id="rh-celula-texto"></p><label id="rh-celula-motivo" hidden>Motivo <input class="input input-sm" list="rh-motivos" maxlength="300"
      autocomplete="off" placeholder="Ex.: Almoço" data-digitar="motivo-da-celula"></label><datalist id="rh-motivos">${REASONS.map((reason) => `<option value="${reason}"></option>`).join("")}</datalist>
      <label id="rh-celula-adicional" hidden>Adicional <select class="input input-sm rh-curto" data-mudar="adicional-da-celula"><option value="${USUAL}">50%</option><option value="${REST_DAY}">100%</option></select></label></div>
    <div class="rh-grade"><table data-digitar="celula" data-mudar="celula-pronta" aria-label="Horas de cada pessoa em cada dia"><thead><tr><th scope="col" class="nome">Nome</th>${days.map(header).join("")}
      <th scope="col" class="soma">Soma total</th><th scope="col" class="dias">Conversão para dias</th></tr></thead><tbody>${team.map(rowHtml).join("")}</tbody></table></div>`;
}

function addPersonHtml() {
  const missing = view.people.filter((p) => !team.includes(p.id) && wasHere(p, days[0], days.at(-1)));
  if (!missing.length) return "";
  return `<select class="input input-sm rh-curto" data-mudar="mais-uma-pessoa" aria-label="Acrescentar pessoa na planilha"><option value="">Acrescentar pessoa…</option>
    ${missing.length > 1 ? `<option value="todos">Todos os que faltam (${missing.length})</option>` : ""}${missing.map((p) => `<option value="${p.id}">${optionLabel(p.id, p.nome)}</option>`).join("")}</select>`;
}

function rowHtml(id) {
  const p = personOf(id);
  const { minutes } = accountOf(id);
  return `<tr data-id="${id}"><th scope="row" class="nome">${personCell(id, p.nome)}</th>${days.map((day) => cellHtml(p, day)).join("")}
    <td class="soma">${minutes ? hoursText(minutes) : ""}</td><td class="dias">${minutes ? daysText(minutes) : ""}</td></tr>`;
}

function cellHtml(p, day) {
  const key = keyOf(p.id, day);
  const cell = cellOf(key);
  const away = !cell.minutes && !wasHere(p, day, day); // com horas já lançadas, dá para corrigir
  return `<td class="${classOf(key)}"><input id="rh-${key}" inputmode="decimal" maxlength="8" autocomplete="off" value="${esc(cell.text ?? cellText(cell.minutes))}" aria-label="${esc(p.nome)}, ${dayLabel(day)}"
    aria-invalid="${Boolean(cell.problem)}" title="${away ? "Não trabalhava na empresa neste dia" : esc(titleOf(cell))}" ${away ? "disabled" : ""}></td>`;
}

const titleOf = ({ minutes, reason, extra }) => (minutes ? [reason, extra === REST_DAY ? "com 100%" : ""].filter(Boolean).join(" · ") : "");

function classOf(key) {
  const cell = cellOf(key);
  return [isRest(dayIn(key)) && "folga", cell.problem ? "erro" : typed.has(key) && "mudou", cell.minutes && cell.reason && "nota",
    cell.minutes && cell.extra === REST_DAY && "dobro"].filter(Boolean).join(" ");
}

/** O que mudou numa célula aparece nela, na soma da linha, no resumo e no botão de guardar. */
function refresh(key) {
  const input = inputOf(key);
  const cell = cellOf(key);
  input.parentElement.className = classOf(key);
  input.title = titleOf(cell);
  input.setAttribute("aria-invalid", Boolean(cell.problem));
  const row = input.closest("tr");
  const { minutes } = accountOf(personIn(key));
  if (!minutes) dailies.delete(personIn(key)); // sem horas, a pessoa sai do resumo, e a diária digitada vai junto
  row.querySelector(".soma").textContent = minutes ? hoursText(minutes) : "";
  row.querySelector(".dias").textContent = minutes ? daysText(minutes) : "";
  paintSummary();
  paintDetail();
  paintPending();
}

/** Só redesenha quando algo mudou: quem digita uma célula e clica direto no resumo perderia o clique se ele fosse trocado nessa hora. */
function paintSummary() {
  const html = summaryHtml();
  if (html !== drawnSummary) view.root.querySelector("#rh-resumo").innerHTML = html;
  drawnSummary = html;
}

/** A linha acima da planilha: de quem e de que dia é a célula, as horas por extenso, o motivo e o adicional. */
function paintDetail() {
  const line = view.root.querySelector("#rh-celula-texto");
  const reason = view.root.querySelector("#rh-celula-motivo");
  const extra = view.root.querySelector("#rh-celula-adicional");
  const cell = cellOf(selected);
  reason.hidden = !cell.minutes || isWrong(cell);
  extra.hidden = reason.hidden;
  extra.querySelector("select").value = cell.extra;
  if (!reason.contains(document.activeElement)) reason.querySelector("input").value = cell.reason;
  if (!selected) {
    line.innerHTML = "Clique num dia e digite as horas. <strong>1,5</strong> é uma hora e meia.";
    return;
  }
  const hours = cell.minutes ? `<strong>${hoursText(cell.minutes)} h</strong>${cell.minutes % 60 ? ` (${duration(cell.minutes)})` : ""}` : "sem horas";
  const text = cell.problem ? `<span class="rh-problema" role="alert">${esc(cell.problem)}</span>` : isWrong(cell) ? "…" : hours;
  line.innerHTML = `<strong>${esc(personOf(personIn(selected)).nome)}</strong> · ${esc(weekdayName(dayIn(selected)))}, ${dataBR(dayIn(selected))} · ${text}`;
}

function paintPending() {
  const bar = view.root.querySelector("#rh-guardar");
  bar.hidden = !pending();
  bar.querySelector("strong").textContent = pending() ? count(pending(), "mudança para guardar", "mudanças para guardar") : "";
}

// ------------------------------------------------------------------ o resumo: dias trabalhados × valor da diária

function summaryHtml() {
  const list = accounts();
  const title = `<div class="card-cabecalho rh-cabecalho"><h3>${icone("carteira", 17)} Resumo de ${esc(data.nome)}</h3>`;
  if (!list.length) return `${title}</div>${empty("relogio", "Nenhuma hora neste período", "Digite as horas na planilha acima. Os dias trabalhados e o total de cada pessoa aparecem aqui.")}`;
  const { sem_pagamento: unpaid, falta: owing } = data.total;
  return `${title}${data.fechado && unpaid ? `<span class="chip aviso">Falta pagar ${brl(owing)}</span>` : ""}
      ${waiting().length ? `<button type="button" class="btn btn-sm" data-acao="marcar-servico-pago">${icone("check", 15)} Marcar como pago</button>` : ""}</div>
    ${restHtml()}<div class="tabela-wrap"><table class="tabela rh-sem-marcar rh-quanto" data-digitar="diaria-do-servico" data-mudar="diaria-pronta"><thead><tr><th class="num">Nº</th><th>Nome</th><th class="num">Dias trabalhados</th>
      <th class="num">Valor da diária</th><th class="num">Total</th><th>Pagamento</th><th class="col-acoes">Ações</th></tr></thead><tbody>${list.map(personHtml).join("")}</tbody>
      <tfoot><tr><td></td><td>Total</td><td class="num" data-rotulo="Dias trabalhados">${daysText(sumOf(list, "minutes"))}</td><td></td>
        <td class="num" data-rotulo="Total" id="rh-total-geral">${brl(sumOf(list, "total"))}</td><td colspan="2"></td></tr></tfoot></table></div>
    <div class="rh-rodape-tabela"><span class="sutil">Dias trabalhados = soma das horas ÷ 8. O valor da diária que você digitar é o de 50% e vale deste período em diante; o que já foi pago não muda. Nos dias com 100%, a conta sai sozinha. O pagamento aparece sozinho quando é
      lançado em Pagamentos Pix ou no Caixa, no centro de custo <strong>${esc(data.centro_custo)}</strong>, separado dos salários.</span></div>`;
}

/** Os dias de folga que ainda estão com 50%, de quem é registrado e ainda não recebeu. `kind`: "folga" ou "sabado". */
const restCells = (kind) => team.filter((id) => personOf(id).vinculo === REGISTERED && !totalOf(id)?.pagamento.ids.length)
  .flatMap((id) => days.filter((day) => restKind(day) === kind).map((day) => keyOf(id, day))).filter((key) => cellOf(key).minutes && cellOf(key).extra === USUAL);

function restHtml() {
  const line = (kind, what, why) => {
    const { length } = restCells(kind);
    return length ? notice("info", `<strong>${count(length, "lançamento", "lançamentos")} de ${what} com 50%.</strong> ${why}
      <button type="button" class="btn btn-sm" data-acao="pagar-folga" data-tipo="${kind}">Passar para 100%</button>`) : "";
  };
  const lines = line("folga", "domingo ou feriado", "Pela lei, esse dia vale 100%, a não ser que a pessoa folgue outro dia na mesma semana.")
    + line("sabado", "sábado", `Desde ${dataBR(data.duas_folgas_desde)} são duas folgas por semana. Se o sábado for uma delas, vale a mesma regra. Confirme com o contador.`);
  return lines ? `<div class="card-corpo rh-notas">${lines}</div>` : "";
}

/** Quem ainda pode ser marcado como pago: tem o valor e nenhum pagamento achado. */
const waiting = () => data.pessoas.filter((p) => !p.pagamento.ids.length && !p.sem_valor);

function personHtml(account, index) {
  const { id, minutes } = account;
  const { nome: name } = personOf(id);
  const stored = totalOf(id);
  const button = (action, icon, label, title) => `<button type="button" class="btn btn-sm btn-fantasma" data-acao="${action}" data-id="${id}" title="${esc(title)}">${icone(icon, 14)} ${label}</button>`;
  return `<tr><td class="num" data-rotulo="Nº">${index + 1}</td><td data-rotulo="Funcionário">${personCell(id, name)}</td><td class="num" data-rotulo="Dias trabalhados">${daysText(minutes)}</td>
    <td class="num" data-rotulo="Valor da diária"><div class="input-prefixo"><span>R$</span><input id="rh-diaria-${id}" class="input input-sm" inputmode="decimal" maxlength="12" autocomplete="off"
      value="${esc(dailies.get(id) ?? numeroBR(savedDaily(id)))}" aria-label="Valor da diária de ${esc(name)}"></div><div id="rh-conta-${id}" class="sutil">${noteOf(account)}</div></td>
    <td class="num" data-rotulo="Total"><strong id="rh-total-${id}">${totalText(account)}</strong></td>
    <td data-rotulo="Pagamento">${stored ? servicePayment({ ...stored.pagamento, competencia: period }) : "—"}${stored?.pagamento.no_salario.length && pode("editar")
    ? button("mudar-centro-do-pix", "etiqueta", "Mudar o centro", `Passar este Pix para ${data.centro_custo}`) : ""}</td>
    <td class="col-acoes">${stored ? `<a class="btn btn-sm btn-fantasma" data-acao="so-com-tudo-guardado" target="_blank" rel="noopener" href="${API}/horas/recibo?mes=${period}&funcionario_id=${id}"
      title="Recibo para a pessoa assinar">${icone("arquivo", 14)} Recibo</a>` : ""}
      ${stored?.total && !stored.pagamento.ids.length && pode("lancar") ? button("pix-do-servico", "pix", "Lançar Pix", "Lançar em Pagamentos Pix, já com o valor e o centro de custo") : ""}</td></tr>`;
}

const totalText = ({ total }) => (total ? brl(total) : "—");

/** Mudou a diária de uma pessoa: a conta dela e o total geral acompanham, sem tirar o cursor do campo. */
function paintDaily(id) {
  const account = accountOf(id);
  document.getElementById(`rh-conta-${id}`).innerHTML = noteOf(account);
  document.getElementById(`rh-total-${id}`).textContent = totalText(account);
  document.getElementById("rh-total-geral").textContent = brl(sumOf(accounts(), "total"));
  paintPending();
}

/** Embaixo da diária: se ela está faltando, se vem do salário ou se uma parte dos dias tem outra. */
function noteOf({ id, parts }) {
  if (parts.some(({ rate }) => !rate)) return `<span class="rh-falta">falta o valor</span>`;
  if (parts.length > 1 || parts[0].extra === REST_DAY) return parts.map(({ rate, extra, minutes }) => `${daysText(minutes)} × ${brl(rate / 100)}${extra === REST_DAY ? " (100%)" : ""}`).join("<br>");
  return dailies.has(id) || personOf(id).diaria_fixa || savedDaily(id) !== personOf(id).diaria ? "" : "pelo salário";
}

// ------------------------------------------------------------------ digitar

/** Onde se começa a digitar numa linha: no dia de hoje ou, num período já fechado, no primeiro dia. */
const startCell = (row) => [...row.querySelectorAll("input:enabled")].at(data.fechado ? 0 : -1);

function selectCell({ target: input }) {
  if (input.tagName !== "INPUT") return; // o nome da pessoa e os botões também recebem o foco
  input.select(); // como no Excel: o que se digita entra no lugar do que estava
  if (!input.closest(".rh-grade")) return;
  selected = keyFrom(input);
  paintDetail();
}

/** Clicar de novo na mesma célula também seleciona tudo, em vez de só mover o cursor. */
function clickAgain(e) {
  if (e.target.tagName !== "INPUT" || e.target !== document.activeElement) return;
  e.preventDefault();
  e.target.select();
}

const STEPS = { Enter: [1, 0], ArrowDown: [1, 0], ArrowUp: [-1, 0], ArrowRight: [0, 1], ArrowLeft: [0, -1] };

/** Enter e as setas andam pela planilha e pelas diárias. Para os lados, só quando o cursor já está na ponta do número. */
function moveCell(e) {
  const input = e.target;
  if (input.tagName !== "INPUT" || !STEPS[e.key]) return;
  const [down, right] = STEPS[e.key].map((step) => (e.key === "Enter" && e.shiftKey ? -step : step));
  const { selectionStart: start, selectionEnd: end, value } = input;
  const whole = start === 0 && end === value.length;
  if (right && !whole && (right > 0 ? end < value.length : start > 0)) return;
  e.preventDefault();
  const { rows } = input.closest("table");
  let cell = input.closest("td");
  do cell = rows[cell.parentElement.rowIndex + down]?.cells[cell.cellIndex + right];
  while (cell?.querySelector("input:disabled"));
  const next = cell?.querySelector("input");
  if (next) {
    next.focus();
    return;
  }
  input.dispatchEvent(new Event("change", { bubbles: true })); // na ponta o foco não sai, mas o que foi digitado fica pronto
  input.select();
}

/** Acabou de digitar: "1.30" e "1h30" viram "1,5", e o que não deu para entender fica marcado. */
function settle(input) {
  const key = keyFrom(input);
  const cell = cellOf(key);
  if (isWrong(cell)) change(key, { problem: Number.isNaN(cell.minutes) ? "Não entendi estas horas. Digite como 1,5 ou 1h30." : "Um dia tem no máximo 24 horas." });
  else {
    input.value = cellText(cell.minutes);
    if (typed.has(key)) change(key, { text: input.value });
  }
  refresh(key);
}

const showProblem = () => inputOf([...typed].find(([, cell]) => cell.problem)?.[0])?.focus();

async function save(button) {
  const wrong = [...dailies.keys()].find((id) => !dailyOf(id));
  if (wrong) {
    toast(`Confira o valor da diária de ${personOf(wrong).nome}. Use só números, como 150,00.`, "erro");
    document.getElementById(`rh-diaria-${wrong}`)?.focus();
    return;
  }
  if ([...typed.values()].some(isWrong)) {
    toast("Confira as células marcadas em vermelho.", "erro");
    showProblem();
    return;
  }
  const [cells, rates] = [[...typed], [...dailies]];
  await busy(button, async () => {
    try {
      await api.post(`${API}/horas`, {
        mes: period, diarias: rates.map(([id, text]) => ({ funcionario_id: id, diaria: parseValor(text) })),
        celulas: cells.map(([key, { minutes, reason, extra }]) => {
          const before = saved.get(key) || NOTHING;
          return { funcionario_id: personIn(key), data: dayIn(key), minutos: minutes, antes: before.minutes, observacoes: reason === before.reason ? null : reason, adicional: extra };
        }),
      });
    } catch (erro) {
      const found = erro.detalhe?.celulas;
      if (!found) throw erro;
      cells.forEach(([, cell]) => { cell.problem = ""; });
      await view.redraw(); // o que outra pessoa mudou passa a aparecer; o que foi digitado aqui continua na tela
      found.map(({ indice, mensagem }) => [cells[indice][0], mensagem]).filter(([key]) => typed.has(key) && inputOf(key)).forEach(([key, problem]) => {
        change(key, { problem });
        refresh(key);
      });
      showProblem();
      if (pending()) toast(erro.message, "erro", { duracao: 7000 });
      return;
    }
    // o que foi digitado enquanto o servidor respondia continua para guardar
    cells.forEach(([key, cell]) => { if (typed.get(key) === cell) typed.delete(key); });
    rates.forEach(([id, text]) => { if (dailies.get(id) === text) dailies.delete(id); });
    toast("Planilha guardada.", "ok");
    await view.redraw();
  });
}

window.addEventListener("beforeunload", (e) => { // fechar a janela pergunta antes de perder o que foi digitado
  if (!pending()) return;
  e.preventDefault();
  e.returnValue = true;
});
window.addEventListener("focus", () => { // a tela ficou aberta de um dia para o outro: falta a coluna de hoje
  if (view.root?.querySelector(".rh-grade") && !data.fechado && days.at(-1) < hojeISO()) view.redraw();
});

// ------------------------------------------------------------------ pagar

function allSaved() {
  if (pending()) toast("Guarde as mudanças da planilha primeiro.", "aviso");
  return !pending();
}

function markPaid() {
  const people = waiting();
  formModal({
    titulo: "Marcar como pago",
    corpo: `<p>Use quando o pagamento não aparece sozinho, como um Pix feito em nome de outra pessoa. O recibo de cada um fica guardado em Holerites.</p>
      <fieldset class="rh-escolher"><legend>Quem já recebeu</legend>${people.map((p) => `<label class="rh-marcar"><input type="checkbox" name="pessoa" value="${p.funcionario_id}" ${people.length === 1 ? "checked" : ""}>
        <span>${esc(p.funcionario)} · <strong>${brl(p.total)}</strong></span></label>`).join("")}</fieldset>
      <div class="campo"><label for="rh-pago-em">Dia do pagamento</label><input id="rh-pago-em" name="data" type="date" class="input" max="${hojeISO()}" value="${hojeISO()}"></div>
      ${notice("info", `Isto não lança nada em Gastos. Lá conta o Pix ou o gasto do Caixa, no centro de custo ${esc(data.centro_custo)}.`)}`,
    salvar: "Marcar como pago",
    onSave: async (form) => {
      const chosen = [...form.querySelectorAll("[name=pessoa]:checked")].map((input) => Number(input.value));
      if (!chosen.length) throw new Error("Marque quem já recebeu.");
      if (!form.elements.data.value) throw new Error("Informe o dia do pagamento.");
      const result = await api.post(`${API}/horas/pagar`, { mes: period, funcionarios: chosen, data: form.elements.data.value });
      toast(`${count(result.guardados.length, "pagamento marcado", "pagamentos marcados")}.`, "ok");
      await view.redraw();
    },
  });
}

const ownerOf = (input) => Number(input.id.slice("rh-diaria-".length));

export const actions = {
  "periodo-do-servico": (button) => {
    wanted = { period: button.dataset.mes };
    return view.redraw();
  },
  "mais-uma-pessoa": (select) => {
    if (!select.value) return;
    const chosen = select.value === "todos" ? [...select.options].map((option) => Number(option.value)).filter(Boolean) : [Number(select.value)];
    team.push(...chosen);
    select.outerHTML = addPersonHtml();
    view.root.querySelector(".rh-grade tbody").insertAdjacentHTML("beforeend", chosen.map(rowHtml).join(""));
    startCell(view.root.querySelector(`.rh-grade tr[data-id="${chosen[0]}"]`))?.focus();
  },
  celula: (table, { target: input }) => {
    change(keyFrom(input), { text: input.value, minutes: minutesIn(input.value) });
    refresh(keyFrom(input));
  },
  "celula-pronta": (table, e) => settle(e.target),
  "motivo-da-celula": (input) => {
    change(selected, { reason: input.value.trim() });
    refresh(selected);
  },
  "adicional-da-celula": (select) => {
    change(selected, { extra: Number(select.value) });
    refresh(selected);
  },
  "pagar-folga": (button) => {
    restCells(button.dataset.tipo).forEach((key) => {
      change(key, { extra: REST_DAY });
      refresh(key);
    });
    view.root.querySelector("[data-acao=guardar-planilha]").focus(); // o botão clicado some com o aviso
  },
  "diaria-do-servico": (table, { target: input }) => {
    const id = ownerOf(input);
    const known = new Set(days.map((day) => saved.get(keyOf(id, day))?.daily).filter(Boolean));
    const same = parseValor(input.value) === savedDaily(id) && known.size < 2; // com duas diárias no período, digitar uma iguala tudo
    if (same) dailies.delete(id);
    else dailies.set(id, input.value);
    paintDaily(id);
  },
  "diaria-pronta": (table, { target: input }) => {
    const id = ownerOf(input);
    const value = parseValor(input.value);
    if (Number.isNaN(value)) return; // guardar diz o que está errado
    if (value === null) dailies.delete(id); // apagou e saiu: volta a que estava
    input.value = numeroBR(value ?? savedDaily(id));
    if (dailies.has(id)) dailies.set(id, input.value);
    paintDaily(id);
  },
  "guardar-planilha": save,
  "desfazer-planilha": async () => {
    const ok = await confirmar({
      titulo: "Desfazer as mudanças", mensagem: `${count(pending(), "mudança que ainda não foi guardada se perde", "mudanças que ainda não foram guardadas se perdem")}. A planilha volta a ficar como estava.`,
      textoConfirmar: "Desfazer", perigo: true,
    });
    if (!ok) return;
    typed.clear();
    dailies.clear();
    await view.redraw();
  },
  "so-com-tudo-guardado": (link, e) => { if (!allSaved()) e.preventDefault(); },
  "marcar-servico-pago": () => { if (allSaved()) markPaid(); },
  "pix-do-servico": (button) => {
    if (!allSaved()) return;
    const p = totalOf(Number(button.dataset.id));
    abrirFormularioPix({ recebedor: p.funcionario, valor: p.total, centro_custo: data.centro_custo, descricao: `Prestação de Serviço · ${data.nome}`, ...p.pix },
      { titulo: `Pix para ${p.funcionario}`, aoSalvar: () => view.redraw() });
  },
  "mudar-centro-do-pix": (button) => busy(button, async () => {
    for (const id of totalOf(Number(button.dataset.id)).pagamento.no_salario) await api.put(`/api/pix/${id}`, { centro_custo: data.centro_custo });
    toast(`O Pix agora está em ${data.centro_custo}.`, "ok");
    await view.redraw();
  }),
};
