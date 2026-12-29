"""API da aba Funcionários: cadastro, holerites, Prestação de Serviço, férias, 13º, vales, feriados e o resumo.

Tudo aqui exige a permissão "funcionarios" (veja ``acesso.permissao_da_rota``). Os holerites ficam numa pasta própria, que a
rota geral dos arquivos não abre. O registro do servidor recebe só os números dos cadastros, nunca nomes ou valores.
Os erros de ``EmployeeError`` viram resposta em ``main.py``.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Literal

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from .. import contexto as ctx
from ..employees import advances, holidays, overtime, overview, payments, payroll_check, payslips, receipts, registry, reports, vacation
from ..employees import labor_rules as rules
from ..employees.base import EmployeeError, as_day, get, month_name, valid_month
from ..employees.models import PAYMENT
from ..tarefas import ErroTarefa
from .comprovantes import _validar as validate_file
from .comum import XLSX, anexo, autor, erro
from .leitura import ler_upload

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/funcionarios", tags=["funcionarios"])


class Person(BaseModel):
    """Os dados da pessoa que também aparecem no holerite."""
    nome: str | None = Field(None, max_length=200)
    cpf: str | None = Field(None, max_length=20)
    codigo: str | None = Field(None, max_length=40)
    cargo: str | None = Field(None, max_length=200)
    departamento: str | None = Field(None, max_length=200)
    empregador: str | None = Field(None, max_length=300)
    empregador_cnpj: str | None = Field(None, max_length=30)
    admissao: date | None = None


class EmployeeInput(Person):
    vinculo: str | None = Field(None, max_length=20)
    desligamento: date | None = None
    afastado_desde: date | None = None
    afastado_ate: date | None = None
    salario: float | None = None
    diaria_fixa: float | None = None
    pix_tipo: Literal["cpf_cnpj", "celular", "email", "aleatoria", ""] | None = None
    pix_chave: str | None = Field(None, max_length=120)
    centro_custo: str | None = Field(None, max_length=200)
    ferias_desde: date | None = None
    observacoes: str | None = Field(None, max_length=1000)
    recalcular_desde: date | None = None  # as horas já lançadas a partir deste dia passam a valer a diária nova


class VacationInput(BaseModel):
    funcionario_id: int | None = None
    periodo_inicio: date | None = None
    data_inicio: date | None = None
    dias: int | None = Field(None, ge=0, le=30)
    dias_vendidos: int | None = Field(None, ge=0, le=10)
    faltas: int | None = Field(None, ge=0, le=366)
    observacoes: str | None = Field(None, max_length=500)


class AdvanceInput(BaseModel):
    funcionario_id: int | None = None
    data: date | None = None  # o dia em que o dinheiro foi entregue
    valor: float | None = None
    parcelas: int | None = None
    primeiro_mes: str | None = Field(None, max_length=7)  # AAAA-MM: o holerite do primeiro desconto
    quitado_em: date | None = None  # o que faltava foi acertado de outro jeito
    ja_lancado: bool | None = None  # o dinheiro já está em Pagamentos Pix ou no Caixa
    observacoes: str | None = Field(None, max_length=300)
    confirmado: bool = False  # a pessoa viu que é repetido e quis lançar mesmo assim


class NoticeInput(BaseModel):
    data: date | None = None  # o dia em que o aviso de férias foi entregue


class PayslipItem(BaseModel):
    descricao: str = Field("", max_length=200)
    referencia: str | None = Field(None, max_length=60)
    vencimento: float | None = None
    desconto: float | None = None


class PayslipFields(BaseModel):
    funcionario_id: int | None = None
    competencia: str | None = Field(None, max_length=7)
    tipo: str | None = Field(None, max_length=30)
    parcela: str | None = Field(None, max_length=30)
    valor: float | None = None
    proventos: float | None = None
    descontos: float | None = None
    salario_base: float | None = None
    inss: float | None = None
    irrf: float | None = None
    fgts: float | None = None
    observacoes: str | None = Field(None, max_length=1000)
    pago: bool = False
    data: date | None = None  # o dia em que foi pago ou, se ainda não foi, em que vai ser
    confirmado: bool = False  # a pessoa viu que é repetido e quis guardar mesmo assim


class PayslipChange(PayslipFields):
    centro_custo: str | None = Field(None, max_length=200)


class PayslipDraft(PayslipFields):
    """Um holerite lido e conferido na tela."""
    rascunho: str = Field(..., max_length=40)
    recebido: str | None = Field(None, max_length=40)  # o arquivo chegou por e-mail ou Telegram: sai da espera ao guardar
    itens: list[PayslipItem] = Field(default_factory=list, max_length=100)
    novo: Person | None = None  # quem ainda não está no cadastro
    lido: Person | None = None  # o que o holerite traz para completar um cadastro que já existe
    atualizar_salario: bool = False
    ferias: VacationInput | None = None
    substitui: int | None = None
    assinado: bool = False  # o arquivo é o holerite já assinado pela pessoa


class PayslipBatch(BaseModel):
    holerites: list[PayslipDraft] = Field(..., max_length=600)
    descartados: list[str] = Field(default_factory=list, max_length=600)


class Drafts(BaseModel):
    rascunhos: list[str] = Field(..., max_length=600)


class ReceiptMatch(BaseModel):
    """O comprovante que esperava e o holerite que ele pagou."""
    id: str = Field(..., max_length=40)
    holerite_id: int


class ReceiptBatch(BaseModel):
    comprovantes: list[ReceiptMatch] = Field(..., min_length=1, max_length=300)


class Chosen(BaseModel):
    """Os holerites (ou as pessoas) marcados na tela."""
    ids: list[int] = Field(..., min_length=1, max_length=1000)


class PayInput(Chosen):
    data: date


class KindInput(Chosen):
    """O que muda em todos os marcados. O que não vier fica como está."""
    tipo: str | None = Field(None, max_length=30)
    parcela: str | None = Field(None, max_length=30)
    competencia: str | None = Field(None, max_length=7)
    confirmado: bool = False


class ServiceCell(BaseModel):
    """As horas de uma pessoa num dia da planilha da Prestação de Serviço."""
    funcionario_id: int
    data: date
    minutos: int
    antes: int  # o que a tela mostrava, para ninguém gravar por cima do que outra pessoa mudou
    observacoes: str | None = Field(None, max_length=500)
    adicional: Literal[50, 100] | None = None


class ServiceDaily(BaseModel):
    funcionario_id: int
    diaria: float


class ServiceSheet(BaseModel):
    """O que mudou na planilha de um período."""
    mes: str = Field(..., max_length=7)
    celulas: list[ServiceCell] = Field(default_factory=list, max_length=5000)
    diarias: list[ServiceDaily] = Field(default_factory=list, max_length=500)


class Holiday(BaseModel):
    nome: str = Field("", max_length=200)
    quando: str = Field("", max_length=12)  # "MM-DD" todo ano, "AAAA-MM-DD" uma vez só, "pascoa+60"


class HolidayList(BaseModel):
    feriados: list[Holiday] = Field(..., max_length=100)


class ServicePaid(BaseModel):
    mes: str = Field(..., max_length=7)
    funcionarios: list[int] = Field(..., min_length=1, max_length=500)
    data: date


def _period(value: str) -> str:
    """O período da Prestação de Serviço (o mês em que ele fecha) ou, sem ele, o que está aberto."""
    return valid_month(value) or rules.period_of(date.today())


def _chosen_period(value: str) -> str:
    """O período em que se vai gravar: aqui não se supõe qual é."""
    if not valid_month(value):
        raise erro(422, "mes_invalido", "Escolha o período da Prestação de Serviço.")
    return value


def _open(path, kind: str, name: str) -> FileResponse:
    return FileResponse(path, media_type=kind, filename=name, content_disposition_type="inline", headers={"Cache-Control": "private, no-store"})


def _pdf(content: bytes, name: str) -> Response:
    return Response(content, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{name}"', "Cache-Control": "private, no-store"})


# --------------------------------------------------------------------------- resumo e cadastro


@router.get("/resumo")
def summary():
    return overview.overview()


@router.get("")
def list_employees():
    return {"funcionarios": registry.employees(), "reajustes": payslips.raises()}


@router.post("", status_code=201)
def create_employee(data: EmployeeInput, request: Request):
    employee = registry.save(data.model_dump(exclude_unset=True, exclude={"recalcular_desde"}), autor(request))
    log.info("Funcionário %s cadastrado (%s)", employee["id"], autor(request))
    return employee


@router.post("/salarios")
def update_salaries(data: Chosen, request: Request):
    """Passa para o cadastro o salário do último holerite das pessoas escolhidas."""
    changed = payslips.apply_raises(data.ids, autor(request))
    log.info("Salário de %d funcionário(s) atualizado pelo holerite (%s)", changed, autor(request))
    return {"alterados": changed}


@router.get("/{id_:int}")
def employee_card(id_: int):
    return overview.card(id_)


@router.patch("/{id_:int}")
def change_employee(id_: int, data: EmployeeInput, request: Request):
    employee = registry.save(data.model_dump(exclude_unset=True, exclude={"recalcular_desde"}), autor(request), id_, data.recalcular_desde)
    log.info("Cadastro do funcionário %s alterado (%s)", id_, autor(request))
    return employee


@router.delete("/{id_:int}", status_code=204)
def delete_employee(id_: int, request: Request):
    registry.delete(id_, autor(request))
    log.info("Funcionário %s excluído (%s)", id_, autor(request))
    return Response(status_code=204)


# --------------------------------------------------------------------------- holerites


def _read(data: bytes, name: str, user: str) -> dict:
    """Lê o arquivo em segundo plano (um PDF com muitas pessoas demora). Nada é guardado na lista ainda."""
    def run(on_progress):
        try:
            return receipts.read_upload(data, name, user, on_progress)
        except EmployeeError as exc:
            raise ErroTarefa(exc.codigo, str(exc)) from exc

    return ctx.tarefas.criar("holerites", run, restrita=True).para_dict()


@router.post("/holerites/ler", status_code=202)
def read_payslips(request: Request, arquivo: UploadFile = File(...)):
    return _read(ler_upload(arquivo), arquivo.filename or "holerite", autor(request))


@router.post("/holerites/recebidos/{id_}/ler", status_code=202)
def read_received(id_: str, request: Request):
    """O holerite que chegou por e-mail ou Telegram segue o mesmo caminho do que é enviado aqui: leitura e conferência."""
    item = next((i for i in payslips.received() if i["id"] == id_ and not i["comprovante"]), None)
    path = ctx.holerites.caminho_original(item["arquivo_id"]) if item else None
    if path is None:
        raise erro(404, "arquivo_nao_encontrado", "Este arquivo não está mais aqui. Ele já foi guardado ou descartado.")
    return _read(path.read_bytes(), item["nome_arquivo"], autor(request))


@router.post("/holerites/recebidos/descartar")
def discard_received(data: Drafts):
    return {"descartados": ctx.caixa_entrada.concluir_holerites(set(data.rascunhos), "descartado")}


@router.post("/holerites/recebidos/registrar")
def settle_received(data: ReceiptBatch, request: Request):
    """Os comprovantes que esperavam dão baixa nos holerites que a pessoa confirmou."""
    paid = receipts.settle({r.id: r.holerite_id for r in data.comprovantes}, autor(request))
    log.info("%d holerite(s) com baixa pelo comprovante (%s)", len(paid), autor(request))
    return {"holerites": paid}


@router.post("/holerites/recebidos/{id_}/devolver", status_code=204)
def give_back_received(id_: str):
    """O comprovante não era de um funcionário: volta para Recebidos, em Ler boletos."""
    receipts.give_back(id_)
    return Response(status_code=204)


@router.get("/holerites/ler/{task_id}")
def reading_progress(task_id: str):
    task = ctx.tarefas.obter(task_id)
    if task is None or not task.restrita:
        raise erro(404, "tarefa_nao_encontrada", "Leitura não encontrada. Envie o arquivo novamente.")
    return task.para_dict()


@router.get("/holerites/rascunhos/{draft_id}")
def open_draft(draft_id: str):
    """O holerite que está sendo conferido, para comparar com o que foi lido."""
    found = ctx.holerites.visualizacao(draft_id)
    if found is None:
        raise erro(404, "arquivo_nao_encontrado", "Arquivo não encontrado. Envie-o novamente.")
    return _open(*found)


@router.post("/holerites/descartar")
def discard_drafts(data: Drafts):
    return {"apagados": payslips.forget_drafts(data.rascunhos)}


@router.get("/holerites")
def list_payslips(mes: str = "", ano: str = "", tipo: str = "", funcionario_id: int | None = None, status: str = "", q: str = "",
                  parcela: str = ""):
    whole = valid_month(mes) and tipo in ("", PAYMENT) and not (funcionario_id or q)  # a folha do mês inteira, para comparar com a anterior
    return {**payslips.search(valid_month(mes), ano if ano.isdigit() and len(ano) == 4 else "", tipo, funcionario_id, status, q, parcela),
            "recebidos": receipts.received(), "mudancas": payroll_check.of_month(valid_month(mes)) if whole else None}


@router.post("/holerites", status_code=201)
def save_payslips(data: PayslipBatch, request: Request):
    result = payslips.save_batch([p.model_dump() for p in data.holerites], data.descartados, autor(request))
    ctx.caixa_entrada.concluir_holerites({p.recebido for p in data.holerites if p.recebido}, "lancado")
    log.info("%d holerite(s) guardado(s), %d funcionário(s) novo(s) (%s)", len(result["guardados"]), result["novos_funcionarios"], autor(request))
    return result


@router.post("/holerites/pagar")
def pay_payslips(data: PayInput, request: Request):
    result = payslips.pay(data.ids, data.data, autor(request))
    log.info("%d holerite(s) marcado(s) como pago(s) (%s)", result["pagos"], autor(request))
    return result


@router.post("/holerites/tipo")
def reclassify_payslips(data: KindInput, request: Request):
    changed = payslips.reclassify(data.ids, data.model_dump(exclude_unset=True, exclude={"ids"}), autor(request))
    log.info("%d holerite(s) com o tipo, a parcela ou o mês alterado (%s)", changed, autor(request))
    return {"alterados": changed}


@router.post("/holerites/excluir")
def delete_payslips(data: Chosen, request: Request):
    deleted = payslips.delete(data.ids, autor(request))
    log.info("%d holerite(s) excluído(s) (%s)", deleted, autor(request))
    return {"excluidos": deleted}


@router.get("/holerites/exportar")
def export_payslips(mes: str = "", ano: str = "", tipo: str = "", funcionario_id: int | None = None, status: str = "", q: str = "",
                    parcela: str = ""):
    found = list_payslips(mes, ano, tipo, funcionario_id, status, q, parcela)["holerites"]
    person = get(funcionario_id, "funcionarios")["nome"] if funcionario_id else ""
    parts = [month_name(valid_month(mes)) or ano or "Todos os meses", tipo, parcela, person, status, f'busca "{q}"' if q else ""]
    name = f"holerites-{valid_month(mes) or ano or 'todos'}.xlsx"
    return anexo(reports.payslips_xlsx(found, " · ".join(part for part in parts if part)), XLSX, name)


@router.patch("/holerites/{id_:int}")
def change_payslip(id_: int, data: PayslipChange, request: Request):
    payslip = payslips.update(id_, data.model_dump(exclude_unset=True), autor(request))
    log.info("Holerite %s alterado (%s)", id_, autor(request))
    return payslip


@router.get("/holerites/{id_:int}/pix")
def payslip_pix(id_: int):
    """O recebedor, a chave, o valor e o QR code, para pagar o holerite no aplicativo do banco."""
    return payments.pix_of(id_)


@router.get("/holerites/{id_:int}/{campo}")
def open_payslip_file(id_: int, campo: Literal["arquivo", "comprovante", "assinado"]):
    return _open(*payslips.file_of(id_, campo))


@router.post("/holerites/{id_:int}/comprovante")
def attach_receipt(id_: int, request: Request, arquivo: UploadFile = File(...)):
    data = ler_upload(arquivo)
    validate_file(data)
    payslip = receipts.attach(id_, data, arquivo.filename or "", autor(request))
    log.info("Comprovante anexado ao holerite %s (%s)", id_, autor(request))
    return payslip


@router.post("/holerites/{id_:int}/assinado")
def attach_signed(id_: int, request: Request, arquivo: UploadFile = File(...)):
    data = ler_upload(arquivo)
    validate_file(data)
    payslip = payslips.sign(id_, data, arquivo.filename or "", autor(request))
    log.info("Holerite %s assinado guardado (%s)", id_, autor(request))
    return payslip


@router.delete("/holerites/{id_:int}/{campo}")
def detach_payslip_file(id_: int, campo: Literal["comprovante", "assinado"], request: Request):
    payslip = payslips.detach(id_, campo, autor(request))
    log.info("Tirado do holerite %s: %s (%s)", id_, campo, autor(request))
    return payslip


# --------------------------------------------------------------------------- Prestação de Serviço


@router.get("/horas")
def services(mes: str = ""):
    return overtime.of_period(_period(mes))


@router.post("/horas", status_code=204)
def save_services(data: ServiceSheet, request: Request):
    overtime.save(_chosen_period(data.mes), [cell.model_dump() for cell in data.celulas], [item.model_dump() for item in data.diarias],
                  autor(request))
    log.info("Prestação de Serviço: %d célula(s) e %d diária(s) gravadas (%s)", len(data.celulas), len(data.diarias), autor(request))
    return Response(status_code=204)


@router.get("/horas/exportar")
def export_services(mes: str = ""):
    period = _period(mes)
    return anexo(reports.service_xlsx(overtime.of_period(period)), XLSX, f"prestacao-de-servico-{period}.xlsx")


@router.get("/horas/recibo")
def service_receipt(mes: str = "", funcionario_id: int | None = None):
    """O recibo de uma pessoa ou, sem ela, o de todas do período (uma folha para cada uma)."""
    period = _period(mes)
    data, people = overtime.of_period(period, funcionario_id), registry.by_id()
    if not data["pessoas"]:
        raise erro(404, "sem_horas", "Não há horas lançadas neste período.")
    return _pdf(reports.service_pdf(data, [people[p["funcionario_id"]] for p in data["pessoas"]]),
                f"prestacao-de-servico-{period}{f'-{funcionario_id}' if funcionario_id else ''}.pdf")


@router.post("/horas/pagar", status_code=201)
def mark_services_paid(data: ServicePaid, request: Request):
    result = overtime.mark_paid(_chosen_period(data.mes), data.funcionarios, data.data, autor(request))
    log.info("%d recibo(s) de Prestação de Serviço guardado(s) (%s)", len(result["guardados"]), autor(request))
    return result


# --------------------------------------------------------------------------- férias e 13º


@router.get("/ferias")
def vacations():
    return vacation.overview()


@router.post("/ferias/conferir")
def check_vacation(data: VacationInput, id: int | None = None):  # noqa: A002 - é o nome do parâmetro na URL
    """Só confere e calcula (avisos, volta ao trabalho e estimativa). Não grava nada."""
    return vacation.save(data.model_dump(exclude_unset=True), "", id, only_check=True)


@router.post("/ferias", status_code=201)
def schedule_vacation(data: VacationInput, request: Request):
    result = vacation.save(data.model_dump(exclude_unset=True), autor(request))
    log.info("Férias %s marcadas (%s)", result["ferias"]["id"], autor(request))
    return result


@router.patch("/ferias/{id_:int}")
def change_vacation(id_: int, data: VacationInput, request: Request):
    result = vacation.save(data.model_dump(exclude_unset=True, exclude={"funcionario_id"}), autor(request), id_)
    log.info("Férias %s alteradas (%s)", id_, autor(request))
    return result


@router.post("/ferias/{id_:int}/aviso")
def give_vacation_notice(id_: int, data: NoticeInput, request: Request):
    """Marca o dia em que a pessoa recebeu (e assinou) o aviso de férias."""
    found = vacation.notice_given(id_, data.data, autor(request))
    log.info("Aviso das férias %s %s (%s)", id_, "entregue" if data.data else "ainda não entregue", autor(request))
    return found


@router.delete("/ferias/{id_:int}", status_code=204)
def delete_vacation(id_: int, request: Request):
    vacation.delete(id_, autor(request))
    log.info("Férias %s excluídas (%s)", id_, autor(request))
    return Response(status_code=204)


@router.get("/ferias/{id_:int}/aviso")
def vacation_notice(id_: int):
    """O aviso de férias em PDF, para a pessoa assinar."""
    found = get(id_, "ferias")
    employee = get(found["funcionario_id"], "funcionarios")
    return _pdf(reports.vacation_notice_pdf(employee, found, vacation.pay_until(as_day(found["data_inicio"]))), f"aviso-de-ferias-{id_}.pdf")


@router.get("/decimo")
def thirteenth(ano: int | None = None):
    year = ano if ano and 2000 <= ano <= date.today().year + 1 else date.today().year
    return overview.thirteenth(year)


# --------------------------------------------------------------------------- vales e empréstimos


@router.get("/vales")
def list_advances():
    found = advances.listing()
    return {**found, "proxima_folha": advances.next_payroll(found["vales"])}


@router.post("/vales", status_code=201)
def create_advance(data: AdvanceInput, request: Request):
    saved = advances.save(data.model_dump(exclude_unset=True), autor(request))
    log.info("Vale lançado (nº %s)", saved["id"])
    return saved


@router.patch("/vales/{id_:int}")
def update_advance(id_: int, data: AdvanceInput, request: Request):
    saved = advances.save(data.model_dump(exclude_unset=True), autor(request), id_)
    log.info("Vale alterado (nº %s)", id_)
    return saved


@router.delete("/vales/{id_:int}", status_code=204)
def delete_advance(id_: int, request: Request):
    advances.delete(id_, autor(request))
    log.info("Vale excluído (nº %s)", id_)
    return Response(status_code=204)


# --------------------------------------------------------------------------- feriados


@router.get("/feriados")
def list_holidays(ano: int | None = None):
    year = ano or date.today().year
    if not 2020 <= year <= 2100:
        raise EmployeeError(422, "ano_invalido", "Ano inválido.")
    return holidays.of_year(year)


@router.put("/feriados")
def save_holidays(data: HolidayList, request: Request):
    holidays.save([item.model_dump() for item in data.feriados])
    log.info("Feriados da cidade mudados por %s: agora são %d", autor(request), len(data.feriados))
    return holidays.of_year(date.today().year)
