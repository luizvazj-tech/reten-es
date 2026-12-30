import copy
import json
import tempfile
import unittest
from pathlib import Path

from retencoes.consulta import Servicos
from retencoes.iss import DADOS, Iss
from retencoes.regras import Catalogo

SP, PALMAS, SALVADOR, CUIABA, CURITIBA, ARACAJU = "3550308", "1721000", "2927408", "5103403", "4106902", "2800308"


class RetencaoIss(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.codigos = Servicos(Catalogo.carregar()).codigos
        cls.iss = Iss(cls.codigos)

    def r(self, codigo, ibge, regime="presumido", local="dentro", tomador="comum", dia="2027-01-10"):
        (linha,) = self.iss.consultar(codigo, ibge, dia, tomador, regime, local)["linhas"]
        return linha["celulas"][0]

    def resumo(self, *a, **k):
        return [(x["texto"], x["aliquota"]) for x in self.r(*a, **k)]

    def test_todas_as_capitais(self):
        self.assertEqual(len(self.iss.municipios), 27)
        self.assertEqual(len({m["uf"] for m in self.iss.municipios.values()}), 27)

    def test_sao_paulo(self):
        self.assertEqual(self.resumo("7.02", SP), [("Não retém", None)])
        self.assertEqual(self.resumo("7.02", SP, local="fora"), [("Retém", "0.05")])
        self.assertEqual(self.resumo("11.02", SP), [("Retém", "0.02")])
        self.assertEqual(self.resumo("1.05", SP), [("Retém", "0.029")])
        self.assertEqual(self.resumo("1.05", SP, local="fora"), [("Não retém", None)])
        # Sem regra geral, a dúvida é dita, e as hipóteses por tomador aparecem.
        (x,) = self.r("17.19", SP)
        self.assertEqual(x["texto"], "Exige análise")
        self.assertIn("se o tomador for: bancos", x["outras"][0])

    def test_regime_do_prestador(self):
        (x,) = self.r("7.02", SP, "simples", "fora")
        self.assertEqual((x["texto"], x["aliquota"]), ("Retém", None))
        self.assertIn("Alíquota efetiva", x["motivos"][0])
        self.assertIn("valor fixo", x["motivos"][1])
        # LC 123, art. 21, § 4º: optante só sofre retenção nas hipóteses do art. 3º da LC 116.
        self.assertEqual(self.resumo("1.05", SP, "simples"), [("Exige análise", None)])
        self.assertEqual(self.resumo("7.02", SP, "imune", "fora"), [("Exige análise", None)])
        for ibge in self.iss.municipios:
            for codigo in ("7.02", "1.05"):
                self.assertEqual(self.resumo(codigo, ibge, "mei"), [("Não retém", None)])

    def test_tomador(self):
        self.assertEqual(self.resumo("7.02", SP, local="fora", tomador="condominio"), [("Retém", "0.05")])
        self.assertEqual(self.resumo("7.02", SP, local="fora", tomador="fundo"), [("Exige análise", None)])
        # Regra só para órgão público não vira resposta do tomador privado.
        (x,) = self.r("7.02", CURITIBA)
        self.assertEqual(x["texto"], "Não conferido")
        self.assertTrue(any("direito público" in o for o in x["outras"]))

    def test_nao_conferido_nunca_vira_dispensa_nem_retencao(self):
        for ibge, m in self.iss.municipios.items():
            if m["situacao"] == "conferida":
                continue
            for codigo in self.codigos:
                no_prestador = codigo in self.iss.do_prestador
                for linha in self.iss.consultar(codigo, ibge, "2027-01-10")["linhas"]:
                    if linha["nome"] == "MEI":
                        continue
                    for fora, celula in enumerate(linha["celulas"]):
                        textos = {x["texto"] for x in celula}
                        if fora and no_prestador:
                            self.assertLessEqual(textos, {"Não retém", "Não conferido"})
                            self.assertIn("LC 116/2003, art", celula[0]["fundamento"])
                        else:
                            self.assertEqual(textos, {"Não conferido"}, (ibge, codigo))
        self.assertIn("5%", self.r("7.02", PALMAS)[0]["motivos"][0])
        self.assertIn("não pôde ser lida", self.r("7.02", SALVADOR)[0]["motivos"][0])
        self.assertEqual(self.resumo("17.19", CUIABA), [("Exige análise", None)])

    def test_toda_regra_do_codigo_aparece(self):
        """Nenhuma regra municipal aplicável some da resposta quando o imposto é da capital."""
        for ibge, m in self.iss.municipios.items():
            if m["situacao"] == "nao_conferida":
                continue
            for codigo in self.codigos:
                for local, fora in (("dentro", False), ("fora", True)):
                    if fora and codigo in self.iss.do_prestador:
                        continue
                    celula = self.r(codigo, ibge, local=local)
                    visto = " ".join([x["fundamento"] for x in celula] + [o for x in celula for o in x["outras"]])
                    for r in m["regras"]:
                        if (r["codigos"] == "todos" or codigo in r["codigos"]) and r["prestador_de_fora"] in (None, fora):
                            self.assertIn(r["fundamento"], visto, (ibge, codigo, local))

    def test_vigencia(self):
        self.assertEqual(self.resumo("7.02", "1302603", dia="2026-01-10"), [("Retém", "0.05")])
        self.assertEqual(self.resumo("7.02", "1302603", dia="2022-03-31"), [("Não conferido", None)])

    def test_condominio_com_regra_propria(self):
        for ibge in ("1302603", "4314902"):
            for codigo in ("7.02", "17.19"):
                (x,) = self.r(codigo, ibge, tomador="condominio")
                self.assertEqual((x["texto"], x["aliquota"]), ("Retém", None), (ibge, codigo))
            self.assertEqual(self.resumo("17.19", ibge), [("Exige análise", None)])
            self.assertEqual(self.resumo("17.19", ibge, tomador="fundo"), [("Exige análise", None)])
            self.assertEqual(self.resumo("17.19", ibge, tomador="condominio", local="fora"), [("Não retém", None)])

    def test_porto_alegre_servicos_excluidos(self):
        excluidos = ("4.22", "4.23", "5.09", "6.01", "6.02", "15.01", "15.09", "21.01", "22.01")
        for codigo in excluidos:
            for tomador in ("comum", "simples", "condominio", "fundo"):
                for regime in ("presumido", "simples"):
                    for local in ("dentro", "fora"):
                        self.assertEqual(self.resumo(codigo, "4314902", regime, local, tomador), [("Não retém", None)], (codigo, tomador, regime, local))
        self.assertIn("DETRAN", str(self.r("21.01", "4314902", tomador="condominio")))
        self.assertIn("administradora", str(self.r("17.12", "4314902", tomador="condominio")))

    def test_inscricao_no_distrito_federal(self):
        self.assertEqual(self.resumo("11.02", "5300108"), [("Não retém", None)])
        (x,) = self.r("11.02", "5300108", local="fora")
        self.assertEqual((x["texto"], x["aliquota"]), ("Depende:", "0.05"))
        self.assertIn("não for inscrito no CF/DF", x["motivos"][0])

    def test_adi_5835(self):
        for ibge in self.iss.municipios:
            for codigo in ("4.22", "4.23", "5.09", "10.04", "15.01", "15.09"):
                textos = {x["texto"] for x in self.r(codigo, ibge, local="fora")}
                # A lei de Belém, ainda não confirmada, manda reter: o conflito é mostrado, e não resolvido.
                self.assertLessEqual(textos, {"Não retém", "Não conferido"} if ibge == "1501402" else {"Não retém"}, (ibge, codigo))
        self.assertIn("ADI 5.835", self.r("15.09", SP, local="fora")[0]["fundamento"])
        self.assertNotIn("ADI", self.r("10.04", SP, local="fora")[0]["fundamento"])

    def test_a_partir_de_2029(self):
        for ibge in self.iss.municipios:
            for regime in ("presumido", "simples", "mei", "imune"):
                for local in ("dentro", "fora"):
                    self.assertEqual(self.resumo("7.02", ibge, regime, local, dia="2029-01-01"), [("Não conferido", None)])
        self.assertEqual(self.resumo("7.02", SP, local="fora", dia="2028-12-31"), [("Retém", "0.05")])

    def test_tabela_invalida(self):
        base = json.loads(DADOS.read_text(encoding="utf-8"))

        def estraga(f):
            d = copy.deepcopy(base)
            f(d["municipios"])
            p = Path(tempfile.mkdtemp()) / "iss.json"
            p.write_text(json.dumps(d), encoding="utf-8")
            with self.assertRaises(ValueError):
                Iss(self.codigos, p)
        estraga(lambda m: m[0]["regras"][0].update(codigos=["99.99"]))
        estraga(lambda m: m[0]["regras"][0].update(resultado="talvez"))
        estraga(lambda m: m.append(m[0]))
        estraga(lambda m: next(x for x in m if x["ibge"] == PALMAS)["regras"][0].update(confirmado=True))
