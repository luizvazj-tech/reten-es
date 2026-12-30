"""Apuração. Nenhuma pendência é convertida em valor zero.

O líquido só é informado quando todos os grupos de tributos foram decididos.
"""
from dataclasses import dataclass
from decimal import Decimal

from . import VERSAO_MOTOR
from .cadastros import ROTULOS
from .prazos import dia_20_do_mes_seguinte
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
    aviso: str = ""
    vencimento: str | None = None
    prazo: str = ""

    def como_dict(self):
        return {
            "grupo": self.grupo, "situacao": self.situacao, "causa": self.causa,
            "valor": None if self.valor is None else str(self.valor),
            "base": None if self.base is None else str(self.base),
            "componentes": [dict(c) for c in self.componentes],
            "aviso": self.aviso, "vencimento": self.vencimento, "prazo": self.prazo,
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


def _dentro(valor, limite):
    return valor < limite.valor or limite.inclusive and valor == limite.valor


def _calcular(v, operacao):
    """Situação, valor, base, componentes e motivos.

    O total é a soma dos percentuais aplicada à base e só então arredondada. A
    diferença de centavos da repartição fica no componente de maior alíquota.
    """
    base = operacao.nota.valor_bruto
    if v.base == "valor_bruto_menos_materiais":
        base -= operacao.nota.materiais_comprovados
    modo = ARREDONDAMENTOS[v.arredondamento]
    exatos = [base * c.aliquota for c in v.componentes]
    exato = sum(exatos)
    total = exato.quantize(CENTAVO, rounding=modo)
    valores = [x.quantize(CENTAVO, rounding=modo) for x in exatos]
    maior = max(range(len(exatos)), key=lambda n: v.componentes[n].aliquota)
    valores[maior] += total - sum(valores)
    componentes = tuple({"tributo": c.tributo, "aliquota": str(c.aliquota), "codigo_receita": c.codigo_receita,
                         "codigo_pendente": c.codigo_pendente, "valor_exato": str(e), "valor": str(x)}
                        for c, e, x in zip(v.componentes, exatos, valores))
    l = v.limite
    if l:
        antes, depois = _dentro(exato, l), _dentro(total, l)
        if l.comparar == "ambos" and antes != depois:
            return INCONCLUSIVO, None, base, componentes, (
                f"O valor exato de R$ {exato.normalize():f} e o arredondado de R$ {total} levam a respostas diferentes quanto à dispensa "
                f"de R$ {l.valor} ({l.fundamento}). Não há critério oficial de arredondamento confirmado.",)
        if antes if l.comparar == "antes_de_arredondar" else depois:
            motivo = f"Valor apurado de R$ {total} dentro do limite de dispensa de R$ {l.valor} ({l.fundamento})."
            return DISPENSADO, Decimal("0.00"), base, componentes, (motivo,)
    return RETER, total, base, componentes, ()


def _grupo(grupo, operacao, catalogo, datas):
    """Ordem: data, liminar, situação da regra, incidência, dispensa, análise e cálculo."""
    vigentes = catalogo.vigentes(grupo, datas)
    registros = tuple(_registro(v) for v in vigentes or ())

    def aberto(causa, *motivos):
        return Item(grupo, INCONCLUSIVO, None, None, (), motivos, registros, causa)

    def faltando(campos):
        return aberto("dado", *(f"Informação faltante: {ROTULOS.get(c, c)}." for c in dict.fromkeys(campos)))

    if vigentes is None:
        return faltando(["nota.credito_contabil"])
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
        analises = []
        for e in catalogo.enquadramentos:
            dia = datas["pagamento"]
            if e.grupo == grupo and (e.inicio is None or e.inicio <= dia) and (e.fim is None or dia <= e.fim):
                resposta, campos = _todas(e.condicoes, operacao)
                if resposta:
                    analises.append(f"{e.motivo} ({e.fundamento}).")
                faltantes += campos
        if analises:
            return aberto("analise", *analises)
        if faltantes:
            return faltando(faltantes)
        return Item(grupo, NAO_INCIDE, Decimal("0.00"), None, (), ("Nenhuma regra vigente alcança a operação.",), registros)

    v = aplicaveis[0]
    registros = (_registro(v),)
    faltantes, analises = [], []
    for d in v.dispensas:
        resposta, campos = _todas(d.condicoes, operacao)
        if resposta:
            return Item(grupo, DISPENSADO, Decimal("0.00"), None, (), (f"{d.motivo} ({d.fundamento}).",), registros)
        faltantes += campos
    for a in v.analises:
        resposta, campos = _todas(a.condicoes, operacao)
        if resposta:
            analises.append(f"{a.motivo} ({a.fundamento}).")
        faltantes += campos
    if analises:
        return aberto("analise", *analises)
    if v.base == "valor_bruto_menos_materiais" and operacao.nota.materiais_comprovados is None:
        faltantes.append("nota.materiais_comprovados")
    if faltantes:
        return faltando(faltantes)
    situacao, valor, base, componentes, motivos = _calcular(v, operacao)
    if situacao == INCONCLUSIVO:
        return aberto("analise", *motivos)
    if situacao == DISPENSADO and v.limite.agregacao == "mesma_ocasiao":
        if operacao.pagamento.outros_na_ocasiao is None:
            return faltando(["pagamento.outros_na_ocasiao"])
        if operacao.pagamento.outros_na_ocasiao:
            return aberto("analise", f"O limite de R$ {v.limite.valor} considera a soma do que se pagou na mesma ocasião ({v.limite.fundamento}).")
    vencimento = dia_20_do_mes_seguinte(datas[v.criterio]).isoformat() if v.prazo and situacao == RETER else None
    return Item(grupo, situacao, valor, base, componentes, motivos, registros, None, v.aviso, vencimento, v.prazo)


def apurar(operacao, catalogo):
    pago, credito = operacao.pagamento.data, operacao.nota.credito_contabil
    datas = {"pagamento": pago, "emissao": operacao.nota.emissao, "pagamento_ou_credito": credito and min(pago, credito)}
    itens = tuple(_grupo(g, operacao, catalogo, datas) for g in catalogo.grupos)
    bruto = operacao.nota.valor_bruto
    liquido = None
    if all(i.situacao != INCONCLUSIVO for i in itens):
        liquido = bruto - sum((i.valor for i in itens), Decimal("0.00"))
        if liquido < 0:
            raise ValueError("As retenções superam o valor bruto: revise os parâmetros.")
    return Resultado(itens, bruto, liquido)
