"""Consulta sem nota: para um serviço, diz se há retenção em cada regime e tributo.

Usa o mesmo motor da apuração. O que a pessoa não informou é presumido na
hipótese comum, e a consulta devolve, para cada presunção que influi, o que
mudaria com a resposta contrária. Nada é presumido em silêncio.
"""
import json
import re
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path

from .cadastros import ROTULOS, operacao
from .motor import DISPENSADO, INCONCLUSIVO, NAO_INCIDE, RETER, apurar
from .valores import sem_acento

LISTA = Path(__file__).parent / "dados" / "lc116.json"
LIGACOES = Path(__file__).parent / "dados" / "codigos-lc116.json"
VINCULOS = {
    "cessao_de_mao_de_obra": "Cessão de mão de obra", "empreitada_total": "Empreitada total", "empreitada_parcial": "Empreitada parcial",
    "subempreitada": "Subempreitada", "sem_cessao": "Sem cessão nem empreitada",
}
# Regimes do prestador e os dados que cada um fixa. O MEI é optante do Simples.
REGIMES = (
    ("presumido", "Lucro presumido", {}),
    ("real", "Lucro real", {}),
    ("simples", "Simples Nacional, Anexos I, II, III e V", {"simples_nacional": True, "anexo_simples": "III"}),
    ("simples_iv", "Simples Nacional, Anexo IV", {"simples_nacional": True, "anexo_simples": "IV"}),
    ("mei", "MEI", {"simples_nacional": True, "anexo_simples": "III"}),
    ("imune", "Imune ou isento", {"imune_ou_isento": True}),
    ("cooperativa", "Cooperativa", {"regime_especial": True}),
)
TOMADORES = (
    ("comum", "Lucro presumido ou real", {}),
    ("simples", "Simples Nacional", {"simples_nacional": True}),
    ("condominio", "Condomínio edilício", {"condominio": True}),
    ("fundo", "Fundo de investimento", {"fundo_de_investimento": True}),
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
    ("nota.materiais_comprovados", "0.00", "0.01", "houver materiais ou equipamentos discriminados na nota"),
    ("pagamento.outros_na_ocasiao", False, True, "houver outro pagamento ao mesmo prestador no mesmo dia"),
)
_A, _B, _VALOR = "12ABC34501DE35", "11222333000181", "100000.00"


RESULTADOS = ("sujeito", "depende", "fora_do_rol", "nao_conferido")
INSS = ("cessao_ou_empreitada", "so_cessao", "nao_consta", "nao_conferido")
INTERPRETACAO = ("Não há tabela oficial que ligue os códigos da LC nº 116/2003 às retenções federais. A correspondência é interpretação, "
                 "e prevalece o serviço efetivamente prestado.")


@dataclass(frozen=True)
class Servico:
    """Subitem da lista da LC nº 116/2003, com sua ligação às retenções, ou natureza do catálogo."""
    codigo: str
    descricao: str
    naturezas: tuple = ()
    a_criar: tuple = ()
    resultado: str = "sujeito"
    ressalva: str = ""
    fundamento: str = ""
    inss: str = ""
    ressalva_inss: str = ""
    fundamento_inss: str = ""
    inss_por_natureza: dict = field(default_factory=dict)

    @property
    def nome(self):
        return f"{self.codigo} - {self.descricao}" if self.codigo else self.descricao


class Servicos:
    def __init__(self, catalogo, lista=LISTA, ligacoes=LIGACOES):
        self.naturezas = {sem_acento(n): Servico("", n, (n,)) for n in catalogo.nomes_naturezas}
        self.codigos = {}
        if catalogo.ficticio:
            return
        ler = lambda caminho: json.loads(Path(caminho).read_text(encoding="utf-8"))
        subitens = {s["codigo"]: s["descricao"] for s in ler(lista)["subitens"]}
        for x in ler(ligacoes):
            codigo = x["codigo"]
            if codigo not in subitens or codigo in self.codigos:
                raise ValueError(f"Código {codigo}: repetido ou fora da lista da LC nº 116/2003.")
            if any(sem_acento(n) not in catalogo.naturezas for n in x["naturezas"]):
                raise ValueError(f"Código {codigo}: natureza não cadastrada.")
            if x["resultado"] not in RESULTADOS or x["inss"] not in INSS or not x["fundamento"] or not x["fundamento_inss"]:
                raise ValueError(f"Código {codigo}: resultado desconhecido ou sem fundamento.")
            if x["resultado"] in ("sujeito", "depende") and not (x["naturezas"] or x["naturezas_a_criar"]):
                raise ValueError(f"Código {codigo}: sujeito a retenção sem natureza indicada.")
            por_natureza = x.get("inss_por_natureza") or {}
            for n, i in por_natureza.items():
                if n not in x["naturezas"] + x["naturezas_a_criar"] or i["inss"] not in INSS or not i["fundamento_inss"]:
                    raise ValueError(f"Código {codigo}: INSS por natureza inválido.")
            self.codigos[codigo] = Servico(codigo, subitens[codigo], tuple(x["naturezas"]), tuple(x["naturezas_a_criar"]), x["resultado"], x["ressalva"],
                                           x["fundamento"], x["inss"], x["ressalva_inss"], x["fundamento_inss"], por_natureza)
        if set(subitens) - set(self.codigos):
            raise ValueError(f"Códigos sem ligação: {', '.join(sorted(set(subitens) - set(self.codigos)))}.")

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


def _operacao(natureza, datas, vinculo, tomador, prestador, valor, respostas):
    dados = {
        "tomador": {"cnpj": _A, "nome": "Consulta", "simples_nacional": False, "condominio": False, "fundo_de_investimento": False, **tomador},
        "prestador": {"cnpj": _B, "nome": "Consulta", "simples_nacional": False, "regime_especial": False, "imune_ou_isento": False, **prestador},
        "contrato": {"objeto": "Consulta", "natureza_servico": natureza, "vinculo": vinculo},
        "nota": {"numero": "1", "emissao": datas["emissao"], "valor_bruto": valor, "credito_contabil": datas["credito"]},
        "pagamento": {"data": datas["pagamento"], "valor": valor},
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


def _hipotese(natureza, datas, vinculo, tomador, prestador, valor, respostas, catalogo):
    """Resultado por tributo de um regime, com as respostas que o alterariam."""
    presumidas = {c: comum for c, comum, _, _ in PRESUNCOES if c not in respostas}
    if not prestador.get("simples_nacional"):
        presumidas.pop("prestador.declaracao_simples_valida", None)
    monta = lambda extras: apurar(_operacao(natureza, datas, vinculo, tomador, prestador, valor, {**presumidas, **respostas, **extras}), catalogo)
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


def _fixa(texto, *motivos, situacao=INCONCLUSIVO, aviso="", fundamento=""):
    return {"situacao": situacao, "texto": texto, "aliquota": None, "valor": None, "componentes": [], "motivos": [m for m in motivos if m],
            "aviso": aviso, "fundamento": fundamento, "regra": "", "mudancas": []}


# Naturezas que emprestam a regra do INSS a serviços do rol que o catálogo não nomeia.
_POR_CESSAO, _POR_EMPREITADA, _OBRA, _LOCACAO = "manutenção", "limpeza", "construção civil", "locação de mão de obra"
_INSS_PROPRIO = {"limpeza", "conservação", "segurança", "vigilância", "transporte de valores", "manutenção", _OBRA, _LOCACAO}
_ANEXO_IV = ("Só cabe nas atividades do Anexo IV: construção e obras de engenharia, projetos e serviços de paisagismo e decoração de interiores, "
             "vigilância, limpeza ou conservação e advocacia (LC nº 123/2006, art. 18, § 5º-C). Não vale para qualquer código.")
_FORA_DO_ROL, _DO_ROL = "conserto isolado", "consultoria"
_MEI_INSS = ("Por interpretação, não há retenção de 11% sobre serviços de MEI: a lei prevê somente o encargo da contratante "
             "(LC nº 123/2006, art. 18-B, § 1º; IN RFB nº 2.110/2022, art. 173).")
_MEI_ENCARGO = ("Em hidráulica, eletricidade, pintura, alvenaria, carpintaria e manutenção ou reparo de veículos, a contratante recolhe a contribuição "
                "patronal por conta própria. É encargo dela, não retenção, e não se desconta do MEI.")


def _emprestada(servico, natureza, catalogo):
    """Natureza cuja regra de INSS se aplica ao código, e se ela foi tomada por aproximação."""
    if servico.inss == "so_cessao":
        proprias = {n for v in catalogo.versoes if v.regra == "R6-M" for c in v.condicoes if c.campo == "contrato.natureza_servico" for n in c.valor}
        if natureza in (_OBRA, _LOCACAO) or natureza and sem_acento(natureza) in proprias:
            return natureza, False
        return _POR_CESSAO, True
    if natureza in _INSS_PROPRIO:
        return natureza, False
    return (_OBRA if re.search(r"111, (I e )?III", servico.fundamento_inss) else _POR_EMPREITADA), True


def _inss(servico, natureza, pendente, forma, calcula, catalogo, respostas):
    incorporado, conservacao = (respostas.get(f"contrato.{c}") for c in ("incorporado_ao_imovel", "conservacao_de_imovel"))
    x = servico.inss_por_natureza.get(natureza or pendente)
    if x:
        servico = replace(servico, inss=x["inss"], ressalva_inss=x["ressalva_inss"], fundamento_inss=x["fundamento_inss"], inss_por_natureza={})
    if servico.inss == "nao_conferido":
        return _fixa("Não conferido", servico.ressalva_inss, fundamento=servico.fundamento_inss)
    if servico.inss == "nao_consta":
        if forma == "cessao_de_mao_de_obra":
            return _fixa("Exige análise", "O serviço não consta do rol do INSS, mas o contrato foi informado como cessão de mão de obra: confirme o que é de fato executado.",
                         servico.ressalva_inss, fundamento=servico.fundamento_inss)
        return _fixa("Não retém", servico.ressalva_inss, situacao=NAO_INCIDE, fundamento=servico.fundamento_inss)
    emprestada, aproximada = _emprestada(servico, natureza, catalogo)
    manutencao = natureza in ("manutenção", _FORA_DO_ROL)
    if manutencao and conservacao and forma not in ("sem_cessao", "cessao_de_mao_de_obra"):
        # Conservação de imóvel sofre os 11% também na empreitada (IN RFB nº 2.110/2022, art. 111, I).
        emprestada, aproximada = "conservação", True
    elif servico.inss == "cessao_ou_empreitada" and "112, XIV" in servico.fundamento_inss and manutencao:
        # O bem incorporado ao imóvel segue a construção civil; o móvel, a manutenção, só por cessão. O conserto isolado de bem móvel não retém.
        if incorporado:
            emprestada, aproximada = _OBRA, True
        elif natureza == _FORA_DO_ROL and forma != "sem_cessao":
            if incorporado is None:
                return _fixa("Exige análise", "Informação faltante: se o conserto é de bem incorporado ao imóvel.", servico.ressalva_inss, fundamento=servico.fundamento_inss)
            contrarias = calcula(natureza)[catalogo.grupos.index("INSS")]["mudancas"]
            return {**_fixa("Não retém", servico.ressalva_inss, situacao=NAO_INCIDE, fundamento=servico.fundamento_inss), "mudancas": contrarias}
    if emprestada == _OBRA and aproximada and forma == "empreitada_total":
        return _fixa("Exige análise", "Só a obra assumida por inteiro pela construtora afasta a retenção; o serviço avulso a sofre.", servico.ressalva_inss,
                     fundamento=servico.fundamento_inss)
    celula = calcula(emprestada)[catalogo.grupos.index("INSS")]
    if celula["situacao"] == RETER:
        celula = {**celula, "fundamento": f"Lei nº 8.212/1991, art. 31; {servico.fundamento_inss}", "motivos": [m for m in (servico.ressalva_inss, *celula["motivos"]) if m]}
        if aproximada or servico.resultado == "depende":
            celula["texto"] = "Depende:"
    elif celula["situacao"] == INCONCLUSIVO and servico.ressalva_inss:
        celula = {**celula, "motivos": [*celula["motivos"], servico.ressalva_inss]}
    return celula


def _do_codigo(servico, natureza, pendente, forma, calcula, catalogo, respostas):
    """Células de um código da LC nº 116/2003 em uma hipótese de serviço."""
    if natureza:
        celulas = calcula(natureza)
    elif servico.resultado == "fora_do_rol":
        celulas = [{**c, "motivos": [], "fundamento": servico.fundamento} if c["situacao"] == NAO_INCIDE else c for c in calcula(_FORA_DO_ROL)]
    else:
        if pendente and servico.resultado != "nao_conferido":
            fixa = _fixa("Regra pendente", f"O sistema ainda não calcula {pendente}. A conferência indicou: {servico.ressalva}", fundamento=servico.fundamento)
        else:
            fixa = _fixa("Não conferido", servico.ressalva, fundamento=servico.fundamento)
        celulas = [fixa] * len(catalogo.grupos)
    saida = []
    for grupo, celula in zip(catalogo.grupos, celulas):
        if grupo == "INSS":
            celula = _inss(servico, natureza, pendente, forma, calcula, catalogo, respostas)
        elif servico.resultado == "depende" and celula["situacao"] == RETER:
            celula = {**celula, "texto": "Depende:"}
        saida.append(celula)
    return saida


def consultar(servico, datas, catalogo, tomador="comum", regime=None, vinculo=None, valor=None, respostas=None):
    """Para cada hipótese do serviço, linhas por regime e colunas por tributo.

    `datas`: emissão, crédito e pagamento, ou um só dia. Cada célula traz uma
    ou mais respostas: sem a forma de contratação, as formas que dão o mesmo
    resultado aparecem juntas.
    """
    datas = {"emissao": datas, "credito": datas, "pagamento": datas} if isinstance(datas, str) else datas
    dados_tomador = {c: d for c, _, d in TOMADORES}[tomador]
    respostas = {c: r for c, r in (respostas or {}).items() if r is not None}
    formas = [vinculo] if vinculo else list(VINCULOS)
    hipoteses = [(n, "") for n in servico.naturezas] + [("", n) for n in servico.a_criar] or [("", "")]
    saida, feitas = [], {}
    for natureza, pendente in hipoteses:
        linhas = []
        for codigo, nome, prestador in REGIMES:
            if regime and codigo != regime:
                continue
            por_forma = []
            for f in formas:
                def calcula(n, f=f):
                    k = (n, f, tuple(prestador.items()))
                    if k not in feitas:
                        feitas[k] = _hipotese(n, datas, f, dados_tomador, prestador, valor or _VALOR, respostas, catalogo)
                    return feitas[k]
                celulas = _do_codigo(servico, natureza, pendente, f, calcula, catalogo, respostas) if servico.codigo else calcula(natureza)
                if prestador.get("simples_nacional") and not catalogo.ficticio:
                    # A dispensa de IRRF e contribuições do prestador optante não depende do serviço nem do contrato.
                    celulas = [d if g != "INSS" and c["situacao"] == INCONCLUSIVO and d["situacao"] == DISPENSADO else c
                               for g, c, d in zip(catalogo.grupos, celulas, calcula(_DO_ROL))]
                if codigo == "mei":
                    celulas = [_fixa("Não retém", _MEI_INSS, situacao=DISPENSADO, aviso=_MEI_ENCARGO) if g == "INSS" else c for g, c in zip(catalogo.grupos, celulas)]
                por_forma.append(celulas)
            linhas.append({"regime": codigo, "nome": nome, "nota": _ANEXO_IV if codigo == "simples_iv" and not catalogo.ficticio else "", "celulas": [_agrupar(formas, coluna) for coluna in zip(*por_forma)]})
        saida.append({"natureza": natureza or pendente, "linhas": _juntar(linhas)})
    return saida


def _agrupar(formas, celulas):
    respostas = []
    for forma, celula in zip(formas, celulas):
        igual = next((r for r in respostas if {**r, "formas": 0} == {**celula, "formas": 0}), None)
        if igual:
            igual["formas"].append(VINCULOS[forma])
        else:
            respostas.append({**celula, "formas": [VINCULOS[forma]]})
    if len(respostas) == 1:
        respostas[0]["formas"] = []
    return respostas


def _juntar(linhas):
    """Lucro presumido e lucro real viram uma linha só quando a resposta é a mesma."""
    if len(linhas) > 1 and linhas[0]["regime"] == "presumido" and linhas[1]["regime"] == "real" and linhas[0]["celulas"] == linhas[1]["celulas"]:
        return [{**linhas[0], "nome": "Lucro presumido ou lucro real"}, *linhas[2:]]
    return linhas


def perguntas():
    """Respostas que a pessoa pode dar para afastar as presunções."""
    # Sobre bem incorporado ao imóvel nada se presume: sem a resposta, o INSS da manutenção por empreitada fica em aberto.
    return [(c, ROTULOS[c]) for c in ("contrato.incorporado_ao_imovel", *(c for c, comum, _, _ in PRESUNCOES if isinstance(comum, bool)))]
