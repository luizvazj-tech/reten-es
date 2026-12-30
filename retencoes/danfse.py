"""Leitura da nota em PDF, no modelo nacional (DANFSe), para auditoria.

Cada valor é procurado logo abaixo do seu rótulo, na mesma coluna. O que não for
encontrado com segurança fica em branco e volta como recado: nunca vira zero.
"""
import json
import re
import subprocess
import sys
import unicodedata
from decimal import Decimal
from pathlib import Path

from .nfse import NOMES, NotaIlegivel, avisar_abatimentos, conferir_total, ler_iss, montar, recusar_pessoa_fisica

LIMITE = 2 * 1024 * 1024
NAO_LIDO = object()
# Rótulos da Nota Técnica SE/CGNFS-e nº 008/2026, com as formas mais curtas dos modelos anteriores.
ROTULOS = {
    "codigo": ("CODIGO DE TRIBUTACAO NACIONAL / MUNICIPAL", "CODIGO DE TRIBUTACAO NACIONAL"),
    "valor": ("VALOR DA OPERACAO / SERVICO", "VALOR DO SERVICO"),
    "emissao_dps": ("DATA E HORA DA EMISSAO DA DPS",),
    "emissao": ("DATA E HORA DA EMISSAO DA NFS-E",),
    "IRRF": ("IRRF",),
    "INSS": ("CONTRIBUICAO PREVIDENCIARIA - RETIDA",),
    "CSRF": ("CONTRIBUICOES SOCIAIS - RETIDAS",),
    "tipo_csrf": ("DESCRICAO CONTRIB. SOCIAIS - RETIDAS",),
    "retencao_iss": ("RETENCAO DO ISSQN",),
    "iss": ("ISSQN APURADO",),
    "aliquota": ("ALIQUOTA APLICADA",),
    "total": ("TOTAL DAS RETENCOES (ISSQN / FEDERAIS)",),
    "documento": ("CNPJ / CPF / NIF", "CNPJ / CPF"),
    "base": ("BC ISSQN", "BASE DE CALCULO DO ISSQN"),
    "desconto": ("DESCONTO INCONDICIONADO",),
    "simples": ("SIMPLES NACIONAL NA DATA DE COMPETENCIA",),
    "especial": ("REGIME ESPECIAL DE TRIBUTACAO DO ISSQN", "REGIME ESPECIAL DE TRIBUTACAO"),
    "ibge": ("CODIGO IBGE / CEP",),
    "municipio": ("MUNICIPIO / SIGLA UF", "MUNICIPIO"),
    "prestacao": ("LOCAL DA PRESTACAO / SIGLA UF / PAIS", "LOCAL DA PRESTACAO"),
}
CAMPO = {rotulo: campo for campo, rotulos in ROTULOS.items() for rotulo in rotulos}
BLOCOS = ("PRESTADOR", "EMITENTE DA NFS-E", "TOMADOR", "INTERMEDIARIO", "DESTINATARIO", "SERVICO PRESTADO", "TRIBUTACAO MUNICIPAL")
DESALINHO, ENTRELINHA = 3, 22
DINHEIRO = re.compile(r"(?:R\$ ?)?(\d{1,3}(?:\.\d{3})+|\d+),(\d{2})")


def simples(texto):
    sem_acento = "".join(c for c in unicodedata.normalize("NFD", texto) if not unicodedata.combining(c))
    return re.sub(r"\s*/\s*", " / ", " ".join(sem_acento.upper().split())).strip(" :")


def ler(conteudo, capitais=()):
    """Devolve (campos do simulador, recados). `capitais` associa o código do IBGE a "Município / UF"."""
    return _interpretar(_trechos(conteudo), dict(capitais))


def _trechos(conteudo):
    if len(conteudo) > LIMITE:
        raise NotaIlegivel("Escolha o PDF de uma só nota, de até 2 MB.")
    try:
        r = subprocess.run([sys.executable, "-I", str(Path(__file__).with_name("extrator_pdf.py"))], input=conteudo, capture_output=True, timeout=15, env={}, check=False)
        lidos = json.loads(r.stdout) if r.returncode == 0 else None
    except (subprocess.TimeoutExpired, ValueError):
        lidos = None
    if lidos is None:
        raise NotaIlegivel("O PDF não pôde ser lido. Envie o XML ou digite no simulador o que consta da nota.")
    if lidos == "senha":
        raise NotaIlegivel("O PDF está protegido por senha. Envie uma cópia sem senha ou o XML.")
    if lidos == "paginas":
        raise NotaIlegivel("O PDF tem páginas demais. Envie só a nota.")
    if not lidos:
        raise NotaIlegivel("O PDF é uma imagem, sem texto que se possa ler. Envie o XML ou digite no simulador o que consta da nota.")
    return lidos


def _localizar(trechos):
    """Devolve {campo: [(bloco, texto), ...]}. O texto é NAO_LIDO quando nada há abaixo do rótulo."""
    titulos = sorted((p, -y, b) for p, _, y, t in trechos for b in BLOCOS if simples(t).startswith(b) and simples(t) not in CAMPO)
    achados = {}
    for pagina, x, y, texto in trechos:
        inicio = simples(texto)
        if not any(rotulo.startswith(inicio) for rotulo in CAMPO):
            continue
        coluna = sorted((t for t in trechos if t[0] == pagina and abs(t[1] - x) <= DESALINHO and t[2] < y), key=lambda t: -t[2])
        # O rótulo pode ocupar mais de uma linha: vale a leitura mais longa que o complete.
        lido, campo, resto = inicio, CAMPO.get(inicio), coluna
        ultimo = y
        for i, t in enumerate(coluna[:3]):
            if ultimo - t[2] > ENTRELINHA:
                break
            lido, ultimo = f"{lido} {simples(t[3])}", t[2]
            if simples(lido) in CAMPO:
                campo, resto, y = CAMPO[simples(lido)], coluna[i + 1:], t[2]
        if campo:
            valor = resto[0][3] if resto and y - resto[0][2] <= ENTRELINHA else NAO_LIDO
            if valor is not NAO_LIDO and any(simples(valor) == r or len(simples(valor)) > 4 and r.startswith(simples(valor)) for r in CAMPO):
                valor = NAO_LIDO
            bloco = next((b for p, menos_y, b in reversed(titulos) if (p, menos_y) < (pagina, -y)), "")
            achados.setdefault(campo, []).append((bloco, valor))
    return achados


def _interpretar(trechos, capitais):
    achados, recados = _localizar(trechos), ["Os dados foram lidos do PDF. Confira cada campo com a nota antes de calcular."]
    if "codigo" not in achados or "valor" not in achados or not {"retencao_iss", "IRRF"} & set(achados):
        raise NotaIlegivel("O PDF não segue o modelo nacional da NFS-e (DANFSe). Envie o XML ou digite no simulador o que consta da nota.")
    if len(achados["codigo"]) > 1:
        raise NotaIlegivel("O PDF contém mais de uma nota. Envie uma por vez.")

    def texto(campo, blocos=None):
        lidos = {v for b, v in achados.get(campo, ()) if blocos is None or b in blocos}
        return lidos.pop() if len(lidos) == 1 else NAO_LIDO

    def dinheiro(campo):
        """Decimal, None se a nota traz um traço, ou NAO_LIDO."""
        v = texto(campo)
        if v is NAO_LIDO:
            return v
        if v.strip() in ("-", "–", "—"):
            return None
        m = DINHEIRO.fullmatch(" ".join(v.split()))
        return Decimal(f"{m[1].replace('.', '')}.{m[2]}") if m and len(m[1]) < 18 else NAO_LIDO

    def rotulado(campo, *opcoes):
        v = texto(campo)
        v = "" if v is NAO_LIDO else simples(v)
        return next((resultado for marca, resultado in opcoes if marca in v), None)

    def municipio(blocos):
        v = texto("ibge", blocos)
        m = None if v is NAO_LIDO else re.match(r"(\d{7})(?!\d)", v.strip())
        return m[1] if m else lugar(texto("municipio", blocos))

    nomes = {simples(nome): ibge for ibge, nome in capitais.items()}

    def lugar(v):
        """Código do IBGE da capital, ou o próprio nome quando não é capital."""
        if v is NAO_LIDO or simples(v) in ("", "-"):
            return ""
        partes = [p.strip() for p in re.split(r" / | - ", simples(v))][:2]
        return nomes.get(" / ".join(partes), " / ".join(partes))

    tudo = " ".join(simples(t[3]) for t in trechos)
    if re.search(r"\b(CANCELADA|SUBSTITUIDA)\b", tudo):
        recados.append("O PDF indica cancelamento ou substituição da nota. Confira se ela ainda vale.")
    if re.search(r"HOMOLOGACAO|SEM VALIDADE|SEM VALOR FISCAL", tudo):
        recados.append("O PDF indica nota de teste, sem valor fiscal.")
    for parte, blocos in (("tomador", ("TOMADOR",)), ("prestador", ("PRESTADOR", "EMITENTE DA NFS-E"))):
        documento = texto("documento", blocos)
        if documento is NAO_LIDO or simples(documento) in ("", "-"):
            recados.append(f"O CNPJ do {parte} não foi lido. O sistema só serve a serviços entre pessoas jurídicas.")
        elif not re.fullmatch(r"[0-9A-Z]{2}\.?[0-9A-Z]{3}\.?[0-9A-Z]{3}/?[0-9A-Z]{4}-?\d{2}", documento.strip().upper()):
            recusar_pessoa_fisica(parte)
    valor = dinheiro("valor")
    if valor is NAO_LIDO:
        raise NotaIlegivel("O valor do serviço não foi lido no PDF. Envie o XML ou digite no simulador o que consta da nota.")
    federais = {g: dinheiro(g) for g in NOMES}
    falhas = [NOMES[g] for g, v in federais.items() if v is NAO_LIDO]
    federais = {g: v for g, v in federais.items() if v is not NAO_LIDO}
    tipo = rotulado("retencao_iss", ("NAO RETIDO", "nao"), ("INTERMEDIARIO", "intermediario"), ("RETIDO", "sim"))
    apurado, desconto, base = (None if v is NAO_LIDO else v for v in map(dinheiro, ("iss", "desconto", "base")))
    iss = ler_iss(tipo, (apurado,), recados)
    avisar_abatimentos({"desconto incondicionado": desconto}, recados)
    if base is not None and valor is not None and base != valor:
        recados.append("A base de cálculo do ISS na nota é diferente do valor do serviço. Pode haver dedução ou desconto. Verifique a base de cada tributo antes de comparar.")
    if falhas:
        recados.append(f"Não foi possível ler a retenção de {', '.join(falhas)}. Informe-a, ou ela não será comparada.")
    if federais.get("CSRF") and re.search(r"NAO RETID", simples(str(texto("tipo_csrf")))):
        recados.append("A nota traz valor de contribuições retidas, mas as descreve como não retidas. Confira.")
    total = dinheiro("total")
    if total is NAO_LIDO or total is None:
        recados.append("O total das retenções não foi lido. Some os valores retidos e compare com a nota.")
    else:
        conferir_total(total, (*federais.values(), iss), recados)
    aliquota = texto("aliquota")
    m = None if aliquota is NAO_LIDO else re.fullmatch(r"(\d{1,2})(?:,(\d{1,4}))? ?%?", aliquota.strip())
    codigo = texto("codigo")
    c = None if codigo is NAO_LIDO else re.match(r"(\d{2})\.?(\d{2})\.?\d{2}(?!\d)", codigo.strip())
    dias = {}
    for campo in ("emissao_dps", "emissao"):
        d = None if texto(campo) is NAO_LIDO else re.match(r"(\d{2})/(\d{2})/(\d{4})\b", texto(campo))
        if d:
            dias[campo] = f"{d[3]}-{d[2]}-{d[1]}"
    if len(set(dias.values())) > 1:
        recados.append("A declaração e a nota têm datas de emissão diferentes. Foi usada a da declaração. Confira.")
    prestacao = lugar(texto("prestacao"))
    return montar(recados, capitais, f"{int(c[1])}.{c[2]}" if c else "", valor, dias.get("emissao_dps") or dias.get("emissao", ""), federais, iss,
                  Decimal(f"{m[1]}.{m[2] or 0}") if m else None,
                  rotulado("simples", ("NAO OPTANTE", "nao"), ("MEI", "mei"), ("MICROEMPREENDEDOR", "mei"), ("OPTANTE", "sim")),
                  bool(rotulado("especial", ("COOPERA", True))), municipio(("TOMADOR",)), municipio(("PRESTADOR", "EMITENTE DA NFS-E")), prestacao)
