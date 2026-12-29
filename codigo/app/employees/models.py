"""Abas do banco dos funcionários (cadastro, holerites, horas da Prestação de Serviço, férias e vales).

Mesma estrutura das outras partes do sistema: banco SQLite, planilha Excel gerada sozinha (``dados/funcionarios.xlsx``),
histórico de quem fez cada alteração e backup diário.
"""

from __future__ import annotations

from ..planilha import CAMPOS_AUTORIA, CAMPOS_COMPROVANTE, Coluna, DefinicaoAba

MONEY = '"R$" #,##0.00'
DAY = "dd/mm/yyyy"
MOMENT = "dd/mm/yyyy hh:mm"

# OVERTIME: as horas a mais, que a empresa paga por diária e chama de Prestação de Serviço
PAYMENT, VACATION, THIRTEENTH, OVERTIME = "Pagamento", "Férias", "13º salário", "Prestação de Serviço"
ADVANCE, TERMINATION = "Adiantamento", "Rescisão"
LOAN = "Vale"  # o dinheiro adiantado sem holerite, lançado à mão (veja advances.py)
PAYSLIP_TYPES = (PAYMENT, VACATION, THIRTEENTH, OVERTIME, ADVANCE, TERMINATION)
INSTALLMENTS = ("1ª parcela", "2ª parcela", "Parcela única")  # só no 13º
PENDING, PAID = "Pendente", "Pago"
UNSIGNED = "Falta assinar"  # não é uma situação guardada: é o filtro dos pagos sem o holerite assinado
# O vínculo com a empresa e o que ele dá: holerite todo mês, férias e 13º. No estagiário, as férias são o recesso (Lei 11.788/2008)
REGISTERED, INTERN = "Registrado", "Estagiário"
BONDS = {REGISTERED: (PAYMENT, VACATION, THIRTEENTH), "Diarista": (), INTERN: (PAYMENT, VACATION), "Prestador": (), "Sócio": (PAYMENT,)}
DEFAULT_CENTER = "Pessoal"
SERVICE_CENTER = "Prestação de Serviço"  # separado dos salários

EMPLOYEE_COLUMNS: list[Coluna] = [
    Coluna("id", "ID", 7, "0"),
    Coluna("nome", "Funcionário", 38),
    Coluna("cpf", "CPF", 16, "@"),
    Coluna("codigo", "Código", 10, "@"),
    Coluna("cargo", "Função", 26),
    Coluna("vinculo", "Vínculo", 14),  # vazio = registrado
    Coluna("departamento", "Departamento", 22),
    Coluna("empregador", "Empregador", 34),
    Coluna("empregador_cnpj", "CNPJ do Empregador", 20, "@"),
    Coluna("admissao", "Admissão", 12, DAY),
    Coluna("desligamento", "Saída", 12, DAY),
    Coluna("afastado_desde", "Afastado desde", 12, DAY),  # INSS ou licença: nesse tempo não se espera o holerite
    Coluna("afastado_ate", "Afastado até", 12, DAY),
    Coluna("salario", "Salário (R$)", 15, MONEY),
    Coluna("diaria_fixa", "Valor da Diária (R$)", 16, MONEY),  # vazio = salário ÷ 26, com 50% a mais
    Coluna("pix_tipo", "Tipo da Chave Pix", 14),
    Coluna("pix_chave", "Chave Pix", 34, "@"),
    Coluna("centro_custo", "Centro de Custo", 24),
    Coluna("ferias_desde", "Férias em Aberto Desde", 16, DAY),  # início do período mais antigo que ainda não foi tirado
    Coluna("observacoes", "Observações", 34),
    Coluna("data_lancamento", "Cadastrado em", 19, MOMENT),
    Coluna("lancado_por", "Cadastrado por", 20),
    Coluna("atualizado_em", "Atualizado em", 19, MOMENT),
]

PAYSLIP_COLUMNS: list[Coluna] = [
    Coluna("id", "ID", 7, "0"),
    Coluna("competencia", "Mês de Referência", 13, "@"),  # AAAA-MM
    Coluna("tipo", "Tipo", 20),
    Coluna("parcela", "Parcela (13º)", 14),
    Coluna("funcionario_id", "Nº do Funcionário", 12, "0"),
    Coluna("funcionario", "Funcionário", 38),
    Coluna("valor", "Líquido (R$)", 15, MONEY),
    Coluna("vencimento", "Data Prevista", 13, DAY),
    Coluna("status", "Situação", 12),
    Coluna("data_pagamento", "Data de Pagamento", 13, DAY),
    Coluna("proventos", "Vencimentos (R$)", 15, MONEY),
    Coluna("descontos", "Descontos (R$)", 15, MONEY),
    Coluna("salario_base", "Salário Base (R$)", 15, MONEY),
    Coluna("inss", "INSS (R$)", 13, MONEY),
    Coluna("irrf", "IRRF (R$)", 13, MONEY),
    Coluna("fgts", "FGTS do Mês (R$)", 13, MONEY),
    Coluna("centro_custo", "Centro de Custo", 24),
    Coluna("observacoes", "Observações", 30),
    Coluna("arquivo", "Holerite", 28),
    Coluna("arquivo_nome", "Nome do Holerite", 30),
    Coluna("comprovante", "Comprovante", 28),
    Coluna("comprovante_nome", "Nome do Comprovante", 30),
    Coluna("assinado", "Holerite Assinado", 28),
    Coluna("assinado_nome", "Nome do Assinado", 30),
    Coluna("itens", "Itens do Holerite", 60),  # uma linha por item: descrição | referência | vencimento | desconto
    Coluna("data_lancamento", "Guardado em", 19, MOMENT),
    Coluna("lancado_por", "Guardado por", 20),
    Coluna("pago_por", "Pago por", 20),
    Coluna("atualizado_em", "Atualizado em", 19, MOMENT),
]

HOUR_COLUMNS: list[Coluna] = [
    Coluna("id", "ID", 7, "0"),
    Coluna("data", "Data", 12, DAY),
    Coluna("funcionario_id", "Nº do Funcionário", 12, "0"),
    Coluna("funcionario", "Funcionário", 38),
    Coluna("minutos", "Minutos", 10, "0"),
    Coluna("diaria", "Valor da Diária (R$)", 15, MONEY),  # o da pessoa no dia: não muda com o próximo aumento
    Coluna("adicional", "Adicional (%)", 12, "0"),  # vazio = 50, o que já está no valor da diária
    Coluna("centro_custo", "Centro de Custo", 24),
    Coluna("observacoes", "Motivo", 34),
    Coluna("data_lancamento", "Lançado em", 19, MOMENT),
    Coluna("lancado_por", "Lançado por", 20),
    Coluna("atualizado_em", "Atualizado em", 19, MOMENT),
]

VACATION_COLUMNS: list[Coluna] = [
    Coluna("id", "ID", 7, "0"),
    Coluna("funcionario_id", "Nº do Funcionário", 12, "0"),
    Coluna("funcionario", "Funcionário", 38),
    Coluna("periodo_inicio", "Período de", 12, DAY),
    Coluna("periodo_fim", "Período até", 12, DAY),
    Coluna("faltas", "Faltas sem Justificativa", 14, "0"),
    Coluna("data_inicio", "Início das Férias", 13, DAY),
    Coluna("data_fim", "Fim das Férias", 13, DAY),
    Coluna("dias", "Dias de Descanso", 12, "0"),
    Coluna("dias_vendidos", "Dias Vendidos", 12, "0"),
    Coluna("holerite_id", "Nº do Holerite", 11, "0"),
    Coluna("aviso_entregue", "Aviso Entregue em", 13, DAY),
    Coluna("observacoes", "Observações", 34),
    Coluna("data_lancamento", "Lançado em", 19, MOMENT),
    Coluna("lancado_por", "Lançado por", 20),
    Coluna("atualizado_em", "Atualizado em", 19, MOMENT),
]


ADVANCE_COLUMNS: list[Coluna] = [
    Coluna("id", "ID", 7, "0"),
    Coluna("data", "Data", 12, DAY),
    Coluna("funcionario_id", "Nº do Funcionário", 12, "0"),
    Coluna("funcionario", "Funcionário", 38),
    Coluna("valor", "Valor (R$)", 15, MONEY),
    Coluna("parcelas", "Parcelas", 10, "0"),
    Coluna("primeiro_mes", "Primeiro Desconto", 13, "@"),  # AAAA-MM: o mês do holerite
    Coluna("quitado_em", "Quitado em", 13, DAY),  # o que faltava foi acertado fora do holerite
    Coluna("ja_lancado", "Já em Pix ou Caixa", 13),  # "Sim" = já conta em Gastos por lá
    Coluna("centro_custo", "Centro de Custo", 24),
    Coluna("observacoes", "Motivo", 34),
    Coluna("data_lancamento", "Lançado em", 19, MOMENT),
    Coluna("lancado_por", "Lançado por", 20),
    Coluna("atualizado_em", "Atualizado em", 19, MOMENT),
]


def _editable(columns: list[Coluna]) -> frozenset[str]:
    return frozenset(c.chave for c in columns) - {"id", "data_lancamento", "atualizado_em"} - CAMPOS_AUTORIA


EMPLOYEE_SHEETS: dict[str, DefinicaoAba] = {
    "funcionarios": DefinicaoAba(
        "funcionarios", "Funcionários", tuple(EMPLOYEE_COLUMNS), _editable(EMPLOYEE_COLUMNS), "nome",
        frozenset({"nome", "cpf", "codigo", "cargo", "vinculo", "departamento", "empregador", "empregador_cnpj", "pix_tipo", "pix_chave",
                   "centro_custo", "observacoes", "lancado_por"}), "4A3F8F", " (Funcionário)", campo_data=""),
    "holerites": DefinicaoAba(
        "holerites", "Holerites", tuple(PAYSLIP_COLUMNS), _editable(PAYSLIP_COLUMNS), "funcionario",
        frozenset({"competencia", "tipo", "parcela", "funcionario", "centro_custo", "observacoes", "arquivo", "arquivo_nome", "assinado",
                   "assinado_nome", "itens"})
        | CAMPOS_COMPROVANTE | CAMPOS_AUTORIA, "7A3B69", " (Holerite)", (PENDING, PAID), "vencimento", PAID, ""),
    "horas": DefinicaoAba(
        "horas", "Prestação de Serviço", tuple(HOUR_COLUMNS), _editable(HOUR_COLUMNS), "funcionario",
        frozenset({"funcionario", "centro_custo", "observacoes", "lancado_por"}), "2F6F5E", " (Horas)", campo_data="data"),
    "ferias": DefinicaoAba(
        "ferias", "Férias", tuple(VACATION_COLUMNS), _editable(VACATION_COLUMNS), "funcionario",
        frozenset({"funcionario", "observacoes", "lancado_por"}), "9A4B2F", " (Férias)", campo_data="data_inicio"),
    "vales": DefinicaoAba(
        "vales", "Vales", tuple(ADVANCE_COLUMNS), _editable(ADVANCE_COLUMNS), "funcionario",
        frozenset({"funcionario", "primeiro_mes", "ja_lancado", "centro_custo", "observacoes", "lancado_por"}), "8A6D1F", " (Vale)",
        campo_data="data"),
}
