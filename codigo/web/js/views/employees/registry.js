// Funcionários · Cadastro: a lista de pessoas e o formulário (salário, valor da hora, admissão, saída e centro de custo).
import { api } from "../../api.js";
import { carregarCentros, opcoesCentro, tratarNovoCentro } from "../../centros.js";
import { icone } from "../../icons.js";
import { brl, confirmar, dataBR, esc, hojeISO, numeroBR, parseValor, toast } from "../../ui.js";
import { API, busy, cardLink, count, empty, FIXED, formModal, loadPeople, moneyField, PAGE, personOf, uploadButton, view } from "./state.js";

const BY_SALARY = "Salário";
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
  target.innerHTML = `
    <section class="card barra-filtros"><div class="filtros-linha">
      <label class="busca">${icone("busca", 16)}<input id="rh-busca-cadastro" class="input" type="search" value="${esc(q)}" autocomplete="off" placeholder="Buscar pelo nome, CPF ou função"
        aria-label="Buscar no cadastro" data-digitar="buscar-cadastro"></label>
      ${left ? `<label class="rh-marcar"><input type="checkbox" data-mudar="mostrar-quem-saiu" ${showLeft ? "checked" : ""}> Mostrar quem saiu (${left})</label>` : ""}
      <button class="btn btn-primario" data-acao="novo-funcionario">${icone("mais", 16)} Novo funcionário</button></div></section>
    <section class="card tabela-card" id="rh-cadastro">${listHtml()}</section>`;
}

function listHtml() {
  const wanted = simple(q);
  const found = view.people.filter((p) => (showLeft || p.situacao === "Ativo") && simple(`${p.nome} ${p.cpf} ${p.cargo}`).includes(wanted));
  if (!found.length) return empty("busca", "Ninguém encontrado", q ? `Nada com “${esc(q)}”.` : "Todos os cadastros são de pessoas que saíram.");
  return `<div class="tabela-wrap"><table class="tabela rh-sem-marcar"><thead><tr><th>Funcionário</th><th>Função</th><th>Admissão</th><th class="num">Salário</th><th class="num">Valor da hora</th>
    <th>Centro de custo</th><th class="col-acoes">Ações</th></tr></thead><tbody>${found.map((p) => `<tr class="${p.situacao === "Ativo" ? "" : "linha-cancelada"}">
    <td data-rotulo="Funcionário">${cardLink(p.id, p.nome)}<div class="sutil">${esc(p.cpf) || "sem CPF"}</div>${missingHtml(p)}</td>
    <td data-rotulo="Função">${esc(p.cargo)
      || `<button class="btn btn-sm btn-fantasma rh-informar" data-acao="editar-funcionario" data-id="${p.id}" aria-label="Informar a função de ${esc(p.nome)}">Informar</button>`}${p.departamento ? `<div class="sutil">${esc(p.departamento)}</div>` : ""}</td>
    <td data-rotulo="Admissão">${dataBR(p.admissao)}${p.desligamento ? `<div class="sutil">saída em ${dataBR(p.desligamento)}</div>` : ""}</td>
    <td class="num" data-rotulo="Salário">${brl(p.salario)}</td>
    <td class="num" data-rotulo="Valor da hora">${brl(p.valor_hora)}<div class="sutil">${p.tipo_hora === FIXED ? "valor fixo" : `salário ÷ ${numberText(p.horas_mes)}`}</div></td>
    <td data-rotulo="Centro de custo"><span class="tag-centro">${icone("etiqueta", 11)}${esc(p.centro_custo || "—")}</span></td>
    <td class="col-acoes"><button class="btn-icone" data-acao="editar-funcionario" data-id="${p.id}" title="Editar" aria-label="Editar ${esc(p.nome)}">${icone("editar", 16)}</button>
      <button class="btn-icone perigo" data-acao="excluir-funcionario" data-id="${p.id}" title="Excluir" aria-label="Excluir ${esc(p.nome)}">${icone("lixeira", 16)}</button></td></tr>`).join("")}</tbody></table></div>
    <div class="rh-rodape-tabela"><span class="sutil">${count(found.length, "pessoa", "pessoas")}. O salário vira valor da hora pela regra da lei: ÷ 220 até 15/12/2026, ÷ 210 desde 16/12/2026 e ÷ 200 a partir de
      16/12/2027. O Fin Pro troca sozinho em cada data.</span></div>`;
}

const numberText = (value) => String(value).replace(".", ",");
/** O que falta no cadastro. As férias em aberto são informadas na aba Férias. */
export const missingHtml = (p) => (p.falta_texto.length ? `<div class="sutil rh-falta">falta ${p.falta_texto.map((text, index) => (p.falta[index] === "ferias_desde"
  ? `<a href="${PAGE}?aba=ferias">${esc(text)}</a>` : esc(text))).join(", ")}</div>` : "");

// ------------------------------------------------------------------ formulário

export async function edit(person = null) {
  const centers = await carregarCentros().catch(() => []);
  const p = person || { tipo_hora: BY_SALARY, centro_custo: "Pessoal" };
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
      ${date("admissao", "Admissão")}${person ? date("desligamento", "Saída da empresa", "Só quando a pessoa sair.") : ""}
      ${moneyField("salario", "Salário do mês", numeroBR(p.salario))}
      <div class="campo"><label for="rh-c-tipo_hora">Valor da hora extra vem de</label><select id="rh-c-tipo_hora" name="tipo_hora" class="input">
        <option value="${BY_SALARY}" ${p.tipo_hora === FIXED ? "" : "selected"}>Salário do mês (conta da lei)</option><option value="${FIXED}" ${p.tipo_hora === FIXED ? "selected" : ""}>Valor fixo por hora</option></select></div>
      <div data-hora-fixa>${moneyField("hora_fixa", "Quanto vale a hora", numeroBR(p.hora_fixa), { hint: "Sem o adicional: ele entra em cada lançamento." })}</div>
      <div class="campo" data-jornada><label for="rh-c-jornada_semanal">Horas por semana no contrato</label><input id="rh-c-jornada_semanal" name="jornada_semanal" class="input" inputmode="decimal" maxlength="5"
        value="${esc(numberText(p.jornada_semanal ?? ""))}" placeholder="Em branco = o máximo da lei"><small class="sutil">Preencha só se for menor, como 36 ou 30.</small></div>
      <div class="campo"><label for="rh-c-centro">Centro de custo</label><select id="rh-c-centro" name="centro_custo" class="input" data-centro-select data-vazio="Pessoal (padrão)">
        ${opcoesCentro(centers, p.centro_custo, { vazio: "Pessoal (padrão)" })}</select><small class="sutil">Onde o holerite entra em Gastos, a partir do próximo.</small></div>
      </div>
      <div class="rh-recalcular" data-recalcular hidden><div class="campo"><label for="rh-c-desde">O valor novo vale para as horas extras desde</label>
        <input id="rh-c-desde" name="recalcular_desde" type="date" class="input" max="${hojeISO()}"><small class="sutil">Em branco, as horas já lançadas ficam com o valor antigo.</small></div></div>
      <details class="rh-mais" ${p.departamento || p.codigo || p.observacoes ? "open" : ""}><summary>Outros dados</summary><div class="grade-campos">
        ${text("departamento", "Departamento", { max: 60 })}${text("codigo", "Código na folha", { max: 20 })}
        ${text("empregador", "Empresa que registra", { max: 120 })}${text("empregador_cnpj", "CNPJ da empresa", { max: 20 })}
        ${text("observacoes", "Observações", { max: 500, wide: true })}</div></details>`,
    onReady: (form) => {
      const field = form.elements;
      const arrange = () => {
        const fixed = field.tipo_hora.value === FIXED;
        form.querySelector("[data-hora-fixa]").hidden = !fixed;
        form.querySelector("[data-jornada]").hidden = fixed;
        form.querySelector("[data-recalcular]").hidden = !person || !hourChanged(form, person);
      };
      form.addEventListener("input", arrange);
      arrange();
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

const amounts = (form) => ({
  salario: parseValor(form.elements.salario.value), hora_fixa: parseValor(form.elements.hora_fixa.value), jornada_semanal: parseValor(form.elements.jornada_semanal.value),
});
const hourChanged = (form, person) => form.elements.tipo_hora.value !== (person.tipo_hora || BY_SALARY)
  || Object.entries(amounts(form)).some(([name, value]) => (value || null) !== (person[name] || null));

function read(form, person) {
  const field = form.elements;
  const values = amounts(form);
  if (field.nome.value.trim().length < 3) throw new Error("Informe o nome completo.");
  if (Object.values(values).some(Number.isNaN)) throw new Error("Confira o salário, a hora e a jornada. Use só números, como 1.234,56.");
  if (field.tipo_hora.value === FIXED && !values.hora_fixa) throw new Error("Informe quanto vale a hora desta pessoa.");
  const texts = Object.fromEntries(["nome", "cpf", "cargo", "departamento", "codigo", "empregador", "empregador_cnpj", "observacoes", "centro_custo", "tipo_hora"]
    .map((name) => [name, field[name].value.trim()]));
  const body = { ...texts, ...values, admissao: field.admissao.value || null };
  if (person) Object.assign(body, { desligamento: field.desligamento.value || null }, hourChanged(form, person) ? { recalcular_desde: field.recalcular_desde.value || null } : {});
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
