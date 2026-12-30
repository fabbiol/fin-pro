// Funcionários · Cadastro: a lista de pessoas, os reajustes e o formulário (vínculo, salário, diária, chave Pix, admissão, saída,
// afastamento e centro de custo).
import { api } from "../../api.js";
import { carregarCentros, opcoesCentro, tratarNovoCentro } from "../../centros.js";
import { icone } from "../../icons.js";
import { brl, confirmar, dataBR, esc, numeroBR, parseValor, toast } from "../../ui.js";
import { keyFields, readKey, watchKey } from "./pix.js";
import {
  API, BONDS, busy, cardLink, count, currentPeriod, empty, formModal, loadPeople, moneyField, monthName, options, PAGE, periodStart, personOf, REGISTERED,
  shiftMonth, uploadButton, view,
} from "./state.js";

let q = "";
let showLeft = false; // mostrar também quem saiu

export async function load() {
  await loadPeople();
  return paint;
}

const simple = (text) => String(text || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();

function paint(target) {
  if (!view.people.length) {
    target.innerHTML = `<section class="card">${empty("usuarios", "Ninguém no cadastro ainda",
      "O jeito mais rápido é enviar os holerites: o Fin Pro cadastra cada pessoa com o nome, o CPF, a função, a admissão e o salário que estão nele.",
      `<div class="linha-botoes">${uploadButton()}<button class="btn" data-acao="novo-funcionario">${icone("mais", 16)} Cadastrar à mão</button></div>`)}</section>`;
    return;
  }
  const left = view.people.filter((p) => p.situacao !== "Ativo").length;
  target.innerHTML = `${raisesHtml()}
    <section class="card barra-filtros"><div class="filtros-linha">
      <label class="busca">${icone("busca", 16)}<input id="rh-busca-cadastro" class="input" type="search" value="${esc(q)}" autocomplete="off" placeholder="Buscar pelo nome, CPF ou função"
        aria-label="Buscar no cadastro" data-digitar="buscar-cadastro"></label>
      ${left ? `<label class="rh-marcar"><input type="checkbox" data-mudar="mostrar-quem-saiu" ${showLeft ? "checked" : ""}> Mostrar quem saiu (${left})</label>` : ""}
      <button class="btn" data-acao="feriados">${icone("calendario", 16)} Feriados</button>
      <button class="btn btn-primario" data-acao="novo-funcionario">${icone("mais", 16)} Novo funcionário</button></div></section>
    <section class="card tabela-card" id="rh-cadastro">${listHtml()}</section>`;
}

/** Os reajustes que vieram no holerite: um clique passa todos para o cadastro. */
function raisesHtml() {
  const { raises } = view;
  if (!raises.length) return "";
  const button = (ids, label, name = "") => `<button class="btn btn-sm ${name ? "" : "btn-primario"}" data-acao="atualizar-salarios" data-ids="${ids}"
    ${name ? `aria-label="Atualizar o salário de ${esc(name)}"` : ""}>${icone("check", 14)} ${label}</button>`;
  return `<section class="card tabela-card"><div class="card-cabecalho rh-cabecalho"><h3>${icone("carteira", 17)} Salários que mudaram no holerite</h3>
    ${raises.length > 1 ? button(raises.map((r) => r.id).join(), `Atualizar todos (${raises.length})`) : ""}</div>
    <div class="tabela-wrap"><table class="tabela rh-sem-marcar"><thead><tr><th>Funcionário</th><th class="num">No cadastro</th><th class="num">No holerite</th>
      <th class="col-acoes">Ações</th></tr></thead><tbody>${raises.map((r) => `<tr><td data-rotulo="Funcionário">${cardLink(r.id, r.nome)}</td>
      <td class="num" data-rotulo="No cadastro">${brl(r.de)}</td><td class="num" data-rotulo="No holerite"><strong>${brl(r.para)}</strong><div class="sutil">${esc(monthName(r.mes))}</div></td>
      <td class="col-acoes">${button(r.id, "Atualizar", r.nome)}</td></tr>`).join("")}</tbody></table></div>
    <div class="rh-rodape-tabela"><span class="sutil">O salário do cadastro é usado nas férias, no 13º e na diária. As horas já lançadas continuam com a diária que tinham.</span></div></section>`;
}

/** O vínculo, quando não é o de quem tem registro, e o afastamento. */
const situationHtml = (p) => [p.vinculo === REGISTERED ? "" : `<span class="chip apagado">${esc(p.vinculo)}</span>`,
  p.afastado ? `<span class="chip aviso">Afastado${p.afastado_ate ? ` até ${dataBR(p.afastado_ate)}` : ""}</span>` : ""].filter(Boolean).join(" ");

function listHtml() {
  const wanted = simple(q);
  const found = view.people.filter((p) => (showLeft || p.situacao === "Ativo") && simple(`${p.nome} ${p.cpf} ${p.cargo} ${p.vinculo}`).includes(wanted));
  if (!found.length) return empty("busca", "Ninguém encontrado", q ? `Nada com “${esc(q)}”.` : "Todos os cadastros são de pessoas que saíram.");
  return `<div class="tabela-wrap"><table class="tabela rh-sem-marcar"><thead><tr><th>Funcionário</th><th>Função</th><th>Admissão</th><th class="num">Salário</th><th class="num">Diária</th>
    <th>Centro de custo</th><th class="col-acoes">Ações</th></tr></thead><tbody>${found.map((p) => `<tr class="${p.situacao === "Ativo" ? "" : "linha-cancelada"}">
    <td data-rotulo="Funcionário">${cardLink(p.id, p.nome)}<div class="sutil">${esc(p.cpf) || "sem CPF"}</div>${situationHtml(p)}${missingHtml(p)}</td>
    <td data-rotulo="Função">${esc(p.cargo)
      || `<button class="btn btn-sm btn-fantasma rh-informar" data-acao="editar-funcionario" data-id="${p.id}" aria-label="Informar a função de ${esc(p.nome)}">Informar</button>`}${p.departamento ? `<div class="sutil">${esc(p.departamento)}</div>` : ""}</td>
    <td data-rotulo="Admissão">${dataBR(p.admissao)}${p.desligamento ? `<div class="sutil">saída em ${dataBR(p.desligamento)}</div>` : ""}</td>
    <td class="num" data-rotulo="Salário">${brl(p.salario)}</td>
    <td class="num" data-rotulo="Diária">${brl(p.diaria)}${p.diaria && !p.diaria_fixa ? `<div class="sutil">pelo salário</div>` : ""}</td>
    <td data-rotulo="Centro de custo"><span class="tag-centro">${icone("etiqueta", 11)}${esc(p.centro_custo || "—")}</span></td>
    <td class="col-acoes"><button class="btn-icone" data-acao="editar-funcionario" data-id="${p.id}" title="Editar" aria-label="Editar ${esc(p.nome)}">${icone("editar", 16)}</button>
      <button class="btn-icone perigo" data-acao="excluir-funcionario" data-id="${p.id}" title="Excluir" aria-label="Excluir ${esc(p.nome)}">${icone("lixeira", 16)}</button></td></tr>`).join("")}</tbody></table></div>
    <div class="rh-rodape-tabela"><span class="sutil">${count(found.length, "pessoa", "pessoas")}. A diária é a da Prestação de Serviço: a que você digitou ou, sem ela, o salário ÷ 26 com 50% a mais.</span></div>`;
}

/** O que falta no cadastro. As férias em aberto são informadas na aba Férias. */
export const missingHtml = (p) => (p.falta_texto.length ? `<div class="sutil rh-falta">falta ${p.falta_texto.map((text, index) => (p.falta[index] === "ferias_desde"
  ? `<a href="${PAGE}?aba=ferias">${esc(text)}</a>` : esc(text))).join(", ")}</div>` : "");

// ------------------------------------------------------------------ formulário

export async function edit(person = null) {
  const centers = await carregarCentros().catch(() => []);
  const p = person || { centro_custo: "Pessoal" };
  const [now, before] = [currentPeriod(), shiftMonth(currentPeriod(), -1)].map(periodStart);
  const since = [[now, `neste período, desde ${dataBR(now)}`], [before, `no período anterior também, desde ${dataBR(before)}`], ["", "só daqui em diante: as horas já lançadas não mudam"]];
  const text = (name, label, { max = 80, wide = false, required = false, extra = "" } = {}) => `<div class="campo ${wide ? "col-2" : ""}"><label for="rh-c-${name}">${label}${required ? " *" : ""}</label>
    <input id="rh-c-${name}" name="${name}" class="input" maxlength="${max}" autocomplete="off" value="${esc(p[name] || "")}" ${extra}></div>`;
  const date = (name, label, hint = "") => `<div class="campo"><label for="rh-c-${name}">${label}</label><input id="rh-c-${name}" name="${name}" type="date" class="input" value="${p[name] || ""}">
    ${hint ? `<small class="sutil">${hint}</small>` : ""}</div>`;
  formModal({
    titulo: person ? `Editar ${person.nome}` : "Novo funcionário",
    tamanho: "lg",
    corpo: `<div class="grade-campos">
      ${text("nome", "Nome completo", { max: 120, wide: true, required: true, extra: person ? "" : "autofocus" })}
      ${text("cpf", "CPF", { max: 14, extra: `inputmode="numeric"` })}${text("cargo", "Função")}
      <div class="campo"><label for="rh-c-vinculo">Vínculo</label><select id="rh-c-vinculo" name="vinculo" class="input">${options(Object.keys(BONDS), p.vinculo || REGISTERED)}</select>
        <small class="sutil" data-vinculo></small></div>
      ${date("admissao", "Admissão")}${person ? date("desligamento", "Saída da empresa", "Só quando a pessoa sair.") : ""}
      ${moneyField("salario", "Salário do mês", numeroBR(p.salario))}
      ${moneyField("diaria_fixa", "Valor da diária", numeroBR(p.diaria_fixa), { hint: " " })}
      <div class="campo"><label for="rh-c-centro">Centro de custo</label><select id="rh-c-centro" name="centro_custo" class="input" data-centro-select data-vazio="Pessoal (padrão)">
        ${opcoesCentro(centers, p.centro_custo, { vazio: "Pessoal (padrão)" })}</select><small class="sutil">Onde o holerite entra em Gastos, a partir do próximo.</small></div>
      ${keyFields(p.pix_tipo, p.pix_chave)}
      </div>
      <div class="rh-recalcular" data-recalcular hidden><div class="campo"><label for="rh-c-desde">A diária nova vale</label>
        <select id="rh-c-desde" name="recalcular_desde" class="input">${options(since, now)}</select></div></div>
      <details class="rh-mais" ${p.departamento || p.codigo || p.observacoes || p.afastado_desde ? "open" : ""}><summary>Afastamento e outros dados</summary><div class="grade-campos">
        ${date("afastado_desde", "Afastamento: primeiro dia", "INSS ou licença. Nos meses inteiros fora, o holerite não é cobrado.")}
        ${date("afastado_ate", "Afastamento: último dia", "Em branco, enquanto não souber.")}
        ${text("departamento", "Departamento", { max: 60 })}${text("codigo", "Código na folha", { max: 20 })}
        ${text("empregador", "Empresa que registra", { max: 120 })}${text("empregador_cnpj", "CNPJ da empresa", { max: 20 })}
        ${text("observacoes", "Observações", { max: 500, wide: true })}</div></details>`,
    onReady: (form) => {
      const field = form.elements;
      const hint = field.diaria_fixa.closest(".campo").querySelector("small");
      const arrange = () => {
        const { salario } = amounts(form);
        hint.textContent = `Em branco, vale a conta: ${salario > 0 ? `${brl(dailyRate(salario))} (salário ÷ 26 + 50%)` : "salário ÷ 26 + 50%"}.`;
        form.querySelector("[data-recalcular]").hidden = !person || !dailyChanged(form, person);
        form.querySelector("[data-vinculo]").textContent = BONDS[field.vinculo.value];
      };
      form.addEventListener("input", arrange);
      arrange();
      watchKey(form);
      let center = p.centro_custo || "";
      field.centro_custo.addEventListener("change", async (e) => { center = await tratarNovoCentro(e.target, center); });
    },
    onSave: async (form) => {
      const body = read(form, person);
      const saved = person ? await api.patch(`${API}/${person.id}`, body) : await api.post(API, body);
      toast(person ? "Cadastro salvo." : `${saved.nome} está no cadastro.`, "ok");
      await view.redraw();
    },
  });
}

const amounts = (form) => ({ salario: parseValor(form.elements.salario.value), diaria_fixa: parseValor(form.elements.diaria_fixa.value) });
/** A mesma conta do servidor: salário ÷ 26, com 50% a mais. */
const dailyRate = (salary) => Math.round((Math.round(salary * 100) * 3) / 52) / 100;
const dailyChanged = (form, person) => {
  const { salario, diaria_fixa: agreed } = amounts(form);
  return (agreed || (salario ? dailyRate(salario) : null)) !== person.diaria;
};

function read(form, person) {
  const field = form.elements;
  const values = amounts(form);
  if (field.nome.value.trim().length < 3) throw new Error("Informe o nome completo.");
  if (Object.values(values).some(Number.isNaN)) throw new Error("Confira o salário e a diária. Use só números, como 1.234,56.");
  const texts = Object.fromEntries(["nome", "cpf", "cargo", "departamento", "codigo", "empregador", "empregador_cnpj", "observacoes", "centro_custo"]
    .map((name) => [name, field[name].value.trim()]));
  const dates = Object.fromEntries(["admissao", "afastado_desde", "afastado_ate"].map((name) => [name, field[name].value || null]));
  const body = { ...texts, ...values, ...dates, ...readKey(form), vinculo: field.vinculo.value };
  if (person) Object.assign(body, { desligamento: field.desligamento.value || null }, dailyChanged(form, person) ? { recalcular_desde: field.recalcular_desde.value || null } : {});
  return body;
}

export const actions = {
  "buscar-cadastro": (input) => {
    q = input.value;
    view.root.querySelector("#rh-cadastro").innerHTML = listHtml();
  },
  "mostrar-quem-saiu": (input) => {
    showLeft = input.checked;
    view.root.querySelector("#rh-cadastro").innerHTML = listHtml();
  },
  "atualizar-salarios": (button) => busy(button, async () => {
    const { alterados } = await api.post(`${API}/salarios`, { ids: button.dataset.ids.split(",").map(Number) });
    toast(`${count(alterados, "salário atualizado", "salários atualizados")} no cadastro.`, "ok");
    await view.redraw();
  }),
  "novo-funcionario": (button) => busy(button, () => edit()),
  "editar-funcionario": (button) => busy(button, () => edit(personOf(button.dataset.id))),
  "excluir-funcionario": async (button) => {
    const p = personOf(button.dataset.id);
    const ok = await confirmar({
      titulo: "Excluir do cadastro", perigo: true, textoConfirmar: "Excluir",
      mensagem: `${p.nome} sai do cadastro. Use só para cadastro feito por engano. Se a pessoa saiu da empresa, edite e informe a data de saída.`,
    });
    if (!ok) return;
    await busy(button, async () => {
      await api.del(`${API}/${p.id}`);
      toast(`${p.nome} saiu do cadastro.`, "ok");
      await view.redraw();
    });
  },
};
