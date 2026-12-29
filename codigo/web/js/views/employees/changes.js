// Funcionários · o que mudou na folha: as mudanças de um holerite desde o anterior e o quadro do mês inteiro.
import { icone } from "../../icons.js";
import { brl, dataBR, esc } from "../../ui.js";
import { cardLink, count, personCell } from "./state.js";

/** As mudanças de um holerite, uma por linha. As que pedem atenção (desconto maior, falta, salário menor) vêm destacadas. */
export const changesHtml = (changes) => `<ul class="rh-mudancas">${changes.map((c) => `<li><span class="chip ${c.atencao ? "aviso" : "apagado"}">${esc(c.tipo)}</span>
  <span>${esc([c.item, c.referencia && `(${c.referencia})`].filter(Boolean).join(" "))}
  <strong>${c.de === null ? brl(c.para) : c.para === null ? `era ${brl(c.de)}` : `de ${brl(c.de)} para ${brl(c.para)}`}</strong></span></li>`).join("")}</ul>`;

/** O quadro do mês: quem mudou, quem entrou e quem saiu desde a folha anterior. `open`: mostrar as linhas. */
export function payrollHtml(check, open) {
  const same = check.quantidade - check.mudaram.length - check.entraram.length;
  const [difference, watch] = [check.total - check.total_anterior, check.mudaram.filter((p) => p.mudancas.some((c) => c.atencao)).length];
  const people = (label, list) => (list.length ? `<li><strong>${label}:</strong> ${list.map((p) => `${cardLink(p.funcionario_id, p.funcionario)} (${esc(p.motivo)})`).join(", ")}</li>` : "");
  const total = `${count(check.quantidade, "holerite", "holerites")}, ${brl(check.total)}${Math.abs(difference) < 0.01 ? ", o mesmo total"
    : `: ${brl(Math.abs(difference))} ${difference > 0 ? "a mais" : "a menos"}`} que em ${esc(check.anterior_nome)}`;
  return `<section class="card rh-folha">
    <header class="caixa-cabecalho"><h3>${icone("olho", 18)} O que mudou na folha de ${esc(check.mes_nome)}
      ${watch ? `<span class="chip aviso">${watch} para olhar</span>` : ""}</h3><span class="sutil">${total}</span><span class="espaco"></span>
      <button class="btn btn-sm btn-fantasma" data-acao="ver-folha" aria-expanded="${open}">${icone(open ? "seta-cima" : "seta-baixo", 14)} ${open ? "Fechar" : "Ver"}</button></header>
    ${open ? `${check.mudaram.length ? `<div class="tabela-wrap"><table class="tabela"><thead><tr><th>Funcionário</th><th class="num">Líquido antes</th>
      <th class="num">Líquido agora</th><th>O que mudou</th></tr></thead><tbody>${check.mudaram.map((p) => `<tr>
        <td data-rotulo="Funcionário">${personCell(p.funcionario_id, p.funcionario)}</td><td class="num" data-rotulo="Líquido antes">${brl(p.de)}</td>
        <td class="num" data-rotulo="Líquido agora">${brl(p.para)}</td><td class="rh-mudou" data-rotulo="O que mudou">${changesHtml(p.mudancas)}${
    p.ferias ? `<div class="sutil">Férias a partir de ${dataBR(p.ferias)}: parte do mês foi paga no recibo delas.</div>` : ""}${
    p.desde ? `<div class="sutil">Comparado com ${esc(p.desde)}, o último holerite de pagamento guardado.</div>` : ""}</td></tr>`).join("")}</tbody></table></div>` : ""}
      <ul class="rh-folha-resto">${people("Entraram", check.entraram)}${people("Saíram", check.sairam)}
        ${same ? `<li class="sutil">${count(same, "holerite não mudou, ou mudou", "holerites não mudaram, ou mudaram")} só alguns reais.</li>` : ""}</ul>` : ""}</section>`;
}
