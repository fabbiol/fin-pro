"""Tratamento de fotos de boletos em papel: recorte do papel e correção de perspectiva ("modo scanner")."""

from __future__ import annotations

import logging
from collections.abc import Callable

import numpy as np
from PIL import Image

log = logging.getLogger(__name__)


def _ordenar_cantos(pontos: np.ndarray) -> np.ndarray:
    """Ordena 4 pontos como superior-esquerdo, superior-direito, inferior-direito, inferior-esquerdo."""
    soma = pontos.sum(axis=1)
    diferenca = np.diff(pontos, axis=1).ravel()
    return np.array([
        pontos[np.argmin(soma)],
        pontos[np.argmin(diferenca)],
        pontos[np.argmax(soma)],
        pontos[np.argmax(diferenca)],
    ], dtype=np.float32)


def _contorno_do_papel(cinza: np.ndarray) -> np.ndarray | None:
    import cv2

    area_total = cinza.shape[0] * cinza.shape[1]
    suave = cv2.GaussianBlur(cinza, (5, 5), 0)
    candidatos = []

    # 1) Papel claro sobre fundo mais escuro (limiar de Otsu)
    _, binaria = cv2.threshold(suave, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    binaria = cv2.morphologyEx(binaria, cv2.MORPH_CLOSE, np.ones((17, 17), np.uint8))
    candidatos.append(binaria)

    # 2) Bordas (fundo claro ou pouco contraste)
    bordas = cv2.Canny(suave, 40, 120)
    bordas = cv2.dilate(bordas, np.ones((5, 5), np.uint8), iterations=2)
    candidatos.append(bordas)

    for mascara in candidatos:
        contornos, _ = cv2.findContours(mascara, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contornos:
            continue
        maior = max(contornos, key=cv2.contourArea)
        proporcao = cv2.contourArea(maior) / area_total
        if not 0.2 <= proporcao <= 0.96:
            continue
        perimetro = cv2.arcLength(maior, True)
        aproximado = cv2.approxPolyDP(maior, 0.02 * perimetro, True)
        if len(aproximado) == 4 and cv2.isContourConvex(aproximado):
            return aproximado.reshape(4, 2).astype(np.float32)
        caixa = cv2.boxPoints(cv2.minAreaRect(maior))
        if cv2.contourArea(caixa) / area_total <= 0.96:
            return caixa.astype(np.float32)
    return None


def _lados_sao_borda(cinza: np.ndarray, cantos: np.ndarray) -> bool:
    """Em cada lado do recorte, o papel (dentro) é mais claro que a mesa (fora)?

    Sem isso, uma sombra sobre a folha é tomada por fundo e o recorte leva embora parte do texto.
    """
    altura, largura = cinza.shape
    distancia = max(altura, largura) * 0.012
    centro = cantos.mean(axis=0)
    for a, b in zip(cantos, np.roll(cantos, -1, axis=0), strict=True):
        normal = np.array([b[1] - a[1], a[0] - b[0]]) / max(float(np.linalg.norm(b - a)), 1.0)
        normal *= np.sign(normal @ (a - centro)) or 1.0  # para fora
        contrastes = []
        for fracao in np.linspace(0.06, 0.94, 40):
            ponto = a + (b - a) * fracao
            (xd, yd), (xf, yf) = np.round([ponto - normal * distancia, ponto + normal * distancia]).astype(int)
            if 0 <= xf < largura and 0 <= yf < altura and 0 <= xd < largura and 0 <= yd < altura:
                contrastes.append(int(cinza[yd, xd]) - int(cinza[yf, xf]))
        # Lado que coincide com a borda da foto não tem "fora" para comparar
        if len(contrastes) >= 10 and np.mean(np.array(contrastes) > 20) < 0.7:
            return False
    return True


def endireitar_documento(imagem: Image.Image) -> tuple[Image.Image, bool]:
    """Recorta o papel da foto e corrige a perspectiva. Devolve (imagem, corrigiu?)."""
    try:
        import cv2
    except ImportError:  # pragma: no cover
        return imagem, False

    rgb = np.array(imagem.convert("RGB"))
    altura, largura = rgb.shape[:2]
    escala = min(1.0, 1000 / max(altura, largura))
    pequena = cv2.resize(rgb, None, fx=escala, fy=escala, interpolation=cv2.INTER_AREA) if escala < 1 else rgb
    cinza = cv2.cvtColor(pequena, cv2.COLOR_RGB2GRAY)

    # Se as bordas da foto já são claras como papel, provavelmente é um scan/recorte: não mexe.
    borda = np.concatenate([cinza[:8].ravel(), cinza[-8:].ravel(), cinza[:, :8].ravel(), cinza[:, -8:].ravel()])
    if np.median(borda) > 200:
        return imagem, False

    cantos = _contorno_do_papel(cinza)
    if cantos is None:
        return imagem, False
    cantos = _ordenar_cantos(cantos)
    if not _lados_sao_borda(cv2.GaussianBlur(cinza, (7, 7), 0), cantos):
        return imagem, False

    cantos = cantos / escala
    (se, sd, id_, ie) = cantos
    nova_largura = int(max(np.linalg.norm(sd - se), np.linalg.norm(id_ - ie)))
    nova_altura = int(max(np.linalg.norm(ie - se), np.linalg.norm(id_ - sd)))
    if nova_largura < 300 or nova_altura < 300:
        return imagem, False
    proporcao = nova_largura / nova_altura
    if not 0.25 <= proporcao <= 4:
        return imagem, False

    destino = np.array([[0, 0], [nova_largura - 1, 0], [nova_largura - 1, nova_altura - 1], [0, nova_altura - 1]], dtype=np.float32)
    matriz = cv2.getPerspectiveTransform(cantos, destino)
    corrigida = cv2.warpPerspective(rgb, matriz, (nova_largura, nova_altura), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    return Image.fromarray(corrigida), True


def achatar(imagem: Image.Image, desvio: Callable) -> Image.Image:
    """Desfaz a curva do papel ("passa a ferro"). ``desvio(x, y)``: quantos pixels cada ponto está abaixo de onde deveria."""
    try:
        import cv2
    except ImportError:  # pragma: no cover
        return imagem
    passo = 16  # a curva é suave: calcula em uma grade e interpola
    largura, altura = imagem.size
    grade_x, grade_y = np.meshgrid(np.arange(0, largura + passo, passo, dtype=np.float32), np.arange(0, altura + passo, passo, dtype=np.float32))
    folga = int(np.ceil(np.abs(desvio(grade_x, grade_y)).max()))  # para não perder o que subiu ou desceu além da borda
    if folga > altura * 0.25:
        return imagem
    grade_x, grade_y = np.meshgrid(np.arange(0, largura + passo, passo, dtype=np.float32),
                                   np.arange(-folga, altura + folga + passo, passo, dtype=np.float32))
    origem_y = grade_y
    for _ in range(3):  # o desvio vale para o ponto da foto, que só se conhece aproximando
        origem_y = grade_y + desvio(grade_x, origem_y)
    x, y = np.meshgrid(np.arange(largura, dtype=np.float32), np.arange(altura + 2 * folga, dtype=np.float32))
    mapa_y = cv2.remap(origem_y.astype(np.float32), x / passo, y / passo, cv2.INTER_LINEAR)
    plana = cv2.remap(np.array(imagem.convert("RGB")), x, mapa_y, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    return Image.fromarray(plana)


def melhorar_para_ocr(imagem: Image.Image) -> Image.Image:
    """Uniformiza a iluminação (remove sombras suaves) mantendo a imagem em tons de cinza."""
    try:
        import cv2
    except ImportError:  # pragma: no cover
        return imagem
    cinza = cv2.cvtColor(np.array(imagem.convert("RGB")), cv2.COLOR_RGB2GRAY)
    fundo = cv2.medianBlur(cv2.dilate(cinza, np.ones((7, 7), np.uint8)), 31)
    normalizada = cv2.divide(cinza, fundo, scale=255)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    return Image.fromarray(clahe.apply(normalizada)).convert("RGB")
