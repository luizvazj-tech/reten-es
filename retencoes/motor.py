"""Apuração. Nenhuma pendência é convertida em valor zero.

O líquido só é informado quando todos os grupos de tributos foram decididos.
"""
from dataclasses import dataclass, replace
from decimal import Decimal

from . import VERSAO_MOTOR
from .cadastros import ROTULOS
from .prazos import dia_20_do_mes_seguinte
from .regras import BLOQUEADA, CONFERIDA
from .valores import ARREDONDAMENTOS, CENTAVO, dinheiro

RETER, DISPENSADO, NAO_INCIDE, INCONCLUSIVO = "reter", "dispensado", "nao_incide", "inconclusivo"
AVISO = "Este resultado não substitui a conferência profissional."


@dataclass(frozen=True)
class Dia:
    """Outras notas conhecidas do mesmo prestador, tomador e dia, para um grupo. O valor é exato, sem truncar."""
    valor: Decimal
    notas: tuple
    em_aberto: bool = False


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

    @property
    def calculado(self):
        """Valor exato, antes de truncar e da dispensa por limite."""
        return sum((Decimal(c["valor_exato"]) for c in self.componentes), Decimal("0.00"))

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
            "fundamento": v.fundamento, "centavos": v.centavos, "impressao": v.impressao, "conteudo": v.original}


def _nomes(numeros, maximo=10):
    resto = len(numeros) - maximo
    return ", ".join(numeros[:maximo]) + (f" e mais {resto}" if resto > 0 else "")


def _dentro(valor, limite):
    return valor < limite.valor or limite.inclusive and valor == limite.valor


def _adotar_destaque(v, destaque, situacao, valor, componentes, motivos):
    """Aplica a tolerância da regra: vale a nota que destacar até esse tanto a mais."""
    calculado = sum((Decimal(c["valor"]) for c in componentes), Decimal("0.00"))
    if destaque is None or not 0 < destaque - calculado <= v.tolerancia:
        return situacao, valor, componentes, motivos
    if situacao == DISPENSADO:
        if _dentro(destaque, v.limite):
            return situacao, valor, componentes, motivos
        return INCONCLUSIVO, None, componentes, (
            f"O valor calculado de R$ {calculado} está dispensado, mas o destaque de R$ {destaque} ultrapassa a dispensa ({v.limite.fundamento}).",)
    maior = max(range(len(componentes)), key=lambda n: v.componentes[n].aliquota)
    componentes = tuple({**c, "valor": str(Decimal(c["valor"]) + destaque - calculado)} if n == maior else c for n, c in enumerate(componentes))
    return situacao, destaque, componentes, (*motivos, f"Adotado o valor destacado na nota, superior em R$ {destaque - calculado} ao calculado de R$ {calculado}.")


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
        if _dentro(exato if l.comparar == "antes_de_arredondar" else total, l):
            motivo = f"Valor apurado de R$ {total} dentro do limite de dispensa de R$ {l.valor} ({l.fundamento})."
            return DISPENSADO, Decimal("0.00"), base, componentes, (motivo,)
    return RETER, total, base, componentes, ()


def _grupo(grupo, operacao, catalogo, datas, destaque, dia=None):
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
            if e.grupo == grupo and e.vigente(datas[e.criterio]):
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
            return Item(grupo, DISPENSADO, Decimal("0.00"), None, (), (f"{d.motivo} ({d.fundamento}).",), registros, None, d.aviso)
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
    somado = situacao == DISPENSADO and v.limite.agregacao == "mesma_ocasiao" and dia is not None
    if somado:
        proprio = sum(Decimal(c["valor"]) for c in componentes)
        # Só o total do dia é truncado: truncar nota a nota poderia afastar retenção devida.
        exata = sum(Decimal(c["valor_exato"]) for c in componentes) + dia.valor
        soma, nomes = exata.quantize(CENTAVO, rounding=ARREDONDAMENTOS[v.arredondamento]), _nomes(dia.notas)
        ultrapassa = not _dentro(exata if v.limite.comparar == "antes_de_arredondar" else soma, v.limite)
        if ultrapassa and not proprio:
            motivos = (f"A soma do dia ultrapassa R$ {v.limite.valor}, mas a retenção desta nota é inferior a um centavo.",)
            return Item(grupo, situacao, valor, base, componentes, motivos, registros)
        if ultrapassa:
            situacao, valor, somado = RETER, proprio, False
            motivos = (f"A nota isolada ficaria dispensada, mas, somada a outras do mesmo dia (nota {nomes}), a retenção chega a R$ {soma} e ultrapassa R$ {v.limite.valor} ({v.limite.fundamento}).",)
    situacao, valor, componentes, motivos = _adotar_destaque(v, destaque, situacao, valor, componentes, motivos)
    if situacao == INCONCLUSIVO:
        return aberto("analise", *motivos)
    if situacao == DISPENSADO and v.limite.agregacao == "mesma_ocasiao":
        if somado and dia.em_aberto:
            return aberto("analise", f"Há outra nota do mesmo dia com este tributo em aberto (nota {nomes}), e o limite de R$ {v.limite.valor} considera a soma do dia ({v.limite.fundamento}).")
        if somado and dia.valor:
            motivos = (f"A retenção somada das notas do mesmo dia (esta e a nota {nomes}) é de R$ {soma}, dentro do limite de dispensa de R$ {v.limite.valor} ({v.limite.fundamento}).",)
        if operacao.pagamento.outros_na_ocasiao is None:
            return faltando(["pagamento.outros_na_ocasiao"])
        if operacao.pagamento.outros_na_ocasiao:
            return aberto("analise", f"O limite de R$ {v.limite.valor} considera a soma do que se pagou ou creditou no mesmo dia ({v.limite.fundamento}).")
    aviso = v.aviso
    if situacao == DISPENSADO and destaque and v.limite.alerta:
        aviso = " ".join(filter(None, (aviso, v.limite.alerta)))
    if datas[v.criterio] < operacao.nota.emissao:
        aviso = " ".join(filter(None, (aviso, "O pagamento ou o crédito contábil é anterior à emissão da nota. Confira as datas.")))
    vencimento = dia_20_do_mes_seguinte(datas[v.criterio]).isoformat() if v.prazo and situacao == RETER else None
    return Item(grupo, situacao, valor, base, componentes, motivos, registros, None, aviso, vencimento, v.prazo)


def apurar_dia(notas, catalogo):
    """Apura em conjunto as notas (operação, praticado) do mesmo prestador, tomador e dia."""
    if len(notas) == 1:
        return [apurar(notas[0][0], catalogo, notas[0][1])]
    grupos = catalogo.grupos_somados
    isoladas = []
    for op, praticado in notas:
        # "Outros pagamentos" não interfere no valor calculado de cada nota.
        sozinha = replace(op, pagamento=replace(op.pagamento, outros_na_ocasiao=False))
        isoladas.append({i.grupo: i for i in apurar(sozinha, catalogo).itens if i.grupo in grupos})
    contam = {g: [(k, notas[k][0].nota.numero, i[g]) for k, i in enumerate(isoladas) if i[g].situacao == INCONCLUSIVO or i[g].calculado] for g in grupos}
    totais = {g: sum((i.calculado for _, _, i in c), Decimal(0)) for g, c in contam.items()}
    abertas = {g: {k for k, _, i in c if i.situacao == INCONCLUSIVO} for g, c in contam.items()}
    resultados = []
    for n, (op, praticado) in enumerate(notas):
        do_dia = {g: Dia(totais[g] - isoladas[n][g].calculado, tuple(numero for k, numero, _ in contam[g] if k != n), bool(abertas[g] - {n}))
                  for g in grupos if any(k != n for k, _, _ in contam[g][:2])}
        resultados.append(apurar(op, catalogo, praticado, do_dia))
    return resultados


def apurar(operacao, catalogo, praticado=None, do_dia=None):
    """`praticado`: valor destacado por grupo, usado só na tolerância de centavos.

    `do_dia`: por grupo, as demais notas do mesmo prestador, tomador e dia.
    """
    destaques = {g: dinheiro(x, g) for g, x in (praticado or {}).items() if x is not None}
    pago, credito = operacao.pagamento.data, operacao.nota.credito_contabil
    datas = {"pagamento": pago, "emissao": operacao.nota.emissao, "pagamento_ou_credito": credito and min(pago, credito)}
    itens = tuple(_grupo(g, operacao, catalogo, datas, destaques.get(g), (do_dia or {}).get(g)) for g in catalogo.grupos)
    bruto = operacao.nota.valor_bruto
    liquido = None
    if all(i.situacao != INCONCLUSIVO for i in itens):
        liquido = bruto - sum((i.valor for i in itens), Decimal("0.00"))
        if liquido < 0:
            raise ValueError("As retenções superam o valor bruto: revise os parâmetros.")
    return Resultado(itens, bruto, liquido)
