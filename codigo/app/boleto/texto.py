"""Extração de campos do boleto a partir de texto posicionado (camada de texto do PDF ou OCR).

Boletos seguem um leiaute de "ficha": rótulos pequenos (Beneficiário, Vencimento,
Nº do Documento, Valor do Documento...) com o valor ao lado ou logo abaixo.
A busca é espacial — para cada rótulo procuramos o valor no mesmo trecho, à direita
ou abaixo — com expressões regulares no texto corrido como plano B.
"""

from __future__ import annotations

import re
import statistics
import unicodedata
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from difflib import get_close_matches
from functools import lru_cache
from itertools import accumulate
from typing import Callable

import numpy as np

from .bancos import BANCOS
from .codigo import ResultadoCodigo, analisar, candidatos_correcao, somente_digitos


@dataclass
class Segmento:
    """Trecho de texto com caixa delimitadora (origem no canto superior esquerdo)."""

    texto: str
    x0: float
    y0: float
    x1: float
    y1: float
    pagina: int = 0
    confianca: float = 1.0
    inclinacao: float = 0.0  # quanto o texto sobe ou desce por pixel de largura (só no OCR de foto torta)

    @property
    def altura(self) -> float:
        return max(self.y1 - self.y0, 1.0)

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2


@dataclass
class CampoTexto:
    valor: object
    confianca: float
    alternativas: list = field(default_factory=list)


@dataclass
class CodigoEncontrado:
    resultado: ResultadoCodigo
    trecho: str
    sugestoes: list[ResultadoCodigo] = field(default_factory=list)
    y: float | None = None


# --------------------------------------------------------------------------- normalização

_MAPA_ESPECIAL = {"º": "o", "°": "o", "ª": "a", "–": "-", "—": "-", "‐": "-"}


def normalizar(texto: str) -> str:
    """Minúsculas e sem acentos, preservando o comprimento (índices batem com o original)."""
    saida = []
    for ch in texto:
        if ch in _MAPA_ESPECIAL:
            saida.append(_MAPA_ESPECIAL[ch])
            continue
        base = unicodedata.normalize("NFKD", ch)[:1] or ch
        saida.append(base.lower()[:1] or base)
    return "".join(saida)


# Palavras dos rótulos: nas letras miúdas o OCR troca uma ou duas ("N° DOCUMEITO", "Vencimenlo")
_PALAVRAS_DE_ROTULO = ("beneficiario", "cedente", "vencimento", "documento", "numero", "pagador", "sacado", "sacador", "avalista",
                       "agencia", "codigo", "especie", "aceite", "processamento", "pagamento", "cobrado", "desconto", "abatimento")


@lru_cache(maxsize=2048)
def _corrigir_palavra(palavra: str) -> str:
    if palavra in _PALAVRAS_DE_ROTULO or sum(ch.isdigit() for ch in palavra) > 2:
        return palavra
    certa = next(iter(get_close_matches(palavra, _PALAVRAS_DE_ROTULO, n=1, cutoff=0.83)), "")
    if not certa or (certa[0] != palavra[0] and not palavra[0].isdigit()):
        return palavra
    return certa[:len(palavra)].ljust(len(palavra))  # mesmo comprimento: as posições no texto continuam valendo


def normalizar_rotulo(texto: str) -> str:
    """Como ``normalizar``, corrigindo as palavras de rótulo que o OCR leu com erro."""
    return re.sub(r"[a-z0-9]{6,}", lambda m: _corrigir_palavra(m.group(0)), normalizar(texto))


_LIGADURAS = str.maketrans({"ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl", " ": " ", "­": ""})


def corrigir_ligaduras(texto: str) -> str:
    """PDFs costumam trazer ligaduras tipográficas ("Beneﬁciário") e espaços especiais."""
    return texto.translate(_LIGADURAS)


# --------------------------------------------------------------------------- valores primitivos

RE_DATA = re.compile(r"(?<!\d)(\d{2})\s?[/.\-]\s?(\d{2})\s?[/.\-]\s?(\d{4}|\d{2})(?!\d)")
RE_MOEDA = re.compile(r"(?<![\d,])(\d{1,3}(?:\.\d{3})+|\d+),(\d{2})(?!\d)")
RE_CNPJ = re.compile(r"(?<!\d)\d{2}\.?\d{3}\.?\d{3}\s?/\s?\d{4}\s?-?\s?\d{2}(?!\d)")
RE_CPF = re.compile(r"(?<!\d)\d{3}\.\d{3}\.\d{3}-?\d{2}(?!\d)")


_MESES_TEXTO = {m: i for i, m in enumerate(("jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"), 1)}
_RE_DATA_EXTENSO = re.compile(
    r"(?<!\d)(\d{1,2})\s*(?:/|-|\.|de)?\s*(jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez)[a-z]*\.?\s*(?:/|-|\.|de)?\s*(\d{4})(?!\d)"
)


def extrair_data(texto: str) -> date | None:
    for m in RE_DATA.finditer(texto):
        dia, mes, ano = int(m.group(1)), int(m.group(2)), m.group(3)
        ano_int = int(ano) + (2000 if len(ano) == 2 else 0)
        try:
            d = date(ano_int, mes, dia)
        except ValueError:
            continue
        if 1997 <= d.year <= 2100:
            return d
    for m in _RE_DATA_EXTENSO.finditer(normalizar(texto)):  # "10/OUT/2026", "10 de outubro de 2026"
        try:
            d = date(int(m.group(3)), _MESES_TEXTO[m.group(2)], int(m.group(1)))
        except ValueError:
            continue
        if 1997 <= d.year <= 2100:
            return d
    return None


def extrair_valor(texto: str) -> Decimal | None:
    for m in RE_MOEDA.finditer(texto):
        inteiro = m.group(1).replace(".", "")
        try:
            valor = Decimal(f"{inteiro}.{m.group(2)}")
        except InvalidOperation:
            continue
        if valor > 0:
            return valor
    return None


RE_CNPJ_SEM_FORMATO = re.compile(r"(?<!\d)\d{2}[. ]?\d{3}[. ]?\d{3}[/. ]{0,2}\d{4}[-. ]{0,2}\d{2}(?!\d)")


def cnpj_valido(digitos: str) -> bool:
    if len(digitos) != 14 or len(set(digitos)) == 1:
        return False
    for tamanho in (12, 13):
        pesos = list(range(tamanho - 7, 1, -1)) + list(range(9, 1, -1))
        soma = sum(int(d) * p for d, p in zip(digitos[:tamanho], pesos))
        dv = 11 - soma % 11
        if (0 if dv >= 10 else dv) != int(digitos[tamanho]):
            return False
    return True


def extrair_cpf_cnpj(texto: str) -> str | None:
    m = RE_CNPJ.search(texto)
    if m:
        d = somente_digitos(m.group(0))
        return f"{d[0:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:14]}"
    m = RE_CPF.search(texto)
    if m:
        d = somente_digitos(m.group(0))
        return f"{d[0:3]}.{d[3:6]}.{d[6:9]}-{d[9:11]}"
    # CNPJ sem a pontuação certa só é aceito com dígitos verificadores válidos (evita pegar trechos da linha digitável)
    for m in RE_CNPJ_SEM_FORMATO.finditer(texto):
        d = somente_digitos(m.group(0))
        if cnpj_valido(d):
            return f"{d[0:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:14]}"
    return None


_PALAVRAS_ROTULO = re.compile(
    r"agencia|codigo|vencimento|local de pagamento|pagavel|nosso numero|data d[oe]|especie|aceite|"
    r"carteira|pagador|sacado|instruc|valor(?!iz|es\b)|bene\w{2,6}rio|cedente|documento|autenticacao|"
    r"ficha de compensacao|recibo|uso do banco|quantidade|processamento|sacador|avalista|\bmora\b|\bmultas?\b|"
    r"desconto|abatimento|deduc|acrescimo|cobrado|juros"
)
# Destas, as que nunca fazem parte do nome de uma empresa (as outras fazem: "AGENCIA DE VIAGENS ... LTDA")
_SO_ROTULO = re.compile(
    r"[%$]|vencimento|local de pagamento|pagavel|nosso numero|data d[oe]|pagador|sacado|sacador|avalista|bene\w{2,6}rio|cedente|"
    r"autenticacao|ficha de compensacao|uso do banco"
)
_PREPOSICOES = {"o", "a", "os", "as", "de", "do", "da", "dos", "das", "ao", "aos", "com", "para", "em", "no", "na", "pelo", "pela"}
_CONECTORES_NOME = {"e", "de", "da", "do", "dos", "das", "para", "em", "&"}
_FIM_DE_NOME = re.compile(r"\b(ltda|eireli|epp|mei?|slu|s\s?[./]?\s?a)\b")
_CONTATO = re.compile(r"\b(fone|tel|telefone|celular|whats\w*|cep|insc\w*|e-?mail|sac)\b(?=\W*($|\d|:|fax|est|mun|\S+@))")
_CNPJ_COM_ERRO = re.compile(r"\W+c\W?n\W?(?!c)[a-z0-9]\W?[a-z0-9]?\W{0,4}\d.*$|\W+c\W?n\W?p\W?[jil1]?\W*$")
_ROTULO_NO_INICIO = re.compile(r"^\W*((cnpj|cpf|endereco|nome|razao social)+\W+)+")
_NUMERO_DE_DOCUMENTO = re.compile(r"\W*(dup(licata)?|nfs?-?e?|nota|fat(ura)?|ped(ido)?|doc(umento)?|n[ro]?)\W*\d")
# Sobras de rótulos e de instruções que não são nome ("CNPJ/CPF/Endereço", "Data", "Nº do Doc")
_NAO_SAO_NOME = set("data no nr num numero doc outras outros cobrar nome razao social endereco cnpj cpf uf cep via tipo moeda real reais".split())


def extrair_documento(texto: str) -> str | None:
    outro = re.search(r"\b(cnp\w?|cpf|insc\w*|cep|fone|tel)\b", normalizar(texto))  # o número que vem depois não é o do documento
    for token in re.findall(r"[A-Za-z0-9][A-Za-z0-9\-/.]*[A-Za-z0-9]|[A-Za-z0-9]", texto[:outro.start()] if outro else texto):
        if not re.search(r"\d", token) or len(token) > 25:
            continue
        if RE_DATA.fullmatch(token) or RE_MOEDA.fullmatch(token) or RE_CNPJ.fullmatch(token):
            continue
        return token
    return None


_RE_ENDERECO = re.compile(
    r"(?:^|[\s,\-–])(av\.?|avenida|rua|r\.|rodovia|rod\.|estrada|alameda|travessa|praca|br-?\d{2,3}|cep)(?=[\s.:,]|$)"
)


def _letras(texto: str) -> int:
    return sum(ch.isalpha() for ch in texto)


def _posicao_documento(texto: str) -> tuple[int, int] | None:
    """Posição do primeiro CPF/CNPJ (formatado ou CNPJ válido sem pontuação) no texto."""
    posicoes = [m.span() for m in (RE_CNPJ.search(texto), RE_CPF.search(texto)) if m]
    posicoes += [m.span() for m in RE_CNPJ_SEM_FORMATO.finditer(texto) if cnpj_valido(m.group(0))]
    return min(posicoes) if posicoes else None


def _fim_da_razao_social(norm: str) -> int:
    """Onde acaba o nome que termina em LTDA, S.A., ME... (0 se não terminar assim).

    Até ali, "avenida", "valores" ou "celular" são do nome ("AUTO POSTO AVENIDA LTDA"), e não outra informação da linha.
    """
    fim = _FIM_DE_NOME.search(norm)
    nome = norm[:fim.start()] if fim else ""
    if _letras(nome) < 3 or _SO_ROTULO.search(nome):
        return 0
    for padrao in (_PALAVRAS_ROTULO, _RE_ENDERECO, _CONTATO):
        m = padrao.search(nome)
        # "Agência/Código ACME LTDA", "Av. Brasil, 100 - ACME LTDA": a linha começa por outra informação
        if m and _letras(nome[:m.start()]) < 3 and (re.search(r"[\d:/]", nome[m.end():]) or _PALAVRAS_ROTULO.search(nome, m.end())):
            return 0
    return fim.end()


def extrair_beneficiario(texto: str) -> str | None:
    t = texto
    # "EMPRESA LTDA - 45262202000140 - AV. BRASIL, 10": o nome vem antes do CPF/CNPJ
    posicao = _posicao_documento(t)
    if posicao:
        antes = t[:posicao[0]]
        t = antes if _letras(re.sub(r"(?i)cpf|cnpj", "", antes)) >= 3 else t[posicao[1]:]
    rotulo = _ROTULO_NO_INICIO.match(normalizar(t))
    t = t[rotulo.end():] if rotulo else t
    fim = _fim_da_razao_social(normalizar(t))
    # Rótulos que o OCR juntou na mesma caixa ("... LTDA Agência/Cód. Beneficiário")
    rotulo = _PALAVRAS_ROTULO.search(normalizar(t), fim)
    cortado = False
    if rotulo:
        if _letras(t[:rotulo.start()]) < 3:
            return None
        t = t[:rotulo.start()]
        cortado = True
    # Endereço ou telefone na mesma linha, ou linha que é só isso
    for padrao in (_RE_ENDERECO, _CONTATO):
        resto = padrao.search(normalizar(t), fim)
        if resto:
            if _letras(t[:resto.start()]) < 3:
                return None
            t = t[:resto.start()]
    t = RE_CNPJ.sub(" ", t)
    t = RE_CPF.sub(" ", t)
    # "ACME LTDA - CNP.J: 66.777.8880001-81" e agência/conta da coluna ao lado: número lido com erro depois do nome
    cnpj_ruim = _CNPJ_COM_ERRO.search(normalizar(t), fim)
    if cnpj_ruim and _letras(t[:cnpj_ruim.start()]) >= 3:
        t = t[:cnpj_ruim.start()]
    t = re.sub(r"\s\d[\d.\- xX]*/[\d.\- xX]+$", "", t.rstrip())
    t = re.sub(r"(?i)[\s\-]*(cpf\s*/\s*cnpj|cnpj\s*/\s*cpf|cnpj|cpf)\s*[:\-]?(?=\s|$)", " ", t)
    t = re.sub(r"\s{2,}", " ", t).strip(" -:/|,.;")
    if ":" in t:  # "Nome: ACME LTDA"; de outros rótulos ("Descrição: Serviços") não sai nome
        rotulo_nome, _, t = t.partition(":")
        if not re.search(r"\b(nome|razao social|empresa)$", normalizar(rotulo_nome).strip()):
            return None
        t = t.strip()
    norm = normalizar(t)
    if len(re.findall(r"[a-z]", norm)) < 3:
        return None
    palavras = t.split()
    if sum(1 for p in palavras if len(p) >= 4 and p.strip("(),.;!?").isalpha() and p.islower()) >= 2:
        return None  # frase, não nome ("Qualquer dúvida sobre este boleto, contate o")
    if not fim:
        # "(+) Outros Acréscimos": o sinal entre parênteses, que o OCR também lê como "(e)" ou "i-)", é das células de valor
        if ")" in norm[:5] or _NUMERO_DE_DOCUMENTO.match(norm) or _PALAVRAS_ROTULO.search(norm):
            return None
        uteis = [p for p in re.findall(r"[a-z0-9]{2,}", normalizar_rotulo(t))
                 if p not in _NAO_SAO_NOME and p not in _PREPOSICOES and p not in _PALAVRAS_DE_ROTULO]
        if not uteis or (cortado and max(map(len, uteis)) < 4):
            return None
        if len(uteis) == 1 and get_close_matches(uteis[0], _PALAVRAS_DE_ROTULO, n=1, cutoff=0.75):
            return None  # rótulo muito mal lido ("Vencimaerito")
        if cortado and normalizar(palavras[-1]).strip(".,") in _PREPOSICOES:
            return None  # fragmento de frase cortado num rótulo ("Após o")
    digitos = len(re.findall(r"\d", t))
    if digitos > len(t) * 0.4:
        return None
    return t[:120]


# --------------------------------------------------------------------------- espaços perdidos no OCR

# O modelo de OCR local tende a omitir espaços ("EMPRESAEXEMPLODESERVICOSLTDA").
# Reinserimos os espaços usando um vocabulário típico de razões sociais, com regras
# conservadoras para não picotar nomes próprios desconhecidos.
_VOCABULARIO = set("""
EMPRESA EMPRESAS EXEMPLO COMERCIO COMERCIAL SERVICOS SERVICO INDUSTRIA INDUSTRIAL INDUSTRIAS CONSTRUCOES CONSTRUCAO
CONSTRUTORA ENGENHARIA TECNOLOGIA TECNOLOGIAS SOLUCOES DISTRIBUIDORA DISTRIBUICAO ALIMENTOS TRANSPORTES TRANSPORTE
LOGISTICA ADMINISTRADORA ADMINISTRACAO CONDOMINIO EDIFICIO RESIDENCIAL ASSOCIACAO ESCOLA COLEGIO CLINICA HOSPITAL
SAUDE SEGUROS SEGURADORA TELECOMUNICACOES TELECOM ENERGIA ELETRICA ELETRICIDADE SANEAMENTO AGUA ESGOTO BANCO CARTOES
CREDITO FINANCEIRA FINANCEIRO IMOBILIARIA IMOVEIS EMPREENDIMENTOS PARTICIPACOES CONSULTORIA CONTABILIDADE CONTABIL
ADVOCACIA ADVOGADOS ASSOCIADOS INFORMATICA SISTEMAS INTERNET PROVEDOR EDUCACAO EDUCACIONAL ENSINO CURSOS ACADEMIA
FARMACIA DROGARIA MATERIAIS AUTO PECAS VEICULOS MOTOS POSTO COMBUSTIVEIS MERCADO SUPERMERCADO SUPERMERCADOS ATACADO
VAREJO MODAS CONFECCOES CALCADOS MOVEIS ELETRONICOS GRAFICA EDITORA COMUNICACAO PUBLICIDADE MARKETING EVENTOS TURISMO
VIAGENS HOTEL RESTAURANTE LANCHONETE PADARIA BEBIDAS IMPORTACAO EXPORTACAO NACIONAL BRASIL BRASILEIRA BRASILEIRO
GRUPO HOLDING COMPANHIA SOCIEDADE COOPERATIVA SINDICATO FEDERACAO INSTITUTO FUNDACAO UNIVERSIDADE FACULDADE CENTRO
PRESTACAO MANUTENCAO LIMPEZA SEGURANCA VIGILANCIA MEDICINA MEDICOS ODONTOLOGIA LABORATORIO DIAGNOSTICOS PLANO PLANOS
VIDA PREVIDENCIA PAGAMENTOS PAGAMENTO INSTITUICAO NEGOCIOS CIDADE MUNICIPAL MUNICIPIO PREFEITURA ESTADO GOVERNO
SECRETARIA FAZENDA RECEITA FEDERAL ESTADUAL AGRICOLA AGRO PRODUTOS EQUIPAMENTOS MAQUINAS INTERNACIONAL PAULISTA
PAULO CARIOCA MINEIRA GAUCHA NORDESTE SUL NORTE LESTE OESTE CENTRAL TELEFONICA TELEFONIA MOVEL DIGITAL CLUBE ESPORTE
LOCACAO LOCADORA TRANSPORTADORA ARMAZENS COMERCIALIZADORA REPRESENTACOES REPRESENTACAO SEGURO CAPITALIZACAO GAS
AGROPECUARIA AUTOPECAS ACESSORIOS LUBRIFICANTES COMERCIALIZACAO INDUSTRIALIZACAO EMPRESARIAIS CONTABILISTAS MOTOSSERRAS
ELETROMOVEIS ELETROELETRONICOS HIDROELETRICA TERMOELETRICA MICROINFORMATICA
""".split())
_SUFIXOS = {"LTDA", "ME", "EPP", "SA", "EIRELI", "MEI"}
_CONECTORES = {"DE", "DA", "DO", "DOS", "DAS", "E", "EM"}


def segmentar_palavras(texto: str) -> str:
    """Reinsere espaços em trechos longos sem espaço, se isso formar palavras conhecidas."""
    def segmentar(bloco: str) -> str:
        letras = bloco.upper()
        if len(letras) < 10 or not letras.isalpha():
            return bloco
        n = len(letras)
        # melhor[i] = (pontuação, lista de pedaços) para o prefixo letras[:i]
        melhor: list[tuple[float, list[tuple[str, str]]] | None] = [None] * (n + 1)
        melhor[0] = (0.0, [])
        for i in range(n):
            if melhor[i] is None:
                continue
            pontos, pedacos = melhor[i]
            for j in range(i + 1, n + 1):
                pedaco = letras[i:j]
                if pedaco in _VOCABULARIO:
                    candidato = (pontos + len(pedaco) ** 1.5, pedacos + [(pedaco, "palavra")])
                elif pedaco in _SUFIXOS and j == n:
                    candidato = (pontos + 1.0, pedacos + [(pedaco, "sufixo")])
                elif pedaco in _CONECTORES:
                    candidato = (pontos + 0.05, pedacos + [(pedaco, "conector")])
                elif len(pedaco) >= 3:
                    candidato = (pontos, pedacos + [(pedaco, "desconhecido")])
                else:
                    continue
                if melhor[j] is None or candidato[0] > melhor[j][0]:
                    melhor[j] = candidato
        if melhor[n] is None:
            return bloco
        pedacos = melhor[n][1]
        # Unifica pedaços desconhecidos vizinhos e só aceita conectores depois de palavra conhecida ("PRADO" não é "PRA DO");
        # o "E" sozinho, só entre duas ("MATERIAIS ELETRICOS" não é "MATERIAIS E LETRICOS")
        ajustados: list[tuple[str, str]] = []
        for k, (pedaco, tipo) in enumerate(pedacos):
            if tipo == "conector":
                vizinhos = [pedacos[k - 1][1] if k > 0 else None, pedacos[k + 1][1] if k + 1 < len(pedacos) else None]
                if vizinhos[0] != "palavra" or (pedaco == "E" and vizinhos[1] != "palavra"):
                    tipo = "desconhecido"
            if tipo == "sufixo" and (k == 0 or len(pedacos[k - 1][0]) < 3):
                tipo = "desconhecido"
            if ajustados and tipo == "desconhecido" and ajustados[-1][1] == "desconhecido":
                ajustados[-1] = (ajustados[-1][0] + pedaco, "desconhecido")
            else:
                ajustados.append((pedaco, tipo))
        # Palavra inteira que só contém outra ("HOSPITALARES", "CREDITORIOS", "AUTOMOTIVA") não é nome grudado
        longas = [parte for parte, tipo in ajustados if tipo == "palavra" and len(parte) >= 5]
        outras = [parte for parte, tipo in ajustados if tipo != "conector" and parte not in longas]
        grudado = ajustados[-1][1] == "sufixo" or len(longas) > 1 or (len(longas) == 1 and all(len(parte) >= 5 for parte in outras))
        if len(ajustados) == 1 or not grudado:
            return bloco
        # Preserva a caixa original do trecho
        resultado, pos = [], 0
        for pedaco, _ in ajustados:
            resultado.append(bloco[pos:pos + len(pedaco)])
            pos += len(pedaco)
        return " ".join(resultado)

    return re.sub(r"[A-Za-zÀ-ÿ]{10,}", lambda m: segmentar(m.group(0)) if normalizar(m.group(0)) == m.group(0).lower() else m.group(0), texto)


# --------------------------------------------------------------------------- linha digitável no texto

_RE_TRECHO_NUMERICO = re.compile(r"[0-9OoIl|SBZ](?:[0-9OoIl|SBZ.\- \t]){38,}[0-9OoIl|SBZ]")
_TRADUCAO_OCR = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "|": "1", "S": "5", "B": "8", "Z": "2"})


def _codigos_no_trecho(trecho: str, referencia: date | None) -> list[CodigoEncontrado]:
    traduzido = trecho.translate(_TRADUCAO_OCR)
    digitos = somente_digitos(traduzido)
    e_linha_digitavel = bool(re.search(r"\d{4}\.\d", traduzido))  # escrita com pontos ("75691.43212 ..."): são 47 dígitos
    if len(digitos) < (47 if e_linha_digitavel else 44):
        return []

    exato = analisar(digitos, referencia)
    if exato and exato.valido:
        return [CodigoEncontrado(exato, trecho)]

    # O trecho pode trazer mais do que o código ("756-0 | 75691.43212 ..."): procura a linha digitável dentro dele
    encontrados: list[CodigoEncontrado] = []
    i = 0
    while i <= len(digitos) - 47:
        achado = next((r for tamanho in (47, 48) if i + tamanho <= len(digitos)
                       and (r := analisar(digitos[i:i + tamanho], referencia)) and r.valido), None)
        if achado:
            encontrados.append(CodigoEncontrado(achado, trecho))
        i += len(achado.linha_digitavel) if achado else 1
    if encontrados:
        return encontrados

    # O código de 44 dígitos só tem um verificador: um pedaço qualquer passa por acaso. Vale quando é um número à parte
    if e_linha_digitavel:
        return []
    limites = [0, *accumulate(len(somente_digitos(parte)) for parte in traduzido.split())]
    for a in limites:
        if a + 44 in limites:
            r = analisar(digitos[a:a + 44], referencia)
            if r and r.valido:
                return [CodigoEncontrado(r, trecho)]

    if len(digitos) in (47, 48) and exato is not None:
        sugestoes = candidatos_correcao(digitos, referencia)
        return [CodigoEncontrado(exato, trecho, sugestoes)]
    return []


def encontrar_codigos(texto: str, referencia: date | None = None) -> list[CodigoEncontrado]:
    """Procura linhas digitáveis/códigos de barras no texto (tolerando ruído de OCR)."""
    vistos: dict[str, CodigoEncontrado] = {}
    fontes = [texto, re.sub(r"\s*\n\s*", " ", texto)]
    for fonte in fontes:
        for m in _RE_TRECHO_NUMERICO.finditer(fonte):
            for c in _codigos_no_trecho(m.group(0), referencia):
                chave = c.resultado.codigo_barras
                existente = vistos.get(chave)
                if existente is None or (c.resultado.valido and not existente.resultado.valido):
                    vistos[chave] = c
    return list(vistos.values())


def encontrar_codigos_segmentos(segmentos: list[Segmento], referencia: date | None = None) -> list[CodigoEncontrado]:
    """Como ``encontrar_codigos``, mas registra a posição vertical de cada código."""
    linhas = agrupar_linhas(segmentos)
    resultado: dict[str, CodigoEncontrado] = {}
    for linha in linhas:
        texto = " ".join(s.texto for s in linha)
        for c in encontrar_codigos(texto, referencia):
            c.y = statistics.fmean(s.cy for s in linha)
            chave = c.resultado.codigo_barras
            # Impressa no recibo e na ficha: fica a posição da ficha, que é a de baixo
            if chave not in resultado or c.resultado.valido >= resultado[chave].resultado.valido:
                resultado[chave] = c
    return list(resultado.values())


@dataclass
class Curvatura:
    """Quanto cada ponto da folha subiu ou desceu na foto (papel torto, em perspectiva, curvado ou amassado)."""

    coef: np.ndarray
    meio: tuple[float, float]
    escala: float
    variacao: float  # diferença entre a maior e a menor inclinação do texto: perto de zero em papel plano

    def desvio(self, x, y):
        """Pixels para baixo em relação à folha reta; aceita números ou matrizes."""
        x, y = (x - self.meio[0]) / self.escala, (y - self.meio[1]) / self.escala
        c = self.coef
        return self.escala * (c[0] * x + c[1] * x * x / 2 + c[2] * x * y + c[3] * x * x * y / 2 + c[4] * x * x * x / 3)


def medir_curvatura(segmentos: list[Segmento]) -> Curvatura | None:
    """Ajusta uma superfície suave à inclinação que o OCR mediu em cada trecho; a integral dela é o ``desvio``."""
    medidos = [s for s in segmentos if s.x1 - s.x0 > 3 * s.altura and abs(s.inclinacao) < 0.35]
    if len(medidos) < 8:
        return None
    meio_x, meio_y = (statistics.fmean(getattr(s, a) for s in medidos for a in par) for par in (("x0", "x1"), ("y0", "y1")))
    escala = max(max(abs(s.x0 - meio_x), abs(s.x1 - meio_x), abs(s.cy - meio_y)) for s in medidos)
    x = np.array([(s.x0 + s.x1) / 2 - meio_x for s in medidos]) / escala
    y = np.array([s.cy - meio_y for s in medidos]) / escala
    inclinacao, peso = np.array([s.inclinacao for s in medidos]), np.array([s.x1 - s.x0 for s in medidos])
    termos = np.column_stack([np.ones_like(x), x, y, x * y, x * x])
    usar = np.ones(len(medidos), bool)
    for _ in range(3):  # descarta os trechos que destoam (caixas mal medidas)
        coef = np.linalg.lstsq(termos[usar] * peso[usar, None], inclinacao[usar] * peso[usar], rcond=None)[0]
        resto = np.abs(termos @ coef - inclinacao)
        usar = resto <= max(3 * float(np.median(resto)), 0.004)
        if usar.sum() < 8:
            return None
    return Curvatura(coef, (meio_x, meio_y), escala, float(np.ptp((termos @ coef)[usar])))


def nivelar(segmentos: list[Segmento]) -> list[Segmento]:
    """Posições como se a folha estivesse reta; a imagem fica como está.

    Num papel inclinado, a caixa de um texto comprido fica alta e se mistura com as linhas vizinhas.
    """
    curvatura = medir_curvatura(segmentos)
    if curvatura is None:
        return segmentos
    nivelados = []
    for s in segmentos:
        centro = s.cy - float(curvatura.desvio((s.x0 + s.x1) / 2, s.cy))
        meia = max(s.altura - abs(s.inclinacao) * (s.x1 - s.x0), s.altura * 0.4) / 2 if abs(s.inclinacao) < 0.35 else s.altura / 2
        nivelados.append(replace(s, y0=centro - meia, y1=centro + meia, inclinacao=0.0))
    return nivelados


def agrupar_linhas(segmentos: list[Segmento]) -> list[list[Segmento]]:
    """Agrupa segmentos em linhas visuais (mesma página e sobreposição vertical)."""
    ordenados = sorted(segmentos, key=lambda s: (s.pagina, s.cy, s.x0))
    linhas: list[list[Segmento]] = []
    for s in ordenados:
        if linhas:
            ultima = linhas[-1]
            ref = ultima[0]
            if ref.pagina == s.pagina and abs(ref.cy - s.cy) < max(ref.altura, s.altura) * 0.5:
                ultima.append(s)
                continue
        linhas.append([s])
    return [sorted(l, key=lambda s: s.x0) for l in linhas]


# --------------------------------------------------------------------------- busca espacial de campos


@dataclass
class _Rotulo:
    padrao: re.Pattern
    prioridade: int = 0
    excluir_antes: re.Pattern | None = None
    excluir_depois: re.Pattern | None = None
    excluir_segmento: re.Pattern | None = None


ROTULOS_BENEFICIARIO = [
    _Rotulo(
        re.compile(r"\bbene\w{2,6}rio\b|\bbeneficiari?\b|\bcedente\b"),
        excluir_antes=re.compile(r"\b(ag\w*|cod\w*|ident\w*|conta|convenio|coop\w*|\w*cpf|\w*cnpj|endereco|sacador|avalista|"
                                 r"\w*sabil\w*)[^a-z]*(d\w\s*)?$"),
        excluir_depois=re.compile(r"^\s*final"),
    ),
    _Rotulo(re.compile(r"\bfavorecido\b|\braz[aã]o social\b"), prioridade=1),
]

ROTULOS_PAGADOR = [
    _Rotulo(re.compile(r"\b(pagador|sacado)\b"), excluir_antes=re.compile(r"\b(recibo|via|cpf|cnpj|endereco)[^a-z]*(d[oe]\s*)?$")),
]

ROTULOS_VENCIMENTO = [
    _Rotulo(re.compile(r"\bvenc(iment\w?|to)?\b\.?|\bvcto\b"), excluir_antes=re.compile(r"\b(apos|antes|ate|anterior)\b")),
    _Rotulo(re.compile(r"\bpag(ar|avel|amento)\b[a-z\s]{0,25}?\bate\b"), prioridade=1, excluir_depois=re.compile(r"^\s*(o\s*)?venc")),
    _Rotulo(re.compile(r"\bdata\s+limite\b|\bvalido\s+ate\b"), prioridade=2),
]

ROTULOS_DOCUMENTO = [
    _Rotulo(re.compile(r"\bn(r|ro|um|umero)?[o0-9*'\"]{0,2}\s*[.:]?\s*(d[oea]\.?)?\s*(doc\w*|titulo)\b\.?")),
    _Rotulo(re.compile(r"\bseu\s+numero\b|\bn\.?\s*(o\s*)?fatura\b|\bnumero\s+da\s+fatura\b"), prioridade=1),
    _Rotulo(re.compile(r"\bnota\s+fiscal(\s+(n|no|numero)\b\.?)?|\b(n|no|numero)\s*[.:]?\s*(da\s+)?nota\s+fiscal\b|\bfatura\s+(n|no)\b"),
            prioridade=2),
]

_EXCLUIR_VALOR = re.compile(r"desconto|abatimento|mora|multa|juros|acrescimo|deduc|outros|encargo")
ROTULOS_VALOR = [
    _Rotulo(re.compile(r"valor\s*(d[oe]\s*)?document\w?"), excluir_segmento=_EXCLUIR_VALOR),
    _Rotulo(re.compile(r"valor\s+cobrado|valor\s+a\s+pagar|total\s+a\s+pagar|valor\s+total"), prioridade=1,
            excluir_segmento=_EXCLUIR_VALOR),
    _Rotulo(re.compile(r"\bvalor\b"), prioridade=2, excluir_segmento=_EXCLUIR_VALOR),
]


_TODOS_OS_ROTULOS = [*ROTULOS_BENEFICIARIO, *ROTULOS_PAGADOR, *ROTULOS_VENCIMENTO, *ROTULOS_DOCUMENTO,
                     _Rotulo(re.compile(r"^\W*(data d\w*|especie|aceite|nosso numero|uso do banco|carteira|local de pag\w*)\b"))]


def _sobrepoe_vertical(a: Segmento, b: Segmento) -> bool:
    return min(a.y1, b.y1) - max(a.y0, b.y0) > min(a.altura, b.altura) * 0.4


def _buscar_campo(
    segmentos: list[Segmento],
    rotulos: list[_Rotulo],
    extrair: Callable[[str], object | None],
    faixa: tuple[float, float] | None = None,
    altura_pagina: float | None = None,
) -> tuple[CampoTexto | None, Segmento | None]:
    """``faixa``: onde o boleto está na página (topo, base); rótulos fora dela valem menos."""
    if not segmentos:
        return None, None
    alt = statistics.median(s.altura for s in segmentos)
    candidatos: list[tuple[float, object, Segmento]] = []

    for s in segmentos:
        norm = normalizar_rotulo(s.texto)
        for rotulo in rotulos:
            m = rotulo.padrao.search(norm)
            if not m:
                continue
            prefixo = re.sub(r"^[\s(=+\-)\d.:]*", "", norm[:m.start()])
            if len(prefixo.split()) > 3 or len(prefixo) > 32:
                continue  # palavra no meio de uma frase ("... de responsabilidade do beneficiário")
            if rotulo.excluir_antes and rotulo.excluir_antes.search(norm[:m.start()]):
                continue
            if rotulo.excluir_depois and rotulo.excluir_depois.search(norm[m.end():]):
                continue
            if rotulo.excluir_segmento and rotulo.excluir_segmento.search(norm):
                continue

            penal_ref = 0.0
            if faixa is not None and altura_pagina:
                penal_ref = max(faixa[0] - s.cy, s.cy - faixa[1], 0.0) / altura_pagina * 4

            base = rotulo.prioridade * 10 + penal_ref + (1 - s.confianca)
            achado = None

            # 1) no próprio segmento, depois do rótulo ("Vencimento: 10/10/2026")
            resto = s.texto[m.end():].strip(" :.-")
            if resto:
                v = extrair(resto)
                if v is not None:
                    achado = (base, v, s)

            # 2) à direita, na mesma linha
            if achado is None:
                direita = sorted(
                    (o for o in segmentos
                     if o is not s and o.pagina == s.pagina and _sobrepoe_vertical(o, s)
                     and o.x0 >= s.x1 - alt * 0.5 and o.x0 - s.x1 < alt * 12),
                    key=lambda o: o.x0,
                )
                for o in direita[:2]:
                    v = extrair(o.texto)
                    if v is not None:
                        achado = (base + 1 + (o.x0 - s.x1) / (alt * 12), v, o)
                        break
                    if _PALAVRAS_ROTULO.search(normalizar_rotulo(o.texto)):
                        break

            # 3) logo abaixo, dentro da "célula" do rótulo (até o próximo rótulo à direita),
            #    o que cobre valores alinhados à direita como Vencimento e Valor
            if achado is None:
                tolerancia = alt * 1.5
                vizinhos_direita = [
                    o.x0 for o in segmentos
                    if o is not s and o.pagina == s.pagina and _sobrepoe_vertical(o, s) and o.x0 > s.x1
                ]
                limite_direita = min(vizinhos_direita) if vizinhos_direita else s.x1 + alt * 25
                abaixo = [
                    o for o in segmentos
                    if o is not s and o.pagina == s.pagina
                    and o.cy - s.cy >= max(s.altura, o.altura) * 0.6 and o.y0 - s.y1 < alt * 3
                    and o.x1 > s.x0 - tolerancia and o.x0 < limite_direita - alt * 0.2
                ]
                abaixo.sort(key=lambda o: (round((o.y0 - s.y1) / alt), min(abs(o.x0 - s.x0), abs(o.x1 - s.x1))))
                for o in abaixo[:4]:
                    v = extrair(o.texto)
                    if v is not None:
                        achado = (base + 2 + (o.y0 - s.y1) / (alt * 3), v, o)
                        break
                    if any(r.padrao.search(normalizar_rotulo(o.texto)) for r in _TODOS_OS_ROTULOS):
                        break  # já é a célula de baixo

            if achado:
                candidatos.append(achado)
            break  # um rótulo por segmento

    if not candidatos:
        return None, None
    candidatos.sort(key=lambda c: c[0])
    melhor_pontuacao, melhor_valor, melhor_seg = candidatos[0]
    contagem = Counter(str(c[1]) for c in candidatos)
    alternativas = []
    for _, v, _seg in candidatos[1:]:
        if str(v) != str(melhor_valor) and v not in alternativas:
            alternativas.append(v)
    confianca = max(0.5, min(0.97, 0.95 - melhor_pontuacao * 0.02)) * melhor_seg.confianca
    if contagem[str(melhor_valor)] > 1:
        confianca = min(0.99, confianca + 0.03)
    return CampoTexto(melhor_valor, round(confianca, 3), alternativas), melhor_seg


_FALLBACK = {
    # "Pagável em qualquer banco até o vencimento": a data só é a do vencimento quando está na mesma linha
    "vencimento": (re.compile(r"(?:(?<!ate o )(?<!apos o )(?<!anterior )(?<!anterior[:.] )venc\w*\W{0,20}|ate o venc\w*[^\w\n]{0,20}|"
                              r"pagar[a-z\s]{0,25}ate\W{0,20})(\d{2}/\d{2}/\d{4})", re.S), extrair_data),
    "valor": (re.compile(r"valor\s*(?:d[oe]\s*)?(?:documento|cobrado|a pagar|total)\W{0,30}([\d.]+,\d{2})", re.S), extrair_valor),
    "numero_documento": (re.compile(r"(?:n|no|nro|num|numero)\.?\s*(?:d[oe]\s*)?doc\w*\W{0,15}([A-Za-z0-9][\w\-/.]*)", re.S), extrair_documento),
    "beneficiario": (re.compile(r"(?:bene\w{2,6}rio|cedente)\s*[:\-]?\s*([^\n]{3,120})"), extrair_beneficiario),
}


_LINHA_DAS_DATAS = re.compile(r"^\D{0,2}\d{2}\s?[/.\-]\s?\d{2}\s?[/.\-]\s?\d{4}(?!\d)")


def _pela_posicao(segmentos: list[Segmento], faixa: tuple[float, float],
                  nome_de_quem_recebe: Callable[[str], str | None]) -> dict[str, tuple[str, Segmento]]:
    """Nome e nº do documento quando os rótulos, que são miúdos, não saem legíveis (foto de longe ou tremida).

    A ficha de compensação é padronizada. Abaixo da linha digitável vêm, à esquerda: o local de pagamento, o
    beneficiário e a linha "data do documento | nº do documento | espécie | aceite | ...". Mais embaixo está quem paga.
    """
    ficha = [s for s in segmentos if faixa[0] + s.altura * 0.6 < s.cy < faixa[0] + (faixa[1] - faixa[0]) * 0.4]
    if not ficha:
        return {}
    esquerda = min(s.x0 for s in ficha)
    um_terco = esquerda + (max(s.x1 for s in ficha) - esquerda) * 0.3
    achados: dict[str, tuple[str, Segmento]] = {}
    nomes = []
    letra = statistics.median(s.altura for s in ficha)
    for primeiro, *outros in agrupar_linhas(ficha):
        if primeiro.x0 > um_terco:
            continue
        data = _LINHA_DAS_DATAS.match(primeiro.texto)
        if data:
            numero = extrair_documento(primeiro.texto[data.end():]) or (extrair_documento(outros[0].texto) if outros else None)
            if numero:
                achados["numero_documento"] = (numero, primeiro)
            break
        norm = normalizar_rotulo(primeiro.texto)
        nome = nome_de_quem_recebe(primeiro.texto) if not _NAO_E_NOME.search(norm) and not _LOCAL_DE_PAGAMENTO.search(norm) else None
        if nome and sum(ch.isdigit() for ch in nome) < 5 and any(len(p) >= 4 and p.isalpha() for p in nome.split()):
            certeza = bool(_FIM_DE_NOME.search(normalizar(nome))) or extrair_cpf_cnpj(primeiro.texto) is not None
            if certeza or (primeiro.confianca >= 0.9 and primeiro.altura >= letra):  # rótulo mal lido é miúdo e incerto
                nomes.append((certeza, len(nomes), nome, primeiro))
    else:
        nomes = [n for n in nomes if n[0]]  # sem a linha das datas não dá para saber onde o quadro do beneficiário acaba
    if nomes:
        *_, nome, segmento = max(nomes, key=lambda n: n[:2])
        achados["beneficiario"] = (nome, segmento)
    return achados


def _nome_completo(segmentos: list[Segmento], origem: Segmento, nome: str, nome_de_quem_recebe: Callable[[str], str | None]) -> str:
    """Razão social quebrada em duas linhas ("COMLUC COMERCIO DE LUBRIFICANTES E" / "COMBUSTIVEIS LTDA")."""
    def vizinha(sentido: int) -> tuple[str | None, float]:
        """Nome logo acima (-1) ou abaixo (1) e a distância até ele, em alturas de letra."""
        perto = [o for o in segmentos if o.pagina == origem.pagina and abs(o.x0 - origem.x0) < origem.altura * 2
                 and origem.altura * 0.6 <= (o.cy - origem.cy) * sentido < origem.altura * 2]
        proxima = min(perto, key=lambda o: abs(o.cy - origem.cy), default=None)
        return (nome_de_quem_recebe(proxima.texto), abs(proxima.cy - origem.cy) / origem.altura) if proxima else (None, 0.0)

    def termina_em_conector(parte: str) -> bool:
        return normalizar(parte.split()[-1]) in _CONECTORES_NOME

    if _FIM_DE_NOME.search(normalizar(nome)):
        acima, _ = vizinha(-1)
        return f"{acima} {nome}" if acima and termina_em_conector(acima) else nome
    abaixo, distancia = vizinha(1)
    # Mais longe que uma entrelinha já é outro quadro: no recibo, o de baixo costuma ser o de quem paga
    continua = abaixo and (termina_em_conector(nome) or (distancia < 1.35 and _FIM_DE_NOME.search(normalizar(abaixo))))
    return f"{nome} {abaixo}" if continua else nome


def extrair_campos(
    segmentos: list[Segmento],
    texto: str,
    faixa: tuple[float, float] | None = None,
    altura_pagina: float | None = None,
) -> dict[str, CampoTexto]:
    """Extrai beneficiário, CPF/CNPJ, nº do documento, vencimento e valor."""
    campos: dict[str, CampoTexto] = {}

    # Quem paga não é quem recebe: o nome e o CNPJ do pagador não servem para o beneficiário
    pagador, _ = _buscar_campo(segmentos, ROTULOS_PAGADOR, extrair_beneficiario, faixa, altura_pagina)
    doc_pagador, _ = _buscar_campo(segmentos, ROTULOS_PAGADOR, extrair_cpf_cnpj, faixa, altura_pagina)
    nomes_do_pagador = {normalizar(str(n)) for n in ([pagador.valor, *pagador.alternativas] if pagador else [])}
    docs_do_pagador = {doc_pagador.valor, *doc_pagador.alternativas} if doc_pagador else set()

    def nome_de_quem_recebe(trecho: str) -> str | None:
        nome = extrair_beneficiario(trecho)
        return nome if nome and normalizar(nome) not in nomes_do_pagador else None

    buscas = {
        "beneficiario": (ROTULOS_BENEFICIARIO, nome_de_quem_recebe),
        "vencimento": (ROTULOS_VENCIMENTO, extrair_data),
        "numero_documento": (ROTULOS_DOCUMENTO, extrair_documento),
        "valor": (ROTULOS_VALOR, extrair_valor),
    }
    seg_beneficiario = None
    for nome, (rotulos, extrator) in buscas.items():
        campo, seg = _buscar_campo(segmentos, rotulos, extrator, faixa, altura_pagina)
        if campo:
            campos[nome] = campo
            if nome == "beneficiario":
                seg_beneficiario = seg

    if faixa is not None and not {"beneficiario", "numero_documento"} <= campos.keys():
        for nome, (valor, seg) in _pela_posicao(segmentos, faixa, nome_de_quem_recebe).items():
            if nome not in campos:
                campos[nome] = CampoTexto(valor, round(0.65 * seg.confianca, 3))
                if nome == "beneficiario":
                    seg_beneficiario = seg

    beneficiario = campos.get("beneficiario")
    if beneficiario and seg_beneficiario is not None:
        # O nome está no recibo e na ficha: numa delas a outra linha dele pode não ter saído legível
        iguais = [o for o in segmentos if o is seg_beneficiario or normalizar(o.texto) == normalizar(seg_beneficiario.texto)]
        beneficiario.valor = max((_nome_completo(segmentos, o, beneficiario.valor, nome_de_quem_recebe) for o in iguais), key=len)

    # Plano B: regex no texto corrido (ordem de leitura)
    texto_norm = normalizar_rotulo(texto)
    for nome, (regex, extrator) in _FALLBACK.items():
        if nome in campos:
            continue
        extrator = nome_de_quem_recebe if nome == "beneficiario" else extrator
        for m in regex.finditer(texto_norm):
            original = texto[m.start(1):m.end(1)]
            v = extrator(original)
            if v is not None:
                campos[nome] = CampoTexto(v, 0.6)
                break

    # CPF/CNPJ do beneficiário: no trecho do nome, logo ao lado/abaixo, ou perto do rótulo
    doc = None
    if seg_beneficiario is not None:
        vizinhos = sorted(
            (o for o in segmentos
             if o.pagina == seg_beneficiario.pagina
             and -seg_beneficiario.altura <= o.y0 - seg_beneficiario.y0 <= seg_beneficiario.altura * 3.5),
            key=lambda o: (abs(o.y0 - seg_beneficiario.y0), abs(o.x0 - seg_beneficiario.x0)),
        )
        doc = next((d for o in [seg_beneficiario, *vizinhos] if (d := extrair_cpf_cnpj(o.texto)) and d not in docs_do_pagador), None)
    if not doc and beneficiario:
        nome = normalizar(beneficiario.valor)
        doc = next((d for o in segmentos if nome in normalizar(o.texto) and (d := extrair_cpf_cnpj(o.texto))), None)
    if not doc:
        m = re.search(r"(?:bene\w{2,6}rio|cedente).{0,160}?(\d{2}\.?\d{3}\.?\d{3}\s?/\s?\d{4}\s?-?\s?\d{2})", texto_norm, re.S)
        if m:
            doc = extrair_cpf_cnpj(texto[m.start(1):m.end(1)])
    if doc and doc not in docs_do_pagador:
        campos["documento_beneficiario"] = CampoTexto(doc, 0.85)
    return campos


# --------------------------------------------------------------------------- guias de tributos e cabeçalhos

_GUIAS = [
    (r"documento de arrecadacao do simples nacional|simples nacional|\bdas[-\s]?mei\b", "Receita Federal - Simples Nacional (DAS)"),
    (r"\bdarf\b|documento de arrecadacao de receitas federais", "Receita Federal (DARF)"),
    (r"guia da previdencia social|\bgps\b[\s\S]{0,40}\binss\b", "INSS - Guia da Previdência Social (GPS)"),
    (r"fgts digital|guia do fgts|guia de recolhimento do fgts|\bgrf\b[\s\S]{0,30}fgts", "FGTS - Caixa Econômica Federal"),
    (r"\bdetran\b|licenciamento anual", "DETRAN"),
    (r"\bipva\b", "IPVA - Secretaria da Fazenda Estadual"),
    (r"\biptu\b", "IPTU - Prefeitura Municipal"),
    (r"documento de arrecadacao estadual|\bdae\b|\bgare\b|\bdarj\b", "Secretaria da Fazenda Estadual"),
    (r"\biss\b[\s\S]{0,30}prefeitura|\bnfs-?e\b[\s\S]{0,40}prefeitura", "Prefeitura Municipal (ISS)"),
]


def eh_nota_fiscal(texto: str) -> bool:
    """DANFE: acompanha a mercadoria, mas não tem código de barras para pagar."""
    return bool(re.search(r"\bdanfe\b|documento auxiliar da nota fiscal eletronica", normalizar(texto)))


def emitente_da_nota(segmentos: list[Segmento]) -> str | None:
    """Quem vendeu é a primeira empresa do DANFE; "Nome / Razão social", mais embaixo, é de quem comprou."""
    for s in sorted(segmentos, key=lambda s: s.y0):
        if "destinatario" in normalizar(s.texto):
            break
        trecho = re.sub(r"(?i)^\W*recebemos de\s+", "", s.texto)  # canhoto: "RECEBEMOS DE ACME LTDA OS PRODUTOS ..."
        fim = _fim_da_razao_social(normalizar(trecho))
        if fim:
            return extrair_beneficiario(trecho[:fim])
    return None


def identificar_guia(texto: str) -> str | None:
    """Reconhece guias de tributos, cujo "beneficiário" é o órgão arrecadador (não a empresa do texto)."""
    norm = normalizar(texto)
    for padrao, nome in _GUIAS:
        if re.search(padrao, norm):
            return nome
    return None


_NAO_E_NOME = re.compile(
    r"\bbanco\b|recibo|ficha|compensacao|pagavel|autenticacao|\bconta\b|fatura|segunda via|\b2a via\b|"
    r"documento de arrecadacao|boleto|nota fiscal|pagador|cliente|vencimento|linha digitavel|www\.|https?:|@|"
    r"\b\d{3}-[\dx]\b|\bdanfe\b|\bcomprovante\b"
)
_LOCAL_DE_PAGAMENTO = re.compile(r"\bpag(a\w*|ue|o)\b|\blocal\b|loteric|rede bancaria|correspondente|preferenc|internet")
_NOMES_BANCOS = {normalizar(nome).split(" (")[0] for nome in BANCOS.values()}
_MARCAS_DE_BANCO = {"itau", "caixa", "bb", "inter", "safra", "btg", "c6", "pagseguro", "daycoval", "original", "pan"}  # só o logotipo


def _eh_nome_de_banco(norm: str) -> bool:
    """O logotipo no alto do boleto é do banco, não de quem recebe."""
    norm = norm.strip(" .-|")
    return norm in _MARCAS_DE_BANCO or any(f"{norm} ".startswith(f"{b} ") for b in _NOMES_BANCOS)


def nome_no_cabecalho(segmentos: list[Segmento], altura_pagina: float | None) -> tuple[CampoTexto | None, str | None]:
    """Nome em destaque (fonte maior) no topo da página e CNPJ próximo — típico de contas de consumo."""
    if not segmentos:
        return None, None
    topo = min(s.y0 for s in segmentos)
    limite = topo + (altura_pagina * 0.22 if altura_pagina else 250)
    mediana = statistics.median(s.altura for s in segmentos)
    regiao = [s for s in segmentos if s.y0 <= limite]

    nome = None
    destaques = sorted((s for s in regiao if s.altura >= mediana * 1.25), key=lambda s: (-s.altura, s.y0))
    for s in destaques[:8]:
        norm = normalizar(s.texto)
        if _NAO_E_NOME.search(norm) or _eh_nome_de_banco(norm):
            continue
        candidato = extrair_beneficiario(s.texto)
        if candidato and len(candidato) >= 4 and len(candidato.split()) <= 10 and not RE_DATA.search(candidato):
            nome = CampoTexto(candidato, round(0.6 * s.confianca, 3))
            break

    documento = None
    for s in sorted(regiao, key=lambda s: s.y0):
        norm = normalizar(s.texto)
        if "pagador" in norm or "cliente" in norm or "sacado" in norm:
            continue
        encontrado = extrair_cpf_cnpj(s.texto)
        if encontrado and len(somente_digitos(encontrado)) == 14:
            documento = encontrado
            nome = nome or _nome_junto_do_cnpj(segmentos, s)
            break
    return nome, documento


def _nome_junto_do_cnpj(segmentos: list[Segmento], do_cnpj: Segmento) -> CampoTexto | None:
    """A empresa que emitiu a conta: no trecho do CNPJ, à esquerda dele ou logo acima ("NOME / endereço / CNPJ")."""
    alt = do_cnpj.altura
    perto = [do_cnpj] + sorted(
        (o for o in segmentos
         if o is not do_cnpj and o.pagina == do_cnpj.pagina and -alt * 0.5 <= do_cnpj.cy - o.cy <= alt * 7
         and o.x0 < do_cnpj.x1 and o.x1 > do_cnpj.x0 - alt * 30),
        key=lambda o: do_cnpj.cy - o.cy,
    )
    nomes = []
    for o in perto:
        norm = normalizar(o.texto)
        nome = extrair_beneficiario(o.texto) if not _NAO_E_NOME.search(norm) and not _eh_nome_de_banco(norm) else None
        if nome and len(nome) >= 4 and not RE_DATA.search(nome):
            conhecidas = sum(p in _VOCABULARIO for p in normalizar(nome).upper().split())
            nomes.append((bool(_FIM_DE_NOME.search(norm)) * 2 + min(conhecidas, 2), nome, o))
    if not nomes:
        return None
    _, nome, origem = max(nomes, key=lambda n: n[0])  # empate: o mais perto do CNPJ
    return CampoTexto(nome, round(0.6 * origem.confianca, 3))
