"""Comprovantes de Pix inventados, com os rótulos que cada banco usa."""

from payslip_samples import pdf

BANKS = {
    "bradesco": """Comprovante de Transação Bancária
Pix
Data da operação: {day} - 10h15
Nº de controle: 123.456.789.012.345.678 | Documento: 0001234
Dados de quem pagou
Nome: EMPRESA MODELO LTDA
CNPJ: 12.345.678/0001-95 | Instituição: BANCO BRADESCO S.A.
Dados de quem recebeu
Nome: {name}
CPF: {cpf}
Instituição: NU PAGAMENTOS S.A.
Chave: {key}
Dados da transação
Valor: R$ {value}
Data: {day}
A transação acima foi realizada por meio do Bradesco Net Empresa.""",
    "nubank": """Comprovante de transferência
{day} - 10:15:22
Valor R$ {value}
Tipo de transferência Pix
Destino
Nome {name}
CPF {cpf}
Chave Pix {key}
Origem
Nome EMPRESA MODELO LTDA
CNPJ 12.345.678/0001-95
ID da transação: E18236120202612051015s0123456789""",
    "banco do brasil": """Comprovante Pix
SISBB - SISTEMA DE INFORMACOES BANCO DO BRASIL
CLIENTE: EMPRESA MODELO LTDA
PIX ENVIADO
VALOR: R$ {value}
DATA: {day} - 10:15:22
PAGO PARA: {name}
CPF: {cpf}
CHAVE PIX: {key}
AUTENTICACAO SISBB: 1.234.567.890.ABC.DEF""",
    "inter": """Pix enviado
R$ {value}
Sobre a transação
Data do pagamento Sexta, {day}
ID da transação E00416968202612051015abcdefghijk
Quem recebeu
Nome {name}
CPF/CNPJ {cpf}
Chave {key}
Quem pagou
Nome EMPRESA MODELO LTDA
CPF/CNPJ 12.345.678/0001-95""",
    "mercado pago": """Comprovante de transferência
{day} às 10:15:22
R$ {value}
De
EMPRESA MODELO LTDA
CNPJ: 12.345.678/0001-95
Para
{name}
CPF: {cpf}
Chave Pix: {key}
ID de transação PIX
E10573521202612051015abcdefghijk""",
}


def receipt_text(bank: str = "bradesco", name: str = "MARIA EXEMPLO DOS SANTOS", value: str = "2.277,27", day: str = "07/12/2026",
                 cpf: str = "***.982.247-**", key: str = "maria@exemplo.com") -> str:
    return BANKS[bank].format(name=name, value=value, day=day, cpf=cpf, key=key)


def receipts_pdf(*texts: str) -> bytes:
    """Um comprovante por página."""
    def page(text):
        def draw(c):
            for number, line in enumerate(text.splitlines()):
                c.drawString(40, 800 - 18 * number, line)
        return draw
    return pdf([page(text) for text in texts])
