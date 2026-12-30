"""Vencimento no dia 20 do mês seguinte, antecipado se não houver expediente bancário.

Considera fins de semana, feriados nacionais e os dias sem expediente bancário
ligados à Páscoa. Feriado local deve ser conferido por quem recolhe.
"""
from datetime import date, timedelta


def _pascoa(ano):
    a, b, c = ano % 19, ano // 100, ano % 100
    d, e = divmod(b, 4)
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes, dia = divmod(h + l - 7 * m + 114, 31)
    return date(ano, mes, dia + 1)


def _util(dia):
    pascoa = _pascoa(dia.year)
    fechados = {date(dia.year, 11, 20), *(pascoa + timedelta(n) for n in (-48, -47, -2, 60))}
    return dia.weekday() < 5 and dia not in fechados


def dia_20_do_mes_seguinte(fato):
    dia = date(fato.year + fato.month // 12, fato.month % 12 + 1, 20)
    while not _util(dia):
        dia -= timedelta(1)
    return dia
