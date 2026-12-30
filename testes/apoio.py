"""Dados e percentuais inventados: não correspondem a pessoa nem a regra real."""
import copy

A, B = "12ABC34501DE35", "11222333000181"

OPERACAO = {
    "tomador": {"cnpj": A, "nome": "Tomadora Fictícia"},
    "prestador": {"cnpj": B, "nome": "Prestadora Fictícia", "simples_nacional": False},
    "contrato": {"objeto": "Serviço fictício", "natureza_servico": "ficticia_a", "vinculo": "sem_cessao"},
    "nota": {"numero": "1", "emissao": "2026-11-30", "valor_bruto": "1000.00"},
    "pagamento": {"data": "2026-12-15", "valor": "1000.00"},
}


def op(**trocas):
    d = copy.deepcopy(OPERACAO)
    for caminho, valor in trocas.items():
        parte, campo = caminho.split("__")
        d[parte][campo] = valor
        if caminho == "nota__valor_bruto":
            d["pagamento"]["valor"] = valor
    return d


def regra(nome="F1", grupo="G1", **trocas):
    d = {
        "regra": nome, "versao": 1, "grupo": grupo, "enunciado": "Regra fictícia", "fundamento": "Norma fictícia, art. 1º",
        "situacao": "conferida", "fonte_oficial": "https://exemplo.invalid/norma", "conferida_por": "Pessoa Fictícia",
        "conferida_em": "2026-01-01", "inicio": "2026-01-01", "fim": None, "criterio": "pagamento",
        "base": "valor_bruto", "arredondamento": "meio_para_cima",
        "componentes": [{"tributo": "TX", "aliquota": "0.07"}],
        "condicoes": [{"campo": "contrato.natureza_servico", "operador": "igual", "valor": "ficticia_a"}],
        "dispensas": [{"motivo": "Dispensa fictícia", "fundamento": "Norma fictícia, art. 2º",
                       "condicoes": [{"campo": "prestador.simples_nacional", "operador": "igual", "valor": True}]}],
        "limite": None,
    }
    d.update(trocas)
    return d


def pendente(**trocas):
    return {"regra": "P1", "versao": 1, "grupo": "G1", "enunciado": "x", "fundamento": "y", "situacao": "pendente", **trocas}


def catalogo(*regras, grupos=("G1",)):
    from retencoes.regras import Catalogo
    return Catalogo({"grupos": grupos, "naturezas": ["ficticia_a", "ficticia_b"], "regras": list(regras)})
