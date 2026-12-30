// Funcionários · monta a tela em abas e entrega cada clique, mudança e envio para a seção que cuida dele.
import { icone } from "../../icons.js";
import { esc, mensagemErro } from "../../ui.js";
import * as advances from "./advances.js";
import * as card from "./card.js";
import * as holidays from "./holidays.js";
import * as hours from "./hours.js";
import * as payslips from "./payslips.js";
import * as reading from "./reading.js";
import * as registry from "./registry.js";
import { keepFocus, PAGE, TABS, view } from "./state.js";
import * as summary from "./summary.js";
import * as thirteenth from "./thirteenth.js";
import * as vacations from "./vacations.js";

// Cada seção tem load(): busca os dados e devolve a função que desenha. open(params), se houver, recebe os filtros do endereço.
const SECTIONS = { resumo: summary, holerites: payslips, ferias: vacations, decimo: thirteenth, horas: hours, vales: advances, cadastro: registry, ficha: card };
const ACTIONS = Object.assign({ "tentar-de-novo": () => redraw() }, reading.actions, holidays.actions, ...Object.values(SECTIONS).map((s) => s.actions));
let turn = 0; // só vale o desenho mais novo: a resposta atrasada de um clique anterior é ignorada

const listen = (attribute) => (e) => {
  const found = e.target.closest?.(`[data-${attribute}]`);
  if (!found) return;
  if (e.type === "submit") e.preventDefault();
  if (e.type === "keydown" && !["Enter", " "].includes(e.key)) return;
  ACTIONS[found.dataset[attribute]]?.(found, e);
};
const LISTENERS = {
  click: listen("acao"), change: listen("mudar"), input: listen("digitar"), submit: listen("enviar"), keydown: listen("teclar"),
};

function onDrop(e) { // arquivo solto ou colado nesta tela é holerite, não boleto
  if (!e.detail?.length) return;
  e.preventDefault();
  reading.receive(e.detail);
}

async function redraw() {
  const mine = ++turn;
  const target = view.root?.querySelector("#rh-conteudo");
  if (!target) return;
  const stale = () => mine !== turn || !target.isConnected;
  try {
    const paint = await SECTIONS[view.tab].load();
    if (stale()) return;
    const scroll = window.scrollY;
    keepFocus(target, () => paint(target));
    window.scrollTo({ top: scroll });
  } catch (erro) {
    if (stale()) return;
    console.error(erro);
    target.innerHTML = `<div class="card vazio"><div class="vazio-icone">${icone("alerta", 26)}</div>
      <h3>Não foi possível carregar esta parte</h3><p>${esc(mensagemErro(erro))}</p>
      <button class="btn" data-acao="tentar-de-novo">${icone("atualizar", 16)} Tentar de novo</button></div>`;
  }
}

export async function mount(el, params) {
  const wanted = params?.get("aba") || "";
  view.root = el;
  view.tab = Object.hasOwn(SECTIONS, wanted) ? wanted : "resumo";
  view.redraw = redraw;
  view.open = (filters) => {
    SECTIONS[view.tab].open?.(filters);
    return redraw();
  };
  const marked = view.tab === "ficha" ? "cadastro" : view.tab;
  el.innerHTML = `
    <nav class="alternar-modo sub-abas config-abas" role="tablist" aria-label="Seções dos funcionários">
      ${TABS.map(([key, icon, label]) => `<a role="tab" href="${PAGE}?aba=${key}" class="${key === marked ? "ativo" : ""}"
        aria-selected="${key === marked}">${icone(icon, 15)} ${esc(label)}</a>`).join("")}
    </nav>
    <div id="rh-conteudo" class="rh"><div class="card esqueleto" style="height:220px"></div></div>`;
  Object.entries(LISTENERS).forEach(([type, listener]) => el.addEventListener(type, listener));
  window.addEventListener("arquivos:soltos", onDrop);
  document.body.dataset.soltar = "Solte para ler os holerites";
  await view.open(params || new URLSearchParams());
}

export function unmount() {
  Object.entries(LISTENERS).forEach(([type, listener]) => view.root?.removeEventListener(type, listener));
  window.removeEventListener("arquivos:soltos", onDrop);
  delete document.body.dataset.soltar;
  view.root = null;
  turn += 1;
}
