"""Cadastros do primeiro módulo: serviços entre pessoas jurídicas privadas.

Campo opcional não informado permanece None. O motor trata None como
informação faltante, nunca como "não".
"""
from dataclasses import MISSING, dataclass, fields
from datetime import date
from decimal import Decimal

from .valores import cnpj, data, dinheiro, sem_acento

VINCULOS = ("cessao_de_mao_de_obra", "empreitada", "empreitada_total", "empreitada_parcial", "subempreitada", "sem_cessao")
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


def _dia(valor, campo):
    dia = data(valor, campo)
    if not 2000 <= dia.year <= 2099:
        raise ValueError(f"{campo}: informe um ano entre 2000 e 2099.")
    return dia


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
    simples_nacional: bool | None = None
    condominio: bool | None = None
    fundo_de_investimento: bool | None = None

    def __post_init__(self):
        _fixar(self, cnpj=cnpj(self.cnpj, "CNPJ do tomador"), nome=_texto(self.nome, "Nome do tomador"))
        _logicos(self, "orgao_publico", "simples_nacional", "condominio", "fundo_de_investimento")
        if self.condominio and self.fundo_de_investimento:
            raise ValueError("Tomador: não pode ser condomínio edilício e fundo de investimento ao mesmo tempo.")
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
    regime_especial: bool | None = None
    imune_ou_isento: bool | None = None
    sociedade_ligada: bool | None = None

    def __post_init__(self):
        _fixar(self, cnpj=cnpj(self.cnpj, "CNPJ do prestador"), nome=_texto(self.nome, "Nome do prestador"))
        _logicos(self, "simples_nacional", "declaracao_simples_valida", "cprb", "possui_empregados",
                 "servico_pessoal_dos_socios", "regime_especial", "imune_ou_isento", "sociedade_ligada")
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
    conservacao_de_imovel: bool | None = None
    cno: str | None = None
    monitoramento_eletronico: bool | None = None
    nas_dependencias_da_contratada: bool | None = None
    construcao_excluida: bool | None = None
    saude_em_hospital: bool | None = None
    incorporado_ao_imovel: bool | None = None

    def __post_init__(self):
        _fixar(self, objeto=_texto(self.objeto, "Objeto do contrato"),
               natureza_servico=sem_acento(_texto(self.natureza_servico, "Natureza do serviço")))
        _opcao(self.vinculo, VINCULOS, "Forma de contratação")
        _logicos(self, "materiais_previstos", "equipamento_inerente", "atividade_especial", "conservacao_de_imovel",
                 "monitoramento_eletronico", "nas_dependencias_da_contratada", "construcao_excluida", "saude_em_hospital",
                 "incorporado_ao_imovel")


@dataclass(frozen=True)
class Nota:
    numero: str
    emissao: date
    valor_bruto: Decimal
    materiais_comprovados: Decimal | None = None
    medida_judicial: bool | None = None
    credito_contabil: date | None = None

    def __post_init__(self):
        _fixar(self, numero=_texto(self.numero, "Número da nota"), emissao=_dia(self.emissao, "Emissão"),
               valor_bruto=dinheiro(self.valor_bruto, "Valor bruto"))
        if self.credito_contabil is not None:
            _fixar(self, credito_contabil=_dia(self.credito_contabil, "Data do crédito contábil"))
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
    outros_na_ocasiao: bool | None = None

    def __post_init__(self):
        _fixar(self, data=_dia(self.data, "Data do pagamento"), valor=dinheiro(self.valor, "Valor do pagamento"))
        _logicos(self, "outros_na_ocasiao")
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
    "tomador.simples_nacional": "se o tomador é optante pelo Simples Nacional",
    "prestador.regime_especial": "se o prestador é cooperativa, transportadora estrangeira de valores ou estaleiro naval do REB",
    "prestador.imune_ou_isento": "se o prestador é imune ou isento de IRPJ, CSLL, PIS, Cofins ou contribuições previdenciárias, como a entidade beneficente",
    "tomador.condominio": "se o tomador é condomínio edilício",
    "tomador.fundo_de_investimento": "se o tomador é fundo de investimento",
    "contrato.conservacao_de_imovel": "se a manutenção é conservação de imóvel, como pintura ou troca de piso",
    "prestador.sociedade_ligada": "se o prestador é sociedade de profissão regulamentada controlada por diretor, gerente ou controlador do tomador, ou por cônjuge ou parente de primeiro grau deles",
    "nota.credito_contabil": "data do lançamento contábil da despesa (se não houve lançamento anterior, repita a data do pagamento)",
    "pagamento.outros_na_ocasiao": "se houve outros pagamentos ou créditos ao mesmo prestador no mesmo dia, inclusive por filiais do tomador, além das notas lançadas no sistema",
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
    "contrato.monitoramento_eletronico": "se a vigilância ou segurança é feita por monitoramento eletrônico",
    "contrato.nas_dependencias_da_contratada": "se a empreitada é executada nas dependências da própria contratada",
    "contrato.construcao_excluida": "se o serviço de construção é apenas um dos excluídos pelo art. 130, § 1º, da IN RFB nº 2.110/2022, como perfuração de poço, jateamento ou instalação de ar-condicionado",
    "contrato.incorporado_ao_imovel": "se a manutenção ou o conserto é de instalação elétrica, hidráulica, elevador ou outro bem incorporado ao imóvel",
    "contrato.saude_em_hospital": "se o serviço de saúde é prestado em hospital ou estabelecimento semelhante, sob subordinação técnica e administrativa dele",
    "contrato.atividade_especial": "se há atividade especial",
    "nota.materiais_comprovados": "valor dos materiais, equipamentos e outras deduções discriminados na nota (0,00 se não houver)",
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
