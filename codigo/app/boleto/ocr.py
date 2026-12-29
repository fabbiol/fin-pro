"""OCR local.

Usa o RapidOCR 3 com o modelo de reconhecimento **latino** (PP-OCRv5), que lê acentos e
espaços do português. Os modelos são baixados uma única vez na primeira execução. Sem
internet nesse momento, cai automaticamente para o modelo básico do ``rapidocr_onnxruntime``.

Os resultados ficam em cache pelo conteúdo da imagem: reenviar o mesmo arquivo (ou a mesma
página em outra rotação já testada) não repete o OCR, que é a etapa mais lenta da leitura.
"""

from __future__ import annotations

import hashlib
import logging
import threading
from collections import OrderedDict

import numpy as np
from PIL import Image

from .texto import Segmento

log = logging.getLogger(__name__)

TAMANHO_CACHE = 64
CONFIANCA_RUIM = 0.85  # abaixo disso a página pode estar de cabeça para baixo (virada ela fica perto de 0,6; em pé, de 0,95)


def _letras_e_pontos(itens: list[tuple]) -> tuple[int, float]:
    """Quantas letras foram lidas e a soma da confiança delas."""
    letras = [sum(ch.isalnum() for ch in str(texto)) for _, texto, _ in itens]
    return sum(letras), sum(n * float(confianca) for n, (_, _, confianca) in zip(letras, itens, strict=True))


class MotorOCR:
    def __init__(self):
        self._motor = None
        self._tipo: str | None = None
        self._lock = threading.Lock()
        self._cache: OrderedDict[str, list[tuple]] = OrderedDict()
        self.erro: str | None = None
        self.acertos_cache = 0

    @property
    def disponivel(self) -> bool:
        for modulo in ("rapidocr", "rapidocr_onnxruntime"):
            try:
                __import__(modulo)
                return True
            except Exception as exc:  # pragma: no cover - depende do ambiente
                self.erro = str(exc)
        return False

    @property
    def modelo(self) -> str | None:
        return {"latino": "RapidOCR PP-OCRv5 (latino)", "basico": "RapidOCR básico"}.get(self._tipo)

    def carregar(self):
        with self._lock:
            return self._carregar()

    def _carregar(self):
        if self._motor is not None:
            return self._motor
        try:
            from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR

            self._motor = RapidOCR(params={
                "Rec.lang_type": LangRec.LATIN,
                "Rec.ocr_version": OCRVersion.PPOCRV5,
                "Rec.model_type": ModelType.MOBILE,
                "Global.log_level": "error",
            })
            self._tipo = "latino"
        except Exception as exc:
            log.warning("Modelo de OCR latino indisponível (%s). Usando o modelo básico.", exc)
            from rapidocr_onnxruntime import RapidOCR

            self._motor = RapidOCR()
            self._tipo = "basico"
        log.info("OCR carregado: %s", self.modelo)
        return self._motor

    @staticmethod
    def _ler_linhas(motor, rgb: np.ndarray, desvirar: bool) -> list[tuple]:
        """``desvirar``: a biblioteca gira 180° as linhas que acha que estão de cabeça para baixo.

        Numa página em pé ela erra em algumas, e a linha digitável ou o nome do beneficiário viram lixo.
        """
        # As três opções sempre explícitas: a biblioteca guarda as da última chamada, e ``reler`` desliga a detecção
        resultado = motor(rgb, use_det=True, use_cls=desvirar, use_rec=True)
        return list(zip(resultado.boxes, resultado.txts, resultado.scores, strict=True)) if resultado.txts else []

    def _reconhecer_bruto(self, rgb: np.ndarray, desvirar: bool) -> list[tuple]:
        motor = self._carregar()
        if self._tipo == "latino":
            itens = self._ler_linhas(motor, rgb, desvirar=False)
            letras, pontos = _letras_e_pontos(itens)
            if desvirar and (letras < 100 or pontos < letras * CONFIANCA_RUIM):
                itens = max(itens, self._ler_linhas(motor, rgb, desvirar=True), key=lambda i: _letras_e_pontos(i)[1])
        else:
            bruto, _ = motor(rgb[:, :, ::-1].copy())
            itens = [(caixa, texto, conf) for caixa, texto, conf in (bruto or [])]
        saida = []
        for caixa, texto, confianca in itens:
            texto = str(texto).strip()
            if not texto:
                continue
            xs = [float(p[0]) for p in caixa]
            ys = [float(p[1]) for p in caixa]
            largura = xs[1] - xs[0]  # cantos na ordem: superior esquerdo, superior direito...
            inclinacao = (ys[1] - ys[0]) / largura if largura > 0 else 0.0
            saida.append((texto, min(xs), min(ys), max(xs), max(ys), float(confianca), inclinacao))
        return saida

    def reconhecer(self, imagem: Image.Image, pagina: int = 0, desvirar: bool = True) -> list[Segmento]:
        """``desvirar``: se a leitura sair ruim, tenta com as linhas viradas 180°. Quem já gira a página não precisa."""
        rgb = np.ascontiguousarray(np.array(imagem.convert("RGB")))
        chave = hashlib.blake2b(rgb.tobytes(), digest_size=16).hexdigest() + f"-{rgb.shape[0]}x{rgb.shape[1]}-{desvirar}"
        with self._lock:
            if chave in self._cache:
                self._cache.move_to_end(chave)
                self.acertos_cache += 1
                brutos = self._cache[chave]
            else:
                brutos = self._reconhecer_bruto(rgb, desvirar)
                self._cache[chave] = brutos
                while len(self._cache) > TAMANHO_CACHE:
                    self._cache.popitem(last=False)
        return [Segmento(texto, x0, y0, x1, y1, pagina, conf, inclinacao) for texto, x0, y0, x1, y1, conf, inclinacao in brutos]

    def reler(self, imagem: Image.Image, trecho: Segmento, esticar: float) -> str:
        """Lê de novo só um trecho, esticado na horizontal.

        Numa linha comprida o texto chega espremido ao reconhecimento, que engole dígitos repetidos ("00000" vira "000").
        """
        sobe = trecho.inclinacao * (trecho.x1 - trecho.x0)
        altura = max(trecho.altura - abs(sobe), trecho.altura * 0.2, 1.0)
        esquerda, direita = trecho.y0 + max(-sobe, 0), trecho.y0 + max(sobe, 0)  # topo do texto em cada ponta
        cantos = (trecho.x0, esquerda, trecho.x0, esquerda + altura, trecho.x1, direita + altura, trecho.x1, direita)
        largura = max(round((trecho.x1 - trecho.x0) * 48 / altura * esticar), 48)
        faixa = imagem.convert("RGB").transform((largura, 48), Image.Transform.QUAD, cantos, Image.Resampling.BICUBIC)
        with self._lock:
            motor = self._carregar()
            if self._tipo != "latino":
                return ""
            resultado = motor(np.array(faixa), use_det=False, use_cls=False, use_rec=True)
        return str(resultado.txts[0]) if resultado.txts else ""


motor_ocr = MotorOCR()
