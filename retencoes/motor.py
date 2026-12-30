"""Apuração. Nenhuma pendência é convertida em valor zero.

O líquido só é informado quando todos os grupos de tributos foram decididos.
"""
from dataclasses import dataclass
from decimal import Decimal

from . import VERSAO_MOTOR
from .cadastros import ROTULOS
from .regras import BLOQUEADA, CONFERIDA
from .valores import ARREDONDAMENTOS, CENTAVO

RETER, DISPENSADO, NAO_INCIDE, INCONCLUSIVO = "reter", "dispensado", "nao_incide", "inconclusivo"
AVISO = "Este resultado não substitui a conferência profissional."


@dataclass(frozen=True)
class Item:
    grupo: str
    situacao: str
    valor: Decimal | None
    base: Decimal | None
    componentes: tuple
    motivos: tuple
    regras: tuple
    causa: str | None = None

    def como_dict(self):
        return {
            "grupo": self.grupo, "situacao": self.situacao, "causa": self.causa,
            "valor": None if self.valor is None else str(self.valor),
            "base": None if self.base is None else str(self.base),
            "componentes": [dict(c) for c in self.componentes],
            "motivos": list(self.motivos), "regras": [dict(r) for r in self.regras],
        }


@dataclass(frozen=True)
class Resultado:
    itens: tuple
    bruto: Decimal
    liquido: Decimal | None

    @property
    def conclusivo(self):
        return self.liquido is not None

    def como_dict(self):
        return {
            "versao_motor": VERSAO_MOTOR, "conclusivo": self.conclusivo, "bruto": str(self.bruto),
            "liquido": None if self.liquido is None else str(self.liquido),
            "itens": [i.como_dict() for i in self.itens], "aviso": AVISO,
        }


def _todas(condicoes, operacao):
    """Lógica de três valores: um "não" decide; faltando dado, fica em aberto."""
    respostas = [(c.campo, c.avaliar(operacao)) for c in condicoes]
    if any(r is False for _, r in respostas):
        return False, []
    faltantes = [campo for campo, r in respostas if r is None]
    return (None if faltantes else True), faltantes


def _registro(v):
    return {"regra": v.regra, "versao": v.numero, "situacao": v.situacao, "enunciado": v.enunciado,
            "fundamento": v.fundamento, "impressao": v.impressao, "conteudo": v.original}


def _calcular(v, operacao):
    base = operacao.nota.valor_bruto
    if v.base == "valor_bruto_menos_materiais":
        base -= operacao.nota.materiais_comprovados
    modo = ARREDONDAMENTOS[v.arredondamento]
    exatos = [base * c.aliquota for c in v.componentes]
    valores = [x.quantize(CENTAVO, rounding=modo) for x in exatos]
    total = sum(valores, Decimal("0.00"))
    componentes = tuple({"tributo": c.tributo, "aliquota": str(c.aliquota), "codigo_receita": c.codigo_receita,
                         "valor_exato": str(e), "valor": str(x)} for c, e, x in zip(v.componentes, exatos, valores))
    if v.limite:
        comparado = sum(exatos) if v.limite.comparar == "antes_de_arredondar" else total
        if comparado < v.limite.valor or v.limite.inclusive and comparado == v.limite.valor:
            motivo = f"Valor apurado de R$ {total} dentro do limite de dispensa de R$ {v.limite.valor} ({v.limite.fundamento})."
            return DISPENSADO, Decimal("0.00"), base, componentes, (motivo,)
    return RETER, total, base, componentes, ()


def _grupo(grupo, operacao, catalogo, datas):
    vigentes = catalogo.vigentes(grupo, datas)
    registros = tuple(_registro(v) for v in vigentes)

    def aberto(causa, *motivos):
        return Item(grupo, INCONCLUSIVO, None, None, (), motivos, registros, causa)

    def faltando(campos):
        return aberto("dado", *(f"Informação faltante: {ROTULOS.get(c, c)}." for c in dict.fromkeys(campos)))

    if not vigentes:
        return aberto("regra", "Não há regra cadastrada para a data.")
    if operacao.nota.medida_judicial:
        return aberto("analise", "Há medida judicial informada: a retenção exige análise individual.")
    impedidas = [v for v in vigentes if v.situacao != CONFERIDA]
    if impedidas:
        return aberto("regra", *(f"{v.regra} {'bloqueada' if v.situacao == BLOQUEADA else 'pendente de conferência no texto oficial'}." for v in impedidas))

    if operacao.contrato.natureza_servico not in catalogo.naturezas:
        return aberto("dado", f"Natureza de serviço não cadastrada: {operacao.contrato.natureza_servico}.")

    aplicaveis, faltantes = [], []
    for v in vigentes:
        resposta, campos = _todas(v.condicoes, operacao)
        if resposta:
            aplicaveis.append(v)
        elif resposta is None:
            faltantes += campos
    if faltantes:
        return faltando(faltantes)
    if len(aplicaveis) > 1:
        return aberto("analise", f"Mais de uma regra aplicável: {', '.join(v.regra for v in aplicaveis)}.")
    if not aplicaveis:
        return Item(grupo, NAO_INCIDE, Decimal("0.00"), None, (), ("Nenhuma regra vigente alcança a operação.",), registros)

    v = aplicaveis[0]
    registros = (_registro(v),)
    faltantes = []
    for d in v.dispensas:
        resposta, campos = _todas(d.condicoes, operacao)
        if resposta:
            return Item(grupo, DISPENSADO, Decimal("0.00"), None, (), (f"{d.motivo} ({d.fundamento}).",), registros)
        faltantes += campos
    if faltantes:
        return faltando(faltantes)
    if v.base == "valor_bruto_menos_materiais" and operacao.nota.materiais_comprovados is None:
        return faltando(["nota.materiais_comprovados"])
    situacao, valor, base, componentes, motivos = _calcular(v, operacao)
    return Item(grupo, situacao, valor, base, componentes, motivos, registros)


def apurar(operacao, catalogo):
    datas = {"pagamento": operacao.pagamento.data, "emissao": operacao.nota.emissao}
    itens = tuple(_grupo(g, operacao, catalogo, datas) for g in catalogo.grupos)
    bruto = operacao.nota.valor_bruto
    liquido = None
    if all(i.situacao != INCONCLUSIVO for i in itens):
        liquido = bruto - sum((i.valor for i in itens), Decimal("0.00"))
        if liquido < 0:
            raise ValueError("As retenções superam o valor bruto: revise os parâmetros.")
    return Resultado(itens, bruto, liquido)
