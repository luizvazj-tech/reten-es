import re
import tempfile
import unittest
from pathlib import Path

from retencoes.armazenamento import Banco
from retencoes.importacao import LoteRecusado, ler, modelo, valor
from retencoes.regras import CAMINHO, Catalogo
from retencoes.web import criar

DADOS = CAMINHO.parent
CSV = (DADOS / "demonstracao.csv").read_bytes()
GRUPOS = ("A", "B", "C")
SENHA = "senha-ficticia-1"


class Importacao(unittest.TestCase):
    def test_valores(self):
        for texto, esperado in (("8.400,00", "8400.00"), ("8400,5", "8400.50"), ("8400", "8400.00"), ("8400.00", "8400.00"), ("R$ 1.234.567,89", "1234567.89")):
            self.assertEqual(valor(texto, "x"), esperado)
        for ruim in ("8.400", "8,400.00", "-1,00", "1.23,00", "=1+1", "1e3", "１２"):
            with self.subTest(ruim), self.assertRaises(ValueError):
                valor(ruim, "x")

    def test_lote_valido(self):
        notas = ler(CSV, GRUPOS)
        self.assertEqual(len(notas), 6)
        self.assertNotIn("simples_nacional", notas[2][0]["prestador"])
        self.assertNotIn("A", notas[5][1])
        self.assertEqual(ler(CSV.decode().encode("cp1252"), GRUPOS), notas)

    def test_recusas(self):
        cab, *linhas = CSV.decode().splitlines()
        def lote(*l, c=cab):
            return "\n".join([c, *l]).encode()
        casos = {
            "vazio": b"", "so cabecalho": modelo(GRUPOS).encode(), "excel": b"PK\x03\x04\x00",
            "repetida": lote(linhas[0], linhas[0]), "coluna": lote(linhas[0], c=cab.replace("objeto", "outra")),
            "parcial": lote(linhas[0].replace(";sim;0,00", ";não;0,00")), "cnpj": lote(linhas[0].replace("12ABC34501DE35", "12ABC34501DE36")),
            "ambiguo": lote(linhas[0].replace("8.400,00", "8.400")), "data": lote(linhas[0].replace("15/12/2026", "31/02/2026")),
            "colunas a menos": lote("a;b"),
        }
        for nome, conteudo in casos.items():
            with self.subTest(nome), self.assertRaises(LoteRecusado):
                ler(conteudo, GRUPOS)


class Telas(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.caminho = str(Path(pasta.name) / "t.db")
        b = Banco(self.caminho)
        self.um, self.dois = b.criar_escritorio("Um"), b.criar_escritorio("Dois")
        b.criar_usuario(self.um, "ana@exemplo.invalid", SENHA, "operador")
        b.criar_usuario(self.um, "leo@exemplo.invalid", SENHA, "leitura")
        b.criar_usuario(self.dois, "bia@exemplo.invalid", SENHA, "operador")
        b.fechar()
        self.app = criar(self.caminho, DADOS / "demonstracao.json", "x" * 32, https=False)

    def csrf(self, c, pagina="/entrar"):
        return re.search(r'name="csrf" value="([^"]+)"', c.get(pagina).text)[1]

    def entrar(self, nome, senha=SENHA):
        c = self.app.test_client()
        self.ultima = c.post("/entrar", data={"csrf": self.csrf(c), "email": f"{nome}@exemplo.invalid", "senha": senha})
        return c

    def importar(self, c, conteudo=CSV):
        import io
        return c.post("/importar", data={"csrf": self.csrf(c, "/regras"), "arquivo": (io.BytesIO(conteudo), "n.csv")})

    def test_exige_entrada(self):
        c = self.app.test_client()
        for rota in ("/", "/importar", "/regras", "/historico", "/memoria/1", "/modelo.csv"):
            self.assertEqual(c.get(rota).headers.get("Location"), "/entrar")

    def test_lista_e_calculo(self):
        c = self.entrar("ana")
        self.assertEqual(self.importar(c).headers["Location"], "/?mes=2027-01")
        p = c.get("/?mes=2026-12").text
        for trecho in ("5 notas, 3 exigem", "Retido a menor", "Retido a maior", "Falta informação", "Confere", "7.932,00", "468,00", "Demonstração", "Líquido antes do ISS", "não apura o ISS"):
            self.assertIn(trecho, p)
        self.assertIn("já excluídos os materiais", p)
        p = c.get("/?mes=2027-01").text
        self.assertIn("C bloqueada.", p)
        self.assertIn("Retenção não informada", p)
        self.assertIn("Lei fictícia, art. 7º", c.get("/memoria/1").text)
        self.assertEqual(c.get("/?mes=2026-12&nota=6").status_code, 404)
        self.assertEqual(c.get("/?mes=1999-01").status_code, 404)

    def test_separacao_entre_escritorios(self):
        self.importar(self.entrar("ana"))
        bia = self.entrar("bia")
        self.assertIn("Nenhuma nota", bia.get("/").text)
        self.assertEqual(bia.get("/memoria/1").status_code, 404)
        self.assertEqual(bia.get("/?mes=2026-12&nota=1").status_code, 404)
        self.assertNotIn("Oficina Modelo", bia.get("/historico").text)

    def test_perfil_de_leitura(self):
        self.importar(self.entrar("ana"))
        leo = self.entrar("leo")
        self.assertEqual(leo.get("/?mes=2026-12").status_code, 200)
        self.assertEqual(self.importar(leo).status_code, 403)
        self.assertEqual(leo.post("/refazer", data={"csrf": self.csrf(leo, "/regras"), "mes": "2026-12"}).status_code, 403)

    def test_pedido_forjado(self):
        c = self.entrar("ana")
        for dados in ({}, {"csrf": "x"}, {"csrf": "é"}):
            self.assertEqual(c.post("/refazer", data={**dados, "mes": "2026-12"}).status_code, 400)

    def test_refazer_preserva_historico(self):
        c = self.entrar("ana")
        self.importar(c)
        c.post("/refazer", data={"csrf": self.csrf(c, "/regras"), "mes": "2026-12"})
        self.assertIn("5 notas", c.get("/?mes=2026-12").text)
        self.assertEqual(c.get("/memoria/1").status_code, 200)
        self.assertEqual(c.get("/historico").text.count('scope="row"'), 11)

    def test_substituicao_aparece_na_tela(self):
        c = self.entrar("ana")
        self.importar(c)
        self.assertNotIn("substituída", c.get("/").text)
        self.importar(c, CSV.replace("8.400,00".encode(), b"8.500,00"))
        p = c.get("/").text
        self.assertIn("a nota 1038 de Oficina Modelo Ltda. já existia e foi substituída", p)
        self.assertIn("R$ 8.400,00", p)
        # Muitas substituições não estouram o cookie, que derrubaria a entrada do usuário.
        cab, linha = CSV.decode().splitlines()[:2]
        muitas = lambda v: "\n".join([cab, *(linha.replace(";1038;", f";{n};").replace("8.400,00", v).replace("Oficina Modelo Ltda.", f"Á{n}ção" * 30) for n in range(5000, 5040))]).encode()
        self.importar(c, muitas("8.400,00"))
        r = self.importar(c, muitas("8.600,00"))
        self.assertLess(max(len(v) for v in r.headers.getlist("Set-Cookie")), 4000)
        self.assertIn("Mais 35 nota(s)", c.get("/").text)

    def test_lote_recusado_nao_grava(self):
        c = self.entrar("ana")
        r = self.importar(c, CSV + b"\nx;y")
        self.assertEqual(r.status_code, 422)
        self.assertIn("Linha 9", r.text)
        self.assertIn("Nenhuma nota", c.get("/").text)

    def test_texto_da_planilha_nao_vira_codigo(self):
        c = self.entrar("ana")
        self.importar(c, CSV.replace("Oficina Modelo".encode(), b"<script>x</script>"))
        p = c.get("/?mes=2026-12").text
        self.assertNotIn("<script>", p)
        self.assertIn("&lt;script&gt;", p)

    def test_suspensao_apos_falhas(self):
        for _ in range(5):
            self.entrar("ana", "errada")
        self.entrar("ana")
        self.assertEqual(self.ultima.status_code, 200)
        self.entrar("bia")
        self.assertEqual(self.ultima.status_code, 302)
        # A tentativa durante a suspensão não foi registrada: o prazo não se renova.
        import sqlite3
        c = sqlite3.connect(self.caminho)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM falha_entrada").fetchone()[0], 5)
        c.close()

    def test_regras_reais_na_tela(self):
        self.app = criar(self.caminho, CAMINHO, "x" * 32, https=False)
        c = self.entrar("ana")
        campos = {
            "tomador_cnpj": "12ABC34501DE35", "tomador_nome": "Tomadora Fictícia", "tomador_simples_nacional": "não",
            "prestador_cnpj": "11222333000181", "prestador_nome": "Limpadora Fictícia", "simples_nacional": "não", "regime_especial": "não",
            "imune_ou_isento": "não", "tomador_condominio": "não", "tomador_fundo_de_investimento": "não",
            "cprb": "não", "possui_empregados": "sim", "atividade_especial": "não", "objeto": "Limpeza", "natureza_servico": "Limpeza",
            "forma_contratacao": "Cessão de mão de obra", "numero_nota": "7", "emissao": "10/12/2026", "credito_contabil": "10/12/2026",
            "valor_bruto": "10.000,00", "materiais_comprovados": "0,00", "data_pagamento": "15/01/2027", "pago_integralmente": "sim",
            "retido_irrf": "100,00", "retido_csrf": "100,00", "retido_inss": "1.100,00"}
        lote = (";".join(campos) + "\n" + ";".join(campos.values())).encode()
        self.assertEqual(self.importar(c, lote).status_code, 302)
        p = c.get("/").text
        for trecho in ("Retido a menor", "Com aviso", "código de receita pendente de confirmação", "8.335,00", "20/01/2027", "19/02/2027",
                       "ADIs 8.053 e 8.071", "Medida judicial não informada"):
            self.assertIn(trecho, p)
        self.assertNotIn("Demonstração", p)
        self.assertIn("Conferida, com aviso", c.get("/regras?em=2027-01-15").text)
        self.assertIn("locação de mão de obra", c.get("/importar").text)

    def test_demonstracao(self):
        from retencoes.demonstracao import aplicacao
        self.app = aplicacao("senha-ficticia-9", https=False)
        c = self.entrar("demo", "senha-ficticia-9")
        self.assertIn("Retido a menor", c.get("/?mes=2026-12").text)
        exemplo = c.get("/exemplo.csv").data
        self.assertEqual(self.importar(c, exemplo).status_code, 302)
        self.assertEqual(self.app.test_client().get("/saude").text, "ok")

    def test_revisao(self):
        from retencoes.revisao import aplicacao
        self.app = aplicacao("senha-ficticia-9", https=False)
        self.assertEqual(self.app.test_client().get("/consulta").headers["Location"], "/entrar")
        self.assertEqual(self.app.test_client().get("/saude").text, "ok")
        c = self.entrar("revisao", "senha-ficticia-9")
        self.assertEqual(c.get("/").headers["Location"], "/consulta")
        p = c.get("/consulta?servico=7.02&capital=3550308&periodo=2027-01-01").text
        self.assertIn("Retém 5%", p)
        self.assertIn("Versão para revisão", p)
        self.assertNotIn("Histórico", p)
        for caminho in ("/regras", "/simulador", "/auditar", "/nota-ficticia.xml"):
            self.assertEqual(c.get(caminho).status_code, 200, caminho)
        for caminho in ("/importar", "/historico", "/modelo.csv", "/memoria/1"):
            self.assertEqual(c.get(caminho).status_code, 404, caminho)

    def test_chave_fraca(self):
        with self.assertRaises(RuntimeError):
            criar(self.caminho, CAMINHO, "curta")


if __name__ == "__main__":
    unittest.main()
