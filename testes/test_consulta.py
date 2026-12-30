import html
import io
import itertools
import json
import re
from urllib.parse import parse_qsl, urlencode
import unittest
from decimal import Decimal as D

from retencoes.cadastros import operacao
from retencoes.consulta import LISTA, REGIMES, VINCULOS, Servicos, consultar
from retencoes.motor import apurar
from retencoes.regras import Catalogo
from testes import test_web


class Consulta(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cat = Catalogo.carregar()
        cls.servicos = Servicos(cls.cat)

    def linhas(self, nome, dia="2027-03-10", **k):
        (h,) = consultar(self.servicos.procurar(nome)[0], dia, self.cat, **k)
        return {l["regime"]: l["celulas"] for l in h["linhas"]}

    def test_lista_da_lei(self):
        codigos = [s["codigo"] for s in json.loads(LISTA.read_text(encoding="utf-8"))["subitens"]]
        self.assertEqual((len(codigos), len(set(codigos))), (200, 200))
        self.assertFalse({"3.01", "7.14", "7.15", "13.01", "17.07"} & set(codigos))

    def test_procura(self):
        for texto in ("7.10", "07.10", "0710", "7.10 - Limpeza, manutenção"):
            self.assertEqual(self.servicos.procurar(texto)[0].codigo, "7.10")
        self.assertEqual(self.servicos.procurar("Vigilância")[0].naturezas, ("vigilância",))
        servico, sugestoes = self.servicos.procurar("monitoramento bens")
        self.assertIsNone(servico)
        self.assertIn("11.02", [s.codigo for s in sugestoes])
        self.assertEqual(self.servicos.procurar("xyz"), (None, []))
        self.assertEqual(self.servicos.procurar("  "), (None, []))

    def celulas(self, codigo, dia="2027-03-10", regime="presumido", **k):
        """[(hipótese, [respostas por tributo])]"""
        return [(h["natureza"], h["linhas"][0]["celulas"]) for h in consultar(self.servicos.codigos[codigo], dia, self.cat, regime=regime, **k)]

    def textos(self, *a, **k):
        return [(n, [c[0]["texto"] for c in cs]) for n, cs in self.celulas(*a, **k)]

    def test_codigo_sem_conferencia_nunca_responde_que_nao_retem(self):
        for s in self.servicos.codigos.values():
            for natureza, celulas in self.celulas(s.codigo):
                irrf, csrf, inss = ([r["texto"] for r in c] for c in celulas)
                if s.resultado == "nao_conferido":
                    self.assertEqual((irrf, csrf), (["Não conferido"],) * 2, s.codigo)
                elif natureza in s.a_criar:
                    self.assertEqual((irrf, csrf), (["Regra pendente"],) * 2, s.codigo)
                if s.inss_por_natureza.get(natureza, {"inss": s.inss})["inss"] == "nao_conferido":
                    self.assertEqual(inss, ["Não conferido"], s.codigo)
                if s.resultado == "depende":
                    self.assertNotIn("Retém", irrf + csrf + inss, s.codigo)
                if s.resultado == "fora_do_rol":
                    self.assertFalse({"Retém", "Depende:"} & set(irrf + csrf), s.codigo)
                if s.inss_por_natureza.get(natureza, {"inss": s.inss})["inss"] == "nao_consta":
                    self.assertEqual(set(inss), {"Exige análise", "Não retém"}, s.codigo)

    def test_inss_segue_o_rol_da_hipotese(self):
        for s in self.servicos.codigos.values():
            for forma in VINCULOS:
                for natureza, celulas in self.celulas(s.codigo, vinculo=forma):
                    x = s.inss_por_natureza.get(natureza, {"inss": s.inss, "fundamento_inss": s.fundamento_inss})
                    r, caso = celulas[2][0], (s.codigo, natureza, forma)
                    retem = r["aliquota"] is not None
                    if retem:
                        self.assertEqual(r["aliquota"], D("0.11"))
                        self.assertIn(x["fundamento_inss"], r["fundamento"])
                    if forma == "sem_cessao" or x["inss"] in ("nao_consta", "nao_conferido") or natureza == "locação de mão de obra":
                        self.assertFalse(retem, caso)
                    elif x["inss"] == "so_cessao" and natureza != "construção civil":
                        self.assertEqual(retem, forma == "cessao_de_mao_de_obra", caso)
                    elif natureza == "conserto isolado" and "112, XIV" in x["fundamento_inss"]:
                        self.assertEqual(r["texto"], "Exige análise", caso)
                    elif natureza == "manutenção":
                        self.assertEqual((retem, r["texto"] == "Exige análise"), (True, False) if forma == "cessao_de_mao_de_obra" else (False, True), caso)
                    elif forma == "empreitada_total":
                        self.assertTrue(retem or natureza == "construção civil" or r["texto"] == "Exige análise", caso)
                    else:
                        self.assertTrue(retem, caso)

    def test_correcoes_do_segundo_laudo(self):
        for codigo, natureza in (("7.11", "elaboração de projetos"), ("17.02", "tradução ou interpretação comercial")):
            for forma in ("empreitada_parcial", "sem_cessao"):
                self.assertEqual(dict(self.textos(codigo, vinculo=forma))[natureza][2], "Não retém")
        for forma in ("cessao_de_mao_de_obra", "empreitada_total", "empreitada_parcial"):
            h = dict(self.celulas("20.02", vinculo=forma))
            for natureza in ("limpeza", "segurança"):
                self.assertEqual(h[natureza][2][0]["aliquota"], D("0.11"))
                self.assertIn("transporte aéreo", " ".join(h[natureza][2][0]["motivos"]))
            r = dict(self.celulas("7.05", vinculo=forma))["conservação"][2][0]
            self.assertEqual(r["aliquota"], D("0.11"))
            self.assertNotIn("Empreitada total não retém", " ".join(r["motivos"]))
        imovel = lambda r: dict(self.textos("14.01", vinculo="empreitada_parcial", respostas={"contrato.incorporado_ao_imovel": r}))["manutenção"][2]
        self.assertEqual((imovel(None), imovel(True), imovel(False)), ("Exige análise", "Depende:", "Não retém"))
        conserto = lambda r: dict(self.textos("14.01", vinculo="cessao_de_mao_de_obra", respostas={"contrato.incorporado_ao_imovel": r}))["conserto isolado"][2]
        self.assertEqual((conserto(None), conserto(True), conserto(False)), ("Exige análise", "Depende:", "Não retém"))

    def test_conservacao_de_imovel_por_empreitada(self):
        for codigo in ("7.05", "7.10", "14.01", "31.01"):
            for conservacao, incorporado in itertools.product((True, None), (False,)):
                for natureza, celulas in self.celulas(codigo, vinculo="empreitada_parcial", respostas={
                        "contrato.incorporado_ao_imovel": incorporado, "contrato.conservacao_de_imovel": conservacao}):
                    if natureza not in ("manutenção", "conserto isolado"):
                        continue
                    (r,) = celulas[2]
                    if conservacao:
                        self.assertNotEqual(r["texto"], "Não retém", (codigo, natureza))
                    elif r["texto"] == "Não retém":
                        self.assertIn("conservação de imóvel", str(r["mudancas"]), (codigo, natureza))

    def test_casos_por_codigo(self):
        cessao = dict(vinculo="cessao_de_mao_de_obra")
        self.assertEqual(self.textos("7.10", **cessao)[0], ("limpeza", ["Retém"] * 3))
        self.assertEqual(self.textos("17.14", vinculo="sem_cessao"), [("advocacia", ["Retém", "Retém", "Não retém"])])
        self.assertEqual(self.textos("6.01", vinculo="sem_cessao"), [("", ["Não retém"] * 3)])
        self.assertEqual(self.textos("6.01", **cessao)[0][1], ["Exige análise"] * 3)
        self.assertEqual(self.textos("7.02", vinculo="empreitada_parcial"), [("construção civil", ["Não retém", "Não retém", "Retém"])])
        self.assertEqual(self.textos("14.01", "2026-12-10", vinculo="sem_cessao"), [("manutenção", ["Não retém", "Depende:", "Não retém"]), ("conserto isolado", ["Não retém"] * 3)])
        self.assertEqual(self.textos("1.03", vinculo="empreitada_parcial"), [("", ["Não conferido", "Não conferido", "Depende:"])])

    def test_mei_e_simples_por_codigo(self):
        for s in self.servicos.codigos.values():
            for regime in ("mei", "simples"):
                for _, celulas in self.celulas(s.codigo, regime=regime):
                    self.assertEqual({r["texto"] for c in celulas[:2] for r in c}, {"Não retém"}, (s.codigo, regime))
        inss = self.celulas("14.01", regime="mei")[0][1][2][0]
        self.assertEqual(inss["texto"], "Não retém")
        self.assertIn("encargo", inss["aviso"])

    def test_datas_distintas(self):
        datas = {"emissao": "2026-12-10", "credito": "2026-12-20", "pagamento": "2027-03-05"}
        irrf, csrf, _ = self.celulas("14.01", datas, vinculo="sem_cessao")[0][1]
        self.assertEqual((irrf[0]["texto"], csrf[0]["aliquota"]), ("Não retém", D("0.01")))

    def test_tabela_invalida_e_recusada(self):
        import tempfile
        from pathlib import Path
        from retencoes.consulta import LIGACOES
        original = json.loads(LIGACOES.read_text(encoding="utf-8"))
        for troca in ({"naturezas": ["inexistente"]}, {"codigo": "3.01"}, {"resultado": "talvez"}, {"fundamento": ""}, {"codigo": "1.02"}, {"naturezas": []}):
            with tempfile.TemporaryDirectory() as pasta, self.subTest(troca), self.assertRaises(ValueError):
                p = Path(pasta) / "t.json"
                p.write_text(json.dumps([{**original[0], **troca}, *original[1:]]), encoding="utf-8")
                Servicos(self.cat, ligacoes=p)

    def test_regimes_e_tributos(self):
        l = self.linhas("limpeza", vinculo="cessao_de_mao_de_obra")
        resumo = lambda r: [(c[0]["texto"], c[0]["aliquota"]) for c in l[r]]
        self.assertEqual(resumo("presumido"), [("Retém", D("0.01")), ("Retém", D("0.01")), ("Retém", D("0.11"))])
        self.assertEqual([t for t, _ in resumo("simples")], ["Não retém"] * 3)
        self.assertEqual([t for t, _ in resumo("simples_iv")], ["Não retém", "Não retém", "Retém"])
        self.assertEqual([t for t, _ in resumo("imune")], ["Exige análise"] * 3)
        self.assertEqual(self.linhas("consultoria", "2026-12-10")["presumido"][1][0]["aliquota"], D("0.0465"))

    def test_formas_de_contratacao(self):
        inss = self.linhas("medicina")["presumido"][2]
        self.assertEqual([(r["texto"], r["formas"][0]) for r in inss], [("Retém", "Cessão de mão de obra"), ("Não retém", "Empreitada total")])
        self.assertEqual(self.linhas("medicina")["presumido"][0][0]["formas"], [])

    def test_presuncao_aparece_e_resposta_a_afasta(self):
        r = self.linhas("medicina")["presumido"][0][0]
        self.assertEqual((r["texto"], [m["texto"] for m in r["mudancas"]]), ("Retém", ["Exige análise"]))
        self.assertIn("hospital", " ".join(r["mudancas"][0]["se"]))
        r = self.linhas("medicina", respostas={"contrato.saude_em_hospital": True})["presumido"][0][0]
        self.assertEqual(r["texto"], "Exige análise")
        r = self.linhas("medicina", respostas={"contrato.saude_em_hospital": False})["presumido"][0][0]
        self.assertNotIn("hospital", " ".join(r["mudancas"][0]["se"]))

    def test_valor_e_limite(self):
        l = self.linhas("limpeza", valor="600.00", vinculo="empreitada_parcial")["presumido"]
        self.assertEqual([c[0]["texto"] for c in l], ["Não retém", "Não retém", "Retém"])
        self.assertIn("mesmo dia", " ".join(l[0][0]["mudancas"][0]["se"]))
        self.assertEqual(l[2][0]["valor"], D("66.00"))

    def test_valores_minimos_nao_quebram(self):
        for valor in ("0.01", "0.05", "0.99", "1.00", "999999999999.99"):
            for nome in ("limpeza", "7.05", "10.05"):
                self.assertTrue(consultar(self.servicos.procurar(nome)[0], "2027-03-10", self.cat, valor=valor))

    def test_tomador_fundo(self):
        l = self.linhas("consultoria", tomador="fundo", vinculo="sem_cessao")["presumido"]
        self.assertEqual([c[0]["texto"] for c in l], ["Não retém"] * 3)

    def test_mesma_resposta_da_apuracao(self):
        """A consulta coincide com a apuração de uma nota equivalente."""
        for natureza, vinculo, dia in itertools.product(self.cat.nomes_naturezas, VINCULOS, ("2026-12-10", "2027-01-10", "2027-03-10")):
            nota = apurar(operacao({
                "tomador": {"cnpj": "12ABC34501DE35", "nome": "F", "simples_nacional": False, "condominio": False, "fundo_de_investimento": False},
                "prestador": {"cnpj": "11222333000181", "nome": "P", "simples_nacional": False, "cprb": False, "possui_empregados": True, "regime_especial": False,
                              "imune_ou_isento": False, "sociedade_ligada": False, "servico_pessoal_dos_socios": False},
                "contrato": {"objeto": "x", "natureza_servico": natureza, "vinculo": vinculo, "atividade_especial": False, "conservacao_de_imovel": False,
                             "monitoramento_eletronico": False, "nas_dependencias_da_contratada": False, "construcao_excluida": False, "saude_em_hospital": False, "incorporado_ao_imovel": False},
                "nota": {"numero": "1", "emissao": dia, "valor_bruto": "9000.00", "materiais_comprovados": "0.00", "credito_contabil": dia},
                "pagamento": {"data": dia, "valor": "9000.00", "outros_na_ocasiao": False}}), self.cat)
            celulas = self.linhas(natureza, dia, vinculo=vinculo, valor="9000.00", regime="presumido", respostas={"contrato.incorporado_ao_imovel": False})["presumido"]
            self.assertEqual([(i.situacao, i.valor or None) for i in nota.itens], [(c[0]["situacao"], c[0]["valor"]) for c in celulas])


class TelaDeConsulta(test_web.Telas):
    def setUp(self):
        super().setUp()
        from retencoes.regras import CAMINHO
        from retencoes.web import criar
        self.ficticia, self.app = self.app, criar(self.caminho, CAMINHO, "x" * 32, https=False)

    CASO = "valor=8.400,00&regime=presumido&forma=cessao_de_mao_de_obra&emissao=2027-01-10"

    def simular(self, c, caso):
        """Envia o formulário do simulador, com os campos escritos como em um endereço."""
        caminho, campos = caso.split("?")
        csrf = re.search(r'name="csrf" value="([^"]+)"', c.get(caminho).text)[1]
        return c.post(caminho, data={**dict(parse_qsl(campos)), "csrf": csrf})

    def test_consulta_so_pelo_codigo(self):
        c = self.entrar("leo")
        p = c.get("/consulta?servico=7.10&periodo=2027-01-01").text
        for trecho in ("Retém 4,65%", "Retém 11%", "código de receita pendente", "Fundo de investimento", "MEI", "Imune ou isento", "Cooperativa", "ISS nas capitais", "Porto Velho",
                       "De 01/01/2026 a 31/12/2026", "A partir de 01/03/2027", "A correspondência é interpretação"):
            self.assertIn(trecho, p)
        self.assertEqual(p.count("capital="), 27)
        self.assertIn("Só há retenção", c.get("/consulta?servico=14.01").text)
        self.assertIn("ISS em São Paulo", c.get("/consulta?servico=7.02&capital=3550308").text)
        self.assertIn("só pode ser consultado pelo código", c.get("/consulta?servico=limpeza").text)
        self.assertIn("Qual destes", c.get("/consulta?servico=ensino").text + c.get("/consulta?servico=vigil").text)
        for tela in ("consulta", "simulador"):
            p = c.get(f"/{tela}?servico=%3Cscript%3E").text
            self.assertIn("Nenhum serviço encontrado", p)
            self.assertNotIn("<script>", p)
            self.assertEqual(self.app.test_client().get(f"/{tela}").status_code, 302)
        for q in ("periodo=2027-01-02", "periodo=x", "capital=1", "iss_tomador=outro"):
            self.assertEqual(c.get(f"/consulta?servico=7.10&{q}").status_code, 400, q)

    def test_simulador(self):
        c = self.entrar("leo")
        p = self.simular(c, f"/simulador?servico=limpeza&{self.CASO}").text
        # 1% + 4,65% + 11% de 8.400,00.
        for trecho in ("R$&nbsp;84,00", "R$&nbsp;390,60", "R$&nbsp;924,00", "R$&nbsp;1.398,60", "R$&nbsp;7.001,40", "Líquido antes do ISS", "Com aviso"):
            self.assertIn(trecho, p)
        self.assertNotIn("Cálculo incompleto", p)
        p = self.simular(c, f"/simulador?servico=7.10&{self.CASO}&capital=1302603&local=dentro").text
        self.assertIn("R$&nbsp;420,00", p)
        self.assertIn("R$&nbsp;6.581,40", p)
        p = self.simular(c, f"/simulador?servico=7.10&{self.CASO}&capital=1721000&local=dentro").text
        self.assertIn("Cálculo incompleto", p)
        self.assertIn("Líquido provisório", p)
        self.assertIn("informe o valor, o regime do prestador, a forma de contratação", c.get("/simulador?servico=7.10").text)
        self.assertIn("informe onde o prestador", self.simular(c, f"/simulador?servico=7.10&{self.CASO}&capital=1302603").text)

    def test_simulador_audita(self):
        c = self.entrar("leo")
        p = self.simular(c, f"/simulador?servico=limpeza&{self.CASO}&retido_irrf=84,00&retido_csrf=390,00&retido_inss=930,00").text
        for trecho in ("Confere", "Retido a menor", "diferença de R$&nbsp;0,60", "Retido a maior", "diferença de R$&nbsp;6,00"):
            self.assertIn(trecho, p)

    def test_entradas_invalidas(self):
        c = self.entrar("leo")
        for q in ("emissao=xx", "credito=xx", "regime=outro", "tomador=outro", "forma=outra", "capital=1", "local=lua"):
            self.assertEqual(self.simular(c, f"/simulador?servico=limpeza&{q}").status_code, 400)
        for q in ("emissao=2025-01-01", "pagamento=9999-12-31", "valor=abc", "valor=0", "valor=" + "9" * 30, "iss_aliquota=6", "iss_aliquota=0", "iss_aliquota=x", "retido_iss=-1"):
            r = self.simular(c, f"/simulador?servico=limpeza&{q}")
            self.assertEqual((r.status_code, 'class="erro"' in r.text), (200, True), q)

    def enviar(self, c, conteudo):
        csrf = re.search(r'name="csrf" value="([^"]+)"', c.get("/auditar").text)[1]
        return c.post("/auditar", data={"csrf": csrf, "arquivo": (io.BytesIO(conteudo), "nota.xml")})

    def campos(self, p):
        """O que a pessoa enviaria ao mandar calcular a tela recebida."""
        formulario = p.split('id="caso"')[1].split("</form>")[0]
        lidos = {n: html.unescape(v) for n, v in re.findall(r'<input[^>]* name="(\w+)"[^>]* value="([^"]*)"', formulario)}
        for nome, opcoes in re.findall(r'<select[^>]* name="(\w+)"[^>]*>(.*?)</select>', formulario, re.S):
            lidos[nome] = (re.search(r'value="([^"]*)" selected', opcoes) or re.search(r'value="([^"]*)"', opcoes))[1]
        return lidos

    def test_auditar_nota(self):
        c = self.entrar("leo")
        lidos = {}
        for tipo in ("xml", "pdf"):
            r = self.enviar(c, c.get(f"/nota-ficticia.{tipo}").data)
            # Sem redirecionamento: nenhum valor da nota passa pelo endereço nem fica no cookie.
            self.assertEqual((r.status_code, r.headers.get("Location"), r.headers["Cache-Control"]), (200, None, "no-store"))
            self.assertNotIn("11222333000181", r.text)
            self.assertIn("Para calcular, informe a forma de contratação", r.text)
            self.assertIn("A nota não informa a forma de contratação", r.text)
            self.assertNotIn("Retenções apuradas", r.text)
            self.assertNotIn("A nota não informa a forma", c.get("/simulador").text)
            lidos[tipo] = {k: v for k, v in self.campos(r.text).items() if k != "csrf"}
            p = c.post("/simulador", data={**self.campos(r.text), "forma": "cessao_de_mao_de_obra"}).text
            self.assertIn("diferença de R$&nbsp;200,00", p)
            self.assertIn(">Confere<", p)
        self.assertEqual(lidos["xml"], lidos["pdf"])
        self.assertEqual((lidos["xml"]["valor"], lidos["xml"]["retido_inss"], lidos["xml"]["capital"]), ("10.000,00", "900,00", "3550308"))
        self.assertIn("Confira cada campo com a nota antes de calcular", r.text)
        self.assertEqual(self.enviar(c, b"%PDF-1.7").status_code, 422)
        self.assertEqual(c.post("/auditar", data={}).status_code, 400)

    def test_valores_fora_do_endereco(self):
        c = self.entrar("leo")
        p = c.get("/simulador?servico=7.10&valor=8.400,00&retido_inss=930,00").text
        self.assertNotIn('value="8.400,00"', p)
        self.assertNotIn('value="930,00"', p)
        self.assertIn('<form method="post" action="/simulador"', p)
        self.assertEqual(c.post("/simulador", data={"servico": "7.10"}).status_code, 400)
        # A escolha entre serviços parecidos conserva o que já foi digitado.
        p = self.simular(c, f"/simulador?servico=ensino&{self.CASO}").text
        escolhido = html.unescape(re.search(r'name="escolhido" value="([^"]+)"', p)[1])
        p = c.post("/simulador", data={**self.campos(p), "escolhido": escolhido}).text
        self.assertIn("Retenções apuradas", p)
        self.assertIn('value="8.400,00"', p)

    def test_na_demonstracao(self):
        self.app = self.ficticia
        c = self.entrar("leo")
        nome = html.unescape(re.search(r'<option value="([^"]+)">', c.get("/consulta").text.split("datalist")[1])[1])
        p = c.get("/consulta", query_string={"servico": nome}).text
        self.assertIn("Demonstração", p)
        self.assertIn('class="cruzada"', p)
        self.assertNotIn("Código da LC", p)
        p = self.simular(c, "/simulador?" + urlencode({"servico": nome, "valor": "1.000,00", "regime": "real", "forma": "sem_cessao", "emissao": "2026-12-10"})).text
        self.assertIn("Retenções apuradas", p)


for nome in [n for n in dir(test_web.Telas) if n.startswith("test_")]:
    setattr(TelaDeConsulta, nome, None)
del nome


if __name__ == "__main__":
    unittest.main()
