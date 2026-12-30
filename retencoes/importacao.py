"""Leitura da planilha de notas em CSV.

O lote é aceito por inteiro ou recusado por inteiro, com o motivo por linha.
"""
import csv
import io
import re
from datetime import datetime

from .cadastros import ROTULOS, operacao
from .valores import dinheiro, sem_acento

LIMITE_LINHAS = 5000
TEXTOS = {
    "tomador_cnpj": ("tomador", "cnpj"), "tomador_nome": ("tomador", "nome"),
    "prestador_cnpj": ("prestador", "cnpj"), "prestador_nome": ("prestador", "nome"),
    "anexo_simples": ("prestador", "anexo_simples"),
    "objeto": ("contrato", "objeto"), "natureza_servico": ("contrato", "natureza_servico"),
    "forma_contratacao": ("contrato", "vinculo"), "codigo_lc116": ("contrato", "codigo_lc116"), "cno": ("contrato", "cno"),
    "numero_nota": ("nota", "numero"),
}
LOGICOS = {
    "tomador_condominio": ("tomador", "condominio"),
    "tomador_fundo_de_investimento": ("tomador", "fundo_de_investimento"), "imune_ou_isento": ("prestador", "imune_ou_isento"),
    "conservacao_de_imovel": ("contrato", "conservacao_de_imovel"),
    "tomador_simples_nacional": ("tomador", "simples_nacional"), "regime_especial": ("prestador", "regime_especial"),
    "sociedade_ligada": ("prestador", "sociedade_ligada"), "outros_pagamentos_na_ocasiao": ("pagamento", "outros_na_ocasiao"),
    "simples_nacional": ("prestador", "simples_nacional"), "declaracao_simples_valida": ("prestador", "declaracao_simples_valida"),
    "cprb": ("prestador", "cprb"), "possui_empregados": ("prestador", "possui_empregados"),
    "servico_pessoal_dos_socios": ("prestador", "servico_pessoal_dos_socios"),
    "materiais_previstos": ("contrato", "materiais_previstos"), "equipamento_inerente": ("contrato", "equipamento_inerente"),
    "monitoramento_eletronico": ("contrato", "monitoramento_eletronico"),
    "nas_dependencias_da_contratada": ("contrato", "nas_dependencias_da_contratada"),
    "construcao_excluida": ("contrato", "construcao_excluida"), "saude_em_hospital": ("contrato", "saude_em_hospital"),
    "incorporado_ao_imovel": ("contrato", "incorporado_ao_imovel"),
    "atividade_especial": ("contrato", "atividade_especial"), "medida_judicial": ("nota", "medida_judicial"),
}
VALORES = {
    "faturamento_mes_anterior": ("prestador", "faturamento_mes_anterior"), "valor_bruto": ("nota", "valor_bruto"),
    "materiais_comprovados": ("nota", "materiais_comprovados"),
}
DATAS = {"emissao": ("nota", "emissao"), "credito_contabil": ("nota", "credito_contabil"), "data_pagamento": ("pagamento", "data")}
OBRIGATORIAS = ("tomador_cnpj", "tomador_nome", "prestador_cnpj", "prestador_nome", "objeto", "natureza_servico",
                "numero_nota", "emissao", "valor_bruto", "data_pagamento", "pago_integralmente")


class LoteRecusado(ValueError):
    def __init__(self, erros):
        super().__init__("O lote não foi importado.")
        self.erros = erros


def colunas(grupos):
    return [*OBRIGATORIAS, *(c for m in (TEXTOS, LOGICOS, VALORES, DATAS) for c in m if c not in OBRIGATORIAS),
            *(f"retido_{g.lower()}" for g in grupos)]


def orientacoes():
    """Coluna opcional e a informação que ela pede."""
    return [(c, ROTULOS[".".join(destino)]) for m in (TEXTOS, LOGICOS, VALORES, DATAS) for c, destino in m.items() if ".".join(destino) in ROTULOS]


def modelo(grupos):
    return "\ufeff" + ";".join(colunas(grupos)) + "\r\n"


def valor(texto, campo):
    """Aceita 8.400,00, 8400,00, 8400 e 8400.00. Recusa 8.400, que é ambíguo."""
    limpo = texto.replace("R$", "").replace("\u00a0", "").strip()
    if re.fullmatch(r"([0-9]{1,3}(\.[0-9]{3})+|[0-9]+),[0-9]{1,2}", limpo):
        limpo = limpo.replace(".", "").replace(",", ".")
    elif not re.fullmatch(r"[0-9]+(\.[0-9]{2})?", limpo):
        raise ValueError(f"{campo}: escreva o valor com centavos, por exemplo 8.400,00.")
    return str(dinheiro(limpo, campo))


def _logico(texto, campo):
    resposta = {"sim": True, "s": True, "não": False, "nao": False, "n": False}.get(texto.lower())
    if resposta is None:
        raise ValueError(f"{campo}: responda sim ou não, ou deixe em branco.")
    return resposta


def _data(texto, campo):
    for formato in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(texto, formato).date().isoformat()
        except ValueError:
            pass
    raise ValueError(f"{campo}: use o formato 31/12/2026.")


def _linha(linha, grupos):
    dados = {p: {} for p in ("tomador", "prestador", "contrato", "nota", "pagamento")}
    praticado, erros = {}, []
    faltam = [c for c in OBRIGATORIAS if not linha.get(c)]
    if faltam:
        return None, None, [f"preencha {', '.join(faltam)}."]
    for mapa, ler in ((TEXTOS, lambda t, c: sem_acento(t).replace(" ", "_") if c == "forma_contratacao" else t.upper() if c == "anexo_simples" else t), (LOGICOS, _logico), (VALORES, valor), (DATAS, _data)):
        for coluna, (parte, campo) in mapa.items():
            if linha.get(coluna):
                try:
                    dados[parte][campo] = ler(linha[coluna], coluna)
                except ValueError as e:
                    erros.append(str(e))
    for g in grupos:
        coluna = f"retido_{g.lower()}"
        if linha.get(coluna):
            try:
                praticado[g] = valor(linha[coluna], coluna)
            except ValueError as e:
                erros.append(str(e))
    try:
        if not _logico(linha["pago_integralmente"], "pago_integralmente"):
            erros.append("pagamento parcial ou com glosa ainda não é aceito.")
    except ValueError as e:
        erros.append(str(e))
    if not erros:
        dados["pagamento"]["valor"] = dados["nota"]["valor_bruto"]
        try:
            operacao(dados)
        except ValueError as e:
            erros.append(str(e))
    return dados, praticado, erros


def ler(conteudo, grupos):
    try:
        texto = conteudo.decode("utf-8-sig")
    except UnicodeDecodeError:
        texto = conteudo.decode("cp1252", errors="replace")
    if "\x00" in texto or texto.startswith("PK"):
        raise LoteRecusado(["O arquivo não é CSV. No Excel, use Salvar como e escolha CSV."])
    primeira = texto.split("\n", 1)[0]
    leitor = csv.reader(io.StringIO(texto, newline=""), delimiter=";" if ";" in primeira else ",")
    try:
        linhas = [(leitor.line_num, l) for l in leitor if any(c.strip() for c in l)]
    except csv.Error:
        raise LoteRecusado(["O arquivo está danificado ou não é CSV."]) from None
    if not linhas:
        raise LoteRecusado(["O arquivo está vazio."])
    cabecalho = [c.strip().lower() for c in linhas[0][1]]
    conhecidas = set(colunas(grupos))
    erros = [f"Coluna desconhecida: {c or '(sem nome)'}." for c in cabecalho if c not in conhecidas]
    erros += [f"Coluna obrigatória ausente: {c}." for c in OBRIGATORIAS if c not in cabecalho]
    if len(set(cabecalho)) != len(cabecalho):
        erros.append("Há coluna repetida.")
    if erros:
        raise LoteRecusado(erros)
    if len(linhas) == 1:
        raise LoteRecusado(["O arquivo não contém notas."])
    if len(linhas) - 1 > LIMITE_LINHAS:
        raise LoteRecusado([f"O arquivo passa de {LIMITE_LINHAS} notas. Divida-o em partes."])

    notas, vistas = [], {}
    for numero, celulas in linhas[1:]:
        if len(celulas) != len(cabecalho):
            erros.append(f"Linha {numero}: quantidade de colunas diferente do cabeçalho.")
            continue
        dados, praticado, problemas = _linha(dict(zip(cabecalho, (c.strip() for c in celulas))), grupos)
        erros += [f"Linha {numero}: {p}" for p in problemas]
        if problemas:
            continue
        identidade = chave(dados)
        if identidade in vistas:
            erros.append(f"Linha {numero}: nota repetida, já consta na linha {vistas[identidade]}.")
        vistas[identidade] = numero
        notas.append((dados, praticado))
    if erros:
        raise LoteRecusado(erros)
    return notas


def chave(dados):
    """Identidade da nota. O ano entra porque a numeração pode recomeçar; zeros à esquerda não distinguem."""
    o = operacao(dados)
    numero = o.nota.numero.upper().lstrip("0") or "0"
    return f"{o.tomador.cnpj}|{o.prestador.cnpj}|{o.nota.emissao.year}|{numero}"


def chave_do_dia(o):
    """Notas somadas no limite do IRRF: raízes do tomador e do prestador e dia do pagamento ou crédito."""
    fato = min(o.pagamento.data, o.nota.credito_contabil or o.pagamento.data)
    return f"{o.tomador.cnpj[:8]}|{o.prestador.cnpj[:8]}|{fato.isoformat()}"
