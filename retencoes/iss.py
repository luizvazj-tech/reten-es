"""Consulta da retenção do ISS nas capitais.

Junta as normas nacionais (LC nº 116/2003 e LC nº 123/2006) às regras de cada
Município, por código de serviço, regime e local do prestador. O que não foi
conferido no texto oficial aparece como "Não conferido", e nunca como dispensa.
"""
import json
import re
from decimal import Decimal
from pathlib import Path

from .motor import INCONCLUSIVO, NAO_INCIDE, RETER

DADOS = Path(__file__).parent / "dados" / "iss.json"
CAMPOS = {"codigos", "resultado", "aliquota", "prestador_de_fora", "prestador_simples", "tomador", "condicao", "fundamento", "inicio", "fim", "confirmado", "observacao"}
ULTIMO_DIA = "2028-12-31"  # Depois, a alíquota muda a cada ano (LC nº 116/2003, art. 8º-B).
LOCAIS = (("dentro", "na capital do tomador", False), ("fora", "em outro Município", True))
GRUPOS = (
    (("presumido", "real", "cooperativa"), "Lucro presumido, lucro real ou cooperativa"),
    (("simples", "simples_iv"), "Simples Nacional"),
    (("mei",), "MEI"),
    (("imune",), "Imune ou isento"),
)
_SEM_BENEFICIO = "o Município do prestador conceder benefício que reduza o ISS a menos de 2% (LC nº 116/2003, art. 6º, § 2º, III)"
_EXTERIOR = "o serviço vier do exterior ou lá tiver começado (LC nº 116/2003, art. 6º, § 2º, I)"
# Tomadores privados comuns. Os demais entram como hipóteses à parte.
_GERAL = re.compile(r"(Pessoa (física|jurídica)(?! de direito público$)|Tomador(?!es)|Demais tomadores|Órgão público ou pessoa jurídica|Inscrito no CNPJ)(?!.*relacionada em)")
_CONDOMINIO = re.compile(r"Condomínio")
_DEVIDO = re.compile(r"imposto (for )?devido a", re.I)
_CADASTRO = re.compile(r"não (for )?inscrito", re.I)
# Condições ligadas à situação do prestador, que a consulta não presume.
_ESPECIAL = re.compile(r"Somente se (a pessoa jurídica prestadora |o prestador )(não (comprovar|tiver)|for (pessoa física|autônomo))")


def _resposta(situacao, texto, *motivos, aliquota=None, fundamento="", mudancas=(), outras=()):
    return {"situacao": situacao, "texto": texto, "aliquota": aliquota, "valor": None, "componentes": [], "motivos": [m for m in motivos if m], "aviso": "",
            "fundamento": fundamento, "regra": "", "mudancas": list(mudancas), "outras": list(outras), "formas": []}


class Iss:
    def __init__(self, codigos, caminho=DADOS):
        dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
        self.nacional = dados["nacional"]
        self.municipios = {m["ibge"]: m for m in sorted(dados["municipios"], key=lambda m: m["municipio"])}
        if len(self.municipios) != len(dados["municipios"]):
            raise ValueError("ISS: Município repetido.")
        for m in (self.nacional, *self.municipios.values()):
            for r in m["regras"]:
                if set(r) != CAMPOS or r["resultado"] not in ("retem", "nao_retem", "analise") or not r["fundamento"]:
                    raise ValueError(f"ISS de {m['municipio']}: regra inválida.")
                if r["codigos"] != "todos" and (not r["codigos"] or set(r["codigos"]) - set(codigos)):
                    raise ValueError(f"ISS de {m['municipio']}: código fora da lista da LC nº 116/2003.")
                if m["ibge"] and m["situacao"] != "conferida" and r["confirmado"]:
                    raise ValueError(f"ISS de {m['municipio']}: regra confirmada em Município não conferido.")
        listas = [r for r in self.nacional["regras"] if r["codigos"] != "todos"]
        # Imposto devido no Município do prestador, com o fundamento de cada código (art. 3º, caput, ou decisão do STF).
        self.do_prestador = {c: r for r in listas if r["resultado"] == "nao_retem" and r["prestador_de_fora"] for c in r["codigos"]}
        self.do_tomador, = [r for r in listas if r["resultado"] == "analise" and r["prestador_de_fora"] is None]
        self.simples, = [r for r in self.nacional["regras"] if r["prestador_simples"] and r["resultado"] == "analise"]
        self.mei, = [r for r in self.nacional["regras"] if r["prestador_simples"] and r["resultado"] == "nao_retem"]

    def consultar(self, codigo, ibge, emissao, tomador="comum", regime=None, local=None):
        """Linhas por regime e uma coluna por local do prestador. Presume o serviço prestado na capital escolhida."""
        municipio = self.municipios[ibge]
        locais = [(nome, fora) for c, nome, fora in LOCAIS if local in (None, "", c)]
        linhas = []
        for regimes, nome in GRUPOS:
            if regime and regime not in regimes:
                continue
            linhas.append({"nome": nome, "celulas": [self._celula(codigo, municipio, emissao, tomador, regimes[0], fora) for _, fora in locais]})
        return {"municipio": municipio, "locais": [n for n, _ in locais], "linhas": linhas}

    def _celula(self, codigo, municipio, emissao, tomador, regime, fora):
        if emissao > ULTIMO_DIA:
            return [_resposta(INCONCLUSIVO, "Não conferido", "As alíquotas do ISS são reduzidas a cada ano, de 2029 a 2032, e o imposto se extingue em 2033. O sistema só responde sobre notas emitidas até 31/12/2028.",
                              fundamento="LC 116/2003, art. 8º-B; LC 214/2025, art. 543, IV")]
        if regime == "mei":
            return [_resposta(NAO_INCIDE, "Não retém", "O MEI recolhe o ISS em valor fixo mensal.", fundamento=self.mei["fundamento"])]
        no_prestador = codigo in self.do_prestador
        servem = [r for r in municipio["regras"] if (r["codigos"] == "todos" or codigo in r["codigos"]) and r["prestador_de_fora"] in (None, fora)
                  and (r["inicio"] or "") <= emissao <= (r["fim"] or "9999")]
        diretas = [r for r in servem if self._direta(r, tomador)]
        if tomador == "condominio" and any(_CONDOMINIO.match(r["tomador"] or "") for r in diretas):
            diretas = [r for r in diretas if "condomínio" in r["tomador"].lower()]
        if fora and no_prestador:
            return self._devido_fora(self.do_prestador[codigo], diretas, regime)
        respostas = [self._municipal(r, tomador, regime, no_prestador) for r in diretas]
        outras = [self._descrever(r) for r in servem if r not in diretas and municipio["situacao"] != "nao_conferida"]
        if not respostas:
            motivos = []
            if codigo in self.do_tomador["codigos"]:
                motivos.append("A LC nº 116/2003, art. 6º, § 2º, II, já indica a pessoa jurídica tomadora como responsável, mas a lei do Município define alíquota e exceções.")
            if municipio["situacao"] == "nao_conferida":
                texto, motivo = "Não conferido", "A lei deste Município não pôde ser lida em fonte oficial."
            elif outras:
                texto = "Exige análise" if municipio["situacao"] == "conferida" else "Não conferido"
                motivo = "Não foi localizada regra geral para este serviço. A retenção depende do tipo de tomador ou da situação do prestador, conforme as hipóteses abaixo."
            else:
                texto, motivo = "Não conferido", "Não foi localizada regra para este serviço."
            fundamentos = "; ".join(dict.fromkeys(r["fundamento"] for r in servem if municipio["situacao"] == "nao_conferida"))
            respostas = [_resposta(INCONCLUSIVO, texto, motivo, *motivos, fundamento=fundamentos)]
        respostas[-1]["outras"] = outras
        return respostas

    @staticmethod
    def _direta(r, tomador):
        """Regra que alcança o tomador informado, sem depender de fato excepcional do prestador."""
        return bool(_GERAL.match(r["tomador"] or "") or tomador == "condominio" and _CONDOMINIO.match(r["tomador"] or "")) and not _ESPECIAL.match(r["condicao"] or "") and (r["codigos"] != "todos" or r["resultado"] == "retem")

    def _devido_fora(self, nacional, diretas, regime):
        """O imposto é do Município do prestador: a lei da capital, em regra, não alcança o tomador."""
        # Regra que só alcança imposto devido à capital não conflita com a lei nacional.
        divergente = [r for r in diretas if r["resultado"] != "nao_retem" and r["codigos"] != "todos" and not _DEVIDO.search(r["condicao"] or "")]
        outras = [self._descrever(r) for r in divergente]
        if any(r["resultado"] == "retem" for r in divergente):
            return [_resposta(INCONCLUSIVO, "Exige análise" if all(r["confirmado"] for r in divergente) else "Não conferido",
                              "Pela lei nacional, o ISS é devido no Município do prestador, mas a lei da capital manda reter.",
                              fundamento=nacional["fundamento"], outras=outras)]
        mudancas = [{"texto": "Exige análise" if regime == "simples" else "Retém", "aliquota": None, "se": [_SEM_BENEFICIO, _EXTERIOR]}]
        return [_resposta(NAO_INCIDE, "Não retém", "O ISS é devido no Município do prestador, desde que ele não tenha unidade na capital do tomador.",
                          fundamento=nacional["fundamento"], mudancas=mudancas, outras=outras + ([nacional["observacao"]] if "STF" in nacional["fundamento"] else []))]

    def _municipal(self, r, tomador, regime, no_prestador):
        condominio = "condomínio" in (r["tomador"] or "").lower()
        motivos, aliquota = [r["condicao"]], r["aliquota"]
        outras = [r["observacao"]] if r["observacao"] else []
        if not r["confirmado"]:
            lido = {"retem": "manda reter", "nao_retem": "não prevê retenção", "analise": "condiciona a retenção"}[r["resultado"]]
            taxa = f" à alíquota de {_percentual(aliquota)}" if aliquota and regime != "simples" else ""
            return _resposta(INCONCLUSIVO, "Não conferido", f"O texto lido {lido}{taxa}, mas ainda precisa ser confirmado na redação oficial vigente.", *motivos,
                             fundamento=r["fundamento"], outras=outras)
        if tomador in ("condominio", "fundo") and not r["tomador"].startswith("Demais tomadores") and not (tomador == "condominio" and condominio):
            nome = "condomínio edilício" if tomador == "condominio" else "fundo de investimento"
            return _resposta(INCONCLUSIVO, "Exige análise", f"Esta regra não menciona o {nome}: alcança {_minuscula(r['tomador'])}. Veja também as outras hipóteses.", *motivos, fundamento=r["fundamento"], outras=outras)
        if r["resultado"] == "analise":
            return _resposta(INCONCLUSIVO, "Exige análise", *motivos, fundamento=r["fundamento"], outras=outras)
        if r["resultado"] == "nao_retem":
            return _resposta(NAO_INCIDE, "Não retém", *motivos, fundamento=r["fundamento"], outras=outras)
        if regime == "imune":
            return _resposta(INCONCLUSIVO, "Exige análise", "A imunidade ou isenção do ISS afasta o imposto, mas a dispensa da retenção depende de comprovação conforme a lei municipal. Sem ela, retém"
                             + (f" {_percentual(aliquota)}." if aliquota else "."), *motivos, fundamento=r["fundamento"], outras=outras)
        texto = "Depende:" if _CADASTRO.search(r["condicao"] or "") else "Retém"
        if regime == "simples":
            fundamento = f"{r['fundamento']}; {self.simples['fundamento']}"
            if no_prestador:
                return _resposta(INCONCLUSIVO, "Exige análise", "A lei municipal manda reter, mas a LC nº 123/2006 só admite a retenção do optante nas hipóteses do art. 3º da LC nº 116/2003, "
                                 "e este serviço não está entre elas.", *motivos, fundamento=fundamento, outras=outras)
            return _resposta(RETER, texto, "Alíquota efetiva de ISS do mês anterior, informada na nota; 2% no mês de início da atividade e 5% se a nota não informar.", "Não retém se o optante recolher o ISS em valor fixo mensal (LC 123/2006, art. 21, § 4º, IV).", *motivos,
                             fundamento=fundamento, outras=outras)
        return _resposta(RETER, texto, *motivos, "" if aliquota else "Alíquota a verificar na lei municipal.", aliquota=aliquota, fundamento=r["fundamento"], outras=outras)

    @staticmethod
    def _descrever(r):
        inicio = {"retem": "Retém", "nao_retem": "Não retém", "analise": "Pode haver retenção"}[r["resultado"]]
        taxa = f" {_percentual(r['aliquota'])}" if r["aliquota"] else ""
        quem = f" se o tomador for: {_minuscula(r['tomador'])}" if r["tomador"] else ""
        texto = f"{inicio}{taxa}{quem}. {r['condicao'] or ''}".strip()
        return f"{texto} {r['fundamento']}." + (f" {r['observacao']}" if r["observacao"] else "") + ("" if r["confirmado"] else " Não conferido no texto oficial vigente.")


def _minuscula(texto):
    return texto[0].lower() + texto[1:]


def _percentual(aliquota):
    return f"{(Decimal(aliquota) * 100).normalize():f}".replace(".", ",") + "%"
