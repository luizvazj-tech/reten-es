"""Duas leituras da consulta: o quadro completo de um serviço e a simulação de um caso.

O quadro parte só do código e cruza todos os regimes de prestador e tomador. A
simulação parte do caso concreto e apura retenções e líquido. Nada fica de fora
em silêncio: o que não se conclui é listado como em aberto, e nunca como zero.
"""
import json
from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal

from .consulta import REGIMES, TOMADORES, consultar
from .iss import GRUPOS as REGIMES_ISS
from .iss import LOCAIS
from .motor import INCONCLUSIVO, RETER

CENTAVO = Decimal("0.01")


def periodos(catalogo, desde=date(2026, 1, 1)):
    """Intervalos em que as regras federais não mudam: [(início, fim ou None)]."""
    vigencias = [x for x in (*catalogo.versoes, *catalogo.enquadramentos)]
    inicios = {desde} | {x.inicio for x in vigencias if x.inicio} | {x.fim + timedelta(1) for x in vigencias if x.fim}
    inicios = sorted(d for d in inicios if d >= desde)
    return [(a, b - timedelta(1) if b else None) for a, b in zip(inicios, [*inicios[1:], None])]


def quadro(servico, dia, catalogo):
    """Para cada hipótese e tributo: linhas (prestador), colunas (tomador) e as respostas distintas, numeradas."""
    por_tomador = [(nome, consultar(servico, dia, catalogo, tomador)) for tomador, nome, _ in TOMADORES]
    saida = []
    for i, hipotese in enumerate(por_tomador[0][1]):
        grupos = []
        for posicao, grupo in enumerate(catalogo.grupos):
            notas = []
            linhas = [[nome, [_numerar(_linha(h[i]["linhas"], regime)["celulas"][posicao], notas) for _, h in por_tomador]] for regime, nome, _ in REGIMES]
            colunas = _unir([[nome, [celulas[n] for _, celulas in linhas]] for n, (nome, _) in enumerate(por_tomador)])
            mantidas = [[nome for nome, _ in por_tomador].index(nomes[0]) for nomes, _ in colunas]
            grupos.append({"grupo": grupo, "colunas": [nomes for nomes, _ in colunas], "notas": notas,
                           "linhas": _unir([[nome, [celulas[n] for n in mantidas]] for nome, celulas in linhas])})
        saida.append({"natureza": hipotese["natureza"], "grupos": grupos})
    return saida


def _linha(linhas, regime):
    # A consulta une lucro presumido e real quando a resposta é a mesma.
    return next(l for l in linhas if l["regime"] == regime or regime == "real" and l["regime"] == "presumido" and all(x["regime"] != "real" for x in linhas))


def _numerar(celula, notas):
    """Troca cada resposta pelo seu número na lista de respostas distintas."""
    saida = []
    for resposta in celula:
        # Condição que não altera a conclusão nem a alíquota não precisa ser destacada no quadro.
        mudancas = [m for m in resposta["mudancas"] if (m["texto"], m["aliquota"]) != (resposta["texto"], resposta["aliquota"])]
        nota = {**resposta, "formas": [], "valor": None, "mudancas": mudancas}
        chave = json.dumps(nota, default=str, sort_keys=True)
        numero = next((n for n, x in enumerate(notas, 1) if json.dumps(x, default=str, sort_keys=True) == chave), None)
        if numero is None:
            notas.append(nota)
            numero = len(notas)
        # Formas de contratação com a mesma conclusão ficam juntas, ainda que por regras diferentes.
        igual = next((x for x in saida if (x["texto"], x["aliquota"]) == (resposta["texto"], resposta["aliquota"])), None)
        if igual:
            igual["formas"] = igual["formas"] + resposta["formas"]
            igual["notas"].append(numero)
        else:
            saida.append({"texto": resposta["texto"], "aliquota": resposta["aliquota"], "situacao": resposta["situacao"], "formas": resposta["formas"], "notas": [numero]})
    if len(saida) == 1:
        saida[0]["formas"] = []
    return saida


def _unir(linhas):
    """Junta as linhas de conteúdo igual, reunindo os nomes."""
    saida = []
    for nome, celulas in linhas:
        igual = next((l for l in saida if l[1] == celulas), None)
        if igual:
            igual[0].append(nome)
        else:
            saida.append([[nome], celulas])
    return saida


def iss_nas_capitais(iss, codigo, dia, tomador="comum"):
    """Uma linha por capital; em cada regime, a resposta para prestador da capital e de fora."""
    linhas = []
    for ibge, municipio in iss.municipios.items():
        regimes = iss.consultar(codigo, ibge, dia, tomador)["linhas"]
        linhas.append({"municipio": municipio, "celulas": [[_curtas(c) for c in l["celulas"]] for l in regimes if l["nome"] != "MEI"]})
    return {"regimes": [nome for _, nome in REGIMES_ISS if nome != "MEI"], "locais": [nome for _, nome, _ in LOCAIS], "linhas": linhas}


def _curtas(celula):
    vistas = []
    for r in celula:
        curta = {"texto": r["texto"], "aliquota": r["aliquota"], "situacao": r["situacao"]}
        if curta not in vistas:
            vistas.append(curta)
    return vistas


def valor_do_iss(resposta, bruto, informada, codigo):
    """Calcula o ISS retido, truncado como os demais tributos. Sem alíquota, o valor fica em aberto."""
    if resposta["situacao"] != RETER:
        return resposta
    aliquota = resposta["aliquota"] or informada
    motivos = list(resposta["motivos"])
    if aliquota is None:
        motivos.insert(0, "Informe a alíquota de ISS destacada na nota para calcular o valor.")
        return {**resposta, "motivos": motivos}
    if resposta["aliquota"] is None:
        motivos.insert(0, "Valor calculado com a alíquota informada na nota, que o sistema não confere.")
    if codigo in ("7.02", "7.05"):
        motivos.append("Calculado sobre o valor total. Os materiais fornecidos pelo prestador podem ser excluídos da base (LC 116/2003, art. 7º, § 2º, I), conforme a lei municipal.")
    return {**resposta, "aliquota": aliquota, "aliquota_da_nota": resposta["aliquota"] is None, "motivos": motivos, "valor": (Decimal(bruto) * Decimal(aliquota)).quantize(CENTAVO, rounding=ROUND_DOWN)}


def fechar_conta(bruto, itens):
    """Soma o que se retém com certeza. `itens`: [(nome, respostas)]. O condicionado e o inconclusivo ficam em aberto."""
    total, abertos = Decimal("0.00"), []
    for nome, respostas in itens:
        if len(respostas) == 1 and respostas[0]["texto"] == "Retém" and respostas[0]["valor"] is not None:
            total += Decimal(respostas[0]["valor"])
        elif any(r["situacao"] in (RETER, INCONCLUSIVO) for r in respostas):
            abertos.append(nome)
    return {"retido": total, "liquido": Decimal(bruto) - total, "abertos": abertos}


def conferir(respostas, informado):
    """Compara o retido na nota com o apurado. Só conclui quando a resposta é certa."""
    if informado is None:
        return None
    r = respostas[0]
    if len(respostas) == 1 and r["texto"] == "Retém" and r["situacao"] == RETER and r.get("aliquota_da_nota") and not informado and Decimal(r["valor"] or 0):
        # O dever de reter é certo, ainda que a alíquota, lida na própria nota, não esteja conferida.
        return {"conclusao": "Retido a menor", "informado": informado, "diferenca": None}
    if len(respostas) > 1 or r["texto"] not in ("Retém", "Não retém") or r["situacao"] == RETER and r["valor"] is None or r.get("aliquota_da_nota"):
        return {"conclusao": "Em aberto", "informado": informado, "diferenca": None}
    devido = Decimal(r["valor"]) if r["situacao"] == RETER else Decimal("0.00")
    diferenca = informado - devido
    # Centavo a mais por arredondamento é aceito, como na apuração das notas.
    certo = diferenca == 0 or devido and diferenca == CENTAVO
    return {"conclusao": "Confere" if certo else "Retido a menor" if diferenca < 0 else "Retido a maior", "informado": informado, "diferenca": abs(diferenca)}
