// Funcionários · Feriados da cidade: a lista que muda os prazos de pagamento, o começo das férias e a Prestação de Serviço.
import { api } from "../../api.js";
import { icone } from "../../icons.js";
import { dataBR, esc, hojeISO, toast } from "../../ui.js";
import { API, busy, formModal, options, view, weekday } from "./state.js";

async function openHolidays() {
  const thisYear = Number(hojeISO().slice(0, 4));
  const years = Object.fromEntries((await Promise.all([thisYear, thisYear + 1].map((ano) => api.get(`${API}/feriados`, { ano })))).map((y) => [y.ano, y]));
  let year = hojeISO().slice(5, 7) === "12" ? thisYear + 1 : thisYear; // em dezembro o que interessa já é o ano que vem
  let city = years[year].da_cidade; // [{nome, quando}]: "MM-DD" todo ano, "AAAA-MM-DD" uma vez só, "pascoa+60" com a Páscoa

  const dayOf = ({ quando }) => {
    if (quando.startsWith("pascoa")) return years[year].moveis.find((m) => m.quando === quando)?.data;
    return quando.length === 5 ? `${year}-${quando}` : quando.startsWith(`${year}-`) ? quando : null;
  };
  const listHtml = () => {
    const national = years[year].feriados.filter((h) => !h.da_cidade);
    const taken = new Set(national.map((h) => h.data));
    const rows = [...national, ...city.map((h, index) => ({ ...h, data: dayOf(h), index })).filter((h) => h.data && !taken.has(h.data))];
    return rows.sort((a, b) => (a.data < b.data ? -1 : 1)).map((h) => `<tr><td data-rotulo="Dia">${dataBR(h.data)}<div class="sutil">${weekday(h.data)}</div></td>
      <td data-rotulo="Feriado">${esc(h.nome)}</td>
      <td data-rotulo="De onde é">${h.index === undefined ? "Nacional" : `Da cidade${h.quando.length === 10 && !h.quando.startsWith("pascoa") ? " · só neste ano" : ""}`}</td>
      <td class="col-acoes">${h.index === undefined ? "" : `<button type="button" class="btn-icone perigo" data-tirar="${h.index}" title="Tirar" aria-label="Tirar ${esc(h.nome)}">${icone("lixeira", 16)}</button>`}</td></tr>`).join("");
  };

  const paint = (form) => {
    form.querySelector("[data-lista]").innerHTML = listHtml();
    form.querySelector("[data-moveis]").innerHTML = years[year].moveis.map((m) => `<label><input type="checkbox" data-movel="${esc(m.quando)}"
      ${city.some((h) => h.quando === m.quando) ? "checked" : ""}> ${esc(m.nome)}: ${dataBR(m.data)}</label>`).join("");
  };

  formModal({
    titulo: "Feriados",
    tamanho: "lg",
    corpo: `<p class="sutil">Os nacionais o Fin Pro já sabe. Os da cidade e do estado ficam aqui. Eles mudam o último dia para pagar o salário, o dia em que as férias
        podem começar e os dias marcados na Prestação de Serviço. Todo mês de novembro, confira com o decreto da prefeitura.</p>
      <div class="campo"><label for="rh-fe-ano">Ano</label><select id="rh-fe-ano" class="input rh-curto">${options(Object.keys(years), year)}</select></div>
      <div class="tabela-wrap"><table class="tabela rh-sem-marcar"><thead><tr><th>Dia</th><th>Feriado</th><th>De onde é</th><th class="col-acoes">Ações</th></tr></thead><tbody data-lista></tbody></table></div>
      <fieldset class="rh-pagamento"><legend>Mudam de dia todo ano, com a Páscoa</legend><div class="linha-botoes" data-moveis></div></fieldset>
      <fieldset class="rh-pagamento"><legend>Acrescentar um feriado</legend>
        <label>Nome <input name="nome" class="input input-sm" maxlength="60" autocomplete="off"></label>
        <label>Dia <input name="dia" type="date" class="input input-sm"></label>
        <label><input name="todo_ano" type="checkbox" checked> Todo ano nesse dia</label>
        <button type="button" class="btn btn-sm" data-acrescentar>${icone("mais", 14)} Acrescentar</button></fieldset>`,
    onReady: (form) => {
      form.querySelector("#rh-fe-ano").addEventListener("change", (e) => { year = Number(e.target.value); paint(form); });
      form.addEventListener("click", (e) => {
        const remove = e.target.closest("[data-tirar]");
        if (remove) city = city.filter((_, index) => index !== Number(remove.dataset.tirar));
        else if (e.target.closest("[data-acrescentar]")) {
          try {
            add(form);
          } catch (erro) {
            toast(erro.message, "aviso");
            return;
          }
        } else return;
        paint(form);
      });
      form.addEventListener("change", (e) => {
        const when = e.target.dataset.movel;
        if (!when) return;
        city = city.filter((h) => h.quando !== when);
        if (e.target.checked) city = [...city, { nome: years[year].moveis.find((m) => m.quando === when).nome, quando: when }];
        paint(form);
      });
      paint(form);
    },
    onSave: async (form) => {
      if (form.elements.nome.value.trim() || form.elements.dia.value) { // digitou e não clicou em Acrescentar
        add(form);
        paint(form);
      }
      await api.put(`${API}/feriados`, { feriados: city });
      toast("Feriados salvos. Os prazos já foram refeitos.", "ok");
      await view.redraw();
    },
  });

  function add(form) {
    const { nome, dia, todo_ano: everyYear } = form.elements;
    if (nome.value.trim().length < 3) throw new Error("Escreva o nome do feriado.");
    if (!dia.value) throw new Error("Escolha o dia do feriado.");
    const quando = everyYear.checked ? dia.value.slice(5) : dia.value;
    if (city.some((h) => h.quando === quando)) throw new Error("Esse dia já está na lista.");
    city = [...city, { nome: nome.value.trim(), quando }];
    if (years[dia.value.slice(0, 4)]) form.querySelector("#rh-fe-ano").value = year = Number(dia.value.slice(0, 4));
    nome.value = dia.value = "";
  }
}

export const actions = { feriados: (button) => busy(button, openHolidays) };
