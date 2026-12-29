// Funcionários · 13º salário: a conta de cada um como no holerite (13º inteiro, 1ª parcela, INSS, imposto de renda e o líquido da 2ª),
// os prazos e o que já foi pago. Sem o holerite, os valores são estimados e aparecem mais claros.
import { api } from "../../api.js";
import { icone } from "../../icons.js";
import { brl, dataBR, esc, hojeISO } from "../../ui.js";
import { changeKind, removePayslips } from "./payslips.js";
import { API, count, empty, loadPeople, notice, PAGE, PAID, personCell, summaryItem, THIRTEENTH, uploadButton, view } from "./state.js";

const STATUS = { "Paga": "ok", "A pagar": "aviso", "Atrasada": "erro", "Aguardando": "info", "Sem holerite": "aviso", "Na rescisão": "apagado", "Sem direito": "apagado",
  "No holerite da 2ª": "ok", "Parcela única": "apagado", "Nada a pagar": "apagado" };
/** Num ano que já passou, a falta do holerite não é pendência: pode ter sido pago antes de o Fin Pro guardar os holerites. */
const statusClass = (status) => (status === "Sem holerite" && data.ano < Number(hojeISO().slice(0, 4)) ? "apagado" : STATUS[status]);
let year = "";
let data = null;

export function open(params) {
  if (/^20\d\d$/.test(params.get("ano") || "")) year = params.get("ano");
}

export async function load() {
  year ||= hojeISO().slice(0, 4);
  [data] = await Promise.all([api.get(`${API}/decimo`, { ano: year }), loadPeople()]);
  return paint;
}

function paint(target) {
  const [first, second] = Object.entries(data.prazos);
  const nav = (by, label, sign) => `<button class="btn-icone" data-acao="ano-do-decimo" data-ano="${data.ano + by}" title="${label}" aria-label="${label}"
    ${by > 0 && data.ano > Number(hojeISO().slice(0, 4)) ? "disabled" : ""}>${sign}</button>`;
  const deadline = ([name, day]) => `${esc(name)} até <strong>${dataBR(day)}</strong>`;
  const { pessoas: people, total } = data;
  target.innerHTML = `
    <section class="card barra-filtros caixa-periodo"><div class="caixa-navegar">${nav(-1, "Ano anterior", "‹")}<strong aria-live="polite">13º de ${data.ano}</strong>${nav(1, "Próximo ano", "›")}</div>
      <span>${deadline(first)} · ${deadline(second)}</span><span class="espaco"></span>
      ${uploadButton("Enviar holerites do 13º", "btn btn-sm")}</section>
    ${data.guardados.length ? `<section class="card rh-guardados"><h3>${icone("arquivo", 17)} Holerites guardados</h3>
      <ul class="lista-entrada">${data.guardados.map(savedHtml).join("")}</ul></section>` : ""}
    ${people.length ? `<section class="resumo-lista rh-quatro">
      ${summaryItem("13º inteiro", brl(total.total), total.sem_salario ? `${total.sem_salario} sem o salário no cadastro` : count(total.pessoas, "pessoa", "pessoas"))}
      ${summaryItem("Descontos", brl(total.inss + total.irrf + total.outros),
        `INSS ${brl(total.inss)} · imposto de renda ${brl(total.irrf)}${total.outros ? ` · outros ${brl(total.outros)}` : ""}`)}
      ${summaryItem("Líquido no ano", brl(total.primeira + total.segunda), "a soma das duas parcelas")}
      ${summaryItem("Já pago", brl(total.pago), total.a_pagar ? `${brl(total.a_pagar)} a pagar` : "pelos holerites", "ok")}</section>
    <section class="card tabela-card"><div class="tabela-wrap"><table class="tabela rh-sem-marcar rh-quanto"><thead><tr><th>Funcionário</th><th>Meses no ano</th>
      <th class="num">13º inteiro</th><th class="num">${esc(first[0])}</th><th class="num">INSS</th><th class="num">Imposto de renda</th>
      ${total.outros ? `<th class="num">Outros descontos</th>` : ""}<th class="num">${esc(second[0])} (líquido)</th></tr></thead>
      <tbody>${people.map(rowHtml).join("")}</tbody>
      <tfoot><tr><td></td><td>Total${total.na_rescisao ? " sem quem saiu" : ""}</td>${[["13º inteiro", total.total], [first[0], total.primeira], ["INSS", total.inss], ["Imposto de renda", total.irrf],
        ...(total.outros ? [["Outros descontos", total.outros]] : []), [`${second[0]} (líquido)`, total.segunda]]
        .map(([label, value]) => `<td class="num" data-rotulo="${esc(label)}">${brl(value)}</td>`).join("")}</tr></tfoot></table></div>
      <div class="rh-rodape-tabela"><span class="sutil">Cada mês com 15 dias ou mais de trabalho vale 1/12 do salário. A 1ª parcela é a metade, sem descontos. Na 2ª saem a 1ª parcela, o INSS
        e o imposto de renda, calculados sobre o 13º inteiro.${total.estimados ? ` <strong>Os valores mais claros são estimados</strong> pelo salário do cadastro, com as tabelas de ${data.tabelas}
        e sem contar dependentes nem pensão. Quando você guarda o holerite, valem os números dele.` : ""}${total.na_rescisao
  ? " Quem saiu da empresa recebeu o 13º na rescisão e fica fora dos totais." : ""}</span></div></section>`
    : `<section class="card">${empty("carteira", `Ninguém no cadastro em ${data.ano}`, "Envie os holerites ou cadastre os funcionários para acompanhar o 13º.",
      `<a class="btn btn-primario" href="${PAGE}?aba=cadastro">Ir para o cadastro</a>`)}</section>`}
    ${people.some((p) => p.sem_admissao) ? `<div class="rh-espaco">${notice("info", "Sem a data de admissão no cadastro, a conta considera o ano inteiro.")}</div>` : ""}`;
}

/** Os holerites guardados de uma parcela: ver, dizer que a parcela é outra ou excluir todos. */
function savedHtml({ parcela: part, holerites: payslips }) {
  const paid = payslips.filter((p) => p.status === PAID).length;
  const state = !paid ? "a pagar" : paid === payslips.length ? "já pagos" : `${count(paid, "já pago", "já pagos")}`;
  const link = `${PAGE}?${new URLSearchParams({ aba: "holerites", ano: data.ano, tipo: THIRTEENTH, parcela: part })}`;
  return `<li data-parcela="${esc(part)}"><div class="info"><span class="titulo">${esc(part)}</span><span class="sutil">${count(payslips.length, "holerite", "holerites")} · ${
    brl(payslips.reduce((sum, p) => sum + p.valor, 0))} · ${state}</span></div>
    <div class="acoes"><a class="btn btn-sm" href="${link}" aria-label="Ver os holerites: ${esc(part)}">${icone("olho", 14)} Ver</a>
      <button class="btn btn-sm" data-acao="mudar-parcela" aria-label="Mudar a parcela dos holerites: ${esc(part)}">${icone("editar", 14)} Mudar a parcela</button>
      <button class="btn btn-sm rh-excluir" data-acao="excluir-parcela" aria-label="Excluir os holerites: ${esc(part)}">${icone("lixeira", 14)} Excluir</button></div></li>`;
}

const savedOf = (button) => data.guardados.find((group) => group.parcela === button.closest("[data-parcela]").dataset.parcela).holerites;

function rowHtml(p) {
  const money = (value, label, estimated, extra = "") => `<td class="num" data-rotulo="${esc(label)}"><span class="${estimated ? "rh-estimado" : ""}">${
    value || (!estimated && extra) ? brl(value || 0) : "—"}</span>${extra}</td>`;
  const part = ({ parcela, situacao, valor, estimativa }, label) => money(valor ?? estimativa, label, valor === null,
    `<div><span class="chip ${statusClass(situacao)}">${esc(situacao)}</span></div>`);
  const [first, second] = p.parcelas;
  return `<tr><td data-rotulo="Funcionário">${personCell(p.funcionario_id, p.funcionario)}${p.saiu ? `<div class="sutil">saiu em ${dataBR(p.saiu)}</div>` : ""}</td>
    <td data-rotulo="Meses no ano">${p.avos} de 12${p.sem_admissao ? `<div class="sutil rh-falta">falta a admissão</div>` : ""}</td>
    ${p.total === null ? `<td class="num" data-rotulo="13º inteiro"><a href="${PAGE}?aba=ficha&id=${p.funcionario_id}" class="rh-falta">falta o salário</a></td>`
      : money(p.total, "13º inteiro", p.estimado, p.estimado ? "" : `<div class="sutil">${p.na_rescisao ? "na rescisão" : "no holerite"}</div>`)}
    ${part(first, first.parcela)}${money(p.inss, "INSS", p.estimado)}${money(p.irrf, "Imposto de renda", p.estimado)}
    ${data.total.outros ? money(p.outros, "Outros descontos", p.estimado) : ""}${part(second, `${second.parcela} (líquido)`)}</tr>`;
}

export const actions = {
  "mudar-parcela": (button) => changeKind(savedOf(button)),
  "excluir-parcela": (button) => removePayslips(savedOf(button), button),
  "ano-do-decimo": (button) => {
    year = button.dataset.ano;
    view.redraw();
  },
};
