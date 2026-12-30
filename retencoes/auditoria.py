"""Confronto entre a retenção praticada e a apurada."""
from .motor import INCONCLUSIVO
from .valores import dinheiro

CONFERE, A_MENOR, A_MAIOR, NAO_AUDITAVEL, NAO_INFORMADO = "confere", "retido_a_menor", "retido_a_maior", "nao_auditavel", "nao_informado"


def auditar(resultado, praticado):
    """`praticado`: valor retido por grupo. Grupo ausente não equivale a zero."""
    desconhecidos = set(praticado) - {i.grupo for i in resultado.itens}
    if desconhecidos:
        raise ValueError(f"Tributo desconhecido: {', '.join(sorted(desconhecidos))}.")
    achados = []
    for item in resultado.itens:
        informado = praticado.get(item.grupo)
        informado = None if informado is None else dinheiro(informado, item.grupo)
        diferenca = None
        if item.situacao == INCONCLUSIVO:
            conclusao = NAO_AUDITAVEL
        elif informado is None:
            conclusao = NAO_INFORMADO
        else:
            diferenca = informado - item.valor
            conclusao = CONFERE if diferenca == 0 else A_MENOR if diferenca < 0 else A_MAIOR
        achados.append({
            "grupo": item.grupo, "conclusao": conclusao,
            "praticado": None if informado is None else str(informado),
            "apurado": None if item.valor is None else str(item.valor),
            "diferenca": None if diferenca is None else str(diferenca),
            "motivos": list(item.motivos),
            "fundamentos": [f"{r['regra']} v{r['versao']}: {r['fundamento']}" for r in item.regras],
        })
    return achados
