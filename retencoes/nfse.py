"""Leitura do XML da NFS-e para auditoria, no leiaute nacional e no da ABRASF.

Devolve só o que a auditoria usa, sem nomes, CNPJ ou número da nota. O que a
nota não informa volta como recado, para que a pessoa responda.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree
from xml.parsers import expat

LIMITE = 1024 * 1024
NOMES = {"IRRF": "IRRF", "CSRF": "CSLL, PIS e Cofins", "INSS": "INSS"}


class NotaIlegivel(ValueError):
    pass


def ler(conteudo, capitais=()):
    """Devolve (campos do simulador, recados)."""
    raiz = _abrir(conteudo)
    for sinal, leitor in (("infNFSe", _nacional), ("infDPS", _nacional), ("InfNfse", _abrasf), ("InfDeclaracaoPrestacaoServico", _abrasf), ("InfRps", _abrasf)):
        achadas = [e for e in raiz.iter() if e.tag == sinal]
        if len(achadas) > 1:
            raise NotaIlegivel("O arquivo contém mais de uma nota. Envie uma por vez.")
        if achadas:
            campos, recados = leitor(achadas[0], capitais)
            if any(e.tag in ("NfseCancelamento", "NfseSubstituicao", "SubstituicaoNfse") for e in raiz.iter()):
                recados.insert(0, "O arquivo indica cancelamento ou substituição da nota. Confira se ela ainda vale.")
            if sinal in ("infDPS", "InfRps") or sinal == "InfDeclaracaoPrestacaoServico":
                recados.insert(0, "O arquivo é da declaração ou do recibo provisório, e não da nota emitida.")
            return campos, recados
    raise NotaIlegivel("O arquivo não segue o leiaute nacional nem o da ABRASF. Digite no simulador o que consta da nota.")


def _abrir(conteudo):
    if not conteudo or len(conteudo) > LIMITE:
        raise NotaIlegivel("Escolha o arquivo XML da nota, de até 1 MB.")

    def recusar(*_):
        raise NotaIlegivel("O arquivo contém definições que uma nota fiscal não tem e foi recusado.")
    previa = expat.ParserCreate()
    # Definições de entidade permitem ler arquivos do servidor ou esgotar a memória.
    previa.StartDoctypeDeclHandler = recusar
    try:
        previa.Parse(conteudo, True)
        raiz = ElementTree.fromstring(conteudo)
    except (expat.ExpatError, ElementTree.ParseError, LookupError, ValueError) as e:
        if isinstance(e, NotaIlegivel):
            raise
        raise NotaIlegivel("O arquivo não é um XML válido. Envie o XML ou o PDF da nota, ou digite no simulador o que consta dela.") from None
    for e in raiz.iter():
        e.tag = e.tag.rsplit("}", 1)[-1]
    return raiz


def _texto(e, caminho):
    achado = None if e is None else e.find(caminho)
    return "" if achado is None or achado.text is None else achado.text.strip()


def _numero(e, caminho):
    """Valor do campo, ou None se ele não consta."""
    texto = _texto(e, caminho)
    if not texto:
        return None
    try:
        valor = Decimal(texto)
    except InvalidOperation:
        valor = None
    if valor is None or not valor.is_finite() or valor < 0 or valor >= 10 ** 13:
        raise NotaIlegivel(f"O campo {caminho.rsplit('/', 1)[-1]} não traz um valor válido.")
    return valor


def _dia(texto, recados):
    try:
        return date.fromisoformat(texto[:10]).isoformat()
    except ValueError:
        recados.append("A data de emissão não foi lida. Informe-a.")
        return ""


def _reais(valor):
    return f"{valor:,.2f}".translate(str.maketrans(",.", ".,"))


def _percentual(valor):
    return f"{valor.normalize():f}".replace(".", ",")


def conferir_total(total, retidos, recados):
    lido = sum((v or Decimal(0) for v in retidos), Decimal(0))
    if total != lido:
        recados.append(f"O total de retenções da nota é R$ {_reais(total)}, mas os campos lidos somam R$ {_reais(lido)}. Confira os valores retidos.")


def montar(recados, capitais, codigo, valor, emissao, federais, iss, aliquota, simples, cooperativa, do_tomador, do_prestador, da_prestacao):
    if not valor:
        raise NotaIlegivel("A nota não traz o valor do serviço.")
    campos = {"servico": codigo, "valor": _reais(valor), "emissao": _dia(emissao, recados)}
    if not codigo:
        recados.append("O código do serviço não foi lido. Informe-o.")
    ausentes = [NOMES[g] for g, v in federais.items() if v is None]
    if ausentes:
        recados.append(f"A nota não traz o campo de retenção de {', '.join(ausentes)}. Foi lido como não retido.")
    campos.update({f"retido_{g.lower()}": _reais(v or Decimal(0)) for g, v in federais.items()})
    if iss is not None:
        campos["retido_iss"] = _reais(iss)
    if aliquota:
        campos["iss_aliquota"] = _percentual(aliquota)
    if simples == "mei":
        campos["regime"] = "mei"
    elif simples == "sim":
        recados.append("O prestador é optante pelo Simples Nacional. Escolha o anexo no campo do regime, pois ele muda o INSS.")
    elif cooperativa:
        campos["regime"] = "cooperativa"
    elif simples == "nao":
        campos["regime"] = "presumido"
        recados.append("O prestador não é optante pelo Simples Nacional. Foi marcado lucro presumido, com o mesmo resultado do lucro real. Se for imune ou isento, altere.")
    else:
        recados.append("A nota não informa se o prestador é optante pelo Simples Nacional. Escolha o regime.")
    if do_tomador in capitais:
        campos["capital"] = do_tomador
        if do_prestador:
            campos["local"] = "dentro" if do_prestador == do_tomador else "fora"
        if da_prestacao and da_prestacao != do_tomador:
            recados.append("O serviço foi prestado em Município diferente do tomador. Confira o ISS na lei do local da prestação.")
    else:
        recados.append("O tomador não está em capital, ou a nota não informa o Município dele. O ISS não será conferido.")
    recados.append("A nota não informa a forma de contratação, o regime do tomador nem a data do pagamento. Complete esses campos.")
    return campos, recados


def _nacional(inf, capitais):
    recados = []
    dps = inf if inf.tag == "infDPS" else inf.find("DPS/infDPS")
    if dps is None:
        raise NotaIlegivel("A nota não traz a declaração de prestação de serviço.")
    trib = dps.find("valores/trib")
    federal = trib.find("tribFed") if trib is not None else None
    retido = _numero(federal, "vRetCSLL")
    tipo = _texto(federal, "piscofins/tpRetPisCofins")
    if tipo == "1":
        # Leiaute anterior à Nota Técnica nº 007/2026: cada contribuição em seu campo. Desde ela, vRetCSLL traz a soma.
        retido = sum((_numero(federal, c) or Decimal(0) for c in ("vRetCSLL", "piscofins/vPis", "piscofins/vCofins")), Decimal(0))
        recados.append("As contribuições foram somadas de três campos da nota, conforme o leiaute anterior à Nota Técnica nº 007/2026. Confira o total.")
    elif tipo in ("0", "2") and retido is None:
        retido = Decimal(0)
    federais = {"IRRF": _numero(federal, "vRetIRRF"), "CSRF": retido, "INSS": _numero(federal, "vRetCP")}
    tipo_iss, iss = _texto(trib, "tribMun/tpRetISSQN"), None
    apurado = _numero(inf, "valores/vISSQN") if inf is not dps else None
    if tipo_iss == "1":
        iss = Decimal(0)
    elif tipo_iss in ("2", "3"):
        iss = apurado
        if tipo_iss == "3":
            recados.append("A nota indica o ISS retido pelo intermediário, e não pelo tomador.")
        if iss is None:
            recados.append("A nota indica ISS retido, mas não traz o valor. Informe-o.")
    total = _numero(inf, "valores/vTotalRet") if inf is not dps else None
    if total is not None:
        conferir_total(total, (*federais.values(), iss), recados)
    aliquota = (_numero(inf, "valores/pAliqAplic") if inf is not dps else None) or _numero(trib, "tribMun/pAliq")
    codigo = _texto(dps, "serv/cServ/cTribNac")
    regime = {"1": "nao", "2": "mei", "3": "sim"}.get(_texto(dps, "prest/regTrib/opSimpNac"))
    return montar(recados, capitais, f"{int(codigo[:2])}.{codigo[2:4]}" if codigo.isascii() and codigo.isdigit() and len(codigo) == 6 else "",
                   _numero(dps, "valores/vServPrest/vServ"), _texto(dps, "dhEmi"), federais, iss, aliquota, regime,
                   _texto(dps, "prest/regTrib/regEspTrib") == "1", _texto(dps, "toma/end/endNac/cMun"),
                   (_texto(inf, "emit/enderNac/cMun") if inf is not dps else "") or _texto(dps, "prest/end/endNac/cMun"), _texto(dps, "serv/locPrest/cLocPrestacao"))


def _abrasf(inf, capitais):
    recados = []
    declaracao = next((e for e in inf.iter() if e.tag == "InfDeclaracaoPrestacaoServico"), inf)
    servico = declaracao.find("Servico")
    valores = servico.find("Valores") if servico is not None else None
    if valores is None:
        raise NotaIlegivel("A nota não traz os valores do serviço.")
    parcelas = [_numero(valores, c) for c in ("ValorPis", "ValorCofins", "ValorCsll")]
    federais = {"IRRF": _numero(valores, "ValorIr"), "CSRF": None if parcelas == [None] * 3 else sum((p or Decimal(0) for p in parcelas), Decimal(0)),
                "INSS": _numero(valores, "ValorInss")}
    if federais["CSRF"]:
        recados.append("Alguns Municípios lançam em PIS e Cofins o imposto do próprio prestador, e não a retenção. Confira o total das contribuições.")
    retido = _texto(valores, "IssRetido") or _texto(servico, "IssRetido")
    iss = None
    if retido == "2":
        iss = Decimal(0)
    elif retido == "1":
        iss = next((v for v in (_numero(valores, "ValorIssRetido"), _numero(valores, "ValorIss"), _numero(inf, "ValoresNfse/ValorIss")) if v is not None), None)
        if iss is None:
            recados.append("A nota indica ISS retido, mas não traz o valor. Informe-o.")
    aliquota = next((v for v in (_numero(valores, "Aliquota"), _numero(inf, "ValoresNfse/Aliquota")) if v), None)
    if aliquota:
        # Há Municípios que gravam 0.05 e outros que gravam 5.
        if aliquota <= Decimal("0.05"):
            aliquota *= 100
        elif aliquota < 1 or aliquota > 5:
            aliquota = None
            recados.append("A alíquota de ISS da nota não foi reconhecida. Informe-a.")
    item = "".join(c for c in _texto(servico, "ItemListaServico").split("/")[0] if c in "0123456789")
    simples = {"1": "sim", "2": "nao"}.get(_texto(declaracao, "OptanteSimplesNacional") or _texto(inf, "OptanteSimplesNacional"))
    especial = _texto(declaracao, "RegimeEspecialTributacao") or _texto(inf, "RegimeEspecialTributacao")
    if especial:
        recados.append("A nota indica regime especial de tributação do prestador. Verifique qual é e escolha o regime correspondente.")
    municipio = lambda *partes: next((t for p in partes for base in (declaracao, inf) if (t := _texto(base, f"{p}/Endereco/CodigoMunicipio"))), "")
    return montar(recados, capitais, f"{int(item[:-2])}.{item[-2:]}" if len(item) in (3, 4) else "", _numero(valores, "ValorServicos"),
                   _texto(inf, "DataEmissao") or _texto(declaracao, "Competencia"), federais, iss, aliquota, simples, False,
                   municipio("Tomador", "TomadorServico"), municipio("PrestadorServico", "Prestador"), _texto(servico, "CodigoMunicipio"))
