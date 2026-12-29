// Funcionários · Férias: quem precisa tirar, até quando, o que está marcado e a marcação com a conta e os avisos da lei.
import { api } from "../../api.js";
import { icone } from "../../icons.js";
import { brl, confirmar, dataBR, debounce, esc, hojeISO, mensagemErro, toast } from "../../ui.js";
import {
  API, busy, cardLink, count, empty, formModal, loadPeople, notice, optionLabel, PAGE, personCell, personOf, REGISTERED, view, weekday,
} from "./state.js";

const STATUS = { "Vencida": "erro", "Parte em dobro": "erro", "Vence logo": "aviso", "A tirar": "info", "Em formação": "apagado", "Marcada": "info", "Tirada": "ok", "A informar": "aviso" };
const FORMING = "Em formação";
const UNKNOWN = "A informar";
let data = null;

export async function load() {
  await loadPeople();
  data = await api.get(`${API}/ferias`);
  return paint;
}

const periodName = (p) => `${dataBR(p.inicio)} a ${dataBR(p.fim)}`;

// ------------------------------------------------------------------ desenho

function paint(target) {
  if (!data.pessoas.length) {
    target.innerHTML = `<section class="card">${empty("sol", "Nenhum funcionário no cadastro", "Com a data de admissão de cada pessoa, o Fin Pro mostra o prazo das férias.",
      `<a class="btn btn-primario" href="${PAGE}?aba=cadastro">Ir para o cadastro</a>`)}</section>`;
    return;
  }
  const unknown = data.pessoas.filter((p) => p.precisa_informar);
  const undated = data.pessoas.filter((p) => !p.admissao);
  target.innerHTML = `
    ${unknown.length ? unknownHtml(unknown) : ""}
    ${undated.length ? `<div class="rh-espaco">${notice("aviso", `<strong>Falta a data de admissão no cadastro:</strong> ${undated.map((p) => cardLink(p.funcionario_id, p.funcionario)).join(", ")}.
      Sem ela não dá para calcular as férias.`)}</div>` : ""}
    <section class="card tabela-card"><div class="card-cabecalho rh-cabecalho"><h3>${icone("calendario", 17)} Férias marcadas</h3>
      <div class="linha-botoes"><button class="btn btn-sm" data-acao="feriados">${icone("calendario", 15)} Feriados</button>
        <button class="btn btn-sm btn-primario" data-acao="marcar-ferias">${icone("mais", 15)} Marcar férias</button></div></div>
      ${data.agenda.length ? `<div class="tabela-wrap">${scheduleHtml()}</div>` : `<div class="card-corpo sutil">Ninguém com férias marcadas daqui para a frente.</div>`}</section>
    <section class="card tabela-card"><div class="card-cabecalho rh-cabecalho"><h3>${icone("sol", 17)} Férias de cada pessoa</h3></div>
      <div class="tabela-wrap">${periodsHtml(data.pessoas)}</div>
      <div class="rh-rodape-tabela"><span class="sutil">A cada 12 meses de trabalho a pessoa ganha 30 dias de férias, menos se tiver mais de 5 faltas. Elas precisam ser tiradas
        nos 12 meses seguintes. Depois disso, o pagamento é em dobro.</span></div></section>`;
}

/** Quem já tinha mais de um ano de casa: o sistema não sabe o que foi tirado antes dele, então pergunta (uma vez só). */
const unknownHtml = (people) => `<section class="card rh-perguntas"><div class="card-cabecalho"><h3>${icone("alerta", 17)} Desde quando as férias estão em aberto?</h3></div>
  <div class="card-corpo"><p class="sutil">Escolha, para cada pessoa, o período mais antigo que ela <strong>ainda não tirou</strong> por completo. É só uma vez.</p>
  ${people.map((p) => `<form class="rh-pergunta" data-enviar="informar-ferias" data-id="${p.funcionario_id}"><label for="rh-desde-${p.funcionario_id}">${esc(p.funcionario)}</label>
    <select id="rh-desde-${p.funcionario_id}" name="desde" class="input input-sm"><option value="">Escolha o período</option>${[...p.desde_opcoes].reverse().map((start, index) => `<option value="${start}">
      Período que começou em ${dataBR(start)}${index === 0 ? " (não há férias atrasadas)" : ""}</option>`).join("")}</select>
    <button class="btn btn-sm">Salvar</button></form>`).join("")}</div></section>`;

/** O aviso que a pessoa assina 30 dias antes: até quando entregar ou o dia em que foi entregue. */
function noticeHtml(v) {
  if (!v.aviso_ate) return "—"; // o recesso do estagiário não tem aviso
  if (v.aviso_entregue) {
    return `<span class="chip ok">Entregue</span><div class="sutil rh-junto">em ${dataBR(v.aviso_entregue)} <button class="btn-icone rh-mini" data-acao="aviso-nao-entregue"
      data-id="${v.id}" title="Ainda não entreguei" aria-label="O aviso de ${esc(v.funcionario)} ainda não foi entregue">${icone("x", 13)}</button></div>`;
  }
  const late = v.aviso_ate < hojeISO();
  return `<span class="${late ? "rh-falta" : ""}">${late ? "era até" : "até"} ${dataBR(v.aviso_ate)}</span>
    <div><button class="btn btn-sm" data-acao="aviso-entregue" data-id="${v.id}">${icone("check", 14)} Já entreguei</button></div>`;
}

const scheduleHtml = () => `<table class="tabela rh-sem-marcar"><thead><tr><th>Funcionário</th><th>Férias</th><th>Período</th><th>Aviso assinado</th><th>Pagar até</th><th class="col-acoes">Ações</th></tr></thead>
  <tbody>${data.agenda.map((v) => `<tr><td data-rotulo="Funcionário">${personCell(v.funcionario_id, v.funcionario)}<div><span class="chip ${v.situacao === "Em férias" ? "ok" : "info"}">${esc(v.situacao)}</span></div></td>
    <td data-rotulo="Férias"><strong>${dataBR(v.data_inicio)} a ${dataBR(v.data_fim)}</strong><div class="sutil">${count(v.dias, "dia", "dias")}${v.dias_vendidos ? `, mais ${v.dias_vendidos} vendidos` : ""}</div></td>
    <td data-rotulo="Período"><span class="sutil">${dataBR(v.periodo_inicio)} a ${dataBR(v.periodo_fim)}</span></td>
    <td data-rotulo="Aviso assinado">${noticeHtml(v)}</td>
    <td data-rotulo="Pagar até">${v.holerite_id ? `<span class="chip ok">Holerite guardado</span>` : dataBR(v.pagar_ate)}</td>
    <td class="col-acoes"><a class="btn btn-sm btn-fantasma" href="${API}/ferias/${v.id}/aviso" target="_blank" rel="noopener" title="Aviso de férias, para a pessoa assinar">${icone("arquivo", 14)} Imprimir aviso</a>
      ${editButtons(v.id)}</td></tr>`).join("")}</tbody></table>`;

const editButtons = (id) => `<button class="btn-icone" data-acao="editar-ferias" data-id="${id}" title="Mudar" aria-label="Mudar">${icone("editar", 16)}</button>
  <button class="btn-icone perigo" data-acao="excluir-ferias" data-id="${id}" title="Desmarcar" aria-label="Desmarcar">${icone("lixeira", 16)}</button>`;

/** Os períodos de férias. Na ficha de uma pessoa (`card`), sem a coluna do nome; `locked`: quem saiu da empresa não marca mais. */
export function periodsHtml(people, { card = false, locked = false } = {}) {
  const rows = people.flatMap((person) => person.periodos.map((p, index) => `<tr>
    ${card ? "" : `<td data-rotulo="Funcionário">${index ? `<span class="sutil">${esc(person.funcionario)}</span>` : personCell(person.funcionario_id, person.funcionario)}</td>`}
    <td data-rotulo="Período de trabalho">${periodName(p)}${p.marcadas.map((v) => `<div class="sutil">${dataBR(v.data_inicio)} a ${dataBR(v.data_fim)}${v.dias_vendidos ? ` · ${v.dias_vendidos} vendidos` : ""}
      ${card && !locked ? editButtons(v.id) : ""}</div>`).join("")}</td>
    <td data-rotulo="Dias que faltam tirar">${p.situacao === FORMING ? `<strong>${Math.floor(p.direito * p.avos / 12)}</strong> dias até agora <div class="sutil">${p.avos} de 12 meses</div>`
    : p.situacao === UNKNOWN ? "—" : `<strong>${p.saldo}</strong> de ${p.direito} <div class="sutil">${usedText(p)}</div>`}</td>
    <td data-rotulo="Tirar até">${[FORMING, UNKNOWN].includes(p.situacao) || !p.saldo || !p.limite ? "—" : `<strong>${dataBR(p.limite)}</strong><div class="sutil">${limitText(p)}</div>`}</td>
    <td data-rotulo="Situação"><span class="chip ${STATUS[p.situacao] || ""}">${esc(p.situacao)}</span></td>
    <td class="col-acoes">${p.saldo && p.situacao !== UNKNOWN && !locked ? `<button class="btn btn-sm btn-fantasma" data-acao="marcar-ferias" data-pessoa="${person.funcionario_id}" data-inicio="${p.inicio}">${icone("mais", 14)} Marcar</button>` : ""}</td></tr>`));
  if (!rows.length) return `<div class="card-corpo sutil">Informe a data de admissão para ver as férias.</div>`;
  return `<table class="tabela rh-sem-marcar"><thead><tr>${card ? "" : "<th>Funcionário</th>"}<th>Período de trabalho</th><th>Dias que faltam tirar</th><th>Tirar até</th><th>Situação</th>
    <th class="col-acoes">Ações</th></tr></thead><tbody>${rows.join("")}</tbody></table>`;
}

/** "tirados 10 · marcados 10 · vendidos 10": o que já acabou, o que ainda vem e o abono. */
function usedText(p) {
  const today = hojeISO();
  const days = (trips) => trips.reduce((sum, v) => sum + v.dias, 0);
  const parts = [["tirados", days(p.marcadas.filter((v) => v.data_fim < today))], ["marcados", days(p.marcadas.filter((v) => v.data_fim >= today))], ["vendidos", p.vendidos]];
  return parts.filter(([, total]) => total).map(([label, total]) => `${label} ${total}`).join(" · ") || "nada tirado ainda";
}

function limitText(p) {
  if (p.dias_para_o_limite < 0) return `venceu há ${count(-p.dias_para_o_limite, "dia", "dias")}`;
  return p.em_dobro ? `<span class="rh-falta">${count(p.em_dobro, "dia", "dias")} em dobro se começar amanhã</span>` : `começar até ${dataBR(p.comecar_ate)}`;
}

// ------------------------------------------------------------------ marcar

const entryOf = (id) => data.pessoas.flatMap((p) => p.periodos.flatMap((x) => x.marcadas)).concat(data.agenda).find((v) => v.id === Number(id));

function schedule({ personId = "", start = "", entry = null } = {}) {
  const people = data.pessoas.filter((p) => p.admissao && (!p.precisa_informar || p.funcionario_id === Number(personId)));
  const values = entry || {};
  const left = data.pessoas.length - people.length;
  formModal({
    titulo: entry ? `Mudar as férias de ${entry.funcionario}` : "Marcar férias",
    tamanho: "lg",
    salvar: entry ? "Salvar" : "Marcar férias",
    corpo: `<div class="grade-campos">
      <div class="campo"><label for="rh-f-pessoa">Funcionário</label><select id="rh-f-pessoa" name="person" class="input" ${entry ? "disabled" : ""}><option value="">Escolha</option>
        ${(entry ? [{ funcionario_id: entry.funcionario_id, funcionario: entry.funcionario }] : people).map((p) => `<option value="${p.funcionario_id}" ${p.funcionario_id === Number(entry?.funcionario_id || personId) ? "selected" : ""}>${optionLabel(p.funcionario_id, p.funcionario)}</option>`).join("")}</select></div>
      <div class="campo"><label for="rh-f-periodo">Férias do período</label><select id="rh-f-periodo" name="period" class="input"></select></div>
      <div class="campo"><label for="rh-f-inicio">Primeiro dia das férias</label><input id="rh-f-inicio" name="start" type="date" class="input" value="${values.data_inicio || ""}"></div>
      <div class="campo"><label for="rh-f-dias">Quantos dias de descanso</label><input id="rh-f-dias" name="days" class="input" inputmode="numeric" maxlength="2" value="${values.dias ?? ""}"></div>
      <div class="campo"><label for="rh-f-vendidos">Dias vendidos (abono)</label><input id="rh-f-vendidos" name="sold" class="input" inputmode="numeric" maxlength="2" value="${values.dias_vendidos || ""}" placeholder="0"></div>
      <div class="campo"><label for="rh-f-faltas">Faltas sem justificativa no período</label><input id="rh-f-faltas" name="absences" class="input" inputmode="numeric" maxlength="3" value="${values.faltas || ""}" placeholder="0"></div>
      <div class="campo col-2"><label for="rh-f-obs">Observações</label><input id="rh-f-obs" name="note" class="input" maxlength="300" autocomplete="off" value="${esc(values.observacoes || "")}"></div>
      </div>${left && !entry ? `<p class="sutil">${count(left, "pessoa não aparece", "pessoas não aparecem")} aqui porque falta a data de admissão ou desde quando as férias estão em aberto.</p>` : ""}
      <div id="rh-f-conta" class="rh-conta" aria-live="polite"></div>`,
    onReady: (form) => prepare(form, { start: values.periodo_inicio || start, entry }),
    onSave: async (form) => {
      const body = read(form);
      if (!entry && !body.funcionario_id) throw new Error("Escolha o funcionário.");
      if (!body.data_inicio || !body.dias) throw new Error("Informe o dia em que as férias começam e quantos dias são.");
      const result = entry ? await api.patch(`${API}/ferias/${entry.id}`, body) : await api.post(`${API}/ferias`, body);
      toast(entry ? "Férias alteradas." : `Férias marcadas. Pague até ${dataBR(result.pagar_ate)}.`, "ok", {
        duracao: 9000, acao: { rotulo: "Aviso em PDF", executar: () => window.open(`${API}/ferias/${result.ferias.id}/aviso`, "_blank", "noopener") },
      });
      await view.redraw();
    },
  });
}

const whole = (text) => (/^\d+$/.test(text.trim()) ? Number(text.trim()) : text.trim() ? NaN : 0);

function read(form) {
  const field = form.elements;
  const numbers = { dias: whole(field.days.value), dias_vendidos: whole(field.sold.value), faltas: whole(field.absences.value) };
  if (Object.values(numbers).some(Number.isNaN)) throw new Error("Nos dias e nas faltas, use só números.");
  if (numbers.dias > 30) throw new Error("As férias têm no máximo 30 dias.");
  if (numbers.dias_vendidos > 10) throw new Error("Dá para vender no máximo 10 dias.");
  if (numbers.faltas > 366) throw new Error("Confira o número de faltas.");
  return { funcionario_id: Number(field.person.value) || null, periodo_inicio: field.period.value || null, data_inicio: field.start.value || null, ...numbers, observacoes: field.note.value };
}

/** Liga os campos: os períodos da pessoa escolhida, os dias que sobram e a conta refeita a cada mudança (sem gravar nada). */
function prepare(form, { start, entry }) {
  const field = form.elements;
  const box = form.querySelector("#rh-f-conta");
  const periodsOf = () => (data.pessoas.find((p) => p.funcionario_id === Number(field.person.value))?.periodos || []).filter((p) => p.saldo || p.inicio === entry?.periodo_inicio);
  const fillPeriods = (wanted) => {
    const list = periodsOf();
    field.period.innerHTML = list.map((p) => `<option value="${p.inicio}" ${p.inicio === wanted ? "selected" : ""}>${periodName(p)}${p.situacao === FORMING ? " (ainda não completou)" : ` (${count(p.saldo, "dia", "dias")})`}</option>`).join("");
    if (!list.length) field.period.innerHTML = `<option value="">${field.person.value ? "Nenhum período em aberto" : "Escolha a pessoa antes"}</option>`;
    fillDays();
  };
  const fillDays = () => {
    const period = periodsOf().find((p) => p.inicio === field.period.value);
    if (!entry && period) {
      field.days.value = period.saldo;
      field.absences.value = period.faltas || "";
    }
  };
  let asked = 0;
  const check = async () => {
    const mine = ++asked;
    let html = "";
    try {
      const body = read(form);
      if (body.funcionario_id && body.data_inicio && body.data_inicio > "2000" && body.dias) {
        const found = await api.post(`${API}/ferias/conferir${entry ? `?id=${entry.id}` : ""}`, body);
        html = accountHtml(found, body);
      }
    } catch (erro) {
      html = notice("erro", esc(mensagemErro(erro)));
    }
    if (mine === asked) box.innerHTML = html;
  };
  const checkSoon = debounce(check, 350);
  field.person.addEventListener("change", () => { fillPeriods(""); check(); });
  field.period.addEventListener("change", () => { fillDays(); check(); });
  form.addEventListener("input", (e) => { if (e.target.tagName !== "SELECT") checkSoon(); });
  fillPeriods(start);
  check();
}

function accountHtml(found, body) {
  const e = found.estimativa;
  const registered = personOf(body.funcionario_id)?.vinculo === REGISTERED;
  const line = (label, value) => `<tr><td>${label}</td><td class="num">${brl(value)}</td></tr>`;
  return `${found.avisos.map((text) => notice("aviso", esc(text))).join("")}
    <div class="rh-datas"><div><span>Último dia</span><strong>${dataBR(found.data_fim)}</strong><small>${weekday(found.data_fim)}</small></div>
      <div><span>Volta em</span><strong>${dataBR(found.retorno)}</strong><small>${weekday(found.retorno)}</small></div>
      ${registered ? `<div><span>Entregar o aviso até</span><strong>${dataBR(found.aviso_ate)}</strong><small>${found.aviso_ate < hojeISO() ? "já passou" : "30 dias antes"}</small></div>` : ""}
      <div><span>Pagar até</span><strong>${dataBR(found.pagar_ate)}</strong><small>2 dias antes</small></div></div>
    ${e ? `<table class="rh-calculo"><caption>Quanto deve dar, antes dos descontos (INSS e imposto de renda)</caption><tbody>
      ${line(`${count(body.dias, "dia", "dias")} de férias`, e.descanso)}
      ${e.vendidos ? line(`${count(body.dias_vendidos, "dia vendido", "dias vendidos")}`, e.vendidos) : ""}${e.terco ? line("1/3 a mais", e.terco) : ""}
      <tr class="total"><td>Total</td><td class="num">${brl(e.total)}</td></tr></tbody></table><p class="sutil">É uma estimativa. O valor certo é o do recibo de férias da contabilidade.</p>`
    : notice("info", "Informe o salário no cadastro para ver quanto as férias devem dar.")}`;
}

async function markNotice(id, day, button) {
  await busy(button, async () => {
    await api.post(`${API}/ferias/${id}/aviso`, { data: day });
    await view.redraw();
  });
}

export const actions = {
  "aviso-entregue": (button) => {
    const v = entryOf(button.dataset.id);
    formModal({
      titulo: "Aviso de férias entregue",
      corpo: `<p>${esc(v.funcionario)} · férias de ${dataBR(v.data_inicio)} a ${dataBR(v.data_fim)}</p>
        <div class="campo"><label for="rh-dia-aviso">Dia em que a pessoa recebeu e assinou</label>
        <input id="rh-dia-aviso" name="data" type="date" class="input" max="${hojeISO()}" value="${hojeISO()}" autofocus></div>`,
      onSave: async (form) => {
        if (!form.elements.data.value) throw new Error("Informe o dia em que o aviso foi entregue.");
        await api.post(`${API}/ferias/${v.id}/aviso`, { data: form.elements.data.value });
        toast("Anotado. Guarde o aviso assinado.", "ok");
        await view.redraw();
      },
    });
  },
  "aviso-nao-entregue": (button) => markNotice(button.dataset.id, null, button),
  "marcar-ferias": (button) => schedule({ personId: button.dataset.pessoa, start: button.dataset.inicio }),
  "editar-ferias": (button) => schedule({ entry: entryOf(button.dataset.id) }),
  "excluir-ferias": async (button) => {
    const v = entryOf(button.dataset.id);
    const ok = await confirmar({
      titulo: "Desmarcar férias", mensagem: `${v.funcionario}: ${dataBR(v.data_inicio)} a ${dataBR(v.data_fim)}. Os dias voltam para o saldo.${v.holerite_id ? " O holerite de férias continua guardado." : ""}`,
      textoConfirmar: "Desmarcar", perigo: true,
    });
    if (!ok) return;
    await busy(button, async () => {
      await api.del(`${API}/ferias/${v.id}`);
      toast("Férias desmarcadas.", "ok");
      await view.redraw();
    });
  },
  "informar-ferias": (form) => {
    const since = form.elements.desde.value;
    if (!since) {
      toast("Escolha o período mais antigo que a pessoa ainda não tirou.", "aviso");
      form.elements.desde.focus();
      return;
    }
    busy(form.querySelector("button"), async () => {
      await api.patch(`${API}/${form.dataset.id}`, { ferias_desde: since });
      toast("Anotado. As férias desta pessoa já estão na lista.", "ok");
      await view.redraw();
    });
  },
};
