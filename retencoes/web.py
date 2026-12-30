"""Telas do sistema. Todo cálculo ocorre no servidor."""
import hmac
import os
import re
import secrets
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from functools import lru_cache

from flask import Flask, Response, abort, flash, g, redirect, render_template, request, session, url_for

from . import danfse, nfse
from .armazenamento import Banco
from .cadastros import VINCULOS
from .consulta import ANEXO_IV, INTERPRETACAO, REGIMES, TOMADORES, VINCULOS as FORMAS, Servicos, consultar, perguntas
from .iss import LOCAIS, Iss
from .quadro import conferir, fechar_conta, iss_nas_capitais, periodos, quadro, valor_do_iss
from .importacao import LoteRecusado, ler, modelo, orientacoes, valor as ler_valor
from .regras import CAMINHO, Catalogo

GRUPOS = {"IRRF": "Imposto de renda (IRRF)", "CSRF": "CSLL, PIS e Cofins", "INSS": "INSS", "ISS": "ISS"}
ISS_TOMADORES = {"comum": "Empresa", "condominio": "Condomínio edilício", "fundo": "Fundo de investimento"}
MESES = "janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro".split()
SITUACOES = {"pendente": "Pendente de conferência", "bloqueada": "Bloqueada", "conferida": "Conferida"}
CAUSAS = {"regra": "Regra pendente", "dado": "Falta informação", "analise": "Exige análise"}
CONCLUSOES = {"retido_a_menor": "Retido a menor", "retido_a_maior": "Retido a maior", "nao_informado": "Retenção não informada"}
CLASSES = {"Confere": "confere", "Retido a menor": "menor", "Retido a maior": "maior"}
BRASILIA = timezone(timedelta(hours=-3))


def reais(valor):
    return f"{Decimal(valor):,.2f}".translate(str.maketrans(",.", ".,"))


def dia(valor):
    return "" if not valor else (valor if isinstance(valor, date) else date.fromisoformat(valor)).strftime("%d/%m/%Y")


def instante(valor):
    return datetime.fromisoformat(valor).astimezone(BRASILIA).strftime("%d/%m/%Y às %H:%M")


def nome_mes(valor):
    ano, mes = valor.split("-")
    return f"{MESES[int(mes) - 1]} de {ano}"


def percentual(valor):
    return f"{(Decimal(valor) * 100).normalize():f}".replace(".", ",") + "%"


def rotulo(grupo):
    return GRUPOS.get(grupo, f"Tributo {grupo}")


def ler_aliquota(texto):
    """Percentual de ISS, até 5% (LC nº 116/2003, art. 8º). Devolve a fração."""
    limpo = texto.replace("%", "").replace(",", ".").strip()
    if not re.fullmatch(r"[0-9]{1,2}(\.[0-9]{1,4})?", limpo) or not 0 < Decimal(limpo) <= 5:
        raise ValueError("Alíquota de ISS: informe um percentual de até 5, por exemplo 2,5.")
    return Decimal(limpo) / 100


def resumo(n):
    """Conclusões da nota. Divergência já apurada aparece mesmo havendo tributo em aberto."""
    linhas = []
    for item, a in zip(n["resultado"]["itens"], n["auditoria"]):
        etiqueta = CAUSAS[item["causa"]] if item["situacao"] == "inconclusivo" else CONCLUSOES.get(a["conclusao"], "Confere")
        linhas.append({**item, "etiqueta": etiqueta, "praticado": a["praticado"], "diferenca": a["diferenca"]})
    achadas = {l["etiqueta"] for l in linhas}
    ordem = [*CONCLUSOES.values(), *CAUSAS.values()]
    etiquetas = [e for e in ordem if e in achadas] or ["Confere"]
    retidos = [l["praticado"] for l in linhas]
    devidos = [l["valor"] for l in linhas]
    return {**n, "linhas": linhas, "etiquetas": etiquetas, "providencia": etiquetas != ["Confere"], "interpretacao": any(l.get("aviso") for l in linhas),
            "sem_medida": "medida_judicial" not in n["operacao"]["nota"],
            "retido": None if None in retidos else sum(map(Decimal, retidos)),
            "devido": None if None in devidos else sum(map(Decimal, devidos))}


def criar(banco=None, regras=None, chave=None, https=None, so_consulta=False):
    app = Flask(__name__, template_folder="telas", static_folder="estilo")
    banco = banco or os.environ.get("RETENCOES_BANCO", "retencoes.db")
    chave = chave or os.environ.get("RETENCOES_CHAVE", "")
    if len(chave) < 32:
        raise RuntimeError("Defina RETENCOES_CHAVE com ao menos 32 caracteres aleatórios.")
    https = os.environ.get("RETENCOES_SEM_HTTPS") != "1" if https is None else https
    app.config.update(SECRET_KEY=chave, SESSION_COOKIE_SECURE=https, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      PERMANENT_SESSION_LIFETIME=timedelta(hours=8), MAX_CONTENT_LENGTH=5 * 1024 * 1024)
    catalogo = Catalogo.carregar(regras or os.environ.get("RETENCOES_REGRAS", CAMINHO))
    servicos = Servicos(catalogo)
    iss = Iss(servicos.codigos) if servicos.codigos else None

    for f in (reais, dia, instante, nome_mes, percentual):
        app.add_template_filter(f)
    app.jinja_env.globals.update(classe=lambda e: CLASSES.get(e, "aberto"), rotulo=rotulo,
                                 ficticio=catalogo.ficticio, so_consulta=so_consulta, situacoes=SITUACOES)

    @app.context_processor
    def comum():
        return {"usuario": g.get("usuario"), "csrf": session.get("csrf", "")}

    @app.before_request
    def porta():
        if request.endpoint == "static":
            return None
        g.banco = Banco(banco)
        session.setdefault("csrf", secrets.token_urlsafe(32))
        if request.method == "POST" and not hmac.compare_digest(session["csrf"].encode(), request.form.get("csrf", "").encode()):
            abort(400)
        g.usuario = g.banco.usuario(session["usuario"]) if "usuario" in session else None
        if g.usuario:
            g.sessao = g.banco.escritorio(g.usuario["escritorio_id"], g.usuario["email"])
        elif request.endpoint not in ("entrar", "saude"):
            return redirect(url_for("entrar"))
        if so_consulta and request.endpoint not in ("entrar", "sair", "saude", "consulta", "simulador", "auditar_nota", "nota_ficticia", "regras"):
            return redirect(url_for("consulta")) if request.endpoint == "notas" else abort(404)
        if request.method == "POST" and request.endpoint in ("importar", "refazer") and g.usuario["perfil"] != "operador":
            abort(403)
        return None

    @app.teardown_request
    def fechar(_):
        if "banco" in g:
            g.banco.fechar()

    @app.after_request
    def protecao(resposta):
        resposta.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
        resposta.headers["X-Content-Type-Options"] = "nosniff"
        resposta.headers["Referrer-Policy"] = "same-origin"
        if https:
            resposta.headers["Strict-Transport-Security"] = "max-age=31536000"
        if request.endpoint != "static":
            resposta.headers["Cache-Control"] = "no-store"
        return resposta

    @app.route("/entrar", methods=["GET", "POST"])
    def entrar():
        if request.method == "POST":
            usuario = g.banco.entrar(request.form.get("email", ""), request.form.get("senha", ""))
            if usuario:
                session.clear()
                session.permanent = True
                session["usuario"] = usuario["id"]
                return redirect(url_for("notas"))
            flash("E-mail ou senha não conferem. Após cinco tentativas, a entrada fica suspensa por 15 minutos.")
        return render_template("entrar.html")

    @app.post("/sair")
    def sair():
        session.clear()
        return redirect(url_for("entrar"))

    @app.get("/")
    def notas():
        meses = g.sessao.meses()
        mes = request.args.get("mes") or (meses[0] if meses else None)
        if mes and mes not in meses:
            abort(404)
        lista = [resumo(n) for n in g.sessao.notas(mes)] if mes else []
        numero = request.args.get("nota", type=int)
        if "nota" in request.args and numero not in [n["numero"] for n in lista]:
            abort(404)
        if numero is None and lista:
            numero = next((n for n in lista if n["providencia"]), lista[0])["numero"]
        escolhida = resumo(g.sessao.consultar(numero)) if numero else None
        return render_template("notas.html", meses=meses, mes=mes, notas=lista, escolhida=escolhida,
                               providencias=sum(n["providencia"] for n in lista))

    @app.route("/importar", methods=["GET", "POST"])
    def importar():
        erros = []
        if request.method == "POST":
            arquivo = request.files.get("arquivo")
            try:
                lidas = ler(arquivo.read() if arquivo else b"", catalogo.grupos)
                g.sessao.importar(lidas, catalogo)
                texto = "1 nota importada." if len(lidas) == 1 else f"{len(lidas)} notas importadas."
                if g.sessao.refeitas:
                    texto += f" A soma do dia mudou a conclusão de {g.sessao.refeitas} nota(s) já lançada(s), que foram refeitas."
                flash(texto)
                trocas = g.sessao.substituidas
                # Os recados viajam no cookie, limitado a 4 KB pelos navegadores.
                for t in trocas[:5]:
                    (dia_antes, antes), (dia_agora, agora) = t["antes"], t["agora"]
                    flash(f"Atenção: a nota {t['numero'][:30]} de {t['prestador'][:60]} já existia e foi substituída. Antes: emissão em {dia(dia_antes)}, R$ {reais(antes)}. "
                          f"Agora: emissão em {dia(dia_agora)}, R$ {reais(agora)}.")
                if len(trocas) > 5:
                    flash(f"Mais {len(trocas) - 5} nota(s) foram substituídas. As apurações anteriores permanecem no histórico.")
                if trocas:
                    flash("Se forem notas distintas, por exemplo de séries diferentes, inclua a série no número e importe-as novamente.")
                return redirect(url_for("notas", mes=max(d["pagamento"]["data"] for d, _ in lidas)[:7]))
            except LoteRecusado as e:
                erros = e.erros
        return render_template("importar.html", erros=erros, naturezas=catalogo.nomes_naturezas, orientacoes=orientacoes(), orientacao=catalogo.orientacao_naturezas,
                               vinculos=[v.replace("_", " ") for v in VINCULOS]), 422 if erros else 200

    @app.get("/modelo.csv")
    def modelo_csv():
        return Response(modelo(catalogo.grupos), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=modelo-de-notas.csv"})

    @app.get("/exemplo.csv")
    def exemplo_csv():
        if not catalogo.ficticio:
            abort(404)
        return Response("\ufeff" + (CAMINHO.parent / "demonstracao.csv").read_text(encoding="utf-8"), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=exemplo-ficticio.csv"})

    @app.get("/saude")
    def saude():
        return "ok"

    @app.post("/refazer")
    def refazer():
        mes = request.form.get("mes", "")
        if mes not in g.sessao.meses():
            abort(404)
        g.sessao.refazer(mes, catalogo)
        flash("Apurações refeitas com as regras atuais. As anteriores permanecem no histórico.")
        return redirect(url_for("notas", mes=mes))

    @app.get("/memoria/<int:numero>")
    def memoria(numero):
        try:
            return render_template("memoria.html", n=resumo(g.sessao.consultar(numero)))
        except LookupError:
            abort(404)

    def procurar(campos):
        """O serviço digitado, ou as sugestões."""
        texto = (campos.get("escolhido") or campos.get("servico", "")).strip()
        return texto, *(servicos.procurar(texto) if texto else (None, []))

    @lru_cache(maxsize=64)
    def quadro_de(nome, inicio):
        return quadro(servicos.procurar(nome)[0], inicio, catalogo)

    @app.get("/consulta")
    def consulta():
        a, hoje = request.args, datetime.now(BRASILIA).date()
        intervalos = periodos(catalogo)
        inicios = [i.isoformat() for i, _ in intervalos]
        atual = max((i for i in inicios if i <= hoje.isoformat()), default=inicios[0])
        periodo, para, capital = a.get("periodo") or atual, a.get("iss_tomador") or "comum", a.get("capital", "")
        if periodo not in inicios or para not in ISS_TOMADORES or capital and not (iss and capital in iss.municipios):
            abort(400)
        texto, servico, sugestoes = procurar(a)
        do_iss = servico and servico.codigo and iss
        return render_template("consulta.html", texto=texto, servico=servico, sugestoes=sugestoes, servicos=servicos.todos(), tem_codigos=bool(servicos.codigos),
                               interpretacao=INTERPRETACAO, anexo_iv=ANEXO_IV, periodo=periodo, intervalos=intervalos, iss_tomador=para, iss_tomadores=ISS_TOMADORES,
                               hipoteses=quadro_de(servico.codigo or servico.descricao, periodo) if servico else [],
                               capitais=iss_nas_capitais(iss, servico.codigo, periodo, para) if do_iss else None,
                               iss=iss.consultar(servico.codigo, capital, periodo, para) if do_iss and capital else None)

    @app.route("/simulador", methods=["GET", "POST"])
    def simulador():
        # Os valores da nota só trafegam no corpo do pedido: o endereço fica em históricos e registros de acesso.
        return simular(request.form if request.method == "POST" else {"servico": request.args.get("servico", "")})

    def simular(a):
        erro, resultado = "", []
        emissao = a.get("emissao") or datetime.now(BRASILIA).date().isoformat()
        pagamento = a.get("pagamento") or emissao
        datas = {"emissao": emissao, "pagamento": pagamento, "credito": a.get("credito") or pagamento}
        opcoes = {"tomador": [c for c, *_ in TOMADORES], "regime": ["", *(c for c, *_ in REGIMES)], "forma": ["", *FORMAS],
                  "capital": ["", *(iss.municipios if iss else ())], "local": ["", *(c for c, *_ in LOCAIS)]}
        escolhas = {c: a.get(c, validas[0]) for c, validas in opcoes.items()}
        respostas = {c: {"sim": True, "nao": False}.get(a.get(c)) for c, _ in perguntas()}
        if any(escolhas[c] not in validas for c, validas in opcoes.items()):
            abort(400)
        try:
            if any(not 2026 <= date.fromisoformat(d).year <= 2099 for d in datas.values()):
                erro = "O sistema tem regras a partir de 1º/01/2026. Informe datas entre 2026 e 2099."
        except ValueError:
            abort(400)
        montante, aliquota, informados = None, None, {}
        try:
            if a.get("valor", "").strip():
                montante = ler_valor(a["valor"], "Valor")
                if Decimal(montante) == 0:
                    raise ValueError("Valor: deve ser maior que zero.")
            if a.get("iss_aliquota", "").strip():
                aliquota = ler_aliquota(a["iss_aliquota"])
            for g_ in (*catalogo.grupos, "ISS"):
                if a.get(f"retido_{g_.lower()}", "").strip():
                    informados[g_] = Decimal(ler_valor(a[f"retido_{g_.lower()}"], f"{rotulo(g_)} retido na nota"))
        except ValueError as e:
            erro = str(e)
        texto, servico, sugestoes = procurar(a)
        faltam = [n for n, v in (("o valor", montante), ("o regime do prestador", escolhas["regime"]), ("a forma de contratação", escolhas["forma"]),
                                 ("onde o prestador é estabelecido", escolhas["local"] or not escolhas["capital"])) if not v]
        if servico and not erro and not faltam:
            do_iss = None
            if servico.codigo and escolhas["capital"]:
                do_iss = iss.consultar(servico.codigo, escolhas["capital"], emissao, escolhas["tomador"], escolhas["regime"], escolhas["local"])
            for h in consultar(servico, datas, catalogo, escolhas["tomador"], escolhas["regime"], escolhas["forma"], montante, respostas):
                itens = list(zip(catalogo.grupos, h["linhas"][0]["celulas"]))
                if do_iss:
                    itens.append(("ISS", [valor_do_iss(r, montante, aliquota, servico.codigo) for r in do_iss["linhas"][0]["celulas"][0]]))
                resultado.append({"natureza": h["natureza"], "itens": [(n, r, conferir(r, informados.get(n))) for n, r in itens], **fechar_conta(montante, itens)})
        else:
            do_iss = None
        return render_template("simulador.html", campos=a, texto=texto, erro=erro, servico=servico, sugestoes=sugestoes, faltam=faltam if servico and not erro else [], resultado=resultado,
                               datas=datas, interpretacao=INTERPRETACAO, montante=montante, escolhas=escolhas, respostas=respostas, perguntas=perguntas(), informados=informados,
                               servicos=servicos.todos(), regimes=REGIMES, tomadores=TOMADORES, formas=FORMAS, grupos=catalogo.grupos, tem_codigos=bool(servicos.codigos),
                               iss=do_iss, capitais=iss.municipios.values() if iss else (), locais=LOCAIS)

    @app.route("/auditar", methods=["GET", "POST"])
    def auditar_nota():
        erro = ""
        if request.method == "POST":
            arquivo = request.files.get("arquivo")
            try:
                conteudo = arquivo.read(danfse.LIMITE + 1) if arquivo else b""
                leitor = danfse if conteudo.startswith(b"%PDF-") else nfse
                capitais = {c: f"{m['municipio']} / {m['uf']}" for c, m in iss.municipios.items()} if iss else {}
                campos, recados = leitor.ler(conteudo, capitais)
                for r in recados:
                    flash(r)
                return simular(campos)
            except nfse.NotaIlegivel as e:
                erro = str(e)
        return render_template("auditar.html", erro=erro), 422 if erro else 200

    @app.get("/nota-ficticia.<any(xml, pdf):tipo>")
    def nota_ficticia(tipo):
        return Response((CAMINHO.parent / f"nota-ficticia.{tipo}").read_bytes(), mimetype=f"application/{tipo}",
                        headers={"Content-Disposition": f"attachment; filename=nota-ficticia.{tipo}"})

    @app.get("/regras")
    def regras():
        em = request.args.get("em") or datetime.now(BRASILIA).date().isoformat()
        try:
            escolhido = date.fromisoformat(em)
        except ValueError:
            abort(400)
        return render_template("regras.html", em=escolhido, regras=[(v, v.vigente(escolhido)) for v in catalogo.versoes])

    @app.get("/historico")
    def historico():
        return render_template("historico.html", apuracoes=[resumo(n) for n in g.sessao.historico()])

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(413)
    def erro(e):
        textos = {400: "O pedido não pôde ser validado. Volte e tente novamente.", 403: "Seu perfil permite apenas consulta.",
                  404: "Página ou nota não encontrada.", 413: "O arquivo passa de 5 MB. Divida-o em partes."}
        return render_template("erro.html", texto=textos[e.code]), e.code

    return app
