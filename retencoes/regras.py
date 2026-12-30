"""Catálogo de regras. Os parâmetros legais ficam em dados/regras.json."""
import hashlib
import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from .cadastros import CAMPOS
from .valores import ARREDONDAMENTOS, data, decimal

PENDENTE, BLOQUEADA, CONFERIDA = "pendente", "bloqueada", "conferida"
OPERADORES = ("igual", "em", "ate", "acima_de")
BASES = {"valor_bruto", "valor_bruto_menos_materiais"}
CRITERIOS = {"pagamento", "emissao"}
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


@dataclass(frozen=True)
class Dispensa:
    motivo: str
    fundamento: str
    condicoes: tuple


@dataclass(frozen=True)
class Limite:
    """Dispensa por valor. `inclusive` diz se o próprio limite está dispensado."""
    valor: Decimal
    inclusive: bool
    comparar: str
    fundamento: str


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
        if c["operador"] in ("ate", "acima_de"):
            valor = decimal(valor, onde)
        elif c["operador"] == "em":
            if not isinstance(valor, list) or not valor:
                raise ValueError(f"{onde}: condição inválida.")
            valor = tuple(valor)
        saida.append(Condicao(c["campo"], c["operador"], valor))
    return tuple(saida)


OBRIGATORIOS = {"regra", "versao", "grupo", "enunciado", "fundamento", "situacao"}
DE_CALCULO = {"componentes", "base", "arredondamento", "condicoes", "dispensas", "limite"}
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

    componentes, limite, condicoes, dispensas = (), None, (), ()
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
        componentes = tuple(Componente(c["tributo"], decimal(c["aliquota"], onde), c.get("codigo_receita")) for c in d["componentes"])
        if any(not 0 < c.aliquota < 1 for c in componentes):
            raise ValueError(f"{onde}: alíquota deve ser fração entre 0 e 1, por exemplo \"0.05\".")
        condicoes = _condicoes(d["condicoes"], onde)
        for x in d["dispensas"]:
            if not x.get("motivo") or not x.get("fundamento") or not x.get("condicoes"):
                raise ValueError(f"{onde}: dispensa sem motivo, fundamento ou condição.")
            dispensas += (Dispensa(x["motivo"], x["fundamento"], _condicoes(x["condicoes"], onde)),)
        if d["limite"] is not None:
            l = d["limite"]
            if l["comparar"] not in ("antes_de_arredondar", "depois_de_arredondar") or type(l["inclusive"]) is not bool or not l.get("fundamento"):
                raise ValueError(f"{onde}: limite de dispensa incompleto.")
            limite = Limite(decimal(l["valor"], onde), l["inclusive"], l["comparar"], l["fundamento"])
    elif DE_CALCULO & set(d):
        raise ValueError(f"{onde}: parâmetros de cálculo só são aceitos depois da conferência oficial.")

    return Versao(
        d["regra"], d["versao"], d["grupo"], d["enunciado"], d["fundamento"], d["situacao"], d.get("observacao", ""),
        inicio, fim, d.get("criterio") or "pagamento", componentes, d.get("base"), d.get("arredondamento"),
        condicoes, dispensas, limite, json.dumps(d, ensure_ascii=False, sort_keys=True),
    )


class Catalogo:
    def __init__(self, dados):
        self.grupos = tuple(dados["grupos"])
        self.ficticio = bool(dados.get("ficticio"))
        self.naturezas = frozenset(dados["naturezas"])
        self.versoes = tuple(_versao(d) for d in dados["regras"])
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

    def vigentes(self, grupo, datas):
        return [v for v in self.versoes if v.grupo == grupo and v.vigente(datas[v.criterio])]
