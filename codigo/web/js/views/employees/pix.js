// Funcionários · Pix: a chave de cada pessoa e a janela para pagar um holerite pelo aplicativo do banco. Nada daqui aparece em
// Pagamentos Pix, que todos os usuários veem.
import { api } from "../../api.js";
import { icone } from "../../icons.js";
import { brl, copiar, esc, hojeISO, toast } from "../../ui.js";
import { formatarChave, inferirTipo, TIPOS_CHAVE, validarChave } from "../pix/chaves.js";
import { API, busy, formModal, options, view } from "./state.js";

// ------------------------------------------------------------------ a chave, no cadastro e na janela do Pix

/** O tipo e a chave. `watchKey` acompanha o que é digitado e `readKey` devolve os dois para gravar. */
export const keyFields = (kind = "", key = "") => `<div class="campo"><label for="rh-pix-tipo">Tipo da chave Pix</label>
    <select id="rh-pix-tipo" name="pix_tipo" class="input">${options([["", "Sem chave"], ...Object.entries(TIPOS_CHAVE).map(([value, { rotulo }]) => [value, rotulo])], kind)}</select></div>
  <div class="campo"><label for="rh-pix-chave">Chave Pix</label><input id="rh-pix-chave" name="pix_chave" class="input" maxlength="77" autocomplete="off"
    spellcheck="false" value="${esc(formatarChave(kind, key))}"><small class="sutil" data-chave aria-live="polite"></small></div>`;

export function watchKey(form) {
  const { pix_tipo: kind, pix_chave: key } = form.elements;
  let chosen = Boolean(kind.value); // a pessoa escolheu o tipo: ele não muda sozinho enquanto ela digita
  const arrange = () => {
    if (!chosen) kind.value = inferirTipo(key.value) || "";
    key.placeholder = TIPOS_CHAVE[kind.value]?.placeholder || "";
    const { estado, texto } = key.value.trim() ? validarChave(kind.value, key.value) : { estado: "neutro", texto: "" };
    const hint = form.querySelector("[data-chave]");
    hint.textContent = texto;
    hint.classList.toggle("rh-falta", estado === "erro");
  };
  kind.addEventListener("change", () => {
    chosen = Boolean(kind.value);
    key.value = chosen ? formatarChave(kind.value, key.value) : "";
    arrange();
  });
  key.addEventListener("input", arrange);
  key.addEventListener("change", () => { key.value = formatarChave(kind.value, key.value.trim()); });
  arrange();
}

export function readKey(form) {
  const { pix_tipo: kind, pix_chave: key } = form.elements;
  const value = key.value.trim();
  const { estado, texto } = value ? validarChave(kind.value, value) : { estado: "ok" };
  if (estado !== "ok") throw new Error(`Confira a chave Pix. ${texto}.`);
  return { pix_tipo: value ? kind.value : "", pix_chave: value };
}

// ------------------------------------------------------------------ pagar um holerite

/** Abre o Pix do holerite. Sem a chave da pessoa, pede e guarda no cadastro antes. */
export const open = (button, payslip, describe) => busy(button, async () => {
  const pix = await api.get(`${API}/holerites/${payslip.id}/pix`);
  if (pix.chave) pay(payslip, describe, pix);
  else askKey(payslip, describe, pix.sugestao || {});
});

function askKey(payslip, describe, { tipo_chave: kind, chave: key }, title = `Chave Pix de ${payslip.funcionario}`) {
  formModal({
    titulo: title,
    corpo: `<p>${key ? "Esta é a chave do último Pix para a pessoa. Confira antes de salvar." : "A chave fica no cadastro. Você só precisa informar uma vez."}</p>
      <div class="grade-campos">${keyFields(kind, key)}</div>`,
    salvar: "Salvar e abrir o Pix",
    onReady: (form) => {
      watchKey(form);
      form.elements.pix_chave.focus();
    },
    onSave: async (form) => {
      const body = readKey(form);
      if (!body.pix_chave) throw new Error("Informe a chave Pix.");
      await api.patch(`${API}/${payslip.funcionario_id}`, body);
      setTimeout(() => open(null, payslip, describe)); // depois que esta janela fechar
    },
  });
}

function pay(payslip, describe, pix) {
  const { el, fechar } = formModal({
    titulo: `Pix para ${pix.recebedor}`,
    tamanho: "lg",
    corpo: `<div class="qr-pix">
      <img src="data:image/svg+xml,${encodeURIComponent(pix.qrcode)}" alt="QR code do Pix" width="220" height="220">
      <div class="qr-info">
        <div><span class="sutil">${esc(describe(payslip))}</span><strong>${brl(pix.valor)}</strong></div>
        <div><span class="sutil">Chave ${esc(TIPOS_CHAVE[pix.tipo_chave].rotulo)}</span><strong class="mono">${esc(pix.chave_formatada)}</strong></div>
        <div class="campo"><label for="rh-pix-codigo">Pix Copia e Cola</label><textarea id="rh-pix-codigo" class="input mono" readonly>${esc(pix.copia_e_cola)}</textarea></div>
        <div class="linha-botoes rh-pix-botoes"><button type="button" class="btn btn-primario" data-pix="codigo">${icone("copiar", 16)} Copiar código</button>
          <button type="button" class="btn" data-pix="chave">${icone("copiar", 16)} Copiar chave</button>
          <button type="button" class="btn btn-fantasma" data-pix="mudar">${icone("editar", 16)} Mudar a chave</button></div>
        <p class="sutil">No aplicativo do banco, confira o nome de quem vai receber antes de confirmar.</p>
        <div class="campo rh-curto"><label for="rh-pix-dia">Dia em que foi pago</label><input id="rh-pix-dia" name="data" type="date" class="input" max="${hojeISO()}" value="${hojeISO()}"></div>
      </div></div>`,
    salvar: "Já paguei",
    onSave: async (form) => {
      if (!form.elements.data.value) throw new Error("Informe o dia em que foi pago.");
      await api.post(`${API}/holerites/pagar`, { ids: [payslip.id], data: form.elements.data.value });
      toast("Holerite marcado como pago.", "ok");
      await view.redraw();
    },
  });
  el.querySelector("[data-pix=codigo]").focus();
  el.addEventListener("click", (e) => {
    const action = e.target.closest("[data-pix]")?.dataset.pix;
    if (action === "codigo") copiar(pix.copia_e_cola, "Pix Copia e Cola copiado");
    if (action === "chave") copiar(pix.chave, "Chave Pix copiada");
    if (action === "mudar") {
      fechar(false);
      askKey(payslip, describe, pix, `Mudar a chave Pix de ${payslip.funcionario}`);
    }
  });
}
