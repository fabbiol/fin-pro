// Funcionários · Prestação de Serviço: as horas a mais, lançadas por dia ou na folha de cada pessoa, e quanto cada uma recebe no período.
import { api } from "../../api.js";
import { pode } from "../../estado.js";
import { icone } from "../../icons.js";
import { brl, confirmar, dataBR, debounce, esc, hojeISO, mensagemErro, toast } from "../../ui.js";
import { abrirFormularioPix } from "../pix/formulario.js";
import {
  API, busy, CLOSING_DAY, count, currentPeriod, duration, empty, formModal, isMonth, keepFocus, loadPeople, monthNav, notice, optionLabel, PAGE,
  periodOf, personCell, personOf, serviceDays, servicePayment, shiftDay, shiftMonth, summaryItem, view, weekday,
} from "./state.js";

const DAY_MINUTES = 24 * 60;
const SERVICE_MINUTES = 8 * 60; // 8 horas = 1 dia trabalhado
const REASONS = ["Almoço", "Sábado", "Domingo", "Feriado"];
const BY_DAY = "dia"; // várias pessoas no mesmo dia
const SHEET = "folha"; // vários dias da mesma pessoa, como na folha de papel

let at = { mode: BY_DAY, period: currentPeriod(), day: hojeISO(), person: "" }; // o que está aberto na tela
let wanted = null; // o que o endereço pediu para abrir
let data = null; // o período, como veio do servidor
let owed = null; // o período anterior, quando ainda falta pagar alguém dele
let base = []; // os lançamentos que já estavam guardados no que está aberto
let lines = []; // as linhas na tela; `id` = já estava guardada
let brought = false; // as linhas que não estavam guardadas vieram do que estava aberto antes
let seenOn = hojeISO(); // quando esta seção foi aberta pela última vez

const numberIn = (text) => (/^\d+$/.test(String(text).trim()) ? Number(text) : NaN);
const minutesOf = (line) => (line.hours.trim() || line.minutes.trim() ? numberIn(line.hours.trim() || "0") * 60 + numberIn(line.minutes.trim() || "0") : 0);
const typed = (text) => Boolean(text.trim()) && numberIn(text) !== 0; // "2x" também conta: a linha errada é avisada, não ignorada
const filled = (l) => Boolean(l.id || typed(l.hours) || typed(l.minutes) || (l.touched && ((at.mode === BY_DAY ? l.person : l.date) || (!l.auto && l.reason.trim()))));
const signature = (list) => JSON.stringify(list.filter(filled).map((l) => [l.id, l.person, l.date, minutesOf(l), l.reason.trim()]));
const changed = (list = lines) => signature(list) !== signature(base.map(lineOf));
const removedIds = () => base.map((h) => h.id).filter((id) => !lines.some((l) => l.id === id));

const lineOf = (h) => ({
  id: h.id, owner: String(h.funcionario_id), daily: h.diaria, person: String(h.funcionario_id), date: h.data,
  hours: String(Math.floor(h.minutos / 60)), minutes: String(h.minutos % 60 || ""), reason: h.observacoes || "",
});

function newLine(person = "") {
  if (at.mode === BY_DAY) return { person, date: at.day, hours: "", minutes: "", reason: reasonFor(at.day), auto: true };
  const next = lines.at(-1)?.date ? shiftDay(lines.at(-1).date, 1) : ""; // na folha, o dia seguinte ao da última linha
  const date = next > lastDay() ? "" : next;
  return { person: at.person, date, hours: "", minutes: "", reason: reasonFor(date), auto: true };
}

/** O motivo mais provável do dia, que a pessoa pode trocar. Em dia de semana, repete o da linha anterior. */
function reasonFor(date, others = lines) {
  if (!date) return "";
  if (data.feriados[date]) return "Feriado";
  const number = new Date(`${date}T12:00`).getDay();
  if (number === 6) return "Sábado";
  if (number === 0) return "Domingo";
  return others.map((l) => l.reason.trim()).filter((reason) => reason && !REASONS.slice(1).includes(reason)).at(-1) || "";
}

/** A diária que vale para a linha: a de quando foi lançada ou, se é nova, a do cadastro. */
const dailyOf = (line) => (line.id && line.owner === line.person && line.daily) || personOf(line.person)?.diaria || null;
/** A mesma conta do servidor: horas ÷ 8 × diária, com meio centavo para cima. */
const worth = (minutes, daily) => Math.round((minutes * Math.round(daily * 100)) / SERVICE_MINUTES) / 100;
const lastDay = () => (data.fim < hojeISO() ? data.fim : hojeISO());
/** O dia que fica aberto ao trocar de período: hoje ou, num que já fechou, o último dele. */
const dayIn = (period) => (period === currentPeriod() ? hojeISO() : `${period}-${CLOSING_DAY}`);

// ------------------------------------------------------------------ abrir um dia, uma folha ou outro período

export function open(params) {
  const newDay = seenOn !== hojeISO(); // o Fin Pro ficou aberto de um dia para o outro: recomeça em hoje
  seenOn = hojeISO();
  const month = isMonth(params.get("mes")) && params.get("mes") <= currentPeriod() ? params.get("mes") : "";
  if (params.get("pessoa")) wanted = { mode: SHEET, person: params.get("pessoa"), period: month || at.period };
  else if (month && month !== at.period) wanted = { period: month, day: dayIn(month) };
  else if (params.get("dia") === "hoje" || (newDay && at.mode === BY_DAY && !changed())) wanted = { mode: BY_DAY, day: hojeISO(), period: currentPeriod() };
}

async function fetchPeriod(period) {
  const [fresh, before] = await Promise.all([
    api.get(`${API}/horas`, { mes: period }), period === currentPeriod() ? api.get(`${API}/horas`, { mes: shiftMonth(period, -1) }) : null,
  ]);
  return { data: fresh, owed: before?.total.sem_pagamento ? before : null };
}

const samePlace = (a, b) => a.mode === b.mode && a.period === b.period && (a.mode === BY_DAY ? a.day === b.day : a.person === b.person);

/** As linhas digitadas que acompanham a troca: quando só o dia ou só a pessoa estava errado, não é preciso digitar de novo. */
const following = (next) => (next.mode === at.mode && next.carry !== false && (at.mode === BY_DAY || next.period === at.period)
  ? lines.filter((l) => !l.id && filled(l)) : []);

async function mayLeave(next) {
  const loose = following(next);
  return !changed(lines.filter((l) => !loose.includes(l))) || confirmar({
    titulo: "Horas não guardadas", mensagem: "Você digitou horas e ainda não guardou. Trocar agora e perder o que foi digitado?", textoConfirmar: "Trocar e perder", perigo: true,
  });
}

/** Passa a mostrar `next`, com os dados que já chegaram. */
function arrive(next, found) {
  const loose = following(next);
  brought = loose.length > 0 && !samePlace(next, at);
  at = { mode: next.mode, period: next.period, day: next.day, person: next.person };
  if (found) ({ data, owed } = found);
  const mine = at.mode === BY_DAY ? (h) => h.data === at.day : (h) => String(h.funcionario_id) === at.person;
  base = data.lancamentos.filter(mine).reverse();
  lines = base.map(lineOf);
  loose.forEach((l) => {
    const date = at.mode === BY_DAY ? at.day : l.date;
    lines.push({ ...l, problem: "", date, person: at.mode === BY_DAY ? l.person : at.person, reason: l.auto ? reasonFor(date) : l.reason });
  });
  if (!lines.length && (at.mode === BY_DAY || at.person)) lines.push(newLine());
}

let asked = 0; // só vale a troca mais nova: a resposta atrasada de um clique anterior é ignorada

async function switchTo(change) {
  const next = { ...at, ...change };
  if (samePlace(next, at)) return true;
  if (!await mayLeave(next)) {
    paintCard(); // o campo volta para o que está aberto
    return false;
  }
  const mine = ++asked;
  return busy(null, async () => {
    const found = next.period === at.period ? null : await fetchPeriod(next.period);
    if (mine !== asked || !view.root) return false;
    arrive(next, found);
    paintAll();
    return true;
  });
}

export async function load() {
  let next = { ...at, ...wanted, carry: !wanted };
  if (samePlace(next, at)) next = at;
  wanted = null;
  if (next !== at && !await mayLeave(next)) next = at;
  const mine = ++asked;
  const [, found] = await Promise.all([loadPeople(), fetchPeriod(next.period)]);
  if (mine !== asked) next = at; // abriram outro dia ou outra folha enquanto os dados vinham: é o que vale
  if (found.data.mes !== next.period) return paint;
  if (next !== at || !changed()) arrive(next, found);
  else ({ data, owed } = found); // o que foi digitado e ainda não foi guardado continua, mesmo depois de passar por outra tela
  return paint;
}

// ------------------------------------------------------------------ desenho

function paint(target) {
  if (!view.people.length) {
    target.innerHTML = `<section class="card">${empty("relogio", "Cadastre os funcionários primeiro",
      "Para lançar as horas é preciso ter o nome e o salário de cada pessoa. Enviando os holerites, o cadastro se faz sozinho.",
      `<div class="linha-botoes"><a class="btn btn-primario" href="${PAGE}?aba=holerites">Enviar holerites</a>
        <a class="btn" href="${PAGE}?aba=cadastro">Cadastrar à mão</a></div>`)}</section>`;
    return;
  }
  target.innerHTML = `<div id="rh-periodo"></div><section class="card" id="rh-lancar"></section><div id="rh-mes-horas"></div>`;
  paintAll();
}

function paintAll() {
  paintPeriod();
  paintCard();
  paintTotals();
}

function paintPeriod() {
  const box = view.root?.querySelector("#rh-periodo");
  if (!box) return;
  keepFocus(box, () => {
    box.innerHTML = `<section class="card barra-filtros caixa-periodo">
      ${monthNav(at.period, "periodo-do-servico", { name: data.nome, now: currentPeriod(), unit: "período", last: currentPeriod() })}
      <span class="sutil">${dataBR(data.inicio)} a ${dataBR(data.fim)}</span>
      <span class="chip ${data.fechado ? "apagado" : "info"}">${data.fechado ? "Fechado" : `Fecha em ${dataBR(data.fim)}`}</span><span class="espaco"></span>
      ${data.total.pessoas ? `<a class="btn btn-sm btn-fantasma" href="${API}/horas/exportar?mes=${at.period}">${icone("planilha", 15)} Excel</a>
        <a class="btn btn-sm btn-fantasma" target="_blank" rel="noopener" href="${API}/horas/recibo?mes=${at.period}" title="O recibo de todos, uma folha para cada pessoa">${icone("arquivo", 15)} Recibos</a>` : ""}</section>
      ${owed ? `<div class="rh-espaco">${notice("aviso", `Falta pagar ${count(owed.total.sem_pagamento, "pessoa", "pessoas")} do período de ${esc(owed.nome)}: <strong>${brl(owed.total.falta)}</strong>.
        <button type="button" class="btn btn-sm" data-acao="periodo-do-servico" data-mes="${owed.mes}">Ver o período</button>`)}</div>` : ""}`;
  });
}

/** O campo da data é desenhado uma vez só: refazê-lo no meio da digitação perderia as teclas e abriria outro dia. */
function paintCard() {
  const box = view.root?.querySelector("#rh-lancar");
  if (!box) return;
  if (box.dataset.modo !== at.mode) {
    box.dataset.modo = at.mode;
    keepFocus(box, () => { box.innerHTML = frameHtml(); });
    box.querySelector("#rh-data-horas")?.addEventListener("blur", (e) => settleDate(e.target));
  }
  if (at.mode === BY_DAY) {
    const date = box.querySelector("#rh-data-horas");
    if (document.activeElement !== date) date.value = at.day;
    box.querySelector("#rh-dia-antes").dataset.dia = shiftDay(at.day, -1);
    box.querySelector("#rh-dia-depois").dataset.dia = shiftDay(at.day, 1);
    box.querySelector("#rh-dia-depois").disabled = at.day >= hojeISO();
    box.querySelector("#rh-dia-texto").innerHTML = `<strong>${esc(weekday(at.day))}</strong>${
      data.feriados[at.day] ? `<span class="chip aviso">Feriado: ${esc(data.feriados[at.day])}</span>` : ""}`;
  } else {
    const inPeriod = view.people.filter((p) => String(p.id) === at.person || ((!p.admissao || p.admissao <= data.fim) && (!p.desligamento || p.desligamento >= data.inicio)));
    box.querySelector("#rh-folha-de").innerHTML = `<option value="">Escolha o funcionário</option>${inPeriod.map((p) => `<option value="${p.id}" ${
      String(p.id) === at.person ? "selected" : ""}>${optionLabel(p.id, p.nome)}</option>`).join("")}`;
  }
  const rest = box.querySelector("#rh-lancar-resto");
  keepFocus(rest, () => { rest.innerHTML = linesHtml(); });
  updateTotal();
}

const frameHtml = () => `
  <div class="card-cabecalho rh-lancar-topo"><h3>${icone("relogio", 17)} Lançar horas</h3><div class="alternar-modo" role="group" aria-label="Como lançar as horas">
    ${[[BY_DAY, "calendario", "Por dia"], [SHEET, "pessoa", "Folha de uma pessoa"]].map(([key, icon, label]) => `<button type="button" id="rh-modo-${key}" data-acao="modo-de-lancar"
      data-modo="${key}" class="${key === at.mode ? "ativo" : ""}" aria-pressed="${key === at.mode}">${icone(icon, 15)} ${label}</button>`).join("")}</div></div>
  <form class="card-corpo" data-enviar="guardar-horas" novalidate>
    <div class="rh-dia">${at.mode === BY_DAY ? `
      <button type="button" id="rh-dia-antes" class="btn-icone" data-acao="mudar-dia" title="Dia anterior" aria-label="Dia anterior">‹</button>
      <input type="date" id="rh-data-horas" class="input" max="${hojeISO()}" aria-label="Dia das horas" data-mudar="escolher-dia">
      <button type="button" id="rh-dia-depois" class="btn-icone" data-acao="mudar-dia" title="Próximo dia" aria-label="Próximo dia">›</button>
      <span id="rh-dia-texto"></span>`
    : `<select id="rh-folha-de" class="input" aria-label="Folha de quem" data-mudar="folha-de"></select>`}</div>
    <datalist id="rh-motivos">${REASONS.map((reason) => `<option value="${reason}"></option>`).join("")}</datalist>
    <div id="rh-lancar-resto"></div>
  </form>`;

function linesHtml() {
  if (at.mode === SHEET && !at.person) return `<p class="sutil">Escolha a pessoa para abrir a folha dela: uma linha para cada dia, como na folha de papel.</p>`;
  const others = at.mode === BY_DAY && workingOn(at.day).some((p) => !lines.some((l) => l.person === String(p.id)));
  return `
      ${brought ? notice("info", `As horas que você digitou e ainda não guardou vieram junto para ${at.mode === BY_DAY ? "este dia" : "esta pessoa"}.`) : ""}
      <div class="rh-horas">${lines.map(lineHtml).join("")}</div>
      <div class="linha-botoes">
        <button type="button" class="btn btn-sm" data-acao="mais-uma-linha">${icone("mais", 15)} ${at.mode === BY_DAY ? "Outra pessoa" : "Outro dia"}</button>
        ${others ? `<button type="button" class="btn btn-sm btn-fantasma" data-acao="todas-as-pessoas"
          title="Uma linha para cada pessoa. As que ficarem sem horas não são guardadas.">${icone("usuarios", 15)} Uma linha para cada pessoa</button>` : ""}
      </div>
      <div class="rh-pe"><span id="rh-total-horas"></span><span class="espaco"></span>
        <button type="submit" class="btn btn-primario" id="rh-guardar-horas">${icone("check", 16)} ${at.mode === BY_DAY ? `Guardar as horas de ${dataBR(at.day)}` : "Guardar a folha"}</button></div>`;
}

const workingOn = (day) => view.people.filter((p) => (!p.admissao || p.admissao <= day) && (!p.desligamento || p.desligamento >= day));
const dayText = (day) => [day && weekday(day), data.feriados[day]].filter(Boolean).join(" · ");

function lineHtml(line, index) {
  const id = (name) => `rh-h${index}-${name}`;
  const field = (name, extra) => `id="${id(name)}" class="input" data-digitar="linha-de-horas" data-campo="${name}" value="${esc(line[name])}" autocomplete="off" ${extra}`;
  const working = at.mode === BY_DAY ? workingOn(at.day) : [];
  const gone = line.person && !working.some((p) => String(p.id) === line.person) ? [{ id: line.person, nome: personOf(line.person)?.nome }] : [];
  return `<div class="rh-hora ${at.mode} ${line.problem ? "erro" : ""}" data-linha="${index}">
    ${at.mode === BY_DAY ? `<div class="campo rh-quem"><label for="${id("person")}">Funcionário</label><select id="${id("person")}" class="input" data-mudar="linha-de-horas" data-campo="person">
      <option value="">Escolha</option>${[...gone, ...working].map((p) => `<option value="${p.id}" ${String(p.id) === line.person ? "selected" : ""}>${optionLabel(p.id, p.nome)}</option>`).join("")}</select></div>`
    : `<div class="campo rh-quem"><label for="${id("date")}">Dia</label><div class="rh-tempo"><input type="date" ${field("date", `min="${data.inicio}" max="${lastDay()}"`)}><span data-semana>${esc(dayText(line.date))}</span></div></div>`}
    <div class="campo"><label for="${id("hours")}">Horas</label><div class="rh-tempo"><input ${field("hours", `inputmode="numeric" maxlength="5" placeholder="0"`)}><span>h</span>
      <input ${field("minutes", `inputmode="numeric" maxlength="2" placeholder="00" aria-label="Minutos"`)}><span>min</span></div></div>
    ${at.mode === BY_DAY ? `<div class="campo"><label for="${id("valor")}">Valor</label><output id="${id("valor")}" class="rh-valor" for="${id("hours")} ${id("minutes")}"></output></div>` : ""}
    <div class="campo rh-obs"><label for="${id("reason")}">Motivo</label><input ${field("reason", `list="rh-motivos" maxlength="300" placeholder="Ex.: Almoço"`)}></div>
    <button type="button" class="btn-icone perigo" data-acao="tirar-linha" title="Tirar esta linha" aria-label="Tirar esta linha">${icone("lixeira", 16)}</button>
    ${line.problem ? `<p class="rh-problema" role="alert">${esc(line.problem)}</p>` : ""}
  </div>`;
}

/** O valor de cada linha e o total, recalculados a cada tecla (o servidor faz a conta final). */
function updateTotal() {
  const box = view.root.querySelector("#rh-total-horas");
  if (!box) return;
  const parts = new Map(); // cada diária e os minutos dela
  let all = 0;
  let value = 0;
  lines.forEach((line, index) => {
    const minutes = minutesOf(line) || 0;
    const daily = dailyOf(line);
    const output = view.root.querySelector(`[data-linha="${index}"] output`);
    if (output) {
      output.textContent = line.person && !daily ? "falta o salário" : minutes && daily ? brl(worth(minutes, daily)) : "—";
      output.classList.toggle("falta", Boolean(line.person && !daily));
    }
    all += minutes;
    if (!minutes || !line.person) return;
    parts.set(daily, (parts.get(daily) || 0) + minutes);
    value += daily ? worth(minutes, daily) : 0;
  });
  const lacking = parts.has(null) ? ` <span class="rh-falta">falta o salário no cadastro</span>` : "";
  const known = [...parts].filter(([daily]) => daily);
  const account = known.map(([daily, part]) => `${serviceDays(part / SERVICE_MINUTES)} × ${brl(daily)}`).join(" + ");
  const total = known.reduce((sum, [daily, part]) => sum + worth(part, daily), 0);
  box.innerHTML = !all ? "" : at.mode === BY_DAY ? `Total do dia: <strong>${duration(all)}</strong> · <strong>${brl(value)}</strong>${lacking}`
    : `<strong>${duration(all)}</strong> ÷ 8 = <strong>${serviceDays(all / SERVICE_MINUTES)}</strong> dias${account ? ` · ${account} = <strong>${brl(total)}</strong>` : ""}${lacking}`;
  view.root.querySelector("#rh-guardar-horas").disabled = !changed();
}

function paintTotals() {
  const box = view.root?.querySelector("#rh-mes-horas");
  if (!box) return;
  const t = data.total;
  if (!t.pessoas) {
    box.innerHTML = `<section class="card">${empty("relogio", "Nenhuma hora neste período", `Lance acima as horas feitas de ${dataBR(data.inicio)} a ${dataBR(data.fim)}. O total de cada pessoa aparece aqui.`)}</section>`;
    return;
  }
  const waiting = data.pessoas.filter((p) => !p.pagamento.ids.length && !p.sem_valor).length;
  box.innerHTML = `
    <section class="resumo-lista rh-quatro">
      ${summaryItem("Horas no período", t.horas, count(t.pessoas, "pessoa", "pessoas"))}
      ${summaryItem("Dias trabalhados", serviceDays(t.diarias), "8 horas = 1 dia")}
      ${summaryItem("Total", brl(t.total), t.sem_valor ? `sem ${count(t.sem_valor, "pessoa", "pessoas")}: falta o salário` : "horas ÷ 8 × diária")}
      ${summaryItem(data.fechado ? "Falta pagar" : "A pagar", brl(t.falta), t.sem_pagamento ? count(t.sem_pagamento, "pessoa", "pessoas") : "todos receberam", t.sem_pagamento ? "" : "ok")}</section>
    <section class="card tabela-card"><div class="card-cabecalho rh-cabecalho"><h3>${icone("carteira", 17)} Quanto cada um recebe</h3>
        ${waiting ? `<button class="btn btn-sm" data-acao="marcar-servico-pago">${icone("check", 15)} Marcar como pago</button>` : ""}</div>
      <div class="tabela-wrap">${peopleTable()}</div>
      <div class="rh-rodape-tabela"><span class="sutil">A diária é o salário ÷ 26 com 50% a mais, ou a combinada no cadastro. O pagamento é achado sozinho em Pagamentos Pix e no Caixa, pelo nome e pelo valor. Em Gastos,
        ele conta no centro de custo <strong>${esc(data.centro_custo)}</strong>, separado dos salários.</span></div></section>
    <section class="card tabela-card"><div class="card-cabecalho rh-cabecalho"><h3>${icone("lista", 17)} Dia a dia</h3></div><div class="tabela-wrap">${entriesTable()}</div></section>`;
}

const peopleTable = () => `<table class="tabela rh-sem-marcar rh-quanto"><thead><tr><th>Funcionário</th><th>Horas</th><th class="num">Dias trabalhados</th><th class="num">Valor da diária</th>
  <th class="num">Total</th><th>Pagamento</th><th class="col-acoes">Ações</th></tr></thead><tbody>${data.pessoas.map(personHtml).join("")}</tbody></table>`;

function personHtml(p) {
  const each = (show) => p.partes.map((part) => `<div>${show(part)}</div>`).join(""); // mais de uma quando a diária mudou no meio do período
  const button = (action, icon, label, title = "") => `<button class="btn btn-sm btn-fantasma" data-acao="${action}" data-id="${p.funcionario_id}" title="${title}">${icone(icon, 14)} ${label}</button>`;
  const lacking = `<button class="btn btn-sm btn-fantasma rh-informar" data-acao="editar-funcionario" data-id="${p.funcionario_id}">Informar o salário</button>`;
  return `<tr>
    <td data-rotulo="Funcionário">${personCell(p.funcionario_id, p.funcionario)}</td>
    <td data-rotulo="Horas"><strong>${p.horas}</strong><div class="sutil rh-junto">em ${count(p.datas, "dia", "dias")}</div></td>
    <td class="num" data-rotulo="Dias trabalhados">${each((part) => serviceDays(part.diarias))}</td>
    <td class="num" data-rotulo="Valor da diária">${each((part) => (part.diaria ? brl(part.diaria) : lacking))}</td>
    <td class="num" data-rotulo="Total"><strong>${p.total ? brl(p.total) : "—"}</strong></td>
    <td data-rotulo="Pagamento">${servicePayment({ ...p.pagamento, competencia: data.mes })}${p.pagamento.no_salario.length && pode("editar")
    ? button("mudar-centro-do-pix", "etiqueta", "Mudar o centro", `Passar este Pix para ${esc(data.centro_custo)}`) : ""}</td>
    <td class="col-acoes">${button("abrir-folha", "lista", "Folha", "Ver e corrigir os dias desta pessoa")}
      <a class="btn btn-sm btn-fantasma" target="_blank" rel="noopener" href="${API}/horas/recibo?mes=${data.mes}&funcionario_id=${p.funcionario_id}" title="Recibo para a pessoa assinar">${icone("arquivo", 14)} Recibo</a>
      ${!p.pagamento.ids.length && p.total && pode("lancar") ? button("pix-do-servico", "pix", "Lançar Pix", "Lançar em Pagamentos Pix, já com o valor e o centro de custo") : ""}</td></tr>`;
}

const entriesTable = () => `<table class="tabela rh-sem-marcar"><thead><tr><th>Dia</th><th>Funcionário</th><th>Horas</th><th>Motivo</th><th class="col-acoes">Ações</th></tr></thead>
  <tbody>${data.lancamentos.map((h) => `<tr>
    <td data-rotulo="Dia"><strong>${dataBR(h.data)}</strong><div class="sutil">${esc(dayText(h.data))}</div></td>
    <td data-rotulo="Funcionário">${personCell(h.funcionario_id, h.funcionario)}</td><td data-rotulo="Horas">${h.horas}</td><td data-rotulo="Motivo">${esc(h.observacoes) || "—"}</td>
    <td class="col-acoes"><button class="btn-icone" data-acao="abrir-folha" data-id="${h.funcionario_id}" data-lancamento="${h.id}" title="Corrigir" aria-label="Corrigir">${icone("editar", 16)}</button>
      <button class="btn-icone perigo" data-acao="excluir-hora" data-id="${h.id}" title="Excluir" aria-label="Excluir">${icone("lixeira", 16)}</button></td></tr>`).join("")}</tbody></table>`;

// ------------------------------------------------------------------ lançar

const canOpen = (day) => day >= "2000" && day <= hojeISO(); // vazia ou com o ano pela metade: a data ainda está sendo digitada
const goToDay = (day) => switchTo({ day, period: periodOf(day) });
const goSoon = debounce((input) => { if (canOpen(input.value)) goToDay(input.value); }, 400); // espera a pessoa acabar de digitar

/** Saiu do campo da data: se ela vale, abre o dia; se ficou pela metade ou no futuro, volta a do dia que está aberto. */
function settleDate(input) {
  if (canOpen(input.value)) {
    goToDay(input.value);
    return;
  }
  if (input.value > hojeISO()) toast("Este dia ainda não chegou. Lance as horas depois de feitas.", "aviso");
  input.value = at.day;
}

/** "1.30", "1:30" ou "1h30" no campo das horas já separa os minutos: é assim que se anota na folha de papel. */
function splitHours(line, box, input) {
  const parts = /^\s*(\d{1,2})\s*[.,:h]\s*(\d{0,2})/i.exec(input.value);
  if (!parts) return;
  const minutes = box.querySelector("[data-campo=minutes]");
  [, line.hours] = parts;
  input.value = line.hours;
  if (parts[2]) {
    line.minutes = parts[2];
    minutes.value = line.minutes;
  }
  minutes.focus();
  minutes.select();
}

/** Mudou o dia de uma linha da folha: o dia da semana e o motivo sugerido acompanham. */
function dateChanged(line, box) {
  box.querySelector("[data-semana]").textContent = dayText(line.date);
  if (!line.auto && line.reason.trim()) return;
  line.auto = true;
  line.reason = reasonFor(line.date, lines.filter((l) => l !== line));
  box.querySelector("[data-campo=reason]").value = line.reason;
}

/** Junta as linhas preenchidas. As que tiverem problema ficam marcadas, e nada é enviado. */
function collect() {
  const ready = lines.filter(filled);
  lines.forEach((line) => { line.problem = ""; });
  ready.forEach((line) => {
    const minutes = minutesOf(line);
    if (!line.person) line.problem = "Escolha o funcionário.";
    else if (!line.date) line.problem = "Informe o dia.";
    else if (line.date < data.inicio || line.date > data.fim) line.problem = `Este dia é de outro período. Aqui vão os dias de ${dataBR(data.inicio)} a ${dataBR(data.fim)}.`;
    else if (line.date > hojeISO()) line.problem = "Este dia ainda não chegou. Lance as horas depois de feitas.";
    else if (Number.isNaN(minutes) || Number(line.minutes || 0) > 59) line.problem = "Confira as horas e os minutos (até 59).";
    else if (!minutes) line.problem = "Informe quantas horas foram feitas.";
    else if (minutes > DAY_MINUTES) line.problem = "Um dia tem no máximo 24 horas.";
  });
  return ready;
}

function showProblems() {
  paintCard();
  view.root.querySelector(".rh-hora.erro .input")?.focus();
}

async function save(button, confirmed = false) {
  const ready = collect();
  if (ready.some((line) => line.problem)) {
    showProblems();
    return;
  }
  const body = {
    linhas: ready.map((l) => ({ id: l.id, funcionario_id: Number(l.person), data: l.date, minutos: minutesOf(l), observacoes: l.reason.trim() })), excluir: removedIds(), confirmado: confirmed,
  };
  let result = null;
  let twins = [];
  await busy(button, async () => {
    try {
      result = await api.post(`${API}/horas`, body);
    } catch (erro) {
      const found = erro.detalhe?.linhas || [];
      if (!found.length) throw erro;
      if (erro.codigo === "horas_repetidas") {
        twins = found;
        return;
      }
      found.forEach(({ indice, mensagem }) => { ready[indice].problem = mensagem; });
      showProblems();
    }
  });
  if (twins.length) {
    const ok = await confirmar({ titulo: "Horas repetidas?", mensagem: `${twins.map((t) => t.mensagem).join(" ")} Guardar mesmo assim?`, textoConfirmar: "Guardar mesmo assim" });
    if (ok) await save(button, true);
    return;
  }
  if (!result) return;
  const parts = [result.gravados && count(result.gravados, "lançamento guardado", "lançamentos guardados"), result.excluidos && count(result.excluidos, "excluído", "excluídos")];
  toast(`${at.mode === BY_DAY ? dataBR(at.day) : personOf(at.person)?.nome}: ${parts.filter(Boolean).join(", ") || "nada mudou"}.`, "ok");
  base = [];
  lines = [];
  await view.redraw();
}

// ------------------------------------------------------------------ pagar

const personIn = (button) => data.pessoas.find((p) => p.funcionario_id === Number(button.dataset.id));

function markPaid() {
  const waiting = data.pessoas.filter((p) => !p.pagamento.ids.length && !p.sem_valor);
  formModal({
    titulo: "Marcar como pago",
    corpo: `<p>Use quando o pagamento não aparece sozinho, como um Pix feito em nome de outra pessoa. O recibo de cada um fica guardado em Holerites.</p>
      <fieldset class="rh-escolher"><legend>Quem já recebeu</legend>${waiting.map((p) => `<label class="rh-marcar"><input type="checkbox" name="pessoa" value="${p.funcionario_id}" ${waiting.length === 1 ? "checked" : ""}>
        <span>${esc(p.funcionario)} · <strong>${brl(p.total)}</strong></span></label>`).join("")}</fieldset>
      <div class="campo"><label for="rh-pago-em">Dia do pagamento</label><input id="rh-pago-em" name="data" type="date" class="input" max="${hojeISO()}" value="${hojeISO()}"></div>
      ${notice("info", `Isto não lança nada em Gastos. Lá conta o Pix ou o gasto do Caixa, no centro de custo ${esc(data.centro_custo)}.`)}`,
    salvar: "Marcar como pago",
    onSave: async (form) => {
      const people = [...form.querySelectorAll("[name=pessoa]:checked")].map((input) => Number(input.value));
      if (!people.length) throw new Error("Marque quem já recebeu.");
      if (!form.elements.data.value) throw new Error("Informe o dia do pagamento.");
      const result = await api.post(`${API}/horas/pagar`, { mes: data.mes, funcionarios: people, data: form.elements.data.value });
      toast(`${count(result.guardados.length, "pagamento marcado", "pagamentos marcados")}.`, "ok");
      await view.redraw();
    },
  });
}

export const actions = {
  "modo-de-lancar": (button) => switchTo({ mode: button.dataset.modo, ...(button.dataset.modo === BY_DAY && periodOf(at.day) !== at.period ? { day: dayIn(at.period) } : {}) }),
  "periodo-do-servico": (button) => switchTo({ period: button.dataset.mes, day: dayIn(button.dataset.mes), carry: false }),
  "mudar-dia": (button) => goToDay(button.dataset.dia),
  "escolher-dia": goSoon,
  "folha-de": (select) => switchTo({ person: select.value }),
  "linha-de-horas": (input) => {
    const box = input.closest("[data-linha]");
    const line = lines[Number(box.dataset.linha)];
    const name = input.dataset.campo;
    line[name] = input.value;
    line.touched = true;
    if (name === "reason") line.auto = false;
    if (name === "hours") splitHours(line, box, input);
    if (name === "date") dateChanged(line, box);
    if (line.problem) {
      line.problem = "";
      box.classList.remove("erro");
      box.querySelector(".rh-problema")?.remove();
    }
    updateTotal();
  },
  "mais-uma-linha": () => {
    lines.push(newLine());
    paintCard();
    view.root.querySelector(`[data-linha="${lines.length - 1}"] .input`).focus();
  },
  "todas-as-pessoas": () => {
    const have = new Set(lines.filter(filled).map((l) => l.person));
    lines = [...lines.filter(filled), ...workingOn(at.day).filter((p) => !have.has(String(p.id))).map((p) => newLine(String(p.id)))];
    paintCard();
    [...view.root.querySelectorAll("[data-campo=hours]")].find((input) => !input.value)?.focus();
  },
  "tirar-linha": (button) => {
    lines.splice(Number(button.closest("[data-linha]").dataset.linha), 1);
    if (!lines.length) lines.push(newLine());
    paintCard();
  },
  "guardar-horas": (form) => {
    const date = form.querySelector("#rh-data-horas");
    if (!date || date.value === at.day) save(form.querySelector("#rh-guardar-horas"));
    else settleDate(date); // a data acabou de mudar: primeiro aparece o dia certo, depois a pessoa guarda
  },
  "abrir-folha": async (button) => {
    if (!await switchTo({ mode: SHEET, person: button.dataset.id })) return;
    const index = lines.findIndex((l) => l.id === Number(button.dataset.lancamento));
    view.root.querySelector("#rh-lancar").scrollIntoView({ block: "start" });
    view.root.querySelector(index < 0 ? "#rh-folha-de" : `#rh-h${index}-hours`).focus({ preventScroll: index < 0 });
  },
  "excluir-hora": async (button) => {
    const h = data.lancamentos.find((entry) => entry.id === Number(button.dataset.id));
    const ok = await confirmar({ titulo: "Excluir horas", mensagem: `${h.funcionario}: ${h.horas} em ${dataBR(h.data)}.`, textoConfirmar: "Excluir", perigo: true });
    if (!ok) return;
    await busy(button, async () => {
      await api.del(`${API}/horas/${h.id}`);
      base = base.filter((entry) => entry.id !== h.id); // o que está aberto acima também deixa de ter este lançamento
      lines = lines.filter((l) => l.id !== h.id);
      toast("Horas excluídas.", "ok");
      await view.redraw();
    });
  },
  "marcar-servico-pago": markPaid,
  "pix-do-servico": (button) => {
    const p = personIn(button);
    abrirFormularioPix({ recebedor: p.funcionario, valor: p.total, centro_custo: data.centro_custo, descricao: `Prestação de Serviço · ${data.nome}`, ...p.pix },
      { titulo: `Pix para ${p.funcionario}`, aoSalvar: () => view.redraw() });
  },
  "mudar-centro-do-pix": (button) => busy(button, async () => {
    for (const id of personIn(button).pagamento.no_salario) await api.put(`/api/pix/${id}`, { centro_custo: data.centro_custo });
    toast(`O Pix agora está em ${data.centro_custo}.`, "ok");
    await view.redraw();
  }),
};
