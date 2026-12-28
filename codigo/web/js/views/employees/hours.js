// Funcionários · Horas extras: o lançamento de cada dia e o total do mês, comparado com o que o holerite pagou.
import { api } from "../../api.js";
import { icone } from "../../icons.js";
import { brl, confirmar, dataBR, debounce, esc, hojeISO, mensagemErro, toast } from "../../ui.js";
import {
  API, busy, count, currentMonth, duration, empty, formModal, goTo, isMonth, keepFocus, loadPeople, monthName, monthNav, notice, optionLabel, PAGE,
  paymentFields, personCell, readPayment, shiftDay, summaryItem, view, weekday,
} from "./state.js";

const DAY_MINUTES = 24 * 60;
let month = currentMonth();
let totals = null; // o mês, como veio do servidor
let day = null; // o dia aberto: { data, nota, sugestao, funcionarios, lancamentos }
let lines = []; // as linhas do dia na tela; `id` = já estava guardada
let warnings = []; // avisos da lei sobre o último dia guardado
let brought = false; // as linhas que não estavam guardadas vieram do dia que estava aberto antes
let seenOn = hojeISO(); // quando esta seção foi aberta pela última vez
const selected = new Set(); // pessoas marcadas para guardar as horas como holerite

const lineOf = (entry) => ({
  id: entry.id, person: String(entry.funcionario_id), hours: String(Math.floor(entry.minutos / 60)), minutes: String(entry.minutos % 60 || ""),
  extra: percent(entry.adicional), note: entry.observacoes || "",
});
const blankLine = (person = "", optional = false) => ({ person, hours: "", minutes: "", extra: percent(day.sugestao), note: "", optional });
const percent = (value) => String(value ?? "").replace(".", ",");
const numberIn = (text) => (/^\d+([.,]\d+)?$/.test(String(text).trim()) ? Number(String(text).trim().replace(",", ".")) : NaN);
const minutesOf = (line) => (line.hours.trim() || line.minutes.trim() ? numberIn(line.hours.trim() || "0") * 60 + numberIn(line.minutes.trim() || "0") : 0);
const typed = (text) => Boolean(text.trim()) && numberIn(text) !== 0; // "2x" também conta: a linha errada é avisada, não ignorada
const filled = (line) => Boolean(line.id || typed(line.hours) || typed(line.minutes) || (line.person && !line.optional) || line.note.trim());
const signature = (list) => JSON.stringify(list.filter(filled).map((l) => [l.id, l.person, minutesOf(l), l.extra, l.note]));
const removedIds = () => day.lancamentos.map((h) => h.id).filter((id) => !lines.some((l) => l.id === id));
const differs = (list) => Boolean(day) && signature(list) !== signature(day.lancamentos.map(lineOf));
const changed = () => differs(lines);

function openDay(fresh) {
  day = fresh;
  lines = fresh.lancamentos.map(lineOf);
  if (!lines.length) lines.push(blankLine());
  warnings = [];
  brought = false;
}

export function open(params) {
  const newDay = seenOn !== hojeISO(); // o Fin Pro ficou aberto de um dia para o outro: recomeça em hoje
  seenOn = hojeISO();
  if (newDay) month = currentMonth();
  if (isMonth(params.get("mes"))) month = params.get("mes");
  if ((newDay || params.get("dia") === "hoje") && !changed()) day = null; // load() abre o dia de hoje
  warnings = [];
}

export async function load() {
  const keep = changed(); // o que foi digitado e ainda não foi guardado continua, mesmo depois de passar por outra tela
  const [, fresh, ofDay] = await Promise.all([
    loadPeople(), api.get(`${API}/horas`, { mes: month }), keep ? null : api.get(`${API}/horas/dia`, { data: day?.data || hojeISO() }),
  ]);
  totals = fresh;
  if (ofDay) {
    const last = warnings; // os avisos do que acabou de ser guardado continuam na tela
    openDay(ofDay);
    warnings = last;
  }
  return paint;
}

// ------------------------------------------------------------------ desenho

function paint(target) {
  if (!view.people.length) {
    target.innerHTML = `<section class="card">${empty("relogio", "Cadastre os funcionários primeiro",
      "Para lançar as horas é preciso ter o nome e o salário (ou o valor da hora) de cada pessoa. Enviando os holerites, o cadastro se faz sozinho.",
      `<div class="linha-botoes"><a class="btn btn-primario" href="${PAGE}?aba=holerites">Enviar holerites</a>
        <a class="btn" href="${PAGE}?aba=cadastro">Cadastrar à mão</a></div>`)}</section>`;
    return;
  }
  target.innerHTML = `<section class="card" id="rh-dia"></section><div id="rh-mes-horas"></div>`;
  paintDay();
  paintMonth();
}

/** O campo da data é desenhado uma vez só: refazê-lo no meio da digitação perderia as teclas e abriria outro dia. */
function paintDay() {
  const box = view.root?.querySelector("#rh-dia");
  if (!box) return;
  if (!box.firstElementChild) {
    box.innerHTML = frameHtml();
    box.querySelector("#rh-data-horas").addEventListener("blur", (e) => settleDate(e.target));
  }
  const date = box.querySelector("#rh-data-horas");
  if (document.activeElement !== date) date.value = day.data;
  box.querySelector("#rh-dia-antes").dataset.dia = shiftDay(day.data, -1);
  box.querySelector("#rh-dia-depois").dataset.dia = shiftDay(day.data, 1);
  box.querySelector("#rh-dia-depois").disabled = day.data >= hojeISO();
  const name = weekday(day.data);
  box.querySelector("#rh-dia-texto").innerHTML = `<strong>${esc(name)}</strong>${
    day.nota && day.nota.toLowerCase() !== name ? `<span class="chip ${day.sugestao > 50 ? "aviso" : "info"}">${esc(day.nota)}</span>` : ""}
    <span class="sutil">Adicional mais comum neste dia: ${percent(day.sugestao)}%. Quem decide é você.</span>`;
  const rest = box.querySelector("#rh-dia-resto");
  keepFocus(rest, () => { rest.innerHTML = dayHtml(); });
  updateDay();
}

const frameHtml = () => `
  <div class="card-cabecalho"><h3>${icone("relogio", 17)} Lançar horas extras</h3></div>
  <form class="card-corpo" data-enviar="guardar-horas" novalidate>
    <div class="rh-dia">
      <button type="button" id="rh-dia-antes" class="btn-icone" data-acao="mudar-dia" title="Dia anterior" aria-label="Dia anterior">‹</button>
      <input type="date" id="rh-data-horas" class="input" max="${hojeISO()}" aria-label="Dia das horas" data-mudar="escolher-dia">
      <button type="button" id="rh-dia-depois" class="btn-icone" data-acao="mudar-dia" title="Próximo dia" aria-label="Próximo dia">›</button>
      <span id="rh-dia-texto"></span>
    </div>
    <div id="rh-dia-resto"></div>
  </form>`;

function dayHtml() {
  return `
      ${brought ? notice("info", "As horas que você digitou e ainda não guardou vieram junto para este dia.") : ""}
      <div id="rh-linhas">${lines.map(lineHtml).join("")}</div>
      <div class="linha-botoes">
        <button type="button" class="btn btn-sm" data-acao="mais-uma-linha">${icone("mais", 15)} Outra pessoa</button>
        ${day.funcionarios.length > 1 ? `<button type="button" class="btn btn-sm btn-fantasma" data-acao="todas-as-pessoas"
          title="Uma linha para cada pessoa. As que ficarem sem horas não são guardadas.">${icone("usuarios", 15)} Uma linha para cada pessoa</button>` : ""}
      </div>
      ${warnings.length ? `<div class="rh-notas">${warnings.map((text) => notice("aviso", esc(text))).join("")}</div>` : ""}
      <div class="rh-pe"><span id="rh-total-dia"></span><span class="espaco"></span>
        <button type="submit" class="btn btn-primario" id="rh-guardar-dia">${icone("check", 16)} Guardar as horas de ${dataBR(day.data)}</button></div>`;
}

function lineHtml(line, index) {
  const id = (name) => `rh-h${index}-${name}`;
  const known = day.funcionarios.some((p) => String(p.id) === line.person);
  const field = (name, extra) => `id="${id(name)}" class="input" data-digitar="linha-de-horas" data-campo="${name}" value="${esc(line[name])}" autocomplete="off" ${extra}`;
  return `<div class="rh-hora ${line.problem ? "erro" : ""}" data-linha="${index}">
    <div class="campo rh-quem"><label for="${id("person")}">Funcionário</label><select id="${id("person")}" class="input" data-mudar="linha-de-horas" data-campo="person">
      <option value="">Escolha</option>${line.person && !known ? `<option value="${esc(line.person)}" selected>${esc(day.lancamentos.find((h) => h.id === line.id)?.funcionario || "")}</option>` : ""}
      ${day.funcionarios.map((p) => `<option value="${p.id}" ${String(p.id) === line.person ? "selected" : ""}>${optionLabel(p.id, p.nome)}</option>`).join("")}</select></div>
    <div class="campo"><label for="${id("hours")}">Horas extras</label><div class="rh-tempo"><input ${field("hours", `inputmode="numeric" maxlength="2" placeholder="0"`)}><span>h</span>
      <input ${field("minutes", `inputmode="numeric" maxlength="2" placeholder="00" aria-label="Minutos"`)}><span>min</span></div></div>
    <div class="campo"><label for="${id("extra")}">Adicional</label><div class="rh-tempo"><input ${field("extra", `inputmode="decimal" maxlength="6"`)}><span>%</span></div></div>
    <div class="campo"><label for="${id("valor")}">Valor</label><output id="${id("valor")}" class="rh-valor" for="${id("hours")} ${id("minutes")} ${id("extra")}"></output></div>
    <div class="campo rh-obs"><label for="${id("note")}">Observação</label><input ${field("note", `maxlength="300" placeholder="Opcional"`)}></div>
    <button type="button" class="btn-icone perigo" data-acao="tirar-linha" title="Tirar esta linha" aria-label="Tirar esta linha">${icone("lixeira", 16)}</button>
    ${line.problem ? `<p class="rh-problema" role="alert">${esc(line.problem)}</p>` : ""}
  </div>`;
}

/** O valor de cada linha e o total do dia, recalculados a cada tecla (o servidor faz a conta final). */
function updateDay() {
  let minutes = 0;
  let value = 0;
  let missing = false;
  lines.forEach((line, index) => {
    const hour = day.funcionarios.find((p) => String(p.id) === line.person)?.valor_hora;
    const time = minutesOf(line);
    const extra = numberIn(line.extra);
    const output = view.root.querySelector(`[data-linha="${index}"] output`);
    const amount = time && hour && !Number.isNaN(extra) ? Math.round((time / 60) * hour * (1 + extra / 100) * 100) / 100 : null;
    output.textContent = line.person && !hour ? "sem o valor da hora" : amount ? brl(amount) : "—";
    output.classList.toggle("falta", Boolean(line.person && !hour));
    minutes += time || 0;
    value += amount || 0;
    missing ||= Boolean(line.person && time && !hour);
  });
  view.root.querySelector("#rh-total-dia").innerHTML = minutes
    ? `Total do dia: <strong>${duration(Math.round(minutes))}</strong> · <strong>${brl(value)}</strong>${missing ? " (falta o valor da hora de alguém no cadastro)" : ""}` : "";
  view.root.querySelector("#rh-guardar-dia").disabled = !changed();
}

const COMPARISON = {
  sem_holerite: ["apagado", "Sem holerite", "Ainda não há holerite de pagamento deste mês para comparar"],
  sem_itens: ["apagado", "Holerite sem itens", "O holerite deste mês foi guardado sem os itens: não dá para comparar"],
  nao_consta: ["erro", "Não está no holerite", "O holerite deste mês não tem horas extras"],
  confere: ["ok", "Confere", "O valor bate com o do holerite"],
};

function comparisonHtml(found) {
  const paid = `no holerite: ${brl(found.horas)}${found.descanso ? ` + ${brl(found.descanso)} de descanso` : ""}`;
  if (found.situacao === "diferente") {
    return `<span class="chip aviso" title="${esc(paid)}">${brl(Math.abs(found.diferenca))} a ${found.diferenca > 0 ? "mais" : "menos"} no holerite</span><div class="sutil">${esc(paid)}</div>`;
  }
  const [kind, label, title] = COMPARISON[found.situacao];
  return `<span class="chip ${kind}" title="${esc(title)}">${label}</span>`;
}

function paintMonth() {
  const box = view.root?.querySelector("#rh-mes-horas");
  if (!box) return;
  const t = totals.total;
  box.innerHTML = `
    <section class="card barra-filtros caixa-periodo">${monthNav(month, "mes-das-horas")}<span class="espaco"></span>
      ${t.pessoas ? `<a class="btn btn-sm btn-fantasma" href="${API}/horas/exportar?mes=${month}">${icone("planilha", 15)} Excel</a>` : ""}</section>
    ${t.pessoas ? `<section class="resumo-lista rh-quatro">
      ${summaryItem("Horas no mês", t.horas, count(t.pessoas, "pessoa", "pessoas"))}
      ${summaryItem("Valor das horas", brl(t.valor), t.sem_valor ? `${count(t.sem_valor, "lançamento", "lançamentos")} sem valor` : "já com o adicional")}
      ${summaryItem("Descanso (DSR)", brl(t.descanso), "estimativa")}
      ${summaryItem("Total a conferir", brl(t.total), "horas + descanso")}</section>
    <section class="card tabela-card">
      <div class="acoes-lote" ${selected.size ? "" : "hidden"}><span>${count(selected.size, "pessoa marcada", "pessoas marcadas")}</span><span class="espaco"></span>
        <button class="btn btn-sm btn-primario" data-acao="horas-em-holerite">${icone("arquivo", 15)} Guardar como holerite de horas extras</button></div>
      <div class="tabela-wrap">${peopleTable()}</div>
      <div class="rh-rodape-tabela"><span class="sutil">A lei manda pagar também o reflexo das horas extras no descanso semanal (DSR). O valor aqui é uma estimativa:
        o certo é o do holerite da contabilidade. Estas horas só entram em Gastos quando houver um holerite com elas.</span></div>
    </section>
    <section class="card tabela-card"><div class="card-cabecalho rh-cabecalho"><h3>${icone("lista", 17)} Lançamentos de ${esc(monthName(month))}</h3></div>
      <div class="tabela-wrap">${entriesTable()}</div></section>`
    : `<section class="card">${empty("relogio", `Nenhuma hora extra em ${monthName(month)}`, "Lance acima, no dia em que alguém fizer hora a mais. O total de cada pessoa aparece aqui.")}</section>`}`;
}

function peopleTable() {
  const everyone = totals.pessoas;
  return `<table class="tabela"><thead><tr><th class="col-check"><input type="checkbox" value="todos" data-mudar="marcar-pessoa-horas" aria-label="Marcar todos"
    ${everyone.every((p) => selected.has(p.funcionario_id)) ? "checked" : ""}></th><th>Funcionário</th><th>Horas</th><th class="num">Valor das horas</th>
    <th class="num">Descanso (DSR)</th><th class="num">Total</th><th>Holerite do mês</th><th class="col-acoes">Ações</th></tr></thead><tbody>${everyone.map((p) => `<tr class="${selected.has(p.funcionario_id) ? "selecionado" : ""}">
    <td class="col-check"><input type="checkbox" value="${p.funcionario_id}" data-mudar="marcar-pessoa-horas" ${selected.has(p.funcionario_id) ? "checked" : ""} aria-label="Marcar ${esc(p.funcionario)}"></td>
    <td data-rotulo="Funcionário">${personCell(p.funcionario_id, p.funcionario)}</td>
    <td data-rotulo="Horas"><strong>${p.horas}</strong> <span class="rh-junto">em ${count(p.dias, "dia", "dias")}</span><div class="sutil">${p.adicionais.map((a) => `${a.horas} a ${percent(a.adicional)}%`).join(" · ")}</div></td>
    <td class="num" data-rotulo="Valor das horas">${brl(p.valor)}${p.sem_valor ? `<div class="sutil rh-falta">falta o valor da hora</div>` : ""}</td>
    <td class="num" data-rotulo="Descanso (DSR)">${brl(p.descanso)}</td><td class="num" data-rotulo="Total">${brl(p.total)}</td>
    <td data-rotulo="Holerite do mês">${comparisonHtml(p.holerite)}</td>
    <td class="col-acoes"><a class="btn btn-sm btn-fantasma" target="_blank" rel="noopener" href="${API}/horas/demonstrativo?mes=${month}&funcionario_id=${p.funcionario_id}"
      title="Demonstrativo das horas, para imprimir e assinar">${icone("arquivo", 14)} Demonstrativo</a></td></tr>`).join("")}</tbody></table>`;
}

const entriesTable = () => `<table class="tabela rh-sem-marcar"><thead><tr><th>Dia</th><th>Funcionário</th><th>Horas</th><th>Adicional</th><th class="num">Valor</th><th>Observação</th>
  <th class="col-acoes">Ações</th></tr></thead><tbody>${totals.lancamentos.map((h) => `<tr>
    <td data-rotulo="Dia"><strong>${dataBR(h.data)}</strong><div class="sutil">${weekday(h.data)}${h.dia.startsWith("Feriado") ? ` · ${esc(h.dia)}` : ""}</div></td>
    <td data-rotulo="Funcionário">${personCell(h.funcionario_id, h.funcionario)}</td><td data-rotulo="Horas">${h.horas}</td><td data-rotulo="Adicional">${percent(h.adicional)}%</td>
    <td class="num" data-rotulo="Valor">${h.valor === null ? `<span class="rh-falta">falta a hora</span>` : brl(h.valor)}</td><td data-rotulo="Observação">${esc(h.observacoes) || "—"}</td>
    <td class="col-acoes"><button class="btn-icone" data-acao="editar-hora" data-id="${h.id}" title="Corrigir" aria-label="Corrigir">${icone("editar", 16)}</button>
      <button class="btn-icone perigo" data-acao="excluir-hora" data-id="${h.id}" title="Excluir" aria-label="Excluir">${icone("lixeira", 16)}</button></td></tr>`).join("")}</tbody></table>`;

// ------------------------------------------------------------------ ações

const canOpen = (date) => date >= "2000" && date <= hojeISO(); // vazia ou com o ano pela metade: a data ainda está sendo digitada
let askedDay = 0;

/** Abre outro dia. O que foi digitado e ainda não foi guardado vai junto; só a mudança no que já estava guardado é que se perde. */
async function goToDay(date) {
  if (date === day.data) return;
  if (differs(lines.filter((l) => l.id)) && !await confirmar({
    titulo: "Mudanças não guardadas", mensagem: `Você mudou horas que já estavam guardadas em ${dataBR(day.data)} e ainda não guardou. Trocar de dia e perder essas mudanças?`,
    textoConfirmar: "Trocar de dia", perigo: true,
  })) {
    view.root.querySelector("#rh-data-horas").value = day.data;
    return;
  }
  const mine = ++askedDay;
  await busy(null, async () => {
    const fresh = await api.get(`${API}/horas/dia`, { data: date });
    if (mine !== askedDay) return; // a data mudou de novo enquanto esta vinha
    const loose = lines.filter((l) => !l.id && filled(l));
    const usual = percent(day.sugestao);
    openDay(fresh);
    if (loose.length) {
      lines = [...lines.filter(filled), ...loose.map((l) => ({ ...l, problem: "", extra: l.extra === usual ? percent(day.sugestao) : l.extra }))];
      brought = true;
    }
    paintDay();
  });
}
const goSoon = debounce((input) => { if (canOpen(input.value)) goToDay(input.value); }, 400); // espera a pessoa acabar de digitar

/** Saiu do campo da data: se ela vale, abre o dia; se ficou pela metade ou no futuro, volta a do dia que está aberto. */
function settleDate(input) {
  if (canOpen(input.value)) {
    goToDay(input.value);
    return;
  }
  if (input.value > hojeISO()) toast("Este dia ainda não chegou. Lance as horas depois de feitas.", "aviso");
  input.value = day.data;
}

/** Junta as linhas preenchidas. As que tiverem problema ficam marcadas, e nada é enviado. */
function collect() {
  const ready = [];
  lines.forEach((line) => {
    line.problem = "";
    if (!filled(line)) return;
    const minutes = minutesOf(line);
    const extra = numberIn(line.extra);
    if (!line.person) line.problem = "Escolha o funcionário.";
    else if (Number.isNaN(minutes) || Number(line.minutes || 0) > 59) line.problem = "Confira as horas e os minutos (até 59).";
    else if (!minutes) line.problem = "Informe quantas horas foram feitas.";
    else if (minutes > DAY_MINUTES) line.problem = "Um dia tem no máximo 24 horas.";
    else if (Number.isNaN(extra)) line.problem = "Informe o adicional, em %.";
    ready.push({ line, body: { id: line.id, funcionario_id: Number(line.person), minutos: Math.round(minutes), adicional: extra, observacoes: line.note.trim() } });
  });
  return ready;
}

async function saveDay(button, confirmed = false) {
  const ready = collect();
  if (ready.some(({ line }) => line.problem)) {
    paintDay();
    return;
  }
  let result = null;
  let twins = null;
  await busy(button, async () => {
    try {
      result = await api.post(`${API}/horas`, { data: day.data, linhas: ready.map(({ body }) => body), excluir: removedIds(), confirmado: confirmed });
    } catch (erro) {
      if (erro.codigo === "horas_repetidas") {
        twins = erro;
        return;
      }
      (erro.detalhe?.linhas || []).forEach(({ indice, mensagem }) => { ready[indice].line.problem = mensagem; });
      if (!erro.detalhe?.linhas) throw erro;
      paintDay();
    }
  });
  if (twins) {
    const ok = await confirmar({ titulo: "Horas repetidas?", mensagem: `${mensagemErro(twins)} Guardar mesmo assim?`, textoConfirmar: "Guardar mesmo assim" });
    if (ok) await saveDay(button, true);
    return;
  }
  if (!result) return;
  openDay(result);
  warnings = result.avisos;
  const parts = [result.gravados && count(result.gravados, "lançamento guardado", "lançamentos guardados"),
    result.excluidos && count(result.excluidos, "excluído", "excluídos")].filter(Boolean);
  toast(`${dataBR(result.data)}: ${parts.join(", ") || "nada mudou"}.`, "ok");
  month = result.data.slice(0, 7);
  await view.redraw();
}

function editEntry(entry) {
  formModal({
    titulo: `Corrigir horas de ${entry.funcionario}`,
    corpo: `<div class="grade-campos">
      <div class="campo"><label for="rh-e-dia">Dia</label><input id="rh-e-dia" name="data" type="date" class="input" max="${hojeISO()}" value="${entry.data}"></div>
      <div class="campo"><label for="rh-e-h">Horas extras</label><div class="rh-tempo"><input id="rh-e-h" name="hours" class="input" inputmode="numeric" maxlength="2" value="${Math.floor(entry.minutos / 60)}"><span>h</span>
        <input name="minutes" class="input" inputmode="numeric" maxlength="2" aria-label="Minutos" value="${entry.minutos % 60 || ""}" placeholder="00"><span>min</span></div></div>
      <div class="campo"><label for="rh-e-a">Adicional</label><div class="rh-tempo"><input id="rh-e-a" name="extra" class="input" inputmode="decimal" maxlength="6" value="${percent(entry.adicional)}"><span>%</span></div></div>
      <div class="campo col-2"><label for="rh-e-o">Observação</label><input id="rh-e-o" name="note" class="input" maxlength="300" autocomplete="off" value="${esc(entry.observacoes || "")}"></div></div>`,
    onSave: async (form) => {
      const line = Object.fromEntries(["hours", "minutes", "extra", "note"].map((name) => [name, form.elements[name].value]));
      const minutes = minutesOf(line);
      const extra = numberIn(line.extra);
      if (!form.elements.data.value) throw new Error("Informe o dia.");
      if (!minutes || Number.isNaN(minutes) || Number(line.minutes || 0) > 59) throw new Error("Confira as horas e os minutos (até 59).");
      if (Number.isNaN(extra)) throw new Error("Informe o adicional, em %.");
      const body = { data: form.elements.data.value, minutos: Math.round(minutes), adicional: extra, observacoes: line.note.trim() };
      let saved;
      try {
        saved = await api.patch(`${API}/horas/${entry.id}`, body);
      } catch (erro) {
        if (erro.codigo !== "horas_repetidas") throw erro;
        if (!await confirmar({ titulo: "Horas repetidas?", mensagem: `${erro.message} Guardar mesmo assim?`, textoConfirmar: "Guardar mesmo assim" })) return false;
        saved = await api.patch(`${API}/horas/${entry.id}`, { ...body, confirmado: true });
      }
      toast(saved.avisos[0] || "Horas corrigidas.", saved.avisos.length ? "aviso" : "ok", { duracao: saved.avisos.length ? 7000 : 3000 });
      await reloadDay();
      return true;
    },
  });
}

/** Depois de mudar um lançamento pela lista: o dia aberto acima também precisa mostrar o que vale agora. */
async function reloadDay() {
  if (!changed()) openDay(await api.get(`${API}/horas/dia`, { data: day.data }));
  await view.redraw();
}

function keepAsPayslips() {
  const chosen = totals.pessoas.filter((p) => selected.has(p.funcionario_id));
  const valueOf = (p, rest) => (rest ? p.total : p.valor);
  const listHtml = (rest) => `${chosen.map((p) => `<li>${esc(p.funcionario)} · ${p.horas} · <strong>${brl(valueOf(p, rest))}</strong></li>`).join("")}
    ${chosen.length > 1 ? `<li>Total: <strong>${brl(chosen.reduce((sum, p) => sum + valueOf(p, rest), 0))}</strong></li>` : ""}`;
  formModal({
    titulo: "Guardar como holerite de horas extras",
    corpo: `<p>Use quando as horas são pagas <strong>à parte</strong> do salário. O Fin Pro faz o demonstrativo de cada pessoa em PDF, guarda em Holerites e o valor entra em Gastos.</p>
      <ul class="rh-lista-simples" aria-live="polite">${listHtml(true)}</ul>
      <label class="rh-marcar"><input type="checkbox" name="descanso" checked> Somar o descanso semanal (DSR)</label>${paymentFields("rh-pago-horas")}`,
    salvar: `Guardar ${count(chosen.length, "holerite", "holerites")}`,
    onReady: (form) => form.elements.descanso.addEventListener("change", (e) => { form.querySelector("ul").innerHTML = listHtml(e.target.checked); }),
    onSave: async (form) => {
      const result = await api.post(`${API}/horas/holerite`, {
        mes: month, funcionarios: chosen.map((p) => p.funcionario_id), descanso: form.elements.descanso.checked, ...readPayment(form),
      });
      selected.clear();
      toast(`${count(result.guardados.length, "holerite de horas extras guardado", "holerites de horas extras guardados")}.`, "ok");
      goTo(`aba=holerites&mes=${month}`);
    },
  });
}

export const actions = {
  "mudar-dia": (button) => goToDay(button.dataset.dia),
  "escolher-dia": goSoon,
  "linha-de-horas": (input) => {
    const box = input.closest("[data-linha]");
    const line = lines[Number(box.dataset.linha)];
    line[input.dataset.campo] = input.value;
    if (line.problem) {
      line.problem = "";
      box.classList.remove("erro");
      box.querySelector(".rh-problema")?.remove();
    }
    updateDay();
  },
  "mais-uma-linha": () => {
    lines.push({ ...blankLine(), extra: lines.at(-1)?.extra || percent(day.sugestao) });
    paintDay();
    view.root.querySelector(`#rh-h${lines.length - 1}-person`).focus();
  },
  "todas-as-pessoas": () => {
    const have = new Set(lines.map((l) => l.person));
    lines = [...lines.filter(filled), ...day.funcionarios.filter((p) => !have.has(String(p.id))).map((p) => blankLine(String(p.id), true))];
    paintDay();
    view.root.querySelector("#rh-linhas input[data-campo=hours]")?.focus();
  },
  "tirar-linha": (button) => {
    lines.splice(Number(button.closest("[data-linha]").dataset.linha), 1);
    if (!lines.length) lines.push(blankLine());
    paintDay();
  },
  "guardar-horas": (form) => {
    const date = form.querySelector("#rh-data-horas");
    if (date.value === day.data) saveDay(form.querySelector("#rh-guardar-dia"));
    else settleDate(date); // a data acabou de mudar: primeiro aparece o dia certo, depois a pessoa guarda
  },
  "mes-das-horas": (button) => {
    month = button.dataset.mes;
    selected.clear();
    view.redraw();
  },
  "marcar-pessoa-horas": (input) => {
    const ids = input.value === "todos" ? totals.pessoas.map((p) => p.funcionario_id) : [Number(input.value)];
    ids.forEach((id) => (input.checked ? selected.add(id) : selected.delete(id)));
    const { value } = input;
    paintMonth();
    view.root.querySelector(`[data-mudar=marcar-pessoa-horas][value="${value}"]`)?.focus();
  },
  "horas-em-holerite": keepAsPayslips,
  "editar-hora": (button) => editEntry(totals.lancamentos.find((h) => h.id === Number(button.dataset.id))),
  "excluir-hora": async (button) => {
    const h = totals.lancamentos.find((entry) => entry.id === Number(button.dataset.id));
    const ok = await confirmar({
      titulo: "Excluir horas", mensagem: `${h.funcionario}: ${h.horas} em ${dataBR(h.data)}, com ${percent(h.adicional)}%.`, textoConfirmar: "Excluir", perigo: true,
    });
    if (!ok) return;
    await busy(button, async () => {
      await api.del(`${API}/horas/${h.id}`);
      toast("Horas excluídas.", "ok");
      await reloadDay();
    });
  },
};
