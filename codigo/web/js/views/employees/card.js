// Funcionários · Ficha: tudo de uma pessoa numa tela só — dados, holerites, férias, vales e a Prestação de Serviço de cada período.
import { api } from "../../api.js";
import { icone } from "../../icons.js";
import { brl, dataBR, esc } from "../../ui.js";
import { formatarChave } from "../pix/chaves.js";
import { remember, rowHtml } from "./payslips.js";
import { missingHtml } from "./registry.js";
import * as advances from "./advances.js";
import { API, count, hoursText, loadPeople, PAGE, serviceDays, servicePayment, summaryItem } from "./state.js";
import * as vacations from "./vacations.js";

let id = 0;
let data = null;

export function open(params) {
  id = Number(params.get("id")) || id;
}

export async function load() {
  [data] = await Promise.all([api.get(`${API}/${id}`), loadPeople(), vacations.load(), advances.load()]); // as férias e os vales são usados pelos botões deles
  remember(data.holerites);
  return paint;
}

function paint(target) {
  const p = data.funcionario;
  const left = p.situacao !== "Ativo";
  const facts = [["Vínculo", esc(p.vinculo)], ["CPF", esc(p.cpf) || "—"], ["Admissão", dataBR(p.admissao)], ...(p.desligamento ? [["Saída", dataBR(p.desligamento)]] : []),
    ...(p.afastado_desde ? [["Afastamento", `${dataBR(p.afastado_desde)} até ${p.afastado_ate ? dataBR(p.afastado_ate) : "voltar"}`]] : []),
    ["Código na folha", esc(p.codigo) || "—"], ["Departamento", esc(p.departamento) || "—"], ["Empresa que registra", esc(p.empregador) || "—"],
    ["Chave Pix", esc(formatarChave(p.pix_tipo, p.pix_chave)) || "—"], ["Centro de custo", esc(p.centro_custo) || "—"], ...(p.observacoes ? [["Observações", esc(p.observacoes)]] : [])];
  target.innerHTML = `
    <section class="card rh-ficha"><div class="rh-ficha-topo"><a class="btn-icone" href="${PAGE}?aba=cadastro" title="Voltar ao cadastro" aria-label="Voltar ao cadastro">${icone("chevron-esq", 18)}</a>
      <div><h2>${esc(p.nome)}</h2><p class="sutil">${esc(p.cargo) || "Função não informada"} <span class="chip ${left ? "apagado" : "ok"}">${esc(p.situacao)}</span>${p.afastado ? ` <span class="chip aviso">Afastado</span>` : ""}</p></div><span class="espaco"></span>
      <button class="btn btn-sm" data-acao="editar-funcionario" data-id="${p.id}">${icone("editar", 15)} Editar</button>
      ${data.holerites.length ? `<a class="btn btn-sm btn-fantasma" href="${API}/holerites/exportar?funcionario_id=${p.id}">${icone("planilha", 15)} Excel dos holerites</a>` : ""}</div>
      <dl class="rh-dados">${facts.map(([label, value]) => `<div><dt>${label}</dt><dd>${value}</dd></div>`).join("")}</dl>${missingHtml(p)}</section>
    <section class="resumo-lista rh-quatro">
      ${summaryItem("Salário", brl(p.salario))}
      ${summaryItem("Diária", brl(p.diaria), p.diaria_fixa ? "valor digitado" : "salário ÷ 26 + 50%")}
      ${summaryItem("Holerites", String(data.registros.holerites), pendingText())}
      ${left ? summaryItem("Dias de férias a tirar", "—", "acertados na rescisão") : summaryItem("Dias de férias a tirar", vacationBalance())}</section>
    <section class="card tabela-card"><div class="card-cabecalho rh-cabecalho"><h3>${icone("arquivo", 17)} Holerites</h3></div>
      ${data.holerites.length ? `<div class="tabela-wrap"><table class="tabela rh-sem-marcar"><thead><tr><th>Tipo</th><th>Mês</th><th class="num">Líquido</th><th>Situação</th><th>Arquivos</th><th class="col-acoes">Ações</th></tr></thead>
        <tbody>${data.holerites.map((h) => rowHtml(h, { card: true })).join("")}</tbody></table></div>` : `<div class="card-corpo sutil">Nenhum holerite guardado desta pessoa.</div>`}</section>
    <section class="card tabela-card"><div class="card-cabecalho rh-cabecalho"><h3>${icone("sol", 17)} Férias</h3></div>
      <div class="tabela-wrap">${vacations.periodsHtml([{ funcionario_id: p.id, funcionario: p.nome, periodos: data.ferias }], { card: true, locked: left })}</div></section>
    ${advances.sectionHtml(p.id)}
    <section class="card tabela-card"><div class="card-cabecalho rh-cabecalho"><h3>${icone("relogio", 17)} Prestação de Serviço</h3></div>
      ${data.servicos.length ? `<div class="tabela-wrap"><table class="tabela rh-sem-marcar"><thead><tr><th>Período</th><th>Horas</th><th class="num">Dias trabalhados</th><th class="num">Total</th><th>Pagamento</th><th class="col-acoes">Ações</th></tr></thead>
        <tbody>${data.servicos.map((s) => serviceHtml(p, s)).join("")}</tbody></table></div>` : `<div class="card-corpo sutil">Nenhuma hora lançada.</div>`}</section>`;
}

const serviceHtml = (p, s) => `<tr><td data-rotulo="Período"><a class="rh-nome" href="${PAGE}?aba=horas&mes=${s.mes}&pessoa=${p.id}" title="Abrir a planilha deste período">${esc(s.nome)}</a></td>
  <td data-rotulo="Horas">${hoursText(s.minutos)}<div class="sutil rh-junto">em ${count(s.datas, "dia", "dias")}</div></td><td class="num" data-rotulo="Dias trabalhados">${serviceDays(s.diarias)}</td>
  <td class="num" data-rotulo="Total">${s.total ? brl(s.total) : "—"}${s.sem_valor ? `<div class="sutil rh-falta">falta o valor da diária</div>` : ""}</td><td data-rotulo="Pagamento">${servicePayment({ ...s.pagamento, competencia: s.mes })}</td>
  <td class="col-acoes"><a class="btn btn-sm btn-fantasma" target="_blank" rel="noopener" href="${API}/horas/recibo?mes=${s.mes}&funcionario_id=${p.id}">${icone("arquivo", 14)} Recibo</a></td></tr>`;

function vacationBalance() {
  if (data.ferias.some((x) => x.situacao === "A informar")) return "A informar";
  return String(data.ferias.filter((x) => x.situacao !== "Em formação").reduce((sum, x) => sum + x.saldo, 0));
}

function pendingText() {
  const pending = data.holerites.filter((h) => h.status !== "Pago").length;
  return pending ? `${pending} a pagar` : "";
}

export const actions = {};
