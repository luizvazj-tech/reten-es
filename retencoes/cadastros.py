"""Cadastros do primeiro módulo: serviços entre pessoas jurídicas privadas.

Campo opcional não informado permanece None. O motor trata None como
informação faltante, nunca como "não".
"""
from dataclasses import MISSING, dataclass, fields
from datetime import date
from decimal import Decimal

from .valores import cnpj, data, dinheiro

VINCULOS = ("cessao_mao_de_obra", "empreitada_total", "empreitada_parcial", "subempreitada", "sem_cessao")
ANEXOS = ("I", "II", "III", "IV", "V")


def _texto(valor, campo):
    if not isinstance(valor, str) or not valor.strip():
        raise ValueError(f"{campo}: preenchimento obrigatório.")
    return valor.strip()


def _logicos(objeto, *nomes):
    for nome in nomes:
        valor = getattr(objeto, nome)
        if valor is not None and not isinstance(valor, bool):
            raise ValueError(f"{nome}: informe verdadeiro, falso ou deixe em branco.")


def _opcao(valor, opcoes, campo):
    if valor is not None and valor not in opcoes:
        raise ValueError(f"{campo}: opção desconhecida.")


def _fixar(objeto, /, **valores):
    for nome, valor in valores.items():
        object.__setattr__(objeto, nome, valor)


@dataclass(frozen=True)
class Tomador:
    cnpj: str
    nome: str
    orgao_publico: bool = False

    def __post_init__(self):
        _fixar(self, cnpj=cnpj(self.cnpj, "CNPJ do tomador"), nome=_texto(self.nome, "Nome do tomador"))
        _logicos(self, "orgao_publico")
        if self.orgao_publico is not False:
            raise ValueError("Tomador: este módulo alcança apenas pessoas jurídicas privadas.")


@dataclass(frozen=True)
class Prestador:
    cnpj: str
    nome: str
    simples_nacional: bool | None = None
    anexo_simples: str | None = None
    declaracao_simples_valida: bool | None = None
    cprb: bool | None = None
    possui_empregados: bool | None = None
    faturamento_mes_anterior: Decimal | None = None
    servico_pessoal_dos_socios: bool | None = None

    def __post_init__(self):
        _fixar(self, cnpj=cnpj(self.cnpj, "CNPJ do prestador"), nome=_texto(self.nome, "Nome do prestador"))
        _logicos(self, "simples_nacional", "declaracao_simples_valida", "cprb", "possui_empregados", "servico_pessoal_dos_socios")
        _opcao(self.anexo_simples, ANEXOS, "Anexo do Simples")
        if self.anexo_simples and self.simples_nacional is not True:
            raise ValueError("Anexo do Simples: só cabe a prestador optante.")
        if self.faturamento_mes_anterior is not None:
            _fixar(self, faturamento_mes_anterior=dinheiro(self.faturamento_mes_anterior, "Faturamento do mês anterior"))


@dataclass(frozen=True)
class Contrato:
    objeto: str
    natureza_servico: str
    vinculo: str | None = None
    codigo_lc116: str | None = None
    materiais_previstos: bool | None = None
    equipamento_inerente: bool | None = None
    atividade_especial: bool | None = None
    cno: str | None = None

    def __post_init__(self):
        _fixar(self, objeto=_texto(self.objeto, "Objeto do contrato"),
               natureza_servico=_texto(self.natureza_servico, "Natureza do serviço"))
        _opcao(self.vinculo, VINCULOS, "Forma de contratação")
        _logicos(self, "materiais_previstos", "equipamento_inerente", "atividade_especial")


@dataclass(frozen=True)
class Nota:
    numero: str
    emissao: date
    valor_bruto: Decimal
    materiais_comprovados: Decimal | None = None
    medida_judicial: bool | None = None

    def __post_init__(self):
        _fixar(self, numero=_texto(self.numero, "Número da nota"), emissao=data(self.emissao, "Emissão"),
               valor_bruto=dinheiro(self.valor_bruto, "Valor bruto"))
        if self.materiais_comprovados is not None:
            _fixar(self, materiais_comprovados=dinheiro(self.materiais_comprovados, "Materiais comprovados"))
        _logicos(self, "medida_judicial")
        if self.valor_bruto == 0:
            raise ValueError("Valor bruto: deve ser maior que zero.")
        if self.materiais_comprovados is not None and self.materiais_comprovados > self.valor_bruto:
            raise ValueError("Materiais comprovados: não podem superar o valor bruto.")


@dataclass(frozen=True)
class Pagamento:
    data: date
    valor: Decimal

    def __post_init__(self):
        _fixar(self, data=data(self.data, "Data do pagamento"), valor=dinheiro(self.valor, "Valor do pagamento"))
        if self.valor == 0:
            raise ValueError("Valor do pagamento: deve ser maior que zero.")


@dataclass(frozen=True)
class Operacao:
    """Uma nota paga integralmente. Parcelas dependem de regra ainda não definida."""
    tomador: Tomador
    prestador: Prestador
    contrato: Contrato
    nota: Nota
    pagamento: Pagamento

    def __post_init__(self):
        if self.tomador.cnpj == self.prestador.cnpj:
            raise ValueError("Tomador e prestador não podem ter o mesmo CNPJ.")
        if self.pagamento.valor != self.nota.valor_bruto:
            raise ValueError("Pagamento parcial ou com glosa ainda não é aceito: o valor deve ser igual ao bruto da nota.")

    def campo(self, caminho):
        objeto = self
        for parte in caminho.split("."):
            objeto = getattr(objeto, parte)
        return objeto


PARTES = {"tomador": Tomador, "prestador": Prestador, "contrato": Contrato, "nota": Nota, "pagamento": Pagamento}
ROTULOS = {
    "prestador.simples_nacional": "se o prestador é optante pelo Simples Nacional",
    "prestador.anexo_simples": "anexo do Simples Nacional do prestador",
    "prestador.declaracao_simples_valida": "declaração válida de opção pelo Simples Nacional",
    "prestador.cprb": "se o prestador está sujeito à CPRB",
    "prestador.possui_empregados": "se o prestador possui empregados",
    "prestador.faturamento_mes_anterior": "faturamento do prestador no mês anterior",
    "prestador.servico_pessoal_dos_socios": "se o serviço é prestado pessoalmente pelos sócios",
    "contrato.vinculo": "forma de contratação",
    "contrato.materiais_previstos": "se o contrato prevê materiais",
    "contrato.equipamento_inerente": "se o equipamento é inerente ao serviço",
    "contrato.atividade_especial": "se há atividade especial",
    "nota.materiais_comprovados": "valor dos materiais comprovados",
    "nota.medida_judicial": "se há medida judicial",
}
CAMPOS = {f"{parte}.{f.name}" for parte, classe in PARTES.items() for f in fields(classe)}


def operacao(dados):
    if not isinstance(dados, dict) or set(dados) != set(PARTES):
        raise ValueError("Operação: informe tomador, prestador, contrato, nota e pagamento.")
    partes = {}
    for nome, classe in PARTES.items():
        conhecidos = {f.name for f in fields(classe)}
        exigidos = {f.name for f in fields(classe) if f.default is MISSING}
        if not isinstance(dados[nome], dict) or exigidos - set(dados[nome]) or set(dados[nome]) - conhecidos:
            raise ValueError(f"{nome}: há campo desconhecido ou obrigatório ausente.")
        partes[nome] = classe(**dados[nome])
    return Operacao(**partes)
