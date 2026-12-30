"""Catálogo de regras. Os parâmetros legais ficam em dados/regras.json."""
import hashlib
import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from .cadastros import CAMPOS
from .valores import ARREDONDAMENTOS, data, decimal, sem_acento

PENDENTE, BLOQUEADA, CONFERIDA = "pendente", "bloqueada", "conferida"
OPERADORES = ("igual", "em", "ate", "acima_de")
BASES = {"valor_bruto", "valor_bruto_menos_materiais"}
CRITERIOS = {"pagamento", "emissao", "pagamento_ou_credito"}
COMPARACOES = ("antes_de_arredondar", "depois_de_arredondar")
AGREGACOES = ("individual", "mesma_ocasiao")
CAMINHO = Path(__file__).parent / "dados" / "regras.json"


@dataclass(frozen=True)
class Condicao:
    campo: str
    operador: str
    valor: object

    def avaliar(self, operacao):
        """True, False ou None quando a informação não foi prestada."""
        atual = operacao.campo(self.campo)
        if atual is None:
            return None
        if self.operador == "igual":
            return atual == self.valor
        if self.operador == "em":
            return atual in self.valor
        return atual <= self.valor if self.operador == "ate" else atual > self.valor


@dataclass(frozen=True)
class Componente:
    tributo: str
    aliquota: Decimal
    codigo_receita: str | None
    codigo_pendente: bool = False


@dataclass(frozen=True)
class Dispensa:
    motivo: str
    fundamento: str
    condicoes: tuple
    aviso: str = ""


@dataclass(frozen=True)
class Enquadramento:
    """Hipótese sem regra aplicável em que afirmar "não incide" seria imprudente."""
    grupo: str
    motivo: str
    fundamento: str
    condicoes: tuple
    inicio: date | None
    fim: date | None
    criterio: str

    def vigente(self, dia):
        return (self.inicio is None or self.inicio <= dia) and (self.fim is None or dia <= self.fim)


@dataclass(frozen=True)
class Limite:
    """Dispensa por valor. `inclusive` diz se o próprio limite está dispensado.

    agregacao="mesma_ocasiao": só dispensa se não houve outros pagamentos ao
    prestador no mesmo dia, somadas as notas que o sistema já conhece. `alerta` é exibido quando a nota destaca valor
    alcançado pela dispensa.
    """
    valor: Decimal
    inclusive: bool
    comparar: str
    fundamento: str
    agregacao: str = "individual"
    alerta: str = ""


@dataclass(frozen=True)
class Versao:
    regra: str
    numero: int
    grupo: str
    enunciado: str
    fundamento: str
    situacao: str
    observacao: str
    inicio: date | None
    fim: date | None
    criterio: str
    componentes: tuple
    base: str | None
    arredondamento: str | None
    condicoes: tuple
    dispensas: tuple
    limite: Limite | None
    original: str
    analises: tuple = ()
    aviso: str = ""
    prazo: str = ""
    tolerancia: Decimal = Decimal("0")
    centavos: str = ""

    @property
    def impressao(self):
        return hashlib.sha256(self.original.encode()).hexdigest()

    def vigente(self, dia):
        return (self.inicio is None or self.inicio <= dia) and (self.fim is None or dia <= self.fim)


def _condicoes(lista, onde):
    saida = []
    for c in lista:
        if set(c) != {"campo", "operador", "valor"} or c["campo"] not in CAMPOS or c["operador"] not in OPERADORES:
            raise ValueError(f"{onde}: condição inválida.")
        valor = c["valor"]
        if c["campo"] == "contrato.natureza_servico":
            valor = [sem_acento(x) for x in valor] if isinstance(valor, list) else sem_acento(valor)
        if c["operador"] in ("ate", "acima_de"):
            valor = decimal(valor, onde)
        elif c["operador"] == "em":
            if not isinstance(valor, list) or not valor:
                raise ValueError(f"{onde}: condição inválida.")
            valor = tuple(valor)
        saida.append(Condicao(c["campo"], c["operador"], valor))
    return tuple(saida)


OBRIGATORIOS = {"regra", "versao", "grupo", "enunciado", "fundamento", "situacao"}
DE_CALCULO = {"componentes", "base", "arredondamento", "condicoes", "dispensas", "limite", "analises", "aviso", "prazo", "tolerancia_destaque", "criterio_centavos"}
DE_CONFERENCIA = {"fonte_oficial", "conferida_por", "conferida_em"}
CONHECIDOS = OBRIGATORIOS | DE_CALCULO | DE_CONFERENCIA | {"observacao", "inicio", "fim", "criterio"}


def _versao(d):
    onde = f"Regra {d.get('regra', '?')} versão {d.get('versao', '?')}"
    if OBRIGATORIOS - set(d) or set(d) - CONHECIDOS:
        raise ValueError(f"{onde}: campo obrigatório ausente ou desconhecido.")
    if d["situacao"] not in (PENDENTE, BLOQUEADA, CONFERIDA):
        raise ValueError(f"{onde}: situação desconhecida.")
    inicio = data(d["inicio"], onde) if d.get("inicio") else None
    fim = data(d["fim"], onde) if d.get("fim") else None
    if inicio and fim and fim < inicio:
        raise ValueError(f"{onde}: vigência termina antes de começar.")

    componentes, limite, condicoes, dispensas, analises = (), None, (), (), ()
    if d["situacao"] == CONFERIDA:
        faltam = sorted(c for c in DE_CONFERENCIA | {"inicio", "criterio", "base", "arredondamento", "componentes", "condicoes"} if not d.get(c))
        faltam += sorted(c for c in ("dispensas", "limite") if c not in d)
        if faltam:
            raise ValueError(f"{onde}: não pode constar como conferida sem {', '.join(faltam)}.")
        if not str(d["fonte_oficial"]).startswith("https://"):
            raise ValueError(f"{onde}: indique o endereço do texto oficial.")
        data(d["conferida_em"], onde)
        if d["criterio"] not in CRITERIOS or d["base"] not in BASES or d["arredondamento"] not in ARREDONDAMENTOS:
            raise ValueError(f"{onde}: critério temporal, base ou arredondamento desconhecido.")
        componentes = tuple(Componente(c["tributo"], decimal(c["aliquota"], onde), c.get("codigo_receita"), bool(c.get("codigo_pendente"))) for c in d["componentes"])
        if any(not 0 < c.aliquota < 1 for c in componentes):
            raise ValueError(f"{onde}: alíquota deve ser fração entre 0 e 1, por exemplo \"0.05\".")
        condicoes = _condicoes(d["condicoes"], onde)
        for x in d["dispensas"]:
            if not x.get("motivo") or not x.get("fundamento") or not x.get("condicoes"):
                raise ValueError(f"{onde}: dispensa sem motivo, fundamento ou condição.")
            dispensas += (Dispensa(x["motivo"], x["fundamento"], _condicoes(x["condicoes"], onde), x.get("aviso", "")),)
        for x in d.get("analises", []):
            if not x.get("motivo") or not x.get("fundamento") or not x.get("condicoes"):
                raise ValueError(f"{onde}: hipótese de análise sem motivo, fundamento ou condição.")
            analises += (Dispensa(x["motivo"], x["fundamento"], _condicoes(x["condicoes"], onde)),)
        if d["limite"] is not None:
            l = d["limite"]
            if l["comparar"] not in COMPARACOES or l.get("agregacao", "individual") not in AGREGACOES or type(l["inclusive"]) is not bool or not l.get("fundamento"):
                raise ValueError(f"{onde}: limite de dispensa incompleto.")
            if l.get("agregacao") == "mesma_ocasiao" and d["criterio"] != "pagamento_ou_credito":
                raise ValueError(f"{onde}: a soma do dia exige o critério de pagamento ou crédito.")
            limite = Limite(decimal(l["valor"], onde), l["inclusive"], l["comparar"], l["fundamento"], l.get("agregacao", "individual"), l.get("alerta", ""))
    elif DE_CALCULO & set(d):
        raise ValueError(f"{onde}: parâmetros de cálculo só são aceitos depois da conferência oficial.")

    return Versao(
        d["regra"], d["versao"], d["grupo"], d["enunciado"], d["fundamento"], d["situacao"], d.get("observacao", ""),
        inicio, fim, d.get("criterio") or "pagamento", componentes, d.get("base"), d.get("arredondamento"),
        condicoes, dispensas, limite, json.dumps(d, ensure_ascii=False, sort_keys=True),
        analises, d.get("aviso", ""), d.get("prazo", ""), decimal(d.get("tolerancia_destaque", "0"), onde), d.get("criterio_centavos", ""),
    )


class Catalogo:
    def __init__(self, dados):
        self.grupos = tuple(dados["grupos"])
        self.ficticio = bool(dados.get("ficticio"))
        self.naturezas = frozenset(sem_acento(n) for n in dados["naturezas"])
        self.nomes_naturezas = tuple(sorted(dados["naturezas"], key=sem_acento))
        self.versoes = tuple(_versao(d) for d in dados["regras"])
        self.orientacao_naturezas = dados.get("orientacao_naturezas", "")
        self.enquadramentos = tuple(
            Enquadramento(e["grupo"], e["motivo"], e["fundamento"], _condicoes(e["condicoes"], "Enquadramento"),
                          data(e["inicio"]) if e.get("inicio") else None, data(e["fim"]) if e.get("fim") else None,
                          e["criterio"])
            for e in dados.get("enquadramentos", []))
        usadas = {n for x in (*self.versoes, *self.enquadramentos) for c in x.condicoes if c.campo == "contrato.natureza_servico"
                  for n in ([c.valor] if isinstance(c.valor, str) else c.valor)}
        if usadas - self.naturezas:
            raise ValueError(f"Natureza usada em regra e não cadastrada: {', '.join(sorted(usadas - self.naturezas))}.")
        for v in self.versoes:
            if v.grupo not in self.grupos:
                raise ValueError(f"Regra {v.regra}: grupo desconhecido.")
        for i, a in enumerate(self.versoes):
            for b in self.versoes[i + 1:]:
                if a.regra != b.regra:
                    continue
                if a.numero == b.numero:
                    raise ValueError(f"Regra {a.regra}: versão repetida.")
                if (a.inicio or date.min) <= (b.fim or date.max) and (b.inicio or date.min) <= (a.fim or date.max):
                    raise ValueError(f"Regra {a.regra}: vigências sobrepostas.")

    @classmethod
    def carregar(cls, caminho=CAMINHO):
        return cls(json.loads(Path(caminho).read_text(encoding="utf-8")))

    @property
    def grupos_somados(self):
        """Grupos cujo limite considera a soma do dia."""
        return tuple(g for g in self.grupos if any(v.grupo == g and v.limite and v.limite.agregacao == "mesma_ocasiao" for v in self.versoes))

    def vigentes(self, grupo, datas):
        """Versões vigentes do grupo, ou None quando falta a data que o critério exige."""
        versoes = [v for v in self.versoes if v.grupo == grupo]
        if any(datas[v.criterio] is None for v in versoes):
            return None
        return [v for v in versoes if v.vigente(datas[v.criterio])]
