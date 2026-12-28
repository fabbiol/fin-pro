// Funcionários · 13º salário: quanto cada um tem no ano, os prazos das parcelas e o que já tem holerite. Tudo antes dos descontos.
import { api } from "../../api.js";
import { icone } from "../../icons.js";
import { brl, dataBR, esc, hojeISO } from "../../ui.js";
import { API, empty, loadPeople, notice, PAGE, personCell, summaryItem, THIRTEENTH, view } from "./state.js";

const STATUS = { "Paga": "ok", "A pagar": "aviso", "Atrasada": "erro", "Aguardando": "info", "Sem holerite": "aviso", "Na rescisão": "apagado", "Sem direito": "apagado" };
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
  const people = data.pessoas;
  target.innerHTML = `
    <section class="card barra-filtros caixa-periodo"><div class="caixa-navegar">${nav(-1, "Ano anterior", "‹")}<strong aria-live="polite">13º de ${data.ano}</strong>${nav(1, "Próximo ano", "›")}</div>
      <span>${deadline(first)} · ${deadline(second)}</span><span class="espaco"></span>
      <a class="btn btn-sm" href="${PAGE}?aba=holerites&ano=${data.ano}&tipo=${encodeURIComponent(THIRTEENTH)}">${icone("arquivo", 15)} Holerites do 13º</a></section>
    ${people.length ? `<section class="resumo-lista rh-quatro">
      ${summaryItem("Estimativa do ano", brl(data.total.estimativa), "antes dos descontos")}
      ${summaryItem("Já pago", brl(data.total.pago), "pelos holerites", "ok")}
      ${summaryItem("Holerites a pagar", brl(data.total.a_pagar))}
      ${summaryItem("Pessoas", String(people.length), data.total.sem_salario ? `${data.total.sem_salario} sem o salário no cadastro` : "")}</section>
    <section class="card tabela-card"><div class="tabela-wrap"><table class="tabela rh-sem-marcar"><thead><tr><th>Funcionário</th><th>Meses no ano</th><th class="num">13º inteiro</th>
      <th>${esc(first[0])}</th><th>${esc(second[0])}</th></tr></thead><tbody>${people.map(rowHtml).join("")}</tbody></table></div>
      <div class="rh-rodape-tabela"><span class="sutil">Cada mês com 15 dias ou mais de trabalho vale 1/12 do salário, mais a média das horas extras. A 1ª parcela sai sem descontos; o INSS e o imposto de
        renda vêm na 2ª. O valor certo é o do holerite da contabilidade.</span></div></section>`
    : `<section class="card">${empty("carteira", `Ninguém no cadastro em ${data.ano}`, "Envie os holerites ou cadastre os funcionários para acompanhar o 13º.",
      `<a class="btn btn-primario" href="${PAGE}?aba=cadastro">Ir para o cadastro</a>`)}</section>`}
    ${people.some((p) => p.sem_admissao) ? `<div class="rh-espaco">${notice("info", "Sem a data de admissão no cadastro, a conta considera o ano inteiro.")}</div>` : ""}`;
}

function rowHtml(p) {
  return `<tr><td data-rotulo="Funcionário">${personCell(p.funcionario_id, p.funcionario)}${p.saiu ? `<div class="sutil">saiu em ${dataBR(p.saiu)}</div>` : ""}</td>
    <td data-rotulo="Meses no ano">${p.avos} de 12${p.sem_admissao ? `<div class="sutil rh-falta">falta a admissão</div>` : ""}</td>
    <td class="num" data-rotulo="13º inteiro">${p.total === null ? `<a href="${PAGE}?aba=ficha&id=${p.funcionario_id}" class="rh-falta">falta o salário</a>` : brl(p.total)}
      ${p.media_horas ? `<div class="sutil">com ${brl(p.media_horas)} de média de horas</div>` : ""}</td>
    ${p.parcelas.map((part) => `<td data-rotulo="${esc(part.parcela)}"><span class="chip ${statusClass(part.situacao)}">${esc(part.situacao)}</span>
      <div class="sutil">${part.valor ? `${brl(part.valor)} no holerite` : part.estimativa ? `cerca de ${brl(part.estimativa)}` : ""}</div></td>`).join("")}</tr>`;
}

export const actions = {
  "ano-do-decimo": (button) => {
    year = button.dataset.ano;
    view.redraw();
  },
};
