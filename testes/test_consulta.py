import itertools
import json
import re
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

    def test_codigo_nao_conferido_nunca_responde(self):
        for s in self.servicos.codigos.values():
            if not s.conferido:
                self.assertEqual(consultar(s, "2027-03-10", self.cat), [])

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

    def test_mesma_resposta_da_apuracao(self):
        """A consulta coincide com a apuração de uma nota equivalente."""
        for natureza, vinculo, dia in itertools.product(self.cat.nomes_naturezas, VINCULOS, ("2026-12-10", "2027-01-10", "2027-03-10")):
            nota = apurar(operacao({
                "tomador": {"cnpj": "12ABC34501DE35", "nome": "F", "simples_nacional": False, "condominio_ou_fundo": False},
                "prestador": {"cnpj": "11222333000181", "nome": "P", "simples_nacional": False, "cprb": False, "possui_empregados": True, "regime_especial": False,
                              "imune_ou_isento": False, "sociedade_ligada": False, "servico_pessoal_dos_socios": False},
                "contrato": {"objeto": "x", "natureza_servico": natureza, "vinculo": vinculo, "atividade_especial": False, "conservacao_de_imovel": False,
                             "monitoramento_eletronico": False, "nas_dependencias_da_contratada": False, "construcao_excluida": False, "saude_em_hospital": False},
                "nota": {"numero": "1", "emissao": dia, "valor_bruto": "9000.00", "materiais_comprovados": "0.00", "credito_contabil": dia},
                "pagamento": {"data": dia, "valor": "9000.00", "outros_na_ocasiao": False}}), self.cat)
            celulas = self.linhas(natureza, dia, vinculo=vinculo, valor="9000.00", regime="presumido")["presumido"]
            self.assertEqual([(i.situacao, i.valor or None) for i in nota.itens], [(c[0]["situacao"], c[0]["valor"]) for c in celulas])


class TelaDeConsulta(test_web.Telas):
    def setUp(self):
        super().setUp()
        from retencoes.regras import CAMINHO
        from retencoes.web import criar
        self.ficticia, self.app = self.app, criar(self.caminho, CAMINHO, "x" * 32, https=False)

    def test_tela(self):
        c = self.entrar("leo")
        p = c.get("/consulta?servico=limpeza&data=2027-01-10").text
        for trecho in ("Lucro presumido ou lucro real", "Retém 4,65%", "Com aviso", "Retém 11%", "código de receita pendente"):
            self.assertIn(trecho, p)
        self.assertEqual(p.count('scope="row"'), len(REGIMES) - 1)
        self.assertIn("R$&nbsp;126,00", c.get("/consulta?servico=medicina&regime=real&data=2027-01-10&valor=8.400,00").text)
        self.assertIn("Qual destes", c.get("/consulta?servico=ensino").text + c.get("/consulta?servico=vigil").text)
        self.assertIn("Nenhum serviço encontrado", c.get("/consulta?servico=%3Cscript%3E").text)
        self.assertNotIn("<script>", c.get("/consulta?servico=%3Cscript%3E").text)

    def test_entradas_invalidas(self):
        c = self.entrar("leo")
        for q in ("data=xx", "regime=outro", "tomador=outro", "forma=outra"):
            self.assertEqual(c.get(f"/consulta?servico=limpeza&{q}").status_code, 400)
        for q in ("data=2025-01-01", "data=9999-12-31", "valor=abc", "valor=0", "valor=" + "9" * 30):
            r = c.get(f"/consulta?servico=limpeza&{q}")
            self.assertEqual((r.status_code, 'class="erro"' in r.text), (200, True), q)
        self.assertEqual(self.app.test_client().get("/consulta").status_code, 302)

    def test_na_demonstracao(self):
        self.app = self.ficticia
        c = self.entrar("leo")
        nome = re.search(r'<option value="([^"]+)">', c.get("/consulta").text.split("datalist")[1])[1]
        p = c.get("/consulta", query_string={"servico": nome, "data": "2026-12-10"}).text
        self.assertIn("Demonstração", p)
        self.assertIn('class="matriz"', p)
        self.assertNotIn("Código da LC", p)


for nome in [n for n in dir(test_web.Telas) if n.startswith("test_")]:
    setattr(TelaDeConsulta, nome, None)
del nome


if __name__ == "__main__":
    unittest.main()
