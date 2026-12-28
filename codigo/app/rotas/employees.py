"""API da aba Funcionários: cadastro, holerites, horas extras, férias, 13º e o resumo.

Tudo aqui exige a permissão "funcionarios" (veja ``acesso.permissao_da_rota``). Os holerites ficam numa pasta própria, que a
rota geral dos arquivos não abre. O registro do servidor recebe só os números dos cadastros, nunca nomes ou valores.
Os erros de ``EmployeeError`` viram resposta em ``main.py``.
"""

from __future__ import annotations

import logging
from datetime import date

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from .. import contexto as ctx
from ..employees import overtime, overview, payslips, registry, reports, vacation
from ..employees import labor_rules as rules
from ..employees.base import EmployeeError, as_day, get, month_name, valid_month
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
    desligamento: date | None = None
    salario: float | None = None
    tipo_hora: str | None = Field(None, max_length=20)
    hora_fixa: float | None = None
    jornada_semanal: float | None = None
    centro_custo: str | None = Field(None, max_length=200)
    ferias_desde: date | None = None
    observacoes: str | None = Field(None, max_length=1000)
    recalcular_desde: date | None = None  # as horas já lançadas a partir deste dia passam a valer o salário novo


class VacationInput(BaseModel):
    funcionario_id: int | None = None
    periodo_inicio: date | None = None
    data_inicio: date | None = None
    dias: int | None = Field(None, ge=0, le=30)
    dias_vendidos: int | None = Field(None, ge=0, le=10)
    faltas: int | None = Field(None, ge=0, le=366)
    observacoes: str | None = Field(None, max_length=500)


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
    itens: list[PayslipItem] = Field(default_factory=list, max_length=100)
    novo: Person | None = None  # quem ainda não está no cadastro
    lido: Person | None = None  # o que o holerite traz para completar um cadastro que já existe
    atualizar_salario: bool = False
    ferias: VacationInput | None = None
    substitui: int | None = None


class PayslipBatch(BaseModel):
    holerites: list[PayslipDraft] = Field(..., max_length=600)
    descartados: list[str] = Field(default_factory=list, max_length=600)


class Drafts(BaseModel):
    rascunhos: list[str] = Field(..., max_length=600)


class PayInput(BaseModel):
    ids: list[int] = Field(..., min_length=1, max_length=1000)
    data: date


class HourLine(BaseModel):
    id: int | None = None
    funcionario_id: int | None = None
    minutos: int | None = None
    adicional: float | None = None
    observacoes: str | None = Field(None, max_length=500)


class DayInput(BaseModel):
    data: date
    linhas: list[HourLine] = Field(default_factory=list, max_length=500)
    excluir: list[int] = Field(default_factory=list, max_length=500)
    confirmado: bool = False


class HourChange(BaseModel):
    data: date | None = None
    minutos: int | None = None
    adicional: float | None = None
    observacoes: str | None = Field(None, max_length=500)
    confirmado: bool = False


class HoursAsPayslip(BaseModel):
    mes: str = Field(..., max_length=7)
    funcionarios: list[int] = Field(..., min_length=1, max_length=500)
    descanso: bool = True
    pago: bool = False
    data: date | None = None


def _month(value: str) -> str:
    """O mês pedido ou, sem ele, o atual."""
    return valid_month(value) or f"{date.today():%Y-%m}"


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
    return {"funcionarios": registry.employees()}


@router.post("", status_code=201)
def create_employee(data: EmployeeInput, request: Request):
    employee = registry.save(data.model_dump(exclude_unset=True, exclude={"recalcular_desde"}), autor(request))
    log.info("Funcionário %s cadastrado (%s)", employee["id"], autor(request))
    return employee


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


@router.post("/holerites/ler", status_code=202)
def read_payslips(arquivo: UploadFile = File(...)):
    """Lê o arquivo em segundo plano (um PDF com muitas pessoas demora). Nada é guardado na lista ainda."""
    data, name = ler_upload(arquivo), arquivo.filename or "holerite"

    def run(on_progress):
        try:
            return payslips.read_file(data, name, on_progress)
        except EmployeeError as exc:
            raise ErroTarefa(exc.codigo, str(exc)) from exc

    return ctx.tarefas.criar("holerites", run, restrita=True).para_dict()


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
def list_payslips(mes: str = "", ano: str = "", tipo: str = "", funcionario_id: int | None = None, status: str = "", q: str = ""):
    return payslips.search(valid_month(mes), ano if ano.isdigit() and len(ano) == 4 else "", tipo, funcionario_id, status, q)


@router.post("/holerites", status_code=201)
def save_payslips(data: PayslipBatch, request: Request):
    result = payslips.save_batch([p.model_dump() for p in data.holerites], data.descartados, autor(request))
    log.info("%d holerite(s) guardado(s), %d funcionário(s) novo(s) (%s)", len(result["guardados"]), result["novos_funcionarios"], autor(request))
    return result


@router.post("/holerites/pagar")
def pay_payslips(data: PayInput, request: Request):
    result = payslips.pay(data.ids, data.data, autor(request))
    log.info("%d holerite(s) marcado(s) como pago(s) (%s)", result["pagos"], autor(request))
    return result


@router.get("/holerites/exportar")
def export_payslips(mes: str = "", ano: str = "", tipo: str = "", funcionario_id: int | None = None, status: str = "", q: str = ""):
    found = list_payslips(mes, ano, tipo, funcionario_id, status, q)["holerites"]
    person = get(funcionario_id, "funcionarios")["nome"] if funcionario_id else ""
    parts = [month_name(valid_month(mes)) or ano or "Todos os meses", tipo, person, status, f'busca "{q}"' if q else ""]
    name = f"holerites-{valid_month(mes) or ano or 'todos'}.xlsx"
    return anexo(reports.payslips_xlsx(found, " · ".join(part for part in parts if part)), XLSX, name)


@router.patch("/holerites/{id_:int}")
def change_payslip(id_: int, data: PayslipChange, request: Request):
    payslip = payslips.update(id_, data.model_dump(exclude_unset=True), autor(request))
    log.info("Holerite %s alterado (%s)", id_, autor(request))
    return payslip


@router.delete("/holerites/{id_:int}", status_code=204)
def delete_payslip(id_: int, request: Request):
    payslips.delete(id_, autor(request))
    log.info("Holerite %s excluído (%s)", id_, autor(request))
    return Response(status_code=204)


@router.get("/holerites/{id_:int}/arquivo")
def open_payslip(id_: int):
    return _open(*payslips.file_of(id_, "arquivo"))


@router.get("/holerites/{id_:int}/comprovante")
def open_receipt(id_: int):
    return _open(*payslips.file_of(id_, "comprovante"))


@router.post("/holerites/{id_:int}/comprovante")
def attach_receipt(id_: int, request: Request, arquivo: UploadFile = File(...)):
    data = ler_upload(arquivo)
    validate_file(data)
    payslip = payslips.attach(id_, data, arquivo.filename or "", autor(request))
    log.info("Comprovante anexado ao holerite %s (%s)", id_, autor(request))
    return payslip


@router.delete("/holerites/{id_:int}/comprovante")
def detach_receipt(id_: int, request: Request):
    payslip = payslips.detach(id_, autor(request))
    log.info("Comprovante tirado do holerite %s (%s)", id_, autor(request))
    return payslip


# --------------------------------------------------------------------------- horas extras


@router.get("/horas")
def hours_of_month(mes: str = "", funcionario_id: int | None = None):
    return overtime.of_month(_month(mes), funcionario_id)


@router.get("/horas/dia")
def hours_of_day(data: date):
    return overtime.of_day(data)


@router.post("/horas")
def save_hours(data: DayInput, request: Request):
    result = overtime.save_day(data.data, [line.model_dump() for line in data.linhas], data.excluir, autor(request), data.confirmado)
    log.info("Horas extras de %s: %d gravada(s), %d excluída(s) (%s)", data.data, result["gravados"], result["excluidos"], autor(request))
    return result


@router.get("/horas/exportar")
def export_hours(mes: str = ""):
    month = _month(mes)
    return anexo(reports.overtime_xlsx(overtime.of_month(month)), XLSX, f"horas-extras-{month}.xlsx")


@router.get("/horas/demonstrativo")
def hours_statement(funcionario_id: int, mes: str = "", descanso: bool = True):
    month, employee = _month(mes), get(funcionario_id, "funcionarios")
    data = overtime.of_month(month, funcionario_id)
    if not data["pessoas"]:
        raise erro(404, "sem_horas", "Não há horas extras desta pessoa neste mês.")
    return _pdf(reports.overtime_pdf(data, employee, descanso), f"horas-extras-{month}-{funcionario_id}.pdf")


@router.post("/horas/holerite", status_code=201)
def hours_as_payslips(data: HoursAsPayslip, request: Request):
    if not valid_month(data.mes):
        raise erro(422, "mes_invalido", "Escolha o mês das horas extras.")
    result = overtime.save_as_payslips(data.mes, data.funcionarios, data.model_dump(), data.descanso, autor(request))
    log.info("%d holerite(s) de horas extras guardado(s) (%s)", len(result["guardados"]), autor(request))
    return result


@router.patch("/horas/{id_:int}")
def change_hours(id_: int, data: HourChange, request: Request):
    entry = overtime.update(id_, data.model_dump(exclude_unset=True), autor(request))
    log.info("Lançamento de horas %s alterado (%s)", id_, autor(request))
    return entry


@router.delete("/horas/{id_:int}", status_code=204)
def delete_hours(id_: int, request: Request):
    overtime.delete(id_, autor(request))
    log.info("Lançamento de horas %s excluído (%s)", id_, autor(request))
    return Response(status_code=204)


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


@router.get("/regras")
def labor_rules():
    """As regras em vigor hoje, para a tela explicar as contas."""
    today = date.today()
    return {"horas_semana": rules.weekly_limit(today), "horas_mes": rules.monthly_hours(None, today),
            "mudancas": [{"desde": since, "horas_semana": hours, "horas_mes": hours * 5} for since, hours in rules.WEEKLY_LIMITS if since > date.min]}
