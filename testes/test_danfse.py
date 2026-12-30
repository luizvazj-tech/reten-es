"""Leitura da nota em PDF. Todas as notas são inventadas."""
import unittest
from pathlib import Path

from retencoes import danfse, nfse

DADOS = Path(__file__).parents[1] / "retencoes" / "dados"
CAPITAIS = {"3550308": "São Paulo / SP", "3304557": "Rio de Janeiro / RJ"}


def pdf(linhas):
    """PDF mínimo, escrito à mão, com os trechos (x, y, texto)."""
    fluxo = "BT /F1 8 Tf\n" + "".join(f"1 0 0 1 {x} {y} Tm ({t.replace('(', chr(92) + '(').replace(')', chr(92) + ')')}) Tj\n" for x, y, t in linhas) + "ET"
    fluxo = fluxo.encode("cp1252")
    objetos = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
               b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
               b"<</Length %d>>stream\n%s\nendstream" % (len(fluxo), fluxo), b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>"]
    saida, posicoes = b"%PDF-1.4\n", []
    for i, o in enumerate(objetos, 1):
        posicoes.append(len(saida))
        saida += b"%d 0 obj%s\nendobj\n" % (i, o)
    tabela = len(saida)
    return saida + b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % p for p in posicoes) + b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % tabela


BASE = {"Código de Tributação Nacional": "17.14.01 - Advocacia", "Valor do Serviço": "R$ 1.000,00", "Data e Hora da emissão da DPS": "05/01/2027 09:00:00",
        "Simples Nacional na Data de Competência": "Não Optante", "IRRF": "R$ 15,00", "Contribuição Previdenciária - Retida": "-",
        "Contribuições Sociais - Retidas": "R$ 46,50", "Retenção do ISSQN": "Não Retido", "ISSQN Apurado": "R$ 50,00", "Alíquota Aplicada": "5,00%",
        "Total das Retenções (ISSQN / Federais)": "R$ 61,50"}


def nota(**mudancas):
    campos = {**BASE, **{k.replace("_", " "): v for k, v in mudancas.items()}}
    linhas = [(40, 800, "TOMADOR DO SERVIÇO"), (40, 788, "Município"), (40, 778, "Rio de Janeiro - RJ"), (220, 788, "CNPJ / CPF / NIF"), (220, 778, "11.222.333/0001-81"), (40, 760, "SERVIÇO PRESTADO")]
    for i, (rotulo, valor) in enumerate(campos.items()):
        x, y = 40 + 180 * (i % 3), 740 - 30 * (i // 3)
        linhas += [(x, y, rotulo)] + ([(x, y - 10, valor)] if valor else [])
    return linhas


class LeituraDoPdf(unittest.TestCase):
    def ler(self, linhas):
        campos, recados = danfse.ler(pdf(linhas), CAPITAIS)
        return campos, " ".join(recados)

    def test_mesmos_campos_do_xml(self):
        do_pdf, _ = danfse.ler((DADOS / "nota-ficticia.pdf").read_bytes(), CAPITAIS)
        do_xml, _ = nfse.ler((DADOS / "nota-ficticia.xml").read_bytes(), CAPITAIS)
        self.assertEqual(do_pdf, do_xml)
        self.assertEqual((do_pdf["retido_inss"], do_pdf["retido_iss"], do_pdf["capital"], do_pdf["local"]), ("900,00", "500,00", "3550308", "dentro"))

    def test_outro_desenho(self):
        campos, recados = self.ler(nota())
        self.assertEqual(campos, {"servico": "17.14", "valor": "1.000,00", "emissao": "2027-01-05", "retido_irrf": "15,00", "retido_csrf": "46,50", "retido_inss": "0,00",
                                  "retido_iss": "0,00", "iss_aliquota": "5", "regime": "presumido", "capital": "3304557"})
        self.assertIn("não traz o campo de retenção de INSS", recados)
        self.assertNotIn("Confira os valores retidos", recados)

    def test_nao_lido_nunca_vira_zero(self):
        for valor in ("", "ilegível", "15.00", "R$ 1.5,00"):
            campos, recados = self.ler(nota(IRRF=valor))
            self.assertNotIn("retido_irrf", campos, valor)
            self.assertIn("Não foi possível ler a retenção de IRRF", recados)
            self.assertIn("os campos lidos somam", recados)
        linhas = [t for t in nota() if t[2] != "IRRF"]
        self.assertNotIn("retido_irrf", self.ler(linhas)[0])
        # Dois valores diferentes para o mesmo rótulo não permitem escolher um.
        self.assertNotIn("retido_irrf", self.ler(nota() + [(40, 300, "IRRF"), (40, 290, "R$ 99,00")])[0])

    def test_iss_retido_e_regimes(self):
        campos, _ = self.ler(nota(**{"Retenção_do_ISSQN": "Retido pelo Tomador", "Total_das_Retenções_(ISSQN_/_Federais)": "R$ 111,50"}))
        self.assertEqual(campos["retido_iss"], "50,00")
        self.assertIn("intermediário", self.ler(nota(**{"Retenção_do_ISSQN": "Retido pelo Intermediário"}))[1])
        for escrito, regime in (("Optante - Microempreendedor Individual (MEI)", "mei"), ("Optante - Microempresa ou Empresa de Pequeno Porte (ME/EPP)", None), ("", None)):
            self.assertEqual(self.ler(nota(**{"Simples_Nacional_na_Data_de_Competência": escrito}))[0].get("regime"), regime, escrito)

    def test_recusas(self):
        for conteudo, motivo in ((b"%PDF-1.7", "não pôde ser lido"), (pdf([]), "imagem"), (pdf([(40, 700, "NOTA FISCAL PAULISTANA"), (40, 690, "IRRF")]), "modelo nacional"),
                                 (pdf(nota() + [(400, 300, "Código de Tributação Nacional"), (400, 290, "01.01.01")]), "mais de uma nota"),
                                 (pdf(nota(**{"Valor_do_Serviço": "mil reais"})), "valor do serviço"), (b"%PDF-" + b"0" * danfse.LIMITE, "2 MB")):
            with self.assertRaises(nfse.NotaIlegivel) as e:
                danfse.ler(conteudo, CAPITAIS)
            self.assertIn(motivo, str(e.exception))

    def test_descontos_e_pessoa_fisica(self):
        self.assertIn("base de cálculo do ISS na nota é diferente", self.ler(nota(BC_ISSQN="R$ 600,00"))[1])
        self.assertIn("desconto incondicionado de R$ 100,00", self.ler(nota(Desconto_Incondicionado="R$ 100,00"))[1])
        self.assertNotIn("Verifique a base", self.ler(nota(BC_ISSQN="R$ 1.000,00", Desconto_Incondicionado="-"))[1])
        self.assertIn("O CNPJ do prestador não foi lido", self.ler(nota())[1])
        for documento in ("111.222.333-44", "AB123"):
            with self.assertRaisesRegex(nfse.NotaIlegivel, "tomador é pessoa física"):
                self.ler([(x, y, documento if t == "11.222.333/0001-81" else t) for x, y, t in nota()])
        self.assertIn("não informa com clareza se o ISS foi retido", self.ler(nota(**{"Retenção_do_ISSQN": "-"}))[1])

    def test_avisa_cancelamento(self):
        self.assertIn("cancelamento", self.ler(nota() + [(200, 400, "CANCELADA")])[1])


if __name__ == "__main__":
    unittest.main()
