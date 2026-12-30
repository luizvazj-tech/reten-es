"""Extrai de um PDF os trechos de texto e a posição de cada um.

Roda em processo separado, com tempo e memória limitados, porque um PDF
malformado pode esgotar o servidor. Recebe o arquivo pela entrada e devolve
JSON: [[página, x, y, texto], ...].
"""
import json
import logging
import resource
import sys
from io import BytesIO

PAGINAS = 5


def trechos(conteudo):
    from pypdf import PdfReader
    leitor = PdfReader(BytesIO(conteudo))
    if leitor.is_encrypted and not leitor.decrypt(""):
        return "senha"
    if len(leitor.pages) > PAGINAS:
        return "paginas"
    saida = []
    for numero, pagina in enumerate(leitor.pages):
        def visitar(texto, cm, tm, *_):
            if texto.strip():
                saida.append([numero, tm[4] * cm[0] + tm[5] * cm[2] + cm[4], tm[4] * cm[1] + tm[5] * cm[3] + cm[5], " ".join(texto.split())])
        pagina.extract_text(visitor_text=visitar)
    return saida


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    resource.setrlimit(resource.RLIMIT_AS, (400 * 1024 * 1024,) * 2)
    logging.disable(logging.CRITICAL)
    json.dump(trechos(sys.stdin.buffer.read()), sys.stdout)
