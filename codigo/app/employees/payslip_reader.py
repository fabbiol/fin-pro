"""Leitura dos holerites: um PDF com todos os funcionários, um arquivo por pessoa ou uma foto.

* cada página é lida pelo texto do PDF; página escaneada e foto passam pelo OCR, tudo no próprio servidor;
* a página pode ter duas vias do mesmo holerite (a da empresa e a do funcionário): elas viram um holerite só;
* cada pessoa fica com o seu próprio arquivo, só com as páginas dela. Se a mesma página tiver duas pessoas, cada uma fica com
  a imagem da sua parte, para o holerite de um nunca mostrar o salário do outro;
* o que não deu para ler vem vazio, para a pessoa preencher na conferência. Nada é adivinhado em silêncio.
"""

from __future__ import annotations

import io
import logging
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import date

import numpy as np

from ..boleto.leitores import PDFIUM_LOCK, _segmentos_textpage, abrir_imagem, eh_pdf, texto_de_segmentos
from ..boleto.ocr import motor_ocr
from ..boleto.texto import RE_CNPJ, RE_CPF, RE_MOEDA, Segmento, agrupar_linhas, corrigir_ligaduras, normalizar
from ..pix import cpf_valido
from .models import ADVANCE, INSTALLMENTS, OVERTIME, PAYMENT, TERMINATION, THIRTEENTH, VACATION

log = logging.getLogger("leitor_boletos.funcionarios")

MAX_PAGES = 300
MIN_LETTERS = 40  # menos que isso no texto da página: é imagem (OCR) ou página em branco
OCR_SCALE = 2.5  # ~180 dpi
CROP_SCALE = 200 / 72

MONTHS = ("janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro")
_DATE = r"(\d{2})\s?[/.\-]\s?(\d{2})\s?[/.\-]\s?(\d{4})"
_NOT_DIGIT = r"[^0-9\n]"
RE_TITLE = re.compile(r"^\W*(?:aviso\s+e\s+)?(?:recibo\s+d[eo]|demonstrativo\s+d[eo]\s+pagamento|contra-?\s?cheque|holerite|"
                      r"folha\s+de\s+pagamento|termo\s+de\s+(?:rescisao|quitacao))")
RE_NET = re.compile(r"\bliquid(?:o\b|\W|$)")  # não pega "importância líquida", da declaração do recibo
# "outubro/novembro de 2026", da Prestação de Serviço: vale o mês em que o período fecha
RE_PERIOD = re.compile(rf"\b(?:{'|'.join(MONTHS)})(?: de 20\d\d)? ?/ ?({'|'.join(MONTHS)})(?: de)? (20\d\d)\b")
RE_MONTH_NAME = re.compile(rf"\b({'|'.join(MONTHS)})\s*(?:/|-|de|\s)\s*(20\d{{2}})\b")
RE_MONTH_LABEL = re.compile(rf"\b(?:mes|competencia|referencia|ref|periodo|folha)\b{_NOT_DIGIT}{{0,25}}(0[1-9]|1[0-2])\s*/\s*(20\d{{2}})(?!\d)")
RE_MONTH = re.compile(r"(?<![\d/])(0[1-9]|1[0-2])\s*/\s*(20\d{2})(?![\d/])")
RE_MONTH_PERIOD = re.compile(rf"{_DATE}\s*(?:a|ate|-)\s*{_DATE}")
RE_PAID_ON = re.compile(rf"\b(?:data d[eo] (?:pagamento|credito|deposito)|pago em|creditado em){_NOT_DIGIT}{{0,12}}{_DATE}")
RE_ACQUISITION = re.compile(rf"aquisitiv\w*{_NOT_DIGIT}{{0,40}}{_DATE}\s*(?:a|ate|-)\s*{_DATE}")
RE_REST = re.compile(rf"(?:gozo|fruicao|descanso|periodo de ferias|ferias de){_NOT_DIGIT}{{0,40}}{_DATE}\s*(?:a|ate|-)\s*{_DATE}")
RE_SOLD = re.compile(r"abono\s+pecuniario[^0-9\n]{0,30}(\d{1,2})(?:,00)?\s*dias?")
# rótulos dos dados da pessoa: "Nome do Funcionário", com o valor ao lado ou embaixo
LABELS = {
    "nome": re.compile(r"^(?:nome(?: do| da)?(?: funcionario| empregado| colaborador| trabalhador)?|funcionario|empregado|colaborador)\b"
                       r"(?:\s*\(a\))?"),
    "codigo": re.compile(r"^(?:codigo|cod\.?|matricula|registro|chapa)\b(?! *(?:desc|e\b))"),
    "cargo": re.compile(r"\b(?:cargo|funcao)\b"),
    "departamento": re.compile(r"\b(?:departamento|depto\.?|setor|secao)(?=\s|:|$)"),
    "admissao": re.compile(r"\badm(?:issao)?\b"),
}
RE_LABEL_WORD = re.compile(r"\b(?:nome|cbo|funcao|cargo|admissao|codigo|matricula|departamento|setor|secao|filial|cpf|pis|data|banco|agencia|conta|"
                           r"endereco|empresa|empregador|cidade|bairro|recibo|pagamento|referencia|descricao|competencia|mes|folha)\b")
# o que se lê num holerite, e não num boleto, numa nota fiscal ou num comprovante do banco (veja ``is_payslip``)
PAYROLL_WORDS = tuple(re.compile(pattern) for pattern in (
    r"holerite|contra-?\s?cheque|folha\s*de\s*pagamento|recibo\s*de\s*(?:pagamento\s*de\s*salario|ferias|quitacao)|rescisao\s*d[eo]\s*contrato",
    r"\bsal(?:ario|\.)?\s*(?:base|contratual|nominal|empregado|mensal|cont)", r"\bf\.?g\.?t\.?s", r"\badm(?:issao)?\b", r"\bcbo\b",
    r"funcionari[oa]|empregad[oa]|colaborador|trabalhador", r"proventos|(?:13\S{0,2}|decimo\s*terceiro)\s*salario", r"aquisitiv|aviso\s*previo",
))
RE_EMPLOYER_LABEL = re.compile(r"(?i)^\s*(?:empresa|empregador|raz[aã]o social)\s*[:.-]+")  # "Empresa Modelo Ltda" não é rótulo
# "12 MARIA EXEMPLO (AUXILIAR)": sem rótulo e sem CPF, como nos recibos do 13º. O código na frente e a função depois dizem que é a pessoa
RE_PERSON = re.compile(r"^\s*(?P<code>\d{1,10}\s*[-.]?\s*)?[^\W\d_][^\d(]+\([^()]{2,60}\)?\s*$")
RE_COMPANY = re.compile(r"\b(?:ltda|eireli|epp|me|s/?\.?a|mei|cia|industria|comercio|servicos|construtora|mineracao|transportes)\b")
# rótulos do rodapé e o campo que cada um preenche ("" = só para não confundir a posição)
FOOTER = (
    ("salario_base", re.compile(r"sal(?:ario|\.)?\s*(?:base|contratual|nominal)")),
    ("", re.compile(r"sal(?:ario|\.)?\s*(?:cont\w*|c)\.?\s*(?:inss|prev)")),
    ("", re.compile(r"base\s*(?:calc\w*)?\.?\s*(?:do\s*)?fgts")),
    ("fgts", re.compile(r"(?:valor\s*(?:do\s*)?)?f\.?g\.?t\.?s\.?\s*(?:do\s*)?mes")),
    ("", re.compile(r"base\s*(?:calc\w*)?\.?\s*(?:do\s*)?ir(?:rf)?")),
    ("", re.compile(r"faixa\s*ir(?:rf)?")),
)


class PayslipError(ValueError):
    """Arquivo que não dá para abrir; a mensagem já vai pronta para a tela."""


@dataclass
class Page:
    """Uma página lida, com o texto e a posição de cada trecho."""
    index: int
    width: float
    height: float
    segments: list[Segmento]
    scanned: bool = False
    turn: float = 0.0  # quanto girar a imagem (graus, anti-horário) para o texto ficar de pé e reto

    @property
    def text(self) -> str:
        return texto_de_segmentos(self.segments)


@dataclass
class Crop:
    """A faixa da página que é de uma pessoa só (topo e base em fração da altura, já com a página de pé)."""
    page: int
    turn: float
    top: float
    bottom: float


@dataclass
class Draft:
    """Um holerite encontrado no arquivo, ainda por conferir."""
    data: dict
    pages: list[int]
    crop: Crop | None = None  # só quando a mesma página tem mais de uma pessoa
    lines: list[str] = field(default_factory=list)


def is_payslip(text: str) -> bool:
    """O texto é de holerite? É o que manda para esta aba o que chega misturado com os boletos (veja ``servico_leitura``)."""
    clean = normalizar(text)
    return (bool(re.search(r"\bliquid(?:os?\b|\W|$)", clean)) and not re.search(r"nota\s*fiscal|\bnfs?-?\s?e\b|\bdanfs?e", clean)
            and sum(bool(word.search(clean)) for word in PAYROLL_WORDS) >= 3)


# --------------------------------------------------------------------------- textos e números


def plain(text) -> str:
    """Sem acento, minúsculo e com um espaço só: para comparar nomes."""
    clean = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", clean).strip().lower()


def name_parts(name: str) -> tuple[str, set[str]]:
    """O primeiro nome e os sobrenomes (sem "de", "da"…), para comparar nomes escritos de jeitos diferentes."""
    first, *others = re.findall(r"[a-z0-9]+", plain(name)) or [""]
    return first, {word for word in others if word not in ("de", "da", "do", "das", "dos", "e")}


def _amounts(text: str) -> list[tuple[float, int, int]]:
    """Os valores em reais do texto: ``[(valor, início, fim), ...]``."""
    return [(float(m.group(1).replace(".", "") + "." + m.group(2)), m.start(), m.end()) for m in RE_MOEDA.finditer(text)]


def _day(parts) -> date | None:
    try:
        return date(int(parts[2]), int(parts[1]), int(parts[0]))
    except ValueError:
        return None


def _center(segment: Segmento, start: int, end: int) -> float:
    """O meio de um pedaço do trecho, para saber em que coluna ele está."""
    size = max(len(segment.texto), 1)
    return segment.x0 + (segment.x1 - segment.x0) * (start + end) / 2 / size


def _tokens(line: list[Segmento]) -> list[tuple[float, float]]:
    """Os valores de uma linha: ``[(valor, posição na horizontal), ...]``."""
    return [(value, _center(s, a, b)) for s in line for value, a, b in _amounts(s.texto)]


def _line_text(line: list[Segmento]) -> str:
    return " ".join(s.texto for s in line)


# --------------------------------------------------------------------------- páginas do arquivo


def _score(segments: list[Segmento]) -> int:
    """Quantas palavras de holerite foram lidas. Zero se a página estiver deitada ou de cabeça para baixo."""
    long = [s for s in segments if len(s.texto) >= 6]
    if sum(s.altura > s.x1 - s.x0 for s in long) * 2 > len(long):
        return 0
    texts = [(normalizar(s.texto), s) for s in segments]

    def average(pattern: str, axis) -> float | None:
        found = [axis(s) for text, s in texts if re.search(pattern, text)]
        return sum(found) / len(found) if found else None

    left, right = average(r"^cod\b|descricao", lambda s: s.x0), average(r"descontos", lambda s: s.x0)
    top, bottom = average(r"^recibo|\bcnpj\b|\bcpf\b|\badm", lambda s: s.cy), average(r"liquid|\bbase\b|fgts", lambda s: s.cy)
    if (left is not None and right is not None and left > right) or (top is not None and bottom is not None and top > bottom):
        return 0
    text = " ".join(text for text, _ in texts)
    return sum(word in text for word in ("liquid", "vencimentos", "descontos", "salario", "admissao", "cpf", "funcionario", "recibo", "inss"))


def _horizontal(segments: list[Segmento]) -> list[Segmento]:
    """Sem o texto na vertical (a declaração na borda do recibo), que entraria no meio das linhas."""
    letters = Counter(round(s.x0 / 3) for s in segments if len(s.texto) == 1 and s.texto.isalpha())
    columns = [x for x, count in letters.items() if count >= 8]
    return [s for s in segments if not (len(s.texto) >= 6 and s.altura > s.x1 - s.x0)
            and not (len(s.texto) <= 2 and any(abs(s.x0 / 3 - x) <= 1 for x in columns))]


def _skew(segments: list[Segmento]) -> float:
    """A inclinação da foto, em graus: a que deixa mais trechos alinhados na mesma linha."""
    if len(segments) < 8:
        return 0.0
    x = np.array([(s.x0 + s.x1) / 2 for s in segments])
    y = np.array([s.cy for s in segments])
    tolerance = float(np.median([s.altura for s in segments])) * 0.2
    far = np.abs(x[:, None] - x[None, :]) > tolerance * 10

    def aligned(angle: float) -> int:
        level = y - x * math.tan(math.radians(angle))
        return int(np.count_nonzero((np.abs(level[:, None] - level[None, :]) < tolerance) & far))

    straight = aligned(0.0)
    best = max((a / 4 for a in range(-32, 33)), key=aligned)
    return best if aligned(best) > straight * 1.15 else 0.0


def _turned(segments: list[Segmento], angle: float, width: int, height: int) -> list[Segmento]:
    """As posições dos trechos depois de girar a imagem ``angle`` graus em volta do centro."""
    sin, cos = math.sin(math.radians(angle)), math.cos(math.radians(angle))
    turned = []
    for s in segments:
        dx, dy, wide = (s.x0 + s.x1) / 2 - width / 2, s.cy - height / 2, s.x1 - s.x0
        x, y = width / 2 + dx * cos + dy * sin, height / 2 - dx * sin + dy * cos
        tall = max(s.altura - wide * abs(sin), s.altura * 0.35)
        turned.append(Segmento(s.texto, x - wide / 2, y - tall / 2, x + wide / 2, y + tall / 2, s.pagina, s.confianca))
    return turned


def _ocr(image, index: int, angles: list[int]) -> Page:
    """Lê a imagem de uma página. ``angles``: os giros a tentar; o que der certo passa para a frente, para a próxima página."""
    best, best_score = Page(index, image.width, image.height, [], True), -1
    for angle in list(angles):
        turned = image.rotate(angle, expand=True, fillcolor="white") if angle else image
        segments = motor_ocr.reconhecer(turned, index, desvirar=False)
        score = _score(segments)
        if score > best_score:
            best, best_score = Page(index, turned.width, turned.height, segments, True, angle), score
        if score >= 3:
            angles.insert(0, angles.pop(angles.index(angle)))
            break
    best.segments = _horizontal(best.segments)
    skew = _skew(best.segments)
    if skew:
        best.segments, best.turn = _turned(best.segments, skew, int(best.width), int(best.height)), best.turn + skew
    return best


def read_pages(data: bytes, on_progress=None) -> list[Page]:
    """As páginas do arquivo, uma por vez (um PDF de 200 páginas não ocupa a memória toda)."""
    report = on_progress or (lambda **_: None)
    if not eh_pdf(data):
        try:
            image = abrir_imagem(data)
        except Exception as exc:
            raise PayslipError("Não consegui abrir este arquivo. Envie um PDF ou uma foto (JPG, PNG ou HEIC).") from exc
        report(pagina=1, paginas=1, etapa="ocr")
        return [_ocr(image, 0, [0, 90, 270, 180]) if motor_ocr.disponivel else Page(0, image.width, image.height, [], True)]

    import pypdfium2 as pdfium

    with PDFIUM_LOCK:
        try:
            document = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as exc:
            raise PayslipError("Não consegui abrir este PDF. Se ele tiver senha, salve uma cópia sem senha e envie de novo.") from exc
        total = len(document)
    pages: list[Page] = []
    angles = [0, 90, 270, 180]
    try:
        if total > MAX_PAGES:
            raise PayslipError(f"Este PDF tem {total} páginas. Divida em arquivos de até {MAX_PAGES} páginas.")
        for index in range(total):
            report(pagina=index + 1, paginas=total, etapa="iniciando")
            image = None
            with PDFIUM_LOCK:
                page = document[index]
                try:
                    width, height = page.get_size()
                    textpage = page.get_textpage()
                    try:
                        segments = _segmentos_textpage(textpage, height, index)
                    finally:
                        textpage.close()
                    if sum(c.isalnum() for s in segments for c in s.texto) < MIN_LETTERS:
                        image = page.render(scale=OCR_SCALE).to_pil().convert("RGB")
                finally:
                    page.close()
            if image is None:
                pages.append(Page(index, width, height, _horizontal(segments)))
                continue
            if image.convert("L").getextrema()[0] > 200:
                continue  # página em branco (verso da folha)
            report(etapa="ocr")
            pages.append(_ocr(image, index, angles) if motor_ocr.disponivel else Page(index, width, height, segments, True))
    finally:
        with PDFIUM_LOCK:
            document.close()
    if not pages:
        raise PayslipError("Este PDF está em branco.")
    return pages


# --------------------------------------------------------------------------- blocos: as vias (ou pessoas) de uma página


def _is_title(line: list[Segmento]) -> bool:
    return any(RE_TITLE.search(normalizar(s.texto)) for s in line) and not _tokens(line)


def _is_net(line: list[Segmento]) -> bool:
    return bool(RE_NET.search(normalizar(_line_text(line))))


def _is_header(line: list[Segmento]) -> bool:
    """A linha dos títulos da tabela (Descrição · Referência · Vencimentos · Descontos)."""
    text = normalizar(_line_text(line))
    return bool(re.search(r"vencimento|provento|creditos", text) and re.search(r"descontos?|debitos", text)
                and not re.search(r"\btotal", text) and not _tokens(line))


def _blocks(page: Page) -> list[list[list[Segmento]]]:
    """As linhas de cada holerite da página (uma página pode ter duas vias, uma embaixo da outra ou lado a lado)."""
    halves = [page.segments]
    nets = [s for s in page.segments if RE_NET.search(normalizar(s.texto))]
    if any(abs(a.cy - b.cy) < a.altura and a.x1 < page.width / 2 < b.x0 for a in nets for b in nets):
        left = [s for s in page.segments if (s.x0 + s.x1) / 2 < page.width / 2]
        halves = [left, [s for s in page.segments if (s.x0 + s.x1) / 2 >= page.width / 2]]
    blocks: list[list[list[Segmento]]] = []
    for segments in halves:
        lines = agrupar_linhas(segments)
        by_table = any(_is_header(line) for line in lines)
        current: list[list[Segmento]] = []
        started = closed = False  # já passou pelo título da tabela / pelo líquido
        for line in lines:
            header, net = _is_header(line), _is_net(line)
            if (started and (header or _is_title(line))) or (closed and net and not by_table):
                # começa outro holerite: neste título ou, se ele não foi lido, logo depois do último valor do anterior
                amounts = [i for i, previous in enumerate(current) if _tokens(previous)]
                cut = len(current) if _is_title(line) or not amounts else amounts[-1] + 1
                blocks.append(current[:cut])
                current, started, closed = current[cut:], False, False
            current.append(line)
            started, closed = started or header or net, closed or net
        if current and not started and blocks:
            blocks[-1] += current  # sobra do rodapé, sem tabela nem líquido
        elif current:
            blocks.append(current)
    return blocks


# --------------------------------------------------------------------------- campos de um holerite


def _column(line: list[Segmento], pattern: str) -> tuple[float, float] | None:
    """Onde está o título de uma coluna: ``(começo, meio)`` na horizontal."""
    for segment in line:
        match = re.search(pattern, normalizar(segment.texto))
        if match:
            return _center(segment, match.start(), match.start()), _center(segment, match.start(), match.end())
    return None


def _kind(head: str) -> tuple[str, str]:
    """O tipo e a parcela, só pelo que está no cabeçalho (nos itens aparecem férias e 13º de outros recibos)."""
    if re.search(r"rescis|quitacao", head):
        return TERMINATION, ""
    if re.search(r"(?:13|\b[il]3)\S{0,2}\s*(?:sal|parc)|decimo\s+terceiro|gratificacao\s+natalina", head):  # na foto, "13º" pode virar "i3°"
        first = re.search(r"\b(?:1|primeira)\s*[ao.]?\s*parc|adianta", head)
        second = re.search(r"\b(?:2|segunda)\s*[ao.]?\s*parc|parcela\s+final", head)
        whole = re.search(r"parcela\s+unica|integral", head)
        return THIRTEENTH, INSTALLMENTS[0] if first else INSTALLMENTS[1] if second else INSTALLMENTS[2] if whole else ""
    if re.search(r"\bferias\b", head):
        return VACATION, ""
    # só com "recibo de…" na frente: muita empresa tem "prestação de serviços" no próprio nome
    if re.search(r"horas?\s+extras?|\b(?:recibo|demonstrativo|resumo)[^\S\n]+(?:d[ae][^\S\n]+)?prestacao\s+de\s+servicos?", head):
        return OVERTIME, ""
    if re.search(r"\badiantamento\b|\bvale\b", head):
        return ADVANCE, ""
    return PAYMENT, ""


def _month(text: str) -> str:
    match = RE_PERIOD.search(text) or RE_MONTH_NAME.search(text)
    if match:
        return f"{match.group(2)}-{MONTHS.index(match.group(1)) + 1:02d}"
    match = RE_MONTH_LABEL.search(text) or RE_MONTH.search(text)
    if match:
        return f"{match.group(2)}-{match.group(1)}"
    match = RE_MONTH_PERIOD.search(text)
    if match and match.group(2, 3) == match.group(5, 6):  # 01/11/2026 a 30/11/2026
        return f"{match.group(3)}-{match.group(2)}"
    return ""


def _clean_name(text: str) -> str:
    """Só o nome: tira o código da frente, o cargo entre parênteses e a pontuação."""
    text = re.sub(r"\(.*", "", text)
    text = re.sub(r"^\s*(?:\d+\s*[-.]?\s*)+", "", text)
    text = re.split(r"\s+-\s+|\s{2,}|\d", text)[0]
    text = re.sub(r"[^A-Za-zÀ-ÿ' .]", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" .-'")
    words = [w for w in text.split() if len(w) > 1]
    is_name = 2 <= len(words) <= 12 and not RE_COMPANY.search(normalizar(text)) and not RE_LABEL_WORD.search(normalizar(text))
    return text if is_name else ""


def _labelled(lines: list[list[Segmento]], label: re.Pattern, accept=lambda text: text) -> str:
    """O valor de um rótulo, já conferido por ``accept`` (que devolve "" para o que não serve).

    Com dois-pontos ("Departamento: OBRAS") o valor está na mesma linha; num título de coluna, embaixo dele."""
    for row, line in enumerate(lines):
        for i, segment in enumerate(line):
            match = label.search(normalizar(segment.texto))
            if not match:
                continue
            rest = segment.texto[match.end():]
            beside = line[i + 1].texto if i + 1 < len(line) else ""
            below = [s for low in lines[row + 1:row + 2] for s in low
                     if s.x0 < segment.x1 + segment.altura and s.x1 > segment.x0 - segment.altura]
            under = below[0].texto if below else ""
            options = (rest, beside, under) if ":" in segment.texto else (rest, under, beside)
            for text in options:
                value = accept(text.strip(" .:-"))
                if value:
                    return value
    return ""


def _short(text: str) -> str:
    """Cargo ou departamento: até o próximo rótulo ou número (a coluna do lado às vezes vem grudada)."""
    text = re.split(r"\s{2,}|\s+\S+:|\d", text)[0].strip()[:60]
    return "" if not re.search(r"[A-Za-z]{3}", text) or RE_LABEL_WORD.fullmatch(normalizar(text)) else text


def _iso_day(text: str) -> str:
    match = re.search(_DATE, text)
    day = _day(match.groups()) if match else None
    return day.isoformat() if day else ""


def _known_name(text: str, known: list[str]) -> str:
    """O nome de quem já está no cadastro e aparece no holerite, em qualquer lugar dele. Só vale se for um só."""
    text = plain(text)
    found = {plain(name): name for name in known if " " in plain(name) and re.search(rf"\b{re.escape(plain(name))}\b", text)}
    whole = [name for key, name in found.items() if not any(key != other and key in other for other in found)]
    return whole[0] if len(whole) == 1 else ""


def _person(lines: list[list[Segmento]]) -> dict:
    """Nome, CPF, código, cargo, departamento e admissão."""
    found = dict.fromkeys(("nome", "cpf", "codigo", "cargo", "departamento", "admissao"), "")
    text = "\n".join(_line_text(line) for line in lines)
    for match in RE_CPF.finditer(text):
        digits = re.sub(r"\D", "", match.group(0))
        if cpf_valido(digits):
            found["cpf"] = f"{digits[:3]}.{digits[3:6]}.{digits[6:9]}-{digits[9:]}"
            break
    if not found["cpf"]:
        match = re.search(r"cpf\D{0,6}(\d{11})(?!\d)", normalizar(text))
        if match and cpf_valido(match.group(1)):
            digits = match.group(1)
            found["cpf"] = f"{digits[:3]}.{digits[3:6]}.{digits[6:9]}-{digits[9:]}"

    raw = ""
    for line in lines:  # "12 MARIA EXEMPLO (AUXILIAR) - CPF: ..."
        whole = _line_text(line)
        where = normalizar(whole).find("cpf")
        if where > 0 and _clean_name(whole[:where]):
            raw = whole[:where]
            break
    raw = raw or _labelled(lines, LABELS["nome"], lambda text: text if _clean_name(text) else "")
    for n, whole in enumerate(map(_line_text, lines if not raw else []), 1):
        match = RE_PERSON.search(whole)
        # na foto, o código às vezes não é lido: sem ele, só vale a linha logo acima da tabela, que é a do nome
        if match and (match["code"] or n == len(lines)) and _clean_name(whole):
            raw = whole
            break
    if raw:
        found["nome"] = _clean_name(raw)
        code = re.match(r"\s*(\d{1,10})\b", raw)
        role = re.search(r"\(([^)]{2,60})\)", raw)
        found["codigo"], found["cargo"] = code.group(1) if code else "", role.group(1).strip() if role else ""
    found["codigo"] = found["codigo"] or _labelled(lines, LABELS["codigo"], lambda text: text if re.fullmatch(r"\d{1,10}", text) else "")
    found["cargo"] = found["cargo"] or _labelled(lines, LABELS["cargo"], _short)
    found["departamento"] = _labelled(lines, LABELS["departamento"], _short)
    found["admissao"] = _labelled(lines, LABELS["admissao"], _iso_day)
    return found


def _employer(lines: list[list[Segmento]]) -> dict:
    """Quem paga: o CNPJ e o nome que está junto dele (na mesma linha ou na de cima)."""
    for row, line in enumerate(lines[:12]):
        for segment in line:
            match = RE_CNPJ.search(segment.texto)
            if not match:
                continue
            beside = re.sub(r"(?i)\bcnpj\b.*$", "", segment.texto[:match.start()]).strip(" -:")
            near = [RE_EMPLOYER_LABEL.sub("", t).strip() for t in (beside, lines[row - 1][0].texto if row else "")]
            near = [t for t in near if t and (re.match(r"empresa \w", normalizar(t)) or not RE_LABEL_WORD.match(normalizar(t)))]
            name = next((t for t in near if RE_COMPANY.search(normalizar(t))), near[0] if near else "")
            return {"empregador": re.sub(r"\s+", " ", name).strip()[:120], "empregador_cnpj": re.sub(r"\s", "", match.group(0))}
    return {"empregador": "", "empregador_cnpj": ""}


def _items(lines: list[list[Segmento]], header: int) -> tuple[list[dict], float | None, float | None]:
    """Os itens da tabela e os dois totais. A coluna de cada valor é a mais próxima do título dela."""
    head = lines[header]
    income, discount = _column(head, r"vencimentos?|proventos?|creditos")[1], _column(head, r"descontos?|debitos")[1]
    reference = _column(head, r"refer\w*|quant\w*|\bref\b|qtde?")
    name_start = (_column(head, r"desc?ric\w*|\bhistorico|\beventos?|\bverbas?") or (head[0].x0, 0))[0]
    boundary = (income + discount) / 2
    if reference and name_start < reference[0] < income:
        values_from, reference_from = (reference[1] + income) / 2, reference[0] - (reference[0] - name_start) / 4
    else:
        values_from = reference_from = income - (discount - income) / 2
    items: list[dict] = []
    totals: tuple[float | None, float | None] = (None, None)
    for line in lines[header + 1:]:
        text = normalizar(_line_text(line))
        values = [(v, x) for v, x in _tokens(line) if x > values_from]
        described = re.sub(r"[^a-z]", "", text)
        if RE_NET.search(text) or any(pattern.search(text) for _, pattern in FOOTER[:3]):
            break
        # nenhum item tem vencimento e desconto juntos: são os totais, mesmo com um aviso escrito ao lado ("Saída-> … Motivo-> …")
        both = any(x <= boundary for _, x in values) and any(x > boundary for _, x in values)
        if values and (not described or both or re.search(r"\btota(?:l|is)\b", text)):
            totals = (next((v for v, x in values if x <= boundary), None), next((v for v, x in values if x > boundary), None))
            break
        if not values or not described:
            continue
        value, x = values[-1]
        name = _line_text([s for s in line if s.x0 < reference_from])
        quantity = _line_text([s for s in line if reference_from <= s.x0 and (s.x0 + s.x1) / 2 <= values_from])
        name = RE_MOEDA.sub("", re.sub(r"^\s*\d{1,6}\s+", "", name))
        items.append({"descricao": re.sub(r"\s+", " ", name).strip(" -|")[:80] or "Item", "referencia": quantity.strip()[:20],
                      "vencimento": value if x <= boundary else None, "desconto": value if x > boundary else None})
    return items, totals[0], totals[1]


def _after_label(lines: list[list[Segmento]], pattern: re.Pattern) -> float | None:
    """O valor que vem depois do rótulo na mesma linha ou, se não houver, na linha de baixo."""
    for row, line in enumerate(lines):
        for segment in line:
            match = pattern.search(normalizar(segment.texto))
            if not match or "base" in normalizar(segment.texto):
                continue
            at = _center(segment, match.start(), match.end())
            values = [v for v, x in _tokens(line) if x > at]
            if values:
                return values[-1]
            below = _tokens(lines[row + 1]) if row + 1 < len(lines) else []
            if below:
                return min(below, key=lambda t: abs(t[1] - at))[0]
    return None


def _footer(lines: list[list[Segmento]]) -> dict:
    """Salário base e FGTS: rótulos numa linha e os valores na de baixo (ou ao lado de cada rótulo)."""
    for row, line in enumerate(lines):
        labels = []
        for segment in line:
            text = normalizar(segment.texto)
            for key, pattern in FOOTER:
                labels += [(_center(segment, m.start(), m.end()), key) for m in pattern.finditer(text)]
        labels = sorted(set(labels))
        if len(labels) < 2 or not any(key for _, key in labels):
            continue
        beside = _tokens(line)
        values = beside or next((_tokens(below) for below in lines[row + 1:row + 3] if _tokens(below)), [])
        if not values:
            continue
        if len(values) == len(labels):
            return {key: value for (_, key), (value, _) in zip(labels, values, strict=True) if key}
        return {key: min(values, key=lambda t: abs(t[1] - x))[0] for x, key in labels if key}
    base = _after_label(lines, re.compile(r"salario\s*(?:base|contratual)"))
    return {"salario_base": base} if base else {}


def parse(lines: list[list[Segmento]], known: list[str] = ()) -> dict:
    """Os dados de um holerite. O que não foi lido vem vazio (textos) ou ``None`` (valores).

    ``known``: os nomes do cadastro, para achar a pessoa num modelo de holerite em que o lugar do nome não foi reconhecido."""
    header = next((i for i, line in enumerate(lines) if _is_header(line)), None)
    first_amount = next((i for i, line in enumerate(lines) if _tokens(line)), 10)
    head_lines = lines[:header if header is not None else first_amount]
    head = normalizar("\n".join(_line_text(line) for line in head_lines))
    text = normalizar("\n".join(_line_text(line) for line in lines))
    kind, installment = _kind(head)
    items, income, discounts = _items(lines, header) if header is not None else ([], None, None)
    if income is None:
        income = _after_label(lines, re.compile(r"total\s*(?:de\s*|dos\s*)?(?:vencimentos|proventos|creditos)"))
    if discounts is None:
        discounts = _after_label(lines, re.compile(r"total\s*(?:de\s*|dos\s*)?(?:descontos|debitos)"))
    if income is None and any(i["vencimento"] for i in items):
        income = round(sum(i["vencimento"] or 0 for i in items), 2)
    if discounts is None and items:
        discounts = round(sum(i["desconto"] or 0 for i in items), 2)
    net = _after_label(lines, RE_NET)
    due = round(income - (discounts or 0), 2) if income is not None else None
    if net != due and any(value == due for line in lines for value, _ in _tokens(line)):
        net = due  # o rótulo "Líquido" não foi lido, mas o valor que fecha a conta está na folha

    def discounted(pattern: str) -> float | None:
        values = [i["desconto"] for i in items if i["desconto"] and re.search(pattern, normalizar(i["descricao"]))]
        return round(sum(values), 2) if values else None

    data = {"tipo": kind, "parcela": installment, "competencia": _month(head) or _month(text), **_person(head_lines), **_employer(lines),
            "valor": net, "proventos": income, "descontos": discounts, "salario_base": None, "fgts": None, **_footer(lines),
            "inss": discounted(r"\binss\b|previdencia"), "irrf": discounted(r"\bi\.?r\.?r?\.?f?\b|imposto\s+de\s+renda"), "itens": items,
            "data_pagamento": "", "periodo_inicio": "", "periodo_fim": "", "data_inicio": "", "data_fim": "", "dias_vendidos": None,
            "mes_suposto": False,
            "pessoas": len({re.sub(r"\D", "", m.group(0)) for m in RE_CPF.finditer(text) if cpf_valido(re.sub(r"\D", "", m.group(0)))})}
    paid = RE_PAID_ON.search(text)
    if paid and _day(paid.groups()):
        data["data_pagamento"] = _day(paid.groups()).isoformat()
    if kind == VACATION:
        for pattern, start, end in ((RE_ACQUISITION, "periodo_inicio", "periodo_fim"), (RE_REST, "data_inicio", "data_fim")):
            match = pattern.search(text)
            first, last = (_day(match.groups()[:3]), _day(match.groups()[3:])) if match else (None, None)
            if first and last and first < last:
                data[start], data[end] = first.isoformat(), last.isoformat()
        sold = RE_SOLD.search(text)
        data["dias_vendidos"] = int(sold.group(1)) if sold else None
        data["competencia"] = (_month(head) if RE_MONTH_NAME.search(head) or RE_MONTH_LABEL.search(head) else "") or data["data_inicio"][:7]
    if not (data["nome"] or data["cpf"]):
        data["nome"] = _known_name(text, known)
    if kind == THIRTEENTH and not data["competencia"]:
        year = re.search(r"(?<!\d\d/\d\d/)\b(20\d{2})\b", head)  # o ano da admissão, numa data completa, não serve
        data["competencia"] = f"{year.group(1)}-{'11' if installment == INSTALLMENTS[0] else '12'}" if year else ""
        data["mes_suposto"] = bool(year)  # veio da parcela: se a pessoa trocar a parcela, a tela troca o mês junto
    return data


# --------------------------------------------------------------------------- juntar páginas e vias


def _same_person(a: dict, b: dict) -> bool:
    if a["cpf"] and b["cpf"]:
        return a["cpf"] == b["cpf"]
    if a["codigo"] and b["codigo"] and a["codigo"] != b["codigo"]:
        return False
    return bool(a["nome"]) and plain(a["nome"]) == plain(b["nome"])


def _same_payslip(a: dict, b: dict) -> bool:
    return (_same_person(a, b) and a["tipo"] == b["tipo"] and a["parcela"] == b["parcela"]
            and (not a["competencia"] or not b["competencia"] or a["competencia"] == b["competencia"])
            and (a["valor"] is None or b["valor"] is None or a["valor"] == b["valor"]))


def _merge(draft: Draft, data: dict, page: int) -> None:
    """Junta a outra via ou a continuação: completa o que faltava e soma os itens da página seguinte."""
    if draft.data["valor"] is None and data["itens"]:
        draft.data["itens"] = [*draft.data["itens"], *data["itens"]]
        draft.data["proventos"] = draft.data["descontos"] = None
    for key, value in data.items():
        if draft.data.get(key) in (None, "", []) and value not in (None, "", []):
            draft.data[key] = value
    if page not in draft.pages:
        draft.pages.append(page)


def read(data: bytes, on_progress=None, known: list[str] = (), pages: list[Page] | None = None) -> list[Draft]:
    """Os holerites que estão no arquivo, cada um com os seus dados e as suas páginas. ``known``: os nomes do cadastro;
    ``pages``: as páginas, quando já foram lidas."""
    drafts: list[Draft] = []
    for page in pages or read_pages(data, on_progress):
        on_page: list[Draft] = []
        for lines in _blocks(page) or [[]]:
            fields = parse(lines, known)
            identified = bool(fields["nome"] or fields["cpf"])
            whole = fields["valor"] is not None
            if not identified and not whole and drafts and not page.scanned and not any(_is_title(line) for line in lines):
                _merge(drafts[-1], fields, page.index)  # continuação da página anterior
                continue
            match = next((d for d in drafts if identified and _same_payslip(d.data, fields)), None)
            if match:
                _merge(match, fields, page.index)
                continue
            tops, bottoms = [s.y0 for line in lines for s in line] or [0], [s.y1 for line in lines for s in line] or [page.height]
            draft = Draft(fields, [page.index], Crop(page.index, page.turn, min(tops) / page.height, max(bottoms) / page.height),
                          [corrigir_ligaduras(_line_text(line)) for line in lines])
            drafts.append(draft)
            on_page.append(draft)
        for draft in on_page if len(on_page) < 2 else []:
            draft.crop = None  # a página é só desta pessoa: guarda a página inteira
    return drafts


# --------------------------------------------------------------------------- um arquivo para cada pessoa


def split(data: bytes, drafts: list[Draft]) -> list[bytes]:
    """O arquivo de cada holerite: o original, se for de uma pessoa só; senão, um PDF só com o que é dela."""
    if len(drafts) == 1:
        return [data]
    if not eh_pdf(data):
        photo = abrir_imagem(data)
        return [_cut(photo, draft.crop) if draft.crop else data for draft in drafts]
    import pypdfium2 as pdfium

    files = []
    with PDFIUM_LOCK:
        document = pdfium.PdfDocument(data)
        try:
            for draft in drafts:
                if draft.crop:
                    page = document[draft.crop.page]
                    try:
                        files.append(_cut(page.render(scale=CROP_SCALE).to_pil(), draft.crop))
                    finally:
                        page.close()
                    continue
                part, output = pdfium.PdfDocument.new(), io.BytesIO()
                try:
                    part.import_pages(document, pages=sorted(draft.pages))
                    part.save(output)
                finally:
                    part.close()
                files.append(output.getvalue())
        finally:
            document.close()
    return files


def _cut(image, crop: Crop) -> bytes:
    """A faixa da página que é desta pessoa, como imagem: o texto do vizinho não vai escondido dentro do arquivo."""
    image = image.convert("RGB")
    right_angle = round(crop.turn / 90) * 90
    if right_angle:
        image = image.rotate(right_angle, expand=True, fillcolor="white")
    if crop.turn != right_angle:
        image = image.rotate(crop.turn - right_angle, fillcolor="white")
    margin = 0.008
    box = (0, int(max(0.0, crop.top - margin) * image.height), image.width, int(min(1.0, crop.bottom + margin) * image.height))
    output = io.BytesIO()
    image.crop(box).save(output, "PDF", resolution=200)
    return output.getvalue()
