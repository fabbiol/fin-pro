// Funcionários · Holerites: a lista por mês, o pagamento, o comprovante e a correção. O envio e a conferência ficam em reading.js.
import { api } from "../../api.js";
import { carregarCentros, opcoesCentro, tratarNovoCentro } from "../../centros.js";
import { icone } from "../../icons.js";
import { brl, confirmar, dataBR, debounce, esc, hojeISO, numeroBR, parseValor, toast } from "../../ui.js";
import * as reading from "./reading.js";
import {
  API, busy, cardLink, count, currentMonth, empty, formModal, INSTALLMENTS, isMonth, loadPeople, moneyField, monthName, notice, options, PAID,
  paymentFields, paymentStatus, PAYSLIP_TYPES, PENDING, peopleOptions, personCell, readPayment, shortMonth, summaryItem, THIRTEENTH, typeTag,
  uploadButton, view,
} from "./state.js";

const filters = { period: null, kind: "", status: "", q: "" }; // period: "2026-11", "2026", "" (todos) ou null (ainda não escolhido)
const selected = new Set(); // holerites marcados para pagar juntos
const shown = new Map(); // os holerites que estão na tela (nesta lista ou na ficha de uma pessoa), pelo número
let data = null;

const query = () => ({
  mes: filters.period?.length === 7 ? filters.period : "", ano: filters.period?.length === 4 ? filters.period : "",
  tipo: filters.kind, status: filters.status, q: filters.q.trim(),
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
    period: isMonth(params.get("mes")) ? params.get("mes") : params.get("ano") || "", kind: params.get("tipo") || "", status: params.get("status") || "", q: "",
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

function paint(target) {
  if (!data.meses.length) {
    target.innerHTML = `<section class="card">${empty("arquivo", "Envie os holerites",
      `Pode ser o PDF da contabilidade com todo mundo junto, um arquivo de cada pessoa ou uma foto. O Fin Pro separa por pessoa, lê o nome,
      o mês e os valores, e você confere antes de guardar. Quem ainda não está no cadastro entra sozinho.`,
      `<div class="linha-botoes">${uploadButton()}</div><p class="sutil">Também dá para arrastar os arquivos para esta tela.</p>`)}</section>`;
    return;
  }
  const years = [...new Set(data.meses.map((m) => m.slice(0, 4)))];
  const months = [...new Set([...data.meses, ...(filters.period?.length === 7 ? [filters.period] : [])])].sort().reverse();
  target.innerHTML = `
    <section class="card barra-filtros">
      <div class="filtros-linha">
        <label class="busca">${icone("busca", 16)}<input id="rh-busca" class="input" type="search" value="${esc(filters.q)}" autocomplete="off"
          placeholder="Buscar nome ou função" aria-label="Buscar pelo nome ou pela função" data-digitar="buscar-holerite"></label>
        <select id="rh-periodo" class="input input-sm rh-curto" aria-label="Mês ou ano" data-mudar="periodo-holerites">
          <option value="">Todos os meses</option>
          <optgroup label="Mês">${options(months.map((m) => [m, monthName(m)]), filters.period)}</optgroup>
          <optgroup label="Ano inteiro">${options(years.map((y) => [y, `Ano de ${y}`]), filters.period)}</optgroup></select>
        <select id="rh-situacao" class="input input-sm rh-curto" aria-label="Situação" data-mudar="situacao-holerites">
          ${options([["", "Todas as situações"], [PENDING, "A pagar"], [PAID, "Pagos"]], filters.status)}</select>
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
  const all = data.por_tipo.reduce((sum, t) => sum + t.quantidade, 0);
  const chip = (kind, label, total) => `<button class="chip-filtro ${filters.kind === kind ? "ativo" : ""}" data-acao="tipo-holerites" data-tipo="${esc(kind)}"
    aria-pressed="${filters.kind === kind}">${label} (${total})</button>`;
  const late = data.atrasados;
  return `
    <div class="chips-situacao rh-tipos">${chip("", "Todos", all)}${data.por_tipo.map((t) => chip(t.tipo, esc(t.tipo), t.quantidade)).join("")}</div>
    <section class="resumo-lista rh-quatro">
      ${summaryItem("Total líquido", brl(data.total.valor), count(data.total.quantidade, "holerite", "holerites"))}
      ${summaryItem("Pago", brl(data.pagos.valor), count(data.pagos.quantidade, "holerite", "holerites"), "ok")}
      ${summaryItem("A pagar", brl(data.a_pagar.valor), count(data.a_pagar.quantidade, "holerite", "holerites"))}
      ${summaryItem("Atrasado", brl(late.valor), count(late.quantidade, "holerite", "holerites"), late.quantidade ? "erro" : "")}
    </section>
    ${data.sem_holerite.length ? `<div class="rh-espaco">${notice("aviso", `<strong>Ainda sem holerite de pagamento em ${esc(periodName())}:</strong>
      ${data.sem_holerite.map((p) => cardLink(p.id, p.nome)).join(", ")}`)}</div>` : ""}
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

function batchHtml() {
  const chosen = data.holerites.filter((p) => selected.has(p.id));
  return `<span>${count(chosen.length, "marcado", "marcados")} · ${brl(chosen.reduce((sum, p) => sum + p.valor, 0))}</span><span class="espaco"></span>
    <button class="btn btn-sm" data-acao="desmarcar-holerites">Desmarcar</button>
    <button class="btn btn-sm btn-primario" data-acao="pagar-holerites">${icone("check", 15)} Marcar como pagos</button>`;
}

function tableHtml() {
  const pending = data.holerites.filter((p) => p.status === PENDING);
  return `<table class="tabela"><thead><tr>
    <th class="col-check"><input type="checkbox" data-mudar="marcar-holerites" value="todos" aria-label="Marcar todos os que falta pagar"
      ${pending.length ? "" : "disabled"} ${pending.length && pending.every((p) => selected.has(p.id)) ? "checked" : ""}></th>
    <th>Funcionário</th><th>Tipo</th><th>Mês</th><th class="num">Líquido</th><th>Situação</th><th>Arquivos</th><th class="col-acoes">Ações</th></tr></thead>
    <tbody>${data.holerites.map((p) => rowHtml(p)).join("")}</tbody></table>`;
}

/** Uma linha da lista. Na ficha da pessoa (`card`) saem o nome e a caixa de marcar. */
export function rowHtml(p, { card = false } = {}) {
  const file = `${API}/holerites/${p.id}`;
  return `<tr class="${selected.has(p.id) && !card ? "selecionado" : ""}">
    ${card ? "" : `<td class="col-check">${p.status === PENDING ? `<input type="checkbox" data-mudar="marcar-holerites" value="${p.id}" ${selected.has(p.id) ? "checked" : ""}
      aria-label="Marcar o holerite de ${esc(p.funcionario)}">` : ""}</td>
    <td data-rotulo="Funcionário">${personCell(p.funcionario_id, p.funcionario)}${p.observacoes ? `<div class="sutil">${esc(p.observacoes)}</div>` : ""}</td>`}
    <td data-rotulo="Tipo">${typeTag(p.tipo, p.parcela)}</td>
    <td data-rotulo="Mês">${shortMonth(p.competencia)}</td>
    <td class="num" data-rotulo="Líquido">${brl(p.valor)}${p.proventos ? `<div class="sutil">bruto ${numeroBR(p.proventos)}</div>` : ""}</td>
    <td data-rotulo="Situação">${paymentStatus(p)}</td>
    <td data-rotulo="Arquivos"><div class="rh-arquivos">
      ${p.tem_arquivo ? `<a class="btn btn-sm btn-fantasma" href="${file}/arquivo" target="_blank" rel="noopener">${icone("arquivo", 14)} Holerite</a>` : ""}
      ${p.tem_comprovante
    ? `<a class="btn btn-sm btn-fantasma" href="${file}/comprovante" target="_blank" rel="noopener">${icone("clipe", 14)} Comprovante</a>
        <button class="btn-icone perigo rh-mini" data-acao="tirar-comprovante" data-id="${p.id}" title="Tirar o comprovante" aria-label="Tirar o comprovante">${icone("x", 13)}</button>`
    : `<label class="btn btn-sm btn-fantasma" tabindex="0" role="button" data-teclar="abrir-arquivos"
        title="Comprovante do Pix ou do depósito, ou o holerite assinado">${icone("mais", 14)} Comprovante
        <input type="file" accept="application/pdf,image/*,.heic,.heif" data-mudar="anexar-comprovante" data-id="${p.id}" hidden></label>`}</div></td>
    <td class="col-acoes">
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
  const value = payslips.reduce((sum, p) => sum + p.valor, 0);
  const one = payslips.length === 1 ? payslips[0] : null;
  formModal({
    titulo: one ? "Marcar como pago" : `Marcar ${payslips.length} holerites como pagos`,
    corpo: `<p>${one ? `${esc(one.funcionario)} · ${esc(describe(one))}` : count(payslips.length, "holerite", "holerites")} · <strong>${brl(value)}</strong></p>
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

async function edit(payslip) {
  const centers = await carregarCentros().catch(() => []);
  formModal({
    titulo: "Corrigir holerite",
    tamanho: "lg",
    extra: payslip.tem_arquivo ? `<a class="btn btn-fantasma" href="${API}/holerites/${payslip.id}/arquivo" target="_blank" rel="noopener">${icone("arquivo", 15)} Ver o arquivo</a>
      <span class="espaco"></span>` : "",
    corpo: `<div class="grade-campos">
      <div class="campo col-2"><label for="rh-pessoa">Funcionário</label><select id="rh-pessoa" name="funcionario_id" class="input">${peopleOptions(payslip.funcionario_id)}</select></div>
      <div class="campo"><label for="rh-tipo">Tipo</label><select id="rh-tipo" name="tipo" class="input">${options(PAYSLIP_TYPES, payslip.tipo)}</select></div>
      <div class="campo"><label for="rh-mes">Mês</label><input id="rh-mes" name="competencia" type="month" class="input" value="${esc(payslip.competencia)}"></div>
      <div class="campo" data-so-decimo><label for="rh-parcela">Parcela do 13º</label><select id="rh-parcela" name="parcela" class="input">
        ${options([["", "Não informada"], ...INSTALLMENTS], payslip.parcela)}</select></div>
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
      const kind = form.elements.tipo;
      const installment = form.querySelector("[data-so-decimo]");
      const showInstallment = () => { installment.hidden = kind.value !== THIRTEENTH; };
      kind.addEventListener("change", showInstallment);
      showInstallment();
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
        funcionario_id: Number(field.funcionario_id.value), tipo: field.tipo.value, competencia: field.competencia.value,
        parcela: field.tipo.value === THIRTEENTH ? field.parcela.value || null : null, ...amounts, centro_custo: field.centro_custo.value,
        observacoes: field.observacoes.value, ...readPayment(form),
      };
      try {
        await api.patch(`${API}/holerites/${payslip.id}`, body);
      } catch (erro) {
        if (erro.codigo !== "repetido") throw erro;
        const ok = await confirmar({
          titulo: "Holerite repetido", mensagem: `${erro.message} O outro é de ${brl(erro.detalhe.repetido.valor)}. Ficar com os dois?`, textoConfirmar: "Ficar com os dois",
        });
        if (!ok) return false;
        await api.patch(`${API}/holerites/${payslip.id}`, { ...body, confirmado: true });
      }
      toast("Holerite corrigido.", "ok");
      await view.redraw();
      return true;
    },
  });
}

export const actions = {
  "buscar-holerite": (input) => {
    filters.q = input.value;
    selected.clear();
    searchSoon();
  },
  "periodo-holerites": (select) => {
    filters.period = select.value;
    filters.kind = "";
    selected.clear();
    refresh();
  },
  "situacao-holerites": (select) => {
    filters.status = select.value;
    selected.clear();
    refresh();
  },
  "tipo-holerites": (button) => {
    filters.kind = button.dataset.tipo;
    selected.clear();
    refresh();
  },
  "limpar-filtros-holerites": () => {
    Object.assign(filters, { period: "", kind: "", status: "", q: "" });
    view.redraw();
  },
  "marcar-holerites": (input) => {
    const chosen = input.value === "todos" ? data.holerites.filter((p) => p.status === PENDING).map((p) => p.id) : [Number(input.value)];
    chosen.forEach((id) => (input.checked ? selected.add(id) : selected.delete(id)));
    const { value } = input;
    paintResult();
    view.root.querySelector(`#rh-lista input[data-mudar=marcar-holerites][value="${value}"]`)?.focus();
  },
  "desmarcar-holerites": () => {
    selected.clear();
    paintResult();
  },
  "pagar-holerites": () => pay(data.holerites.filter((p) => selected.has(p.id))),
  "pagar-holerite": (button) => pay([payslipOf(button.dataset.id)]),
  "editar-holerite": (button) => busy(button, () => edit(payslipOf(button.dataset.id))),
  "excluir-holerite": async (button) => {
    const p = payslipOf(button.dataset.id);
    const ok = await confirmar({
      titulo: "Excluir holerite", perigo: true, textoConfirmar: "Excluir",
      mensagem: `${p.funcionario} · ${describe(p)} · ${brl(p.valor)}${p.status === PAID ? `, pago em ${dataBR(p.data_pagamento)}` : ""}. Ele sai da lista, dos Gastos e do Fechamento do mês.`,
    });
    if (!ok) return;
    await busy(button, async () => {
      await api.del(`${API}/holerites/${p.id}`);
      selected.delete(p.id);
      toast("Holerite excluído.", "ok");
      await view.redraw();
    });
  },
  "anexar-comprovante": async (input) => {
    const file = input.files[0];
    input.value = "";
    if (!file) return;
    const label = input.closest("label");
    label.classList.add("rh-ocupado");
    await busy(null, async () => {
      await api.enviarPara(`${API}/holerites/${input.dataset.id}/comprovante`, file);
      toast("Comprovante anexado.", "ok");
      await view.redraw();
    });
    label.classList.remove("rh-ocupado");
  },
  "tirar-comprovante": async (button) => {
    const p = payslipOf(button.dataset.id);
    const ok = await confirmar({
      titulo: "Tirar o comprovante", mensagem: `O holerite de ${p.funcionario} fica sem comprovante. Você pode anexar outro depois.`, textoConfirmar: "Tirar", perigo: true,
    });
    if (!ok) return;
    await busy(button, async () => {
      await api.del(`${API}/holerites/${p.id}/comprovante`);
      await view.redraw();
    });
  },
};
