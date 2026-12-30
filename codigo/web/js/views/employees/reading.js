// Funcionários · Holerites: o envio do arquivo, a leitura (com progresso) e a conferência antes de guardar.
// Nada entra na lista sem a pessoa conferir. O que foi lido continua aqui se ela trocar de tela e voltar.
import { api } from "../../api.js";
import { icone } from "../../icons.js";
import { brl, confirmar, dataBR, esc, hojeISO, mensagemErro, numeroBR, parseValor, toast, uid } from "../../ui.js";
import { changesHtml } from "./changes.js";
import {
  API, busy, checkPayment, count, goTo, INSTALLMENTS, kindOf, kindOptions, kindValue, notice, options, PAID, paymentFields, peopleOptions,
  personOf, THIRTEENTH, uploadButton, VACATION, view,
} from "./state.js";

const NEW = "novo"; // no campo Funcionário: cadastrar a pessoa que veio no holerite
const AMOUNTS = [["proventos", "Total de vencimentos"], ["descontos", "Total de descontos"], ["salario_base", "Salário base"],
  ["inss", "INSS"], ["irrf", "Imposto de renda"], ["fgts", "FGTS do mês"]];
const NEW_PERSON = [["nome", "Nome completo", "text", "col-2"], ["cpf", "CPF", "text"], ["admissao", "Admissão", "date"], ["cargo", "Função", "text", "col-2"]];
const PERSON_FIELDS = ["nome", "cpf", "codigo", "cargo", "departamento", "empregador", "empregador_cnpj", "admissao"];
const PATIENCE = 8; // falhas seguidas de conexão antes de desistir de acompanhar uma leitura
const LOOSE = { key: "avulsos", name: "Arquivos de uma pessoa só" }; // na conferência, eles ficam juntos num grupo

const queue = []; // arquivos sendo enviados e lidos, e os que deram erro
const drafts = []; // holerites lidos, à espera da conferência
const payment = { pago: false, data: "" }; // vale para todos, menos os que tiverem o próprio pagamento
let onlyDoubts = false;
let receipts = 0; // comprovantes achados nos arquivos desta fila
let chain = Promise.resolve(); // um arquivo de cada vez, na ordem em que chegaram

export const pending = () => queue.length > 0 || drafts.length > 0;

// ------------------------------------------------------------------ enviar e acompanhar a leitura

/** `signed`: os arquivos são os holerites já assinados. */
export const receive = (files, signed = false) => enqueue([...files].map((file) => ({
  name: file.name || "foto.png", signed,
  start: (entry) => api.enviarPara(`${API}/holerites/ler`, file, (sent, done) => {
    entry.progress = sent * 20;
    entry.text = done ? "Lendo…" : "Enviando…";
    paintQueue();
  }),
})));

/** O que chegou por e-mail ou Telegram já está no servidor: é só ler. */
export const receiveStored = (items) => enqueue(items.map((item) => ({
  name: item.nome_arquivo, received: item.id, start: () => api.post(`${API}/holerites/recebidos/${item.id}/ler`),
})));

function enqueue(files) {
  const before = queue.length + drafts.length;
  files.forEach((file) => {
    const entry = { key: uid(), progress: 0, text: "Na fila…", error: "", ...file };
    queue.push(entry);
    chain = chain.then(() => read(entry));
  });
  if (!queue.length) return;
  if (view.tab !== "holerites") goTo("aba=holerites");
  else if (before) paintQueue();
  else view.redraw();
}

const wait = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });

async function follow(task, entry) {
  let failures = 0;
  while (["na_fila", "processando"].includes(task.status)) {
    entry.progress = 20 + task.percentual * 0.8;
    entry.text = task.status === "na_fila" ? "Na fila…" : task.paginas > 1 ? `Lendo a página ${Math.max(task.pagina, 1)} de ${task.paginas}` : "Lendo…";
    paintQueue();
    await wait(600);
    try {
      task = await api.get(`${API}/holerites/ler/${task.id}`);
      failures = 0;
    } catch (erro) { // a internet pode oscilar no meio de uma leitura comprida
      failures += 1;
      if (erro.status === 404 || erro.status === 401 || failures > PATIENCE) throw erro;
    }
  }
  if (task.status === "erro") throw new Error(task.erro.mensagem);
  return task.resultado;
}

async function read(entry) {
  try {
    const { holerites: payslips, comprovantes } = await follow(await entry.start(entry), entry);
    const found = payslips.map((payslip) => draftOf(payslip, payslips.length > 1 ? entry : LOOSE, entry));
    drafts.push(...found);
    if (drafts.length === 1) drafts[0].open = true;
    queue.splice(queue.indexOf(entry), 1);
    const here = view.root && view.tab === "holerites";
    if (here) await view.redraw();
    receipts += comprovantes;
    if (queue.some((other) => !other.error)) return; // avisa uma vez só, no fim da fila
    if (!here) toast("Os arquivos foram lidos. Falta conferir.", "ok", { duracao: 9000, acao: { rotulo: "Conferir", executar: () => goTo("aba=holerites") } });
    else if (receipts) toast(`${count(receipts, "comprovante lido", "comprovantes lidos")}. ${drafts.length ? "Depois de guardar os holerites, dê" : "Dê"} baixa em Para conferir.`, "ok", { duracao: 9000 });
    receipts = 0;
  } catch (erro) {
    entry.error = mensagemErro(erro);
    if (view.root && view.tab === "holerites") paintQueue();
    else toast(`${entry.name}: ${entry.error}`, "erro", { duracao: 9000 });
  }
}

/** O holerite lido, do jeito que a tela precisa: valores em texto e as escolhas da pessoa. `group`: o arquivo de onde ele veio.
 * `received`: o número dele entre os que chegaram por e-mail e Telegram. `signed`: a pessoa disse que o arquivo já está assinado. */
function draftOf(found, group, { received, signed = false }) {
  const person = Object.fromEntries(PERSON_FIELDS.map((name) => [name, found[name] || ""]));
  const same = found.repetido;
  const signs = signed && same && !same.tem_assinado;
  return {
    ...found,
    ...Object.fromEntries(["valor", ...AMOUNTS.map(([name]) => name)].map((name) => [name, numeroBR(found[name])])),
    key: uid(), group, received, signed, read: person, newPerson: { ...person }, salary: found.salario_base,
    person: found.funcionario_id ? String(found.funcionario_id) : found.nome ? NEW : "",
    keep: Boolean(!same || signs), repeat: signs ? "signed" : same ? "skip" : "", twin: false, open: false, problem: "", observacoes: "",
    updateSalary: false, markVacation: found.tipo === VACATION && hasVacationDates(found), pay: "", payDate: found.data_pagamento || "",
  };
}

const hasVacationDates = (d) => Boolean(d.periodo_inicio && d.data_inicio && d.data_fim);
const vacationDays = (d) => Math.round((new Date(`${d.data_fim}T12:00`) - new Date(`${d.data_inicio}T12:00`)) / 86400000) + 1;
const kept = () => drafts.filter((d) => d.keep);
const nameOf = (d) => (d.person === NEW ? d.newPerson.nome : personOf(d.person)?.nome) || d.nome || "Sem nome";
const noInstallment = (d) => d.tipo === THIRTEENTH && !d.parcela;
const watch = (d) => d.mudancas.some((c) => c.atencao); // um desconto maior, uma falta ou um salário menor
/** É só o assinado de um holerite que já está guardado: o valor, o pagamento e o cadastro não mudam. */
const attaches = (d) => d.repeat === "signed";
const otherValue = (d) => Math.abs((parseValor(d.valor) || 0) - d.repetido.valor) >= 0.01;
const doubt = (d) => Boolean(d.problem || (attaches(d) ? d.avisos_pessoa.length || otherValue(d)
  : d.avisos.length || watch(d) || d.repetido || d.twin || d.signed || !d.person || !d.competencia || !d.valor || noInstallment(d)));
/** Os holerites repetidos que podem ser o assinado do que está guardado. Os enviados como assinados já vêm escolhidos. */
const signable = () => drafts.filter((d) => d.repetido && !d.repetido.tem_assinado && !d.signed);
/** O salário base do holerite é outro: houve reajuste, ou o cadastro está errado. */
const salaryChanged = (d) => Boolean(!attaches(d) && d.salary && personOf(d.person)?.salario && Math.abs(personOf(d.person).salario - d.salary) >= 0.01);
const draftOfElement = (el) => drafts.find((d) => d.key === el.closest("[data-rascunho]")?.dataset.rascunho);
const groupOfElement = (el) => drafts.filter((d) => d.group.key === el.closest("[data-grupo]").dataset.grupo);

// ------------------------------------------------------------------ desenho

export function paint(target) {
  target.innerHTML = `
    <section class="card rh-fila" id="rh-fila" aria-live="polite" ${queue.length ? "" : "hidden"}>${queueHtml()}</section>
    ${drafts.length ? reviewHtml() : ""}`;
  updateTotals();
}

function queueHtml() {
  return `<ul class="lista-entrada">${queue.map((entry) => `<li>
    <div class="info"><span class="titulo">${icone("arquivo", 16)} ${esc(entry.name)}</span>${entry.error
      ? `<span class="erro">${esc(entry.error)}</span>` : `<span class="sutil">${esc(entry.text)}</span>`}</div>
    <div class="acoes">${entry.error
      ? `<button class="btn btn-sm btn-fantasma" data-acao="esquecer-arquivo" data-chave="${entry.key}">${icone("x", 14)} Tirar da lista</button>`
      : `<div class="progresso" role="progressbar" aria-label="Leitura de ${esc(entry.name)}" aria-valuemin="0" aria-valuemax="100"
          aria-valuenow="${Math.round(entry.progress)}"><div class="progresso-barra" style="width:${entry.progress}%"></div></div>`}</div></li>`).join("")}</ul>
    ${!drafts.length && queue.every((entry) => entry.error) ? `<div class="rh-outro">${uploadButton("Enviar outro arquivo", "btn btn-sm")}</div>` : ""}`;
}

function paintQueue() {
  const box = view.root?.querySelector("#rh-fila");
  if (!box) return;
  box.hidden = !queue.length;
  box.innerHTML = queueHtml();
  updateTotals(); // enquanto lê, ainda não dá para guardar
}

function reviewHtml() {
  const doubts = drafts.filter(doubt).length;
  const dates = [...new Set(drafts.map((d) => d.data_pagamento).filter(Boolean))];
  const suggested = dates.length === 1 && payment.data !== dates[0] && dates[0] <= hojeISO() ? dates[0] : "";
  const shown = onlyDoubts && doubts ? drafts.filter(doubt) : drafts;
  const raised = kept().filter(salaryChanged);
  return `
    <section class="card rh-conferir">
      <div class="card-cabecalho"><h3>${icone("scan", 17)} Confira ${count(drafts.length, "holerite", "holerites")} antes de guardar</h3>
        ${uploadButton("Enviar mais", "btn btn-sm btn-fantasma")}</div>
      <div class="card-corpo">
        <p class="sutil" id="rh-so-assinados">Veja se cada folha é da pessoa e do mês certos. Só o arquivo assinado é guardado: o valor e o pagamento dos holerites não mudam.</p>
        <div id="rh-novos"><p class="sutil">Compare o nome, o mês, o tipo (no 13º, também a parcela) e o valor com o arquivo e corrija o que estiver diferente. O pagamento abaixo vale para todos.</p>
          <div data-mudar="pagamento-de-todos">${paymentFields("rh-pago", payment)}</div>
          ${suggested ? `<div class="sugestoes">No holerite está a data ${dataBR(suggested)}.
            <button class="sugestao" data-acao="usar-data-do-holerite" data-dia="${suggested}">Já paguei nesse dia</button></div>` : ""}</div>
        ${signable().length > 1 ? `<label class="rh-marcar"><input type="checkbox" data-mudar="repetidos-assinados">
          <span>Os <strong>${signable().length} repetidos</strong> são os mesmos holerites, já assinados: guardar só o assinado de cada um</span></label>` : ""}
        ${raised.length > 1 ? `<label class="rh-marcar"><input type="checkbox" data-mudar="salario-de-todos" ${raised.every((d) => d.updateSalary) ? "checked" : ""}>
          <span>O salário de <strong>${raised.length} pessoas</strong> mudou neste holerite: atualizar todos no cadastro</span></label>` : ""}
        ${drafts.length > 5 && doubts ? `<div class="chips-situacao">
          <button class="chip-filtro ${onlyDoubts ? "" : "ativo"}" data-acao="ver-todos-rascunhos">Todos (${drafts.length})</button>
          <button class="chip-filtro ${onlyDoubts ? "ativo" : ""}" data-acao="ver-duvidas">Precisam de atenção (${doubts})</button></div>` : ""}
      </div>
    </section>
    <div id="rh-rascunhos">${[...new Set(shown.map((d) => d.group))].map((group) => `${drafts.length > 1 ? groupHtml(group) : ""}${
      shown.filter((d) => d.group === group).map(draftHtml).join("")}`).join("")}</div>
    <section class="card rh-barra">
      <div><strong id="rh-total-rascunhos"></strong><span class="sutil" id="rh-fora"></span></div>
      <span class="espaco"></span>
      <button class="btn btn-fantasma" data-acao="descartar-rascunhos">Não guardar nenhum</button>
      <button class="btn btn-primario" data-acao="guardar-rascunhos" id="rh-guardar"></button>
    </section>`;
}

/** O cabeçalho de um arquivo com várias pessoas: o que for escolhido aqui vale para todos os holerites dele. */
function groupHtml(group) {
  const all = drafts.filter((d) => d.group === group);
  const shared = (read) => (all.every((d) => read(d) === read(all[0])) ? read(all[0]) : null);
  const field = (name, label, control) => `<div class="campo"><label for="rh-${group.key}-${name}">${label}</label>${control(
    `id="rh-${group.key}-${name}" class="input" data-mudar="mudar-grupo" data-campo="${name}"`)}</div>`;
  const pay = shared((d) => d.pay);
  const manyFiles = drafts.some((d) => d.group !== group);
  return `<section class="rh-grupo" data-grupo="${group.key}">
    <div class="rh-grupo-topo"><h4>${icone("arquivo", 16)} ${esc(group === LOOSE && all.length === 1 ? all[0].arquivo_nome : group.name)}</h4>
      <span class="sutil">${count(all.length, "holerite", "holerites")}</span><span class="espaco"></span>
      ${all.length > 1 ? `<button class="btn btn-sm rh-excluir" data-acao="tirar-grupo">${icone("lixeira", 14)} Tirar os ${all.length}</button>` : ""}</div>
    ${all.length > 1 ? `<div class="rh-grupo-campos">
      ${field("tipo", "Tipo de todos", (attributes) => `<select ${attributes}>${kindOptions(shared(kindValue), "Vários tipos")}</select>`)}
      ${field("competencia", "Mês de todos", (attributes) => `<input type="month" ${attributes} value="${esc(shared((d) => d.competencia) || "")}">`)}
      ${manyFiles && !all.every(attaches) ? field("pay", "Pagamento de todos", (attributes) => `<select ${attributes}>${pay === null ? `<option value="" selected disabled>Cada um de um jeito</option>` : ""}${
        payOptions(pay ?? "varios", "Igual aos outros arquivos")}</select>`) : ""}
      ${manyFiles && pay ? field("payDate", "Dia do pagamento", (attributes) => `<input type="date" ${attributes} value="${esc(shared((d) => d.payDate) || "")}">`) : ""}
    </div>` : ""}</section>`;
}

const payOptions = (chosen, same) => options([["", same], ["yes", "Já paguei em"], ["no", "Vou pagar em"]], chosen);

function draftHtml(d) {
  const id = (name) => `rh-${d.key}-${name}`;
  const field = (name, label, control, wide = "") => `<div class="campo ${wide}"><label for="${id(name)}">${label}</label>${control}</div>`;
  const moneyInput = (name) => `<div class="input-prefixo"><span>R$</span><input id="${id(name)}" class="input" inputmode="decimal" autocomplete="off"
    data-digitar="campo-rascunho" data-campo="${name}" value="${esc(d[name])}" ${attaches(d) ? "disabled" : ""}></div>`;
  const newLabel = d.read.nome ? `+ Cadastrar ${d.read.nome}` : "+ Cadastrar uma pessoa nova";
  return `<article class="card rh-rascunho ${d.keep ? "" : "fora"} ${d.keep && doubt(d) ? "duvida" : ""}" data-rascunho="${d.key}">
    <div class="rh-linha">
      <label class="rh-guardar" title="Guardar este holerite"><input type="checkbox" data-mudar="guardar-ou-nao" ${d.keep ? "checked" : ""}
        aria-label="Guardar o holerite de ${esc(nameOf(d))}"></label>
      ${field("person", "Funcionário", `<select id="${id("person")}" class="input" data-mudar="campo-rascunho" data-campo="person">
        ${peopleOptions(d.person)}<option value="${NEW}" ${d.person === NEW ? "selected" : ""}>${esc(newLabel)}</option></select>`)}
      ${field("competencia", "Mês", `<input id="${id("competencia")}" type="month" class="input" data-mudar="campo-rascunho" data-campo="competencia"
        value="${esc(d.competencia)}">`)}
      ${field("tipo", "Tipo", `<select id="${id("tipo")}" class="input" data-mudar="campo-rascunho" data-campo="tipo">${kindOptions(kindValue(d))}</select>`)}
      ${field("valor", "Valor líquido", moneyInput("valor"))}
      <div class="rh-botoes"><button class="btn btn-sm" data-acao="abrir-rascunho" aria-expanded="${d.open}" aria-label="${d.open ? "Fechar" : "Ver"} o holerite de ${esc(nameOf(d))}">${icone(d.open ? "seta-cima" : "olho", 15)} ${d.open ? "Fechar" : "Ver"}</button>
        <button class="btn-icone perigo" data-acao="tirar-rascunho" title="Tirar da lista" aria-label="Tirar da lista o holerite de ${esc(nameOf(d))}">${icone("lixeira", 16)}</button></div>
    </div>
    ${notesHtml(d)}
    ${d.open ? detailHtml(d, field, moneyInput, id) : ""}
  </article>`;
}

/** O holerite que já está guardado (ou outro igual na lista) e o que fazer com este. */
function repeatHtml(d) {
  const old = d.repetido;
  const choices = [["skip", "Não guardar este"]];
  if (old) choices.push(["signed", old.tem_assinado ? "Trocar o assinado por este" : "É ele mesmo, assinado"]);
  if (old && !d.signed) choices.push(["replace", old.status === PAID ? "Trocar o antigo por este (o pagamento continua)" : "Trocar o antigo por este"]);
  if (!d.signed) choices.push(["both", "Guardar os dois"]);
  const text = [];
  if (attaches(d)) {
    text.push(`É o assinado do holerite de <strong>${brl(old.valor)}</strong> guardado em ${dataBR(old.data_lancamento)}. O valor e o pagamento dele não mudam.`);
    if (otherValue(d)) text.push(`Neste arquivo ${d.valor ? `o valor lido é outro (${esc(d.valor)})` : "o valor não foi lido"}: confira se é o mesmo holerite.`);
  } else if (old) {
    text.push(`Já há um holerite guardado desta pessoa, com o mesmo tipo e mês: <strong>${brl(old.valor)}</strong>,
      ${old.status === PAID ? "já pago" : "ainda não pago"}, guardado em ${dataBR(old.data_lancamento)}${old.tem_assinado ? ", com o assinado" : ""}.`);
    if (old.tem_assinado && !d.signed && otherValue(d)) text.push("O assinado é do valor antigo: se trocar, peça para assinar este também.");
  }
  if (d.twin) {
    text.push(`Há outro igual a este na lista (mesma pessoa, tipo e mês).${d.signed ? " Guarde um de cada vez: se o outro é o holerite sem assinatura, ele vai primeiro." : ""}`);
  }
  return notice(attaches(d) && !otherValue(d) ? "ok" : "aviso", `<p>${text.join(" ")}</p>
    <div class="chips-situacao">${choices.map(([value, label]) => `<button class="chip-filtro ${d.repeat === value ? "ativo" : ""}" data-acao="escolher-repetido"
      data-valor="${value}">${label}</button>`).join("")}</div>`);
}

function notesHtml(d) {
  const notes = [];
  if (d.problem) notes.push(notice("erro", esc(d.problem)));
  if (d.repetido || d.twin) notes.push(repeatHtml(d));
  else if (d.signed) {
    notes.push(notice("aviso", `Não achei este holerite entre os guardados. Confira a pessoa, o mês e o tipo: se ele já estiver lá, entra só o assinado;
      se não, ele é guardado como um holerite novo, já assinado.`));
  }
  if (attaches(d)) return `<div class="rh-notas">${[...notes, ...d.avisos_pessoa.map((text) => notice("aviso", esc(text)))].join("")}</div>`;
  if (noInstallment(d)) notes.push(notice("aviso", "Não achei a parcela neste holerite. Escolha em Tipo se é a 1ª, a 2ª ou a parcela única."));
  d.avisos.forEach((text) => notes.push(notice("aviso", esc(text))));
  if (d.mudancas.length) notes.push(notice(watch(d) ? "aviso" : "info", `<strong>Mudou desde ${esc(d.comparado_com)}:</strong>${changesHtml(d.mudancas)}`));
  if (d.person === NEW) {
    notes.push(notice("info", `<strong>Pessoa nova.</strong> ${esc([d.newPerson.nome || "Ela", d.newPerson.cargo].filter(Boolean).join(", "))}${d.newPerson.cargo ? "," : ""} entra no cadastro ao guardar${d.open ? "" : " (abra para ver os dados)"}.`));
  }
  if (salaryChanged(d)) {
    notes.push(`<label class="rh-marcar"><input type="checkbox" data-mudar="marca-rascunho" data-campo="updateSalary" ${d.updateSalary ? "checked" : ""}>
      <span>Mudar o salário do cadastro de ${brl(personOf(d.person).salario)} para <strong>${brl(d.salary)}</strong> (marque só se for o salário de hoje)</span></label>`);
  }
  if (d.tipo === VACATION) {
    notes.push(hasVacationDates(d)
      ? `<label class="rh-marcar"><input type="checkbox" data-mudar="marca-rascunho" data-campo="markVacation" ${d.markVacation ? "checked" : ""}>
          Marcar também as férias: ${dataBR(d.data_inicio)} a ${dataBR(d.data_fim)} (${count(vacationDays(d), "dia", "dias")}${d.dias_vendidos ? ` e ${d.dias_vendidos} vendidos` : ""}),
          do período que começou em ${dataBR(d.periodo_inicio)}</label>`
      : notice("info", "Não achei as datas das férias neste recibo. Depois de guardar, marque as férias na aba Férias."));
  }
  return `<div class="rh-notas">${notes.join("")}</div>`;
}

function detailHtml(d, field, moneyInput, id) {
  const file = `${API}/holerites/rascunhos/${d.rascunho}`;
  const personInput = ([name, label, type, wide]) => field(`novo-${name}`, label, `<input id="${id(`novo-${name}`)}" class="input" type="${type}" autocomplete="off"
    data-digitar="pessoa-nova" data-campo="${name}" value="${esc(d.newPerson[name])}">`, wide);
  const items = d.itens || [];
  return `<div class="rh-detalhe">
    <div class="rh-previa">${d.arquivo_tipo === "pdf"
      ? `<iframe src="${file}#toolbar=0&navpanes=0&view=FitH" title="Holerite de ${esc(nameOf(d))}"></iframe>`
      : `<img src="${file}" alt="Holerite de ${esc(nameOf(d))}">`}
      <a class="btn btn-sm btn-fantasma" href="${file}" target="_blank" rel="noopener">${icone("externo", 14)} Abrir o arquivo em outra aba</a></div>
    ${attaches(d) ? "" : `<div class="rh-campos">
      ${d.person === NEW ? `<h4>Dados para o cadastro</h4><div class="grade-campos">${NEW_PERSON.map(personInput).join("")}</div>` : ""}
      <h4>Valores do holerite</h4>
      <div class="grade-campos">
        ${AMOUNTS.map(([name, label]) => field(name, label, moneyInput(name))).join("")}
        ${field("pay", "Pagamento deste holerite", `<select id="${id("pay")}" class="input" data-mudar="campo-rascunho" data-campo="pay">
          ${payOptions(d.pay, "Igual aos outros")}</select>`)}
        ${d.pay ? field("payDate", "Dia do pagamento", `<input id="${id("payDate")}" type="date" class="input" data-mudar="campo-rascunho" data-campo="payDate" value="${esc(d.payDate)}">`) : ""}
        <div class="campo col-2"><label for="${id("observacoes")}">Observações</label><input id="${id("observacoes")}" class="input" maxlength="500"
          data-digitar="campo-rascunho" data-campo="observacoes" value="${esc(d.observacoes)}" autocomplete="off"></div>
      </div>
      ${items.length ? `<details><summary>Itens lidos (${items.length})</summary>${itemsTable(items)}</details>` : ""}
    </div>`}
  </div>`;
}

export const itemsTable = (items) => `<div class="tabela-wrap"><table class="tabela rh-solta"><thead><tr><th>Descrição</th><th>Referência</th>
  <th class="num">Vencimento</th><th class="num">Desconto</th></tr></thead><tbody>${items.map((i) => `<tr><td data-rotulo="Descrição">${esc(i.descricao)}</td>
  <td data-rotulo="Referência">${esc(i.referencia) || "—"}</td><td class="num" data-rotulo="Vencimento">${i.vencimento ? brl(i.vencimento) : "—"}</td>
  <td class="num" data-rotulo="Desconto">${i.desconto ? brl(i.desconto) : "—"}</td></tr>`).join("")}</tbody></table></div>`;

/** Redesenha um holerite só (e o cabeçalho do arquivo dele), sem tirar a pessoa do campo em que ela está. */
function repaint(d, focus = "") {
  const old = view.root?.querySelector(`[data-rascunho="${d.key}"]`);
  if (!old) return;
  old.outerHTML = draftHtml(d);
  repaintGroup(d.group);
  updateTotals();
  if (focus) view.root.querySelector(`[data-rascunho="${d.key}"] ${focus}`)?.focus();
}

function repaintGroup(group) {
  const old = view.root?.querySelector(`[data-grupo="${group.key}"]`);
  if (old) old.outerHTML = groupHtml(group);
}

/** O que a pessoa mudou num holerite. Mudou de quem, o quê ou de quando: a repetição é conferida de novo ao guardar. */
function change(d, name, value) {
  Object.assign(d, name === "tipo" ? kindOf(value) : { [name]: value });
  if (!["person", "competencia", "tipo"].includes(name)) return;
  if (d.repetido || d.twin) Object.assign(d, { repetido: null, twin: false, repeat: "", keep: true });
  Object.assign(d, { problem: "", mudancas: [] }); // a comparação era com outra pessoa ou outro mês
  if (name === "person" && value === NEW) d.open = true;
  if (name === "competencia") d.mes_suposto = false;
  else if (d.mes_suposto && d.tipo === THIRTEENTH) d.competencia = `${d.competencia.slice(0, 4)}-${d.parcela === INSTALLMENTS[0] ? 11 : 12}`; // o arquivo só traz o ano
}

/** Tira holerites da conferência e apaga os arquivos deles, que ainda não foram guardados. */
const drop = (list, button) => busy(button, async () => {
  await api.post(`${API}/holerites/descartar`, { rascunhos: list.map((d) => d.rascunho) });
  drafts.splice(0, drafts.length, ...drafts.filter((d) => !list.includes(d)));
  const same = (a, b) => ["person", "tipo", "parcela", "competencia"].every((name) => a[name] === b[name]) && nameOf(a) === nameOf(b);
  drafts.filter((d) => d.twin && !drafts.some((other) => other !== d && same(d, other)))
    .forEach((d) => Object.assign(d, { twin: false, repeat: "", keep: true, problem: "" })); // o igual a ele saiu da lista
  await view.redraw();
});

function updateTotals() {
  const total = view.root?.querySelector("#rh-total-rascunhos");
  if (!total) return;
  const chosen = kept();
  const sum = chosen.reduce((s, d) => s + (parseValor(d.valor) || 0), 0);
  total.textContent = `${count(chosen.length, "holerite", "holerites")} · ${brl(sum)}`;
  view.root.querySelector("#rh-fora").textContent = drafts.length > chosen.length ? ` ${count(drafts.length - chosen.length, "não vai", "não vão")} ser guardado${
    drafts.length - chosen.length === 1 ? "" : "s"}` : "";
  const button = view.root.querySelector("#rh-guardar");
  button.innerHTML = `${icone("check", 16)} Guardar ${count(chosen.length, "holerite", "holerites")}`;
  button.disabled = !chosen.length || queue.some((entry) => !entry.error);
  const onlySigned = chosen.length > 0 && chosen.every(attaches);
  view.root.querySelector("#rh-so-assinados").hidden = !onlySigned;
  view.root.querySelector("#rh-novos").hidden = onlySigned;
  const all = view.root.querySelector("[data-mudar=repetidos-assinados]");
  if (all) all.checked = signable().every(attaches);
}

// ------------------------------------------------------------------ guardar

/** Confere o que dá para conferir aqui (o servidor confere tudo de novo). Lança o motivo em palavras simples. */
function payloadOf(d) {
  if ((d.repetido || d.twin) && !d.repeat) throw new Error("Escolha o que fazer com o holerite repetido.");
  if (!d.person) throw new Error("Escolha de quem é este holerite.");
  if (d.person === NEW && d.newPerson.nome.trim().length < 3) throw new Error("Informe o nome da pessoa nova.");
  if (!d.competencia) throw new Error("Informe o mês a que o holerite se refere.");
  const payslip = {
    rascunho: d.rascunho, recebido: d.received || null, competencia: d.competencia, tipo: d.tipo, parcela: d.tipo === THIRTEENTH ? d.parcela || null : null,
  };
  if (attaches(d)) return { ...payslip, funcionario_id: Number(d.person), assinado: true, substitui: d.repetido.id };
  const amounts = Object.fromEntries(["valor", ...AMOUNTS.map(([name]) => name)].map((name) => [name, parseValor(d[name])]));
  if (amounts.valor === null) throw new Error("Informe o valor líquido.");
  if (Object.values(amounts).some(Number.isNaN)) throw new Error("Confira os valores. Use só números, como 1.234,56.");
  const orNull = (values) => Object.fromEntries(Object.entries(values).map(([name, value]) => [name, value || null]));
  return {
    ...payslip, ...amounts, assinado: d.signed, itens: d.itens || [], observacoes: d.observacoes || null, atualizar_salario: d.updateSalary,
    ...(d.person === NEW ? { novo: orNull(d.newPerson) } : { funcionario_id: Number(d.person), lido: orNull(d.read) }),
    ...checkPayment(d.pay ? { pago: d.pay === "yes", data: d.payDate } : payment),
    ferias: d.tipo === VACATION && d.markVacation ? {
      periodo_inicio: d.periodo_inicio, data_inicio: d.data_inicio, dias: vacationDays(d), dias_vendidos: d.dias_vendidos,
    } : null,
    substitui: d.repeat === "replace" ? d.repetido.id : null, confirmado: d.repeat === "both",
  };
}

async function save(button) {
  const chosen = kept();
  const sent = [...drafts];
  drafts.forEach((d) => { d.problem = ""; });
  const lines = chosen.map((d) => {
    try {
      return payloadOf(d);
    } catch (erro) {
      d.problem = erro.message;
      return null;
    }
  });
  if (lines.includes(null)) return showProblems();
  return busy(button, async () => {
    let result;
    try {
      result = await api.post(`${API}/holerites`, { holerites: lines, descartados: drafts.filter((d) => !d.keep).map((d) => d.rascunho) });
    } catch (erro) {
      if (erro.codigo !== "conferir_linhas") throw erro;
      erro.detalhe.linhas.forEach((line) => markProblem(chosen[line.indice], line));
      return showProblems();
    }
    drafts.splice(0, drafts.length, ...drafts.filter((d) => !sent.includes(d))); // o que chegou enquanto guardava continua na conferência
    onlyDoubts = false;
    Object.assign(payment, { pago: false, data: "" });
    const stored = result.guardados.length - result.assinados;
    const parts = stored ? [count(stored, "holerite guardado", "holerites guardados")] : [];
    if (result.assinados) parts.push(count(result.assinados, "holerite assinado guardado", "holerites assinados guardados"));
    if (result.substituidos) parts.push(count(result.substituidos, "trocado", "trocados"));
    if (result.novos_funcionarios) parts.push(count(result.novos_funcionarios, "pessoa nova no cadastro", "pessoas novas no cadastro"));
    toast(`${parts.join(", ")}.`, "ok", { duracao: 6000 });
    const months = [...new Set(result.guardados.map((p) => p.competencia))];
    return goTo(`aba=holerites&mes=${months.length === 1 ? months[0] : ""}`);
  });
}

function markProblem(d, line) {
  if (line.codigo === "repetido") Object.assign(d, { repetido: line.repetido, repeat: "" });
  else if (line.codigo === "repetido_na_lista") Object.assign(d, { twin: true, repeat: "" });
  d.problem = ["repetido", "repetido_na_lista"].includes(line.codigo) ? "Escolha o que fazer com o holerite repetido." : line.mensagem;
}

async function showProblems() {
  const wrong = drafts.filter((d) => d.problem);
  onlyDoubts = false;
  await view.redraw();
  toast(`Confira ${count(wrong.length, "holerite", "holerites")} em vermelho. Nada foi guardado ainda.`, "aviso", { duracao: 6000 });
  view.root?.querySelector(`[data-rascunho="${wrong[0]?.key}"]`)?.scrollIntoView({ block: "center" });
}

export const actions = {
  "abrir-arquivos": (label, e) => {
    e.preventDefault();
    label.querySelector("input").click();
  },
  "enviar-holerites": (input) => {
    const files = [...input.files];
    input.value = "";
    receive(files);
  },
  "enviar-assinados": (input) => {
    const files = [...input.files];
    input.value = "";
    receive(files, true);
  },
  "esquecer-arquivo": (button) => {
    queue.splice(queue.findIndex((entry) => entry.key === button.dataset.chave), 1);
    if (pending()) paintQueue();
    else view.redraw();
  },
  "pagamento-de-todos": (box) => {
    payment.pago = box.querySelector("input[type=radio]:checked").value === "1";
    payment.data = box.querySelector("[data-dia]").value;
  },
  "usar-data-do-holerite": (button) => {
    Object.assign(payment, { pago: true, data: button.dataset.dia });
    view.redraw();
  },
  "ver-todos-rascunhos": () => {
    onlyDoubts = false;
    view.redraw();
  },
  "ver-duvidas": () => {
    onlyDoubts = true;
    view.redraw();
  },
  "guardar-ou-nao": (input) => {
    const d = draftOfElement(input);
    d.keep = input.checked;
    d.problem = "";
    if (d.keep && d.repeat === "skip") d.repeat = d.signed && d.repetido ? "signed" : "";
    repaint(d, "[data-mudar=guardar-ou-nao]");
  },
  "escolher-repetido": (button) => {
    const d = draftOfElement(button);
    Object.assign(d, { repeat: button.dataset.valor, keep: button.dataset.valor !== "skip", problem: "" });
    repaint(d, `[data-valor=${d.repeat}]`);
  },
  "repetidos-assinados": (input) => {
    signable().forEach((d) => Object.assign(d, { repeat: input.checked ? "signed" : "skip", keep: input.checked, problem: "" }));
    view.redraw();
  },
  "marca-rascunho": (input) => {
    draftOfElement(input)[input.dataset.campo] = input.checked;
    const all = view.root.querySelector("[data-mudar=salario-de-todos]");
    if (all) all.checked = kept().filter(salaryChanged).every((d) => d.updateSalary);
  },
  "salario-de-todos": (input) => {
    kept().filter(salaryChanged).forEach((d) => { d.updateSalary = input.checked; });
    view.redraw();
  },
  "pessoa-nova": (input) => { draftOfElement(input).newPerson[input.dataset.campo] = input.value.trim(); },
  "campo-rascunho": (input) => {
    const d = draftOfElement(input);
    const name = input.dataset.campo;
    change(d, name, input.value);
    if (input.tagName === "SELECT") return repaint(d, `[data-campo="${name}"]`);
    if (name === "competencia") {
      input.closest("[data-rascunho]").querySelector(".rh-notas").outerHTML = notesHtml(d);
      repaintGroup(d.group);
    }
    return updateTotals();
  },
  "mudar-grupo": (input) => {
    const all = groupOfElement(input);
    const { campo: name } = input.dataset;
    if (name === "tipo" && !input.value) return; // "Vários tipos" não é uma escolha
    all.forEach((d) => change(d, name, input.value));
    all.forEach((d) => {
      const card = view.root.querySelector(`[data-rascunho="${d.key}"]`);
      if (card) card.outerHTML = draftHtml(d);
    });
    if (input.tagName === "SELECT") {
      repaintGroup(all[0].group);
      document.getElementById(input.id)?.focus();
    }
    updateTotals();
  },
  "tirar-rascunho": (button) => drop([draftOfElement(button)], button),
  "tirar-grupo": async (button) => {
    const all = groupOfElement(button);
    const ok = await confirmar({
      titulo: `Tirar os ${all.length} holerites?`, textoConfirmar: `Tirar os ${all.length}`, perigo: true,
      mensagem: `${all[0].group === LOOSE ? "Os holerites" : `Os holerites de ${all[0].group.name}`} saem desta conferência e não são guardados. O arquivo original continua com você.`,
    });
    if (ok) await drop(all, button);
  },
  "abrir-rascunho": (button) => {
    const d = draftOfElement(button);
    d.open = !d.open;
    repaint(d, "[data-acao=abrir-rascunho]");
  },
  "guardar-rascunhos": save,
  "descartar-rascunhos": async (button) => {
    const ok = await confirmar({
      titulo: "Não guardar nenhum?", mensagem: `Os ${drafts.length} holerites lidos saem desta tela. O arquivo original continua com você.`,
      textoConfirmar: "Não guardar", perigo: true,
    });
    if (ok) await drop([...drafts], button);
  },
};
