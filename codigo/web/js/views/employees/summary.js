// Funcionários · Resumo: a folha do mês, o que falta pagar, a Prestação de Serviço, o que precisa de atenção e os últimos 12 meses.
import { api } from "../../api.js";
import { montarGraficoSeries } from "../../grafico.js";
import { icone } from "../../icons.js";
import { brl, dataBR, esc } from "../../ui.js";
import { API, colorOf, count, hoursText, monthName, PAGE, SERIES, shortMonth, uploadButton } from "./state.js";

const LEVEL = { erro: "erro", aviso: "alerta", info: "info" };
let data = null;

export async function load() {
  data = await api.get(`${API}/resumo`);
  return paint;
}

const kpi = (href, kind, icon, label, value, detail) => `<a class="card kpi ${kind}" href="${PAGE}?aba=${href}"><div class="kpi-topo"><span>${esc(label)}</span><span class="kpi-icone">${icone(icon, 18)}</span></div>
  <div class="kpi-valor">${esc(value)}</div><div class="kpi-detalhe">${esc(detail)}</div></a>`;

function paint(target) {
  const started = data.folha || data.funcionarios.ativos || data.funcionarios.sairam;
  if (!started) {
    target.innerHTML = `<section class="card rh-comeco"><h2>Comece enviando os holerites</h2>
      <p>Mande o arquivo que a contabilidade envia. O Fin Pro lê o nome, o mês e os valores, cadastra cada pessoa e guarda o holerite de cada uma separado.</p>
      <ol class="passos"><li><strong>Envie</strong><p>PDF com todo mundo junto, um arquivo por pessoa ou foto.</p></li><li><strong>Confira</strong><p>Nada é guardado sem você ver.</p></li>
        <li><strong>Pague e marque</strong><p>O valor entra em Gastos, no centro de custo Pessoal, sem o nome de ninguém.</p></li>
        <li><strong>Lance as horas</strong><p>Como na planilha: as horas de cada dia são somadas e viram dias trabalhados. O total sai sozinho.</p></li>
        <li><strong>Acompanhe</strong><p>Férias e 13º com o prazo de cada pessoa.</p></li></ol>
      <div class="linha-botoes">${uploadButton()}<a class="btn" href="${PAGE}?aba=cadastro">Cadastrar à mão</a></div></section>`;
    return;
  }
  const { folha, a_pagar: due, servico: service, funcionarios: people } = data;
  const change = folha?.anterior ? folha.total - folha.anterior : 0;
  const changeText = [!folha?.anterior ? "salários do mês" : Math.abs(change) < 0.01 ? "igual ao mês anterior" : `${brl(Math.abs(change))} a ${change > 0 ? "mais" : "menos"} que no mês anterior`,
    ...(folha?.outros || []).map((o) => `${o.tipo} à parte: ${brl(o.valor)}`)].join(" · ");
  target.innerHTML = `
    <section class="kpis">
      ${kpi(folha ? `holerites&mes=${folha.mes}` : "holerites", "marca", "carteira", folha ? `Folha de ${shortMonth(folha.mes)}` : "Folha", folha ? brl(folha.total) : "—", folha ? changeText : "nenhum holerite de pagamento")}
      ${kpi("holerites&status=Pendente", due.quantidade ? "aviso" : "ok", "relogio", "Holerites a pagar", brl(due.valor), due.quantidade ? count(due.quantidade, "holerite", "holerites") : "tudo pago")}
      ${kpi(`horas&mes=${service.mes}`, "marca", "calendario", "Prestação de Serviço", brl(service.total.total),
    `${service.total.pessoas ? `${hoursText(service.total.minutos)} h · ${count(service.total.pessoas, "pessoa", "pessoas")}` : "nenhuma hora"} até ${dataBR(service.fim)}`)}
      ${kpi("cadastro", "marca", "usuarios", "Funcionários", String(people.ativos), people.sairam ? `${count(people.sairam, "pessoa saiu", "pessoas saíram")}` : "trabalhando na empresa")}
    </section>
    <section class="card rh-atalhos">${uploadButton()}<a class="btn" href="${PAGE}?aba=horas&dia=hoje">${icone("relogio", 16)} Lançar horas de hoje</a>
      <a class="btn" href="${PAGE}?aba=ferias">${icone("sol", 16)} Marcar férias</a></section>
    <section class="card"><div class="card-cabecalho"><h3>${icone("sino", 17)} Precisa de atenção</h3></div><div class="card-corpo">
        ${data.avisos.length ? `<ul class="rh-avisos">${data.avisos.map((a) => `<li><a class="alerta ${a.nivel}" href="${esc(a.link)}">${icone(LEVEL[a.nivel], 17)}<div><strong>${esc(a.titulo)}</strong><span>${esc(a.detalhe)}</span></div>
          ${icone("chevron-dir", 16)}</a></li>`).join("")}</ul>` : `<p class="sutil">Tudo em dia.</p>`}</div></section>
    <section class="card"><div class="card-cabecalho"><h3>${icone("grafico", 17)} Custo por mês</h3></div><div class="card-corpo">
      <div id="rh-grafico"></div><div id="rh-legenda"></div></div></section>`;
  paintChart(target);
}

/** Os 12 meses empilhados por tipo, com a legenda e a mesma informação em tabela. */
function paintChart(target) {
  const valueOf = (month, key) => (key === "outros" ? (month.tipos.Adiantamento || 0) + (month.tipos["Rescisão"] || 0) : month.tipos[key] || 0);
  const lines = data.meses.map((m) => ({ mes: m.mes, rotulo: shortMonth(m.mes).replace(/\/20/, "/"), valores: Object.fromEntries(SERIES.map((s) => [s.chave, valueOf(m, s.chave)])), total: m.total }));
  const present = SERIES.filter((s) => lines.some((line) => line.valores[s.chave]));
  montarGraficoSeries(target.querySelector("#rh-grafico"), {
    linhas: lines, series: present, vazio: "Os holerites e a Prestação de Serviço dos últimos 12 meses aparecem aqui.",
    titulo: "Valor líquido dos holerites e da Prestação de Serviço por mês, separado por tipo",
  });
  if (!present.length) return;
  target.querySelector("#rh-legenda").innerHTML = `
    ${present.length > 1 ? `<div class="legenda">${present.map((s) => `<span><i style="background:${colorOf(s.chave)}"></i>${esc(s.rotulo)}</span>`).join("")}</div>` : ""}
    <details class="rh-mais"><summary>Ver os números</summary><div class="tabela-wrap"><table class="tabela rh-solta"><thead><tr><th>Mês</th>${present.map((s) => `<th class="num">${esc(s.rotulo)}</th>`).join("")}<th class="num">Total</th></tr></thead>
      <tbody>${lines.filter((line) => line.total).reverse().map((line) => `<tr><td data-rotulo="Mês"><a href="${PAGE}?aba=holerites&mes=${line.mes}">${esc(monthName(line.mes))}</a></td>
        ${present.map((s) => `<td class="num" data-rotulo="${esc(s.rotulo)}">${line.valores[s.chave] ? brl(line.valores[s.chave]) : "—"}</td>`).join("")}<td class="num" data-rotulo="Total">${brl(line.total)}</td></tr>`).join("")}</tbody></table></div></details>`;
}

export const actions = {};
