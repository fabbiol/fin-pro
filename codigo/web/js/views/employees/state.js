// Funcionários · o que as seções da tela compartilham: as abas, os tipos de holerite, textos de mês e de horas e o cadastro.
import { api } from "../../api.js";
import { icone } from "../../icons.js";
import { abrirModal, brl, dataBR, esc, hojeISO, isoDeData, mensagemErro, MESES, toast } from "../../ui.js";

export const API = "/api/funcionarios";
export const PAGE = "#/funcionarios";

export const TABS = [
  ["resumo", "painel", "Resumo"],
  ["holerites", "arquivo", "Holerites"],
  ["ferias", "sol", "Férias"],
  ["decimo", "calendario", "13º salário"],
  ["horas", "relogio", "Prestação de Serviço"],
  ["vales", "carteira", "Vales"],
  ["cadastro", "usuarios", "Cadastro"],
];

// Os mesmos nomes de app/employees/models.py
export const PAYMENT = "Pagamento";
export const VACATION = "Férias";
export const THIRTEENTH = "13º salário";
export const SERVICE = "Prestação de Serviço";
const PAYSLIP_TYPES = [PAYMENT, VACATION, THIRTEENTH, SERVICE, "Adiantamento", "Rescisão"];
export const INSTALLMENTS = ["1ª parcela", "2ª parcela", "Parcela única"];
export const PENDING = "Pendente";
export const PAID = "Pago";
export const UNSIGNED = "Falta assinar"; // o filtro dos pagos sem o holerite assinado
export const REGISTERED = "Registrado";
export const BONDS = { [REGISTERED]: "Tem holerite, férias e 13º.", "Diarista": "Sem holerite, férias nem 13º.", "Estagiário": "Tem holerite e recesso, sem 13º.",
  "Prestador": "Sem holerite, férias nem 13º.", "Sócio": "Tem só o holerite (pró-labore)." };

// Uma cor fixa para cada tipo, na ordem em que foram conferidas (daltonismo e contraste, nos temas claro e escuro)
export const SERIES = [
  { chave: PAYMENT, rotulo: "Pagamento", cor: "#0d9488" },
  { chave: VACATION, rotulo: "Férias", cor: "#2a62c7" },
  { chave: THIRTEENTH, rotulo: "13º salário", cor: "#d97706" },
  { chave: SERVICE, rotulo: SERVICE, cor: "#8b5cf6" },
  { chave: "outros", rotulo: "Vales, adiantamento e rescisão", cor: "#db2777" },
];
export const colorOf = (kind) => (SERIES.find((s) => s.chave === kind) || SERIES.at(-1)).cor;

/**
 * root: elemento da tela (null = a pessoa saiu dela) · tab: seção aberta · people: o cadastro, como veio do servidor ·
 * raises: quem teve reajuste no holerite e não no cadastro · redraw/open: preenchidos em mount.js (redesenhar a seção; abrir de
 * novo com outros filtros)
 */
export const view = { root: null, tab: "resumo", people: [], raises: [], redraw: async () => {}, open: async () => {} };

/** Abre uma seção da tela. `query`: o que vem depois de "?", ex.: "aba=holerites&mes=2026-11". */
export function goTo(query) {
  const hash = `${PAGE}?${query}`;
  if (location.hash === hash) view.open(new URLSearchParams(query));
  else location.hash = hash;
}

export async function loadPeople() {
  ({ funcionarios: view.people, reajustes: view.raises } = await api.get(API));
  return view.people;
}

export const personOf = (id) => view.people.find((p) => p.id === Number(id));

/** "Nome · Função", para as listas de escolher a pessoa. */
export const optionLabel = (id, name) => esc([name, personOf(id)?.cargo].filter(Boolean).join(" · "));

/** <option>s com os funcionários: primeiro quem trabalha na empresa, depois quem saiu. */
export function peopleOptions(selected, { blank = "Escolha o funcionário", onlyActive = false } = {}) {
  const shown = view.people.filter((p) => !onlyActive || p.situacao === "Ativo" || p.id === Number(selected));
  return `<option value="">${esc(blank)}</option>${shown.map((p) => `<option value="${p.id}" ${p.id === Number(selected) ? "selected" : ""}>${
    optionLabel(p.id, p.nome)}${p.situacao === "Ativo" ? "" : " (saiu)"}</option>`).join("")}`;
}

export const options = (list, selected) => list.map((item) => {
  const [value, label] = Array.isArray(item) ? item : [item, item];
  return `<option value="${esc(value)}" ${String(value) === String(selected ?? "") ? "selected" : ""}>${esc(label)}</option>`;
}).join("");

// O tipo do holerite e, no 13º, a parcela são uma escolha só: "13º salário|1ª parcela"
const KINDS = PAYSLIP_TYPES.flatMap((kind) => (kind === THIRTEENTH
  ? INSTALLMENTS.map((part) => [`${kind}|${part}`, `${kind} · ${part.toLowerCase()}`]) : [[kind, kind]]));
export const kindValue = ({ tipo, parcela }) => (parcela ? `${tipo}|${parcela}` : tipo);
export function kindOf(value) {
  const [tipo, parcela = ""] = value.split("|");
  return { tipo, parcela };
}
/** <option>s do tipo com a parcela. Sem `value` (holerites de tipos diferentes), a primeira linha é `blank`. */
export const kindOptions = (value, blank = "") => options([
  ...(value ? [] : [["", blank]]), ...(value === THIRTEENTH ? [[THIRTEENTH, `${THIRTEENTH} · qual parcela?`]] : []), ...KINDS], value);

// ------------------------------------------------------------------ datas, meses e horas

const noon = (iso) => new Date(`${iso}T12:00`); // meio-dia: o fuso não muda o dia
export const currentMonth = () => hojeISO().slice(0, 7);
export const isMonth = (text) => /^20\d\d-(0[1-9]|1[0-2])$/.test(text || "");
/** "2026-11" vira "novembro de 2026". */
export const monthName = (month) => (month ? noon(`${month}-15`).toLocaleDateString("pt-BR", { month: "long", year: "numeric" }) : "");
/** "2026-11" vira "nov/2026". */
export const shortMonth = (month) => (month ? `${MESES[Number(month.slice(5, 7)) - 1]}/${month.slice(0, 4)}` : "—");
export const weekday = (iso) => noon(iso).toLocaleDateString("pt-BR", { weekday: "long" });

export function shiftMonth(month, by) {
  const [year, number] = month.split("-").map(Number);
  return isoDeData(new Date(year, number - 1 + by, 1)).slice(0, 7);
}

export function shiftDay(iso, by) {
  const day = noon(iso);
  day.setDate(day.getDate() + by);
  return isoDeData(day);
}

/** 90 vira "1h30"; 120 vira "2h". */
export function duration(minutes) {
  const left = minutes % 60;
  return `${Math.floor(minutes / 60)}h${left ? String(left).padStart(2, "0") : ""}`;
}

/** As horas em número, como na planilha da empresa: 90 minutos são "1,5". */
export const hoursText = (minutes) => (minutes / 60).toLocaleString("pt-BR", { maximumFractionDigits: 2 });
/** O que aparece numa célula: "1,5" ou "10". O que não é uma parte redonda da hora fica em horas e minutos: "1h20". */
export const cellText = (minutes) => (!minutes ? "" : minutes % 15 && minutes % 6 ? duration(minutes) : hoursText(minutes));

/**
 * Os minutos do que foi digitado numa célula. "1,5" é uma hora e meia, como na planilha; "1h30", "1:30" e "1.30", como na folha de
 * papel, também: com duas casas, só 00, 25, 50 e de 60 em diante são partes da hora. Vazio = 0; NaN = não deu para entender.
 */
export function minutesIn(text) {
  const clean = text.trim().toLowerCase().replace(/\s*(h|:|min)\s*/g, "$1");
  if (!clean) return 0;
  const clock = /^(\d{0,2})[:h]([0-5]\d)?(?:min)?$/.exec(clean);
  if (clock) return clock[1] || clock[2] ? Number(clock[1]) * 60 + Number(clock[2] || 0) : NaN;
  const decimal = /^(\d{0,2})(?:[.,](\d*))?$/.exec(clean);
  if (!decimal?.[1] && !decimal?.[2]) return NaN;
  const [, hours, part = ""] = decimal;
  const inMinutes = /^[0-5]\d$/.test(part) && !["00", "25", "50"].includes(part);
  return Number(hours) * 60 + (inMinutes ? Number(part) : Math.round(Number(`0.${part || 0}`) * 60));
}

// O período da Prestação de Serviço fecha todo dia 20 e tem o nome do mês em que fecha: 21/10 a 20/11 é "2026-11"
const CLOSING_DAY = 20;
const periodOf = (iso) => (Number(iso.slice(8)) > CLOSING_DAY ? shiftMonth(iso.slice(0, 7), 1) : iso.slice(0, 7));
export const currentPeriod = () => periodOf(hojeISO());
export const periodStart = (period) => shiftDay(`${shiftMonth(period, -1)}-${CLOSING_DAY}`, 1);
/** As horas em dias trabalhados (8 horas = 1), sem arredondar o que muda a conta: 2,5 ou 2,6875. */
export const serviceDays = (value) => value.toLocaleString("pt-BR", { maximumFractionDigits: 4 });

/** ‹ novembro de 2026 › — os botões chamam a ação `action` com o mês em data-mes. */
export function monthNav(month, action, { name = monthName(month), now = currentMonth(), unit = "mês", last = "" } = {}) {
  const button = (by, label, sign) => `<button type="button" class="btn-icone" data-acao="${action}" data-mes="${shiftMonth(month, by)}"
    title="${label}" aria-label="${label}" ${by > 0 && month === last ? "disabled" : ""}>${sign}</button>`;
  return `<div class="caixa-navegar">${button(-1, `${unit === "mês" ? "Mês" : "Período"} anterior`, "‹")}<strong aria-live="polite">${esc(name)}</strong>${
    button(1, `Próximo ${unit}`, "›")}${month === now ? "" : `<button type="button" class="btn btn-sm btn-fantasma" data-acao="${action}"
      data-mes="${now}">${unit === "mês" ? "Este mês" : "Período atual"}</button>`}</div>`;
}

// ------------------------------------------------------------------ partes que se repetem nas seções

export const count = (n, one, many) => `${n} ${n === 1 ? one : many}`;
export const cardLink = (id, name) => `<a class="rh-nome" href="${PAGE}?aba=ficha&id=${id}" title="Abrir a ficha">${esc(name)}</a>`;
/** O nome da pessoa (abre a ficha) e, embaixo, a função dela. */
export function personCell(id, name) {
  const role = personOf(id)?.cargo;
  return `${cardLink(id, name)}${role ? `<div class="sutil">${esc(role)}</div>` : ""}`;
}

export const typeTag = (kind, installment = "") => `<span class="rh-tipo"><i style="background:${colorOf(kind)}"></i>${esc(kind)}</span>${
  installment ? `<div class="sutil">${esc(installment)}</div>` : ""}`;

/** A situação do pagamento de um holerite, em texto e cor. Sem o dia informado, aparece o prazo da lei. */
export function paymentStatus(payslip) {
  if (payslip.status === PAID) return `<span class="chip ok">Pago</span><div class="sutil">em&nbsp;${dataBR(payslip.data_pagamento)}</div>`;
  const [before, after] = payslip.vencimento ? ["para", "era&nbsp;para"] : ["até", "prazo:"];
  const day = payslip.pagar_ate ? `<div class="sutil">${payslip.atrasado ? after : before}&nbsp;${dataBR(payslip.pagar_ate)}</div>` : "";
  return `<span class="chip ${payslip.atrasado ? "erro" : "aviso"}">${payslip.atrasado ? "Atrasado" : "A pagar"}</span>${day}`;
}

/** A situação do pagamento da Prestação de Serviço de uma pessoa: achado em Pix ou no Caixa, ou marcado à mão. */
export function servicePayment({ situacao, onde, data, diferenca, no_salario: misplaced, competencia }) {
  if (situacao === "falta") return `<span class="chip aviso">Falta pagar</span>`;
  if (situacao === "aberto") return `<span class="chip apagado">Em aberto</span>`;
  const receipt = `<a href="${PAGE}?aba=holerites&mes=${competencia}&tipo=${encodeURIComponent(SERVICE)}">recibo</a>`;
  const where = situacao === "pago" ? `${onde === "Recibo" ? receipt : esc(onde)} · ${dataBR(data)}` : `para ${dataBR(data)}`;
  return `<span class="chip ${situacao === "pago" ? "ok" : "info"}">${situacao === "pago" ? "Pago" : "Pix lançado"}</span><div class="sutil rh-junto">${where}</div>${
    diferenca ? `<div class="sutil rh-falta">${brl(Math.abs(diferenca))} a ${diferenca > 0 ? "menos" : "mais"}</div>` : ""}${
    misplaced.length ? `<div class="sutil rh-falta">está no centro de custo dos salários</div>` : ""}`;
}

export const notice = (kind, html) => `<div class="alerta ${kind}">${icone({ erro: "erro", aviso: "alerta", ok: "ok" }[kind] || "info", 16)}<div>${html}</div></div>`;

export const summaryItem = (label, value, detail = "", kind = "") => `<div class="card resumo-item ${kind}"><span>${esc(label)}</span>
  <strong>${esc(value)}</strong>${detail ? `<small class="sutil">${detail}</small>` : ""}</div>`;

export const empty = (icon, title, text, extra = "") => `<div class="vazio"><div class="vazio-icone">${icone(icon, 26)}</div>
  <h3>${esc(title)}</h3><p>${text}</p>${extra}</div>`;

/** O botão que envia os holerites (vários arquivos de uma vez). reading.js recebe os arquivos. */
export const uploadButton = (label = "Enviar holerites", className = "btn btn-primario", action = "enviar-holerites") => `<label class="${className}"
  tabindex="0" role="button" data-teclar="abrir-arquivos">${icone("upload", 16)} ${esc(label)}<input type="file" multiple
  accept="application/pdf,image/*,.heic,.heif" data-mudar="${action}" hidden></label>`;

export const moneyField = (name, label, value, { required = false, hint = "" } = {}) => `<div class="campo"><label for="rh-${name}">${esc(label)}${
  required ? " *" : ""}</label><div class="input-prefixo"><span>R$</span><input id="rh-${name}" name="${name}" class="input" inputmode="decimal"
  autocomplete="off" value="${esc(value ?? "")}"></div>${hint ? `<small class="sutil">${esc(hint)}</small>` : ""}</div>`;

// ------------------------------------------------------------------ pagamento: já foi ou ainda vai ser

/** "Ainda vou pagar" ou "Já paguei", e o dia. `name` separa um grupo do outro quando há mais de um na tela. */
export function paymentFields(name, { pago = false, data = "" } = {}) {
  return `<fieldset class="rh-pagamento">
    <legend>Pagamento</legend>
    <label><input type="radio" name="${name}" value="" ${pago ? "" : "checked"}> Ainda vou pagar</label>
    <label><input type="radio" name="${name}" value="1" ${pago ? "checked" : ""}> Já paguei</label>
    <label>Dia <input type="date" class="input input-sm" data-dia value="${esc(data || "")}"></label>
    <small class="sutil">Sem o dia, vale o prazo da lei.</small>
  </fieldset>`;
}

/** Confere a escolha: quem já pagou precisa dizer o dia, e ele não pode estar no futuro. */
export function checkPayment({ pago, data }) {
  if (pago && !data) throw new Error("Informe o dia em que foi pago.");
  if (pago && data > hojeISO()) throw new Error("O dia do pagamento ainda não chegou. Marque “Ainda vou pagar”.");
  return { pago, data: data || null };
}

export const readPayment = (container) => checkPayment({
  pago: container.querySelector(".rh-pagamento input[type=radio]:checked")?.value === "1",
  data: container.querySelector(".rh-pagamento [data-dia]").value,
});

// ------------------------------------------------------------------ formulários e botões

/** Janela com formulário. Se `onSave` falhar, o motivo aparece nela mesma e nada do que foi digitado se perde. */
export function formModal({ titulo, corpo, salvar = "Salvar", tamanho = "", extra = "", onSave, onReady }) {
  const { el, fechar } = abrirModal({
    titulo,
    tamanho,
    corpo: `<form id="rh-form" class="rh-form" novalidate>${corpo}<div class="alerta erro" role="alert" data-erro hidden></div></form>`,
    rodape: `${extra}<button type="button" class="btn btn-fantasma" data-fechar>Cancelar</button>
      <button type="submit" form="rh-form" class="btn btn-primario" data-salvar>${esc(salvar)}</button>`,
  });
  const form = el.querySelector("#rh-form");
  const button = el.querySelector("[data-salvar]");
  const message = el.querySelector("[data-erro]");
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (button.disabled) return;
    message.hidden = true;
    button.disabled = true;
    try {
      if (await onSave(form) !== false) fechar(true);
    } catch (erro) {
      message.innerHTML = `${icone("erro", 16)}<div>${esc(mensagemErro(erro))}</div>`;
      message.hidden = false;
      message.scrollIntoView({ block: "nearest" });
    } finally {
      button.disabled = false;
    }
  });
  onReady?.(form, el);
  return { el, form, fechar };
}

/** Redesenha sem tirar a pessoa do campo em que ela está digitando. */
export function keepFocus(target, paint) {
  const active = target.contains(document.activeElement) ? document.activeElement : null;
  const { id, selectionStart: start, selectionEnd: end } = active || {};
  paint();
  const again = id && document.getElementById(id);
  if (!again) return;
  again.focus({ preventScroll: true });
  if (typeof start === "number") again.setSelectionRange(start, end);
}

/** Trava o botão enquanto o servidor responde (dois cliques não gravam duas vezes) e mostra o erro, se houver. */
export async function busy(button, task) {
  if (button?.disabled) return undefined;
  if (button) button.disabled = true;
  try {
    return await task();
  } catch (erro) {
    toast(mensagemErro(erro), "erro", { duracao: 7000 });
    return undefined;
  } finally {
    if (button) button.disabled = false;
  }
}

