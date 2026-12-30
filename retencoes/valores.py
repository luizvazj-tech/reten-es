"""Conversões estritas: dinheiro nunca passa por ponto flutuante."""
import unicodedata
from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, InvalidOperation

CENTAVO = Decimal("0.01")
ARREDONDAMENTOS = {
    "meio_para_cima": ROUND_HALF_UP,
    "meio_para_par": ROUND_HALF_EVEN,
    "truncar": ROUND_DOWN,
}


def sem_acento(texto):
    """Minúsculas, sem acento e com espaços simples: "Segurança " vira "seguranca"."""
    base = unicodedata.normalize("NFKD", texto).lower()
    return " ".join("".join(c for c in base if not unicodedata.combining(c)).split())


def decimal(valor, campo="valor"):
    if isinstance(valor, (bool, float)):
        raise ValueError(f"{campo}: informe o número como texto, por exemplo \"10.50\".")
    try:
        numero = Decimal(valor)
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{campo}: número inválido.") from None
    if not numero.is_finite():
        raise ValueError(f"{campo}: número inválido.")
    return numero


def dinheiro(valor, campo="valor"):
    numero = decimal(valor, campo)
    if numero < 0:
        raise ValueError(f"{campo}: não pode ser negativo.")
    if numero >= 10 ** 12:
        raise ValueError(f"{campo}: valor acima do aceito, de R$ 999.999.999.999,99.")
    if numero != numero.quantize(CENTAVO):
        raise ValueError(f"{campo}: use no máximo duas casas decimais.")
    return numero.quantize(CENTAVO)


def data(valor, campo="data"):
    if type(valor) is date:
        return valor
    try:
        return date.fromisoformat(valor)
    except (TypeError, ValueError):
        raise ValueError(f"{campo}: data inválida, use AAAA-MM-DD.") from None


def cnpj(valor, campo="CNPJ"):
    """Aceita o CNPJ numérico e o alfanumérico; devolve 14 caracteres sem pontuação."""
    texto = str(valor).upper()
    for sinal in "./- ":
        texto = texto.replace(sinal, "")
    base, dv = texto[:12], texto[12:]
    valido = (
        len(texto) == 14
        and all(c in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ" for c in base)
        and all(c in "0123456789" for c in dv)
        and texto != "0" * 14
    )
    if valido:
        for _ in range(2):
            pesos = [2 + i % 8 for i in range(len(base))]
            resto = sum((ord(c) - 48) * p for c, p in zip(reversed(base), pesos)) % 11
            base += str(0 if resto < 2 else 11 - resto)
        valido = base == texto
    if not valido:
        raise ValueError(f"{campo}: número inválido.")
    return texto
