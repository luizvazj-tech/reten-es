"""Consulta sem nota: para um serviço, diz se há retenção em cada regime e tributo.

Usa o mesmo motor da apuração. O que a pessoa não informou é presumido na
hipótese comum, e a consulta devolve, para cada presunção que influi, o que
mudaria com a resposta contrária. Nada é presumido em silêncio.
"""
import json
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from .cadastros import ROTULOS, operacao
from .motor import DISPENSADO, INCONCLUSIVO, NAO_INCIDE, RETER, apurar
from .valores import sem_acento

LISTA = Path(__file__).parent / "dados" / "lc116.json"
VINCULOS = {
    "cessao_de_mao_de_obra": "Cessão de mão de obra", "empreitada_total": "Empreitada total", "empreitada_parcial": "Empreitada parcial",
    "subempreitada": "Subempreitada", "sem_cessao": "Sem cessão nem empreitada",
}
# Regimes do prestador: dados que cada um fixa e, quando o tema não foi conferido, o motivo.
REGIMES = (
    ("presumido", "Lucro presumido", {}, ""),
    ("real", "Lucro real", {}, ""),
    ("simples", "Simples Nacional, Anexos I, II, III e V", {"simples_nacional": True, "anexo_simples": "III"}, ""),
    ("simples_iv", "Simples Nacional, Anexo IV", {"simples_nacional": True, "anexo_simples": "IV"}, ""),
    ("mei", "MEI", {}, "A retenção sobre serviços de MEI ainda não foi conferida em fonte oficial."),
    ("imune", "Imune ou isento", {"imune_ou_isento": True}, ""),
    ("cooperativa", "Cooperativa", {"regime_especial": True}, ""),
)
TOMADORES = (
    ("comum", "Lucro presumido ou real", {}),
    ("simples", "Simples Nacional", {"simples_nacional": True}),
    ("condominio", "Condomínio ou fundo de investimento", {"condominio_ou_fundo": True}),
)
# Hipótese comum e a contrária, com o texto que a pessoa lê.
PRESUNCOES = (
    ("prestador.declaracao_simples_valida", True, False, "o prestador do Simples não entregar declaração válida de opção"),
    ("prestador.sociedade_ligada", False, True, "o prestador for sociedade ligada ao tomador (Decreto nº 9.580/2018, art. 715)"),
    ("contrato.saude_em_hospital", False, True, "o serviço de saúde for prestado em hospital, sob subordinação técnica e administrativa"),
    ("contrato.conservacao_de_imovel", False, True, "a manutenção for conservação de imóvel, como pintura ou troca de piso"),
    ("contrato.monitoramento_eletronico", False, True, "a vigilância for por monitoramento eletrônico"),
    ("contrato.nas_dependencias_da_contratada", False, True, "a empreitada for executada nas dependências da contratada"),
    ("contrato.construcao_excluida", False, True, "o serviço de construção for um dos excluídos da retenção, como perfuração de poço ou jateamento"),
    ("contrato.atividade_especial", False, True, "houver atividade especial"),
    ("prestador.cprb", False, True, "o prestador estiver sujeito à CPRB"),
    ("prestador.possui_empregados", True, False, "o prestador não tiver empregados"),
    ("prestador.servico_pessoal_dos_socios", False, True, "o serviço for prestado pessoalmente pelos sócios"),
    ("nota.materiais_comprovados", "0.00", "1.00", "houver materiais ou equipamentos discriminados na nota"),
    ("pagamento.outros_na_ocasiao", False, True, "houver outro pagamento ao mesmo prestador no mesmo dia"),
)
_A, _B, _VALOR = "12ABC34501DE35", "11222333000181", "100000.00"


@dataclass(frozen=True)
class Servico:
    """Subitem da lista da LC nº 116/2003 ou natureza do catálogo."""
    codigo: str
    descricao: str
    naturezas: tuple
    conferido: bool = True
    ressalva: str = ""

    @property
    def nome(self):
        return f"{self.codigo} - {self.descricao}" if self.codigo else self.descricao


class Servicos:
    def __init__(self, catalogo, lista=LISTA):
        self.naturezas = {sem_acento(n): Servico("", n, (n,)) for n in catalogo.nomes_naturezas}
        self.codigos = {}
        if not catalogo.ficticio:
            dados = json.loads(Path(lista).read_text(encoding="utf-8"))
            ligacoes = {x["codigo"]: x for x in dados.get("ligacoes", [])}
            for s in dados["subitens"]:
                x = ligacoes.pop(s["codigo"], {})
                if any(sem_acento(n) not in catalogo.naturezas for n in x.get("naturezas", [])):
                    raise ValueError(f"Código {s['codigo']}: natureza não cadastrada.")
                self.codigos[s["codigo"]] = Servico(s["codigo"], s["descricao"], tuple(x.get("naturezas", ())), x.get("confirmado") is True, x.get("ressalva", ""))
            if ligacoes:
                raise ValueError(f"Código fora da lista da LC nº 116/2003: {', '.join(sorted(ligacoes))}.")

    def todos(self):
        return [*self.codigos.values(), *self.naturezas.values()]

    def procurar(self, texto):
        """Devolve (serviço, sugestões). Aceita o código, com ou sem ponto e zeros, ou palavras da descrição."""
        texto = " ".join(texto.split())[:300]
        codigo = re.match(r"0?([0-9]{1,2})\.?([0-9]{2})(?![0-9])", texto)
        if codigo and f"{int(codigo[1])}.{codigo[2]}" in self.codigos:
            return self.codigos[f"{int(codigo[1])}.{codigo[2]}"], []
        if sem_acento(texto) in self.naturezas:
            return self.naturezas[sem_acento(texto)], []
        palavras = sem_acento(texto).split()
        achados = [s for s in self.todos() if palavras and all(p in sem_acento(s.nome) for p in palavras)]
        return None, achados


def _operacao(natureza, dia, vinculo, tomador, prestador, valor, respostas):
    dados = {
        "tomador": {"cnpj": _A, "nome": "Consulta", "simples_nacional": False, "condominio_ou_fundo": False, **tomador},
        "prestador": {"cnpj": _B, "nome": "Consulta", "simples_nacional": False, "regime_especial": False, "imune_ou_isento": False, **prestador},
        "contrato": {"objeto": "Consulta", "natureza_servico": natureza, "vinculo": vinculo},
        "nota": {"numero": "1", "emissao": dia, "valor_bruto": valor, "credito_contabil": dia},
        "pagamento": {"data": dia, "valor": valor},
    }
    for campo, resposta in respostas.items():
        parte, nome = campo.split(".")
        dados[parte][nome] = resposta
    return operacao(dados)


def _leitura(item):
    """O que se compara entre duas hipóteses."""
    if item.situacao == INCONCLUSIVO:
        return item.situacao, item.motivos
    return item.situacao, item.valor, item.motivos if item.situacao == DISPENSADO else ()


TEXTOS = {RETER: "Retém", DISPENSADO: "Não retém", NAO_INCIDE: "Não retém", INCONCLUSIVO: "Exige análise"}


def _celula(item):
    aliquota = sum((Decimal(c["aliquota"]) for c in item.componentes), Decimal(0)) if item.situacao == RETER else None
    regra = item.regras[0] if len(item.regras) == 1 else None
    return {
        "situacao": item.situacao, "texto": TEXTOS[item.situacao], "aliquota": aliquota, "valor": item.valor if item.situacao == RETER else None,
        "componentes": [dict(c) for c in item.componentes] if item.situacao == RETER else [], "motivos": ["Nenhuma regra conferida alcança este serviço nas condições informadas."] if item.situacao == NAO_INCIDE else list(item.motivos), "aviso": item.aviso,
        "fundamento": regra["fundamento"] if regra and item.situacao == RETER else "", "regra": f"{regra['regra']}, versão {regra['versao']}" if regra else "",
    }


def _hipotese(natureza, dia, vinculo, tomador, prestador, valor, respostas, catalogo):
    """Resultado por tributo de um regime, com as respostas que o alterariam."""
    presumidas = {c: comum for c, comum, _, _ in PRESUNCOES if c not in respostas}
    if not prestador.get("simples_nacional"):
        presumidas.pop("prestador.declaracao_simples_valida", None)
    monta = lambda extras: apurar(_operacao(natureza, dia, vinculo, tomador, prestador, valor, {**presumidas, **respostas, **extras}), catalogo)
    base = monta({}).itens
    celulas = [{**_celula(i), "mudancas": []} for i in base]
    for campo, _, contraria, texto in PRESUNCOES:
        if campo not in presumidas:
            continue
        for celula, antes, depois in zip(celulas, base, monta({campo: contraria}).itens):
            if _leitura(antes) == _leitura(depois) or antes.situacao == depois.situacao == INCONCLUSIVO:
                continue
            nova = _celula(depois)
            igual = next((m for m in celula["mudancas"] if (m["texto"], m["aliquota"]) == (nova["texto"], nova["aliquota"])), None)
            if igual:
                igual["se"].append(texto)
            else:
                celula["mudancas"].append({"se": [texto], "texto": nova["texto"], "aliquota": nova["aliquota"]})
    return celulas


def _fixa(motivo):
    return {"situacao": INCONCLUSIVO, "texto": "Exige análise", "aliquota": None, "valor": None, "componentes": [], "motivos": [motivo],
            "aviso": "", "fundamento": "", "regra": "", "mudancas": []}


def consultar(servico, dia, catalogo, tomador="comum", regime=None, vinculo=None, valor=None, respostas=None):
    """Para cada natureza do serviço, linhas por regime e colunas por tributo.

    Cada célula traz uma ou mais respostas: sem a forma de contratação, as
    formas que dão o mesmo resultado aparecem juntas.
    """
    dados_tomador = {c: d for c, _, d in TOMADORES}[tomador]
    respostas = {c: r for c, r in (respostas or {}).items() if r is not None}
    formas = [vinculo] if vinculo else list(VINCULOS)
    hipoteses = []
    for natureza in servico.naturezas if servico.conferido else ():
        linhas = []
        for codigo, nome, prestador, pendente in REGIMES:
            if regime and codigo != regime:
                continue
            if pendente:
                linhas.append({"regime": codigo, "nome": nome, "celulas": [[{**_fixa(pendente), "formas": []}] for _ in catalogo.grupos]})
                continue
            por_forma = [_hipotese(natureza, dia, f, dados_tomador, prestador, valor or _VALOR, respostas, catalogo) for f in formas]
            celulas = []
            for n in range(len(catalogo.grupos)):
                respostas_da_celula = []
                for f, celulas_da_forma in zip(formas, por_forma):
                    igual = next((r for r in respostas_da_celula if {**r, "formas": 0} == {**celulas_da_forma[n], "formas": 0}), None)
                    if igual:
                        igual["formas"].append(VINCULOS[f])
                    else:
                        respostas_da_celula.append({**celulas_da_forma[n], "formas": [VINCULOS[f]]})
                if len(respostas_da_celula) == 1:
                    respostas_da_celula[0]["formas"] = []
                celulas.append(respostas_da_celula)
            linhas.append({"regime": codigo, "nome": nome, "celulas": celulas})
        hipoteses.append({"natureza": natureza, "linhas": _juntar(linhas)})
    return hipoteses


def _juntar(linhas):
    """Lucro presumido e lucro real viram uma linha só quando a resposta é a mesma."""
    if len(linhas) > 1 and linhas[0]["regime"] == "presumido" and linhas[1]["regime"] == "real" and linhas[0]["celulas"] == linhas[1]["celulas"]:
        return [{**linhas[0], "nome": "Lucro presumido ou lucro real"}, *linhas[2:]]
    return linhas


def perguntas():
    """Respostas que a pessoa pode dar para afastar as presunções."""
    return [(c, ROTULOS[c]) for c, comum, _, _ in PRESUNCOES if isinstance(comum, bool)]
