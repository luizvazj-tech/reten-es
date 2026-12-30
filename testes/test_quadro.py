import re
import unittest
from datetime import date
from decimal import Decimal as D

from retencoes.consulta import REGIMES, TOMADORES, Servicos, consultar
from retencoes.iss import Iss
from retencoes.nfse import NotaIlegivel, ler
from retencoes.quadro import conferir, fechar_conta, iss_nas_capitais, periodos, quadro, valor_do_iss
from retencoes.regras import CAMINHO, Catalogo

EXEMPLO = (CAMINHO.parent / "nota-ficticia.xml").read_text(encoding="utf-8")
CAPITAIS = ("3550308", "4106902")
ABRASF = """<CompNfse xmlns="http://www.abrasf.org.br/nfse.xsd"><Nfse><InfNfse Id="1"><Numero>1</Numero><DataEmissao>2026-12-10T10:00:00</DataEmissao>
<ValoresNfse><Aliquota>5</Aliquota><ValorIss>500.00</ValorIss></ValoresNfse><PrestadorServico><Endereco><CodigoMunicipio>3518800</CodigoMunicipio></Endereco></PrestadorServico>
<DeclaracaoPrestacaoServico><InfDeclaracaoPrestacaoServico><Competencia>2026-12-10</Competencia><Servico><Valores><ValorServicos>10000.00</ValorServicos>
<ValorPis>65.00</ValorPis><ValorCofins>300.00</ValorCofins><ValorInss>1100.00</ValorInss><ValorIr>100.00</ValorIr><ValorCsll>100.00</ValorCsll></Valores>
<IssRetido>1</IssRetido><ItemListaServico>07.10</ItemListaServico><CodigoMunicipio>3550308</CodigoMunicipio></Servico>
<TomadorServico><Endereco><CodigoMunicipio>3550308</CodigoMunicipio></Endereco></TomadorServico><OptanteSimplesNacional>2</OptanteSimplesNacional>
</InfDeclaracaoPrestacaoServico></DeclaracaoPrestacaoServico></InfNfse></Nfse></CompNfse>"""


class Quadro(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cat = Catalogo.carregar()
        cls.servicos = Servicos(cls.cat)
        cls.iss = Iss(cls.servicos.codigos)

    def test_periodos(self):
        self.assertEqual(periodos(self.cat), [(date(2026, 1, 1), date(2026, 12, 31)), (date(2027, 1, 1), date(2027, 2, 28)), (date(2027, 3, 1), None)])

    def test_quadro_repete_a_consulta(self):
        """Toda combinação de prestador, tomador e forma mostra a mesma conclusão da consulta detalhada."""
        for codigo in ("7.02", "7.10", "14.01", "17.14", "4.03", "17.06", "20.02"):
            servico = self.servicos.codigos[codigo]
            for dia in ("2026-06-01", "2027-01-10", "2027-03-10"):
                hipoteses = quadro(servico, dia, self.cat)
                for tomador, nome_tomador, _ in TOMADORES:
                    for regime, nome_regime, _ in REGIMES:
                        for h, original in zip(hipoteses, consultar(servico, dia, self.cat, tomador, regime), strict=True):
                            for g, celula in zip(h["grupos"], original["linhas"][0]["celulas"], strict=True):
                                coluna = next(i for i, nomes in enumerate(g["colunas"]) if nome_tomador in nomes)
                                vista = next(celulas for nomes, celulas in g["linhas"] if nome_regime in nomes)[coluna]
                                self.assertEqual({(r["texto"], r["aliquota"]) for r in vista}, {(r["texto"], r["aliquota"]) for r in celula}, (codigo, dia, tomador, regime))
                                notas = [g["notas"][n - 1] for r in vista for n in r["notas"]]
                                for r in celula:
                                    self.assertTrue(any((n["motivos"], n["fundamento"]) == (r["motivos"], r["fundamento"]) for n in notas))

    def test_iss_nas_capitais(self):
        q = iss_nas_capitais(self.iss, "7.02", "2027-01-10")
        sp = next(l for l in q["linhas"] if l["municipio"]["uf"] == "SP")
        self.assertEqual([[c["texto"] for c in celula] for celula in sp["celulas"][0]], [["Não retém"], ["Retém"]])
        self.assertEqual((len(q["linhas"]), {len(l["celulas"]) for l in q["linhas"]}), (27, {len(q["regimes"])}))

    def r(self, texto, situacao, valor=None, aliquota=None):
        return {"texto": texto, "situacao": situacao, "valor": valor, "aliquota": aliquota, "motivos": []}

    def test_nota_que_nada_reteve(self):
        # O dever é certo, embora a alíquota venha da própria nota.
        c = conferir([valor_do_iss(self.r("Retém", "reter"), "1000.00", D("0.05"), "7.10")], D("0.00"))
        self.assertEqual((c["conclusao"], c["diferenca"]), ("Retido a menor", None))

    def test_fechamento(self):
        certo, nada = self.r("Retém", "reter", D("110.00")), self.r("Não retém", "nao_incide")
        for aberto in (self.r("Depende:", "reter", D("50.00")), self.r("Exige análise", "inconclusivo"), self.r("Retém", "reter")):
            f = fechar_conta("1000.00", [("INSS", [certo]), ("CSRF", [nada]), ("IRRF", [aberto])])
            self.assertEqual(f, {"retido": D("110.00"), "liquido": D("890.00"), "abertos": ["IRRF"]})
            self.assertEqual(conferir([aberto], D("0.00"))["conclusao"], "Em aberto")
        for informado, esperado in (("110.00", "Confere"), ("110.01", "Confere"), ("110.02", "Retido a maior"), ("109.99", "Retido a menor")):
            self.assertEqual(conferir([certo], D(informado))["conclusao"], esperado)
        self.assertEqual(conferir([nada], D("0.01"))["conclusao"], "Retido a maior")
        self.assertIsNone(conferir([certo], None))

    def test_valor_do_iss(self):
        self.assertEqual(valor_do_iss(self.r("Retém", "reter", aliquota="0.05"), "333.33", D("0.02"), "7.10")["valor"], D("16.66"))
        self.assertEqual(valor_do_iss(self.r("Retém", "reter"), "1000.00", D("0.0201"), "7.02")["valor"], D("20.10"))
        # A alíquota lida na própria nota não serve para dizer que a nota confere.
        self.assertEqual(conferir([valor_do_iss(self.r("Retém", "reter"), "1000.00", D("0.05"), "7.10")], D("50.00"))["conclusao"], "Em aberto")
        self.assertEqual(conferir([valor_do_iss(self.r("Retém", "reter", aliquota="0.05"), "1000.00", D("0.02"), "7.10")], D("20.00"))["conclusao"], "Retido a menor")
        self.assertIsNone(valor_do_iss(self.r("Retém", "reter"), "1000.00", None, "7.10")["valor"])


class LeituraDaNota(unittest.TestCase):
    def ler(self, texto):
        return ler(texto.encode("utf-8"), CAPITAIS)

    def test_leiaute_nacional(self):
        campos, recados = self.ler(EXEMPLO)
        self.assertEqual(campos, {"servico": "7.10", "valor": "10.000,00", "emissao": "2026-12-10", "retido_irrf": "100,00", "retido_csrf": "465,00", "retido_inss": "900,00",
                                  "retido_iss": "500,00", "iss_aliquota": "5", "regime": "presumido", "capital": "3550308", "local": "dentro"})
        self.assertNotIn("total de retenções", " ".join(recados))

    def test_contribuicoes_no_leiaute_anterior(self):
        antiga = EXEMPLO.replace("<tpRetPisCofins>3</tpRetPisCofins>", "<vPis>65.00</vPis><vCofins>300.00</vCofins><tpRetPisCofins>1</tpRetPisCofins>").replace("465.00", "100.00")
        self.assertEqual(self.ler(antiga)[0]["retido_csrf"], "465,00")
        proprias = EXEMPLO.replace("<tpRetPisCofins>3</tpRetPisCofins>", "<vPis>65.00</vPis><vCofins>300.00</vCofins><tpRetPisCofins>8</tpRetPisCofins>").replace("465.00", "100.00")
        self.assertEqual(self.ler(proprias)[0]["retido_csrf"], "100,00")

    def test_o_que_a_nota_nao_diz_e_avisado(self):
        campos, recados = self.ler(re.sub(r"<tribFed>.*</tribFed>", "", EXEMPLO, flags=re.S))
        self.assertEqual(campos["retido_inss"], "0,00")
        self.assertIn("não traz o campo de retenção de IRRF, CSLL, PIS e Cofins, INSS", " ".join(recados))
        self.assertIn("total de retenções da nota é R$ 1.965,00", " ".join(recados))
        campos, recados = self.ler(EXEMPLO.replace("<opSimpNac>1<", "<opSimpNac>3<"))
        self.assertNotIn("regime", campos)
        self.assertIn("Escolha o anexo", " ".join(recados))
        self.assertEqual(self.ler(EXEMPLO.replace("<opSimpNac>1<", "<opSimpNac>2<"))[0]["regime"], "mei")
        self.assertEqual(self.ler(EXEMPLO.replace("<tpRetISSQN>2<", "<tpRetISSQN>1<"))[0]["retido_iss"], "0,00")
        self.assertNotIn("capital", self.ler(EXEMPLO.replace("<endNac><cMun>3550308<", "<endNac><cMun>3518800<"))[0])

    def test_abrasf(self):
        campos, recados = self.ler(ABRASF)
        self.assertEqual(campos, {"servico": "7.10", "valor": "10.000,00", "emissao": "2026-12-10", "retido_irrf": "100,00", "retido_csrf": "465,00", "retido_inss": "1.100,00",
                                  "retido_iss": "500,00", "iss_aliquota": "5", "regime": "presumido", "capital": "3550308", "local": "fora"})
        self.assertIn("imposto do próprio prestador", " ".join(recados))
        for gravada, lida in (("0.05", "5"), ("0.025", "2,5"), ("2.5", "2,5"), ("0.5", None), ("50", None)):
            self.assertEqual(self.ler(ABRASF.replace("<Aliquota>5<", f"<Aliquota>{gravada}<"))[0].get("iss_aliquota"), lida, gravada)

    def test_o_que_muda_a_base_e_avisado(self):
        def recados(texto, *trocas):
            for de, para in trocas:
                self.assertIn(de, texto)
                texto = texto.replace(de, para, 1)
            return " ".join(self.ler(texto)[1])
        self.assertIn("desconto incondicionado de R$ 1.000,00", recados(EXEMPLO, ("<trib><tribMun>", "<vDescCondIncond><vDescIncond>1000.00</vDescIncond></vDescCondIncond><trib><tribMun>")))
        self.assertIn("dedução ou redução de R$ 4.000,00", recados(EXEMPLO, ("<trib><tribMun>", "<vDedRed><vDR>4000.00</vDR></vDedRed><trib><tribMun>")))
        self.assertIn("por percentual ou por documentos", recados(EXEMPLO, ("<trib><tribMun>", "<vDedRed><pDR>40.00</pDR></vDedRed><trib><tribMun>")))
        texto = recados(ABRASF, ("<ValorServicos>10000.00</ValorServicos>", "<ValorServicos>10000.00</ValorServicos><ValorDeducoes>4000.00</ValorDeducoes><DescontoIncondicionado>1000.00</DescontoIncondicionado><OutrasRetencoes>50.00</OutrasRetencoes>"))
        for trecho in ("desconto incondicionado de R$ 1.000,00 e dedução de R$ 4.000,00", "outras retenções de R$ 50,00"):
            self.assertIn(trecho, texto)
        self.assertNotIn("Verifique a base", recados(EXEMPLO) + recados(ABRASF))
        self.assertIn("ambiente de teste", recados(EXEMPLO))
        self.assertIn("indica como não retidas", recados(EXEMPLO, ("<tpRetPisCofins>3<", "<tpRetPisCofins>0<")))

    def test_pessoa_fisica_e_recusada(self):
        for texto, de, para in ((EXEMPLO, "<toma><CNPJ>12ABC34501DE35</CNPJ>", "<toma><CPF>00000000191</CPF>"), (EXEMPLO, "<prest><CNPJ>11222333000181</CNPJ>", "<prest><CPF>00000000191</CPF>"),
                                (EXEMPLO, "<toma><CNPJ>12ABC34501DE35</CNPJ>", "<toma><NIF>X1</NIF>"),
                                (ABRASF, "<TomadorServico>", "<TomadorServico><IdentificacaoTomador><CpfCnpj><Cpf>00000000191</Cpf></CpfCnpj></IdentificacaoTomador>")):
            self.assertIn(de, texto)
            with self.assertRaisesRegex(NotaIlegivel, "pessoa física"):
                self.ler(texto.replace(de, para, 1))

        self.assertIn("não identifica o tomador", " ".join(self.ler(re.sub("<toma>.*</toma>", "", EXEMPLO, flags=re.S))[1]))
        self.assertIn("não identifica o tomador", " ".join(self.ler(re.sub("<TomadorServico>.*</TomadorServico>", "", ABRASF, flags=re.S))[1]))

    def test_iss_duvidoso(self):
        self.assertEqual(self.ler(ABRASF.replace("</Valores>", "<ValorIssRetido>0.00</ValorIssRetido></Valores>", 1))[0]["retido_iss"], "500,00")
        for texto in (EXEMPLO.replace("<tpRetISSQN>2</tpRetISSQN>", ""), ABRASF.replace("<IssRetido>1</IssRetido>", ""), ABRASF.replace("<IssRetido>1<", "<IssRetido>true<")):
            campos, recados = self.ler(texto)
            self.assertNotIn("retido_iss", campos)
            self.assertIn("não informa com clareza se o ISS foi retido", " ".join(recados))

    def test_item_da_lista(self):
        for gravado, lido in (("07.10", "7.10"), ("7.10 / 7100", "7.10"), ("07.02.01", "7.02"), ("105", "1.05"), ("1401", "14.01"), ("10.5", ""), ("7.1", ""), ("071001", "")):
            campos, recados = self.ler(ABRASF.replace("07.10", gravado, 1))
            self.assertEqual(campos["servico"], lido, gravado)
            self.assertEqual("código do serviço não foi lido" in " ".join(recados), not lido, gravado)

    def test_recusas(self):
        bomba = '<!DOCTYPE a [<!ENTITY b "x">]>'
        for texto in ("", "%PDF-1.7", "<a>", "<a/>", bomba + "<a>&b;</a>", f"<L>{ABRASF}{ABRASF}</L>", EXEMPLO.replace("<vServ>10000.00", "<vServ>-1"), EXEMPLO.replace("<vServ>10000.00", "<vServ>NaN"),
                      EXEMPLO.replace("<vServ>10000.00", "<vServ>"), "x" * (1024 * 1024 + 1)):
            with self.subTest(texto[:40]), self.assertRaises(NotaIlegivel):
                self.ler(texto)
        with self.assertRaises(NotaIlegivel):
            ler((bomba + "<a>&b;</a>").encode("utf-16"), CAPITAIS)


if __name__ == "__main__":
    unittest.main()
