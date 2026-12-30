import json
import sqlite3
import unittest
from decimal import Decimal as D

from retencoes.armazenamento import Banco
from retencoes.auditoria import auditar
from retencoes.cadastros import operacao
from retencoes.motor import apurar
from retencoes.regras import Catalogo
from retencoes.valores import cnpj, dinheiro
from testes.apoio import A, B, catalogo, op, pendente, regra


def roda(cat, **trocas):
    return apurar(operacao(op(**trocas)), cat)


class Valores(unittest.TestCase):
    def test_cnpj(self):
        self.assertEqual(cnpj("12.ABC.345/01DE-35"), A)
        self.assertEqual(cnpj("11.222.333/0001-81"), B)
        for ruim in ("11222333000182", "12ABC34501DE36", "0" * 14, "", "1122233300018A", None):
            with self.assertRaises(ValueError):
                cnpj(ruim)

    def test_dinheiro(self):
        for ruim in (10.5, "NaN", "Infinity", "-1", "1.001", "abc", True, None):
            with self.assertRaises(ValueError):
                dinheiro(ruim)


class Cadastros(unittest.TestCase):
    def test_recusas(self):
        for trocas in (
            {"tomador__orgao_publico": True}, {"prestador__cnpj": A}, {"pagamento__valor": "999.99"},
            {"nota__valor_bruto": "0"}, {"nota__materiais_comprovados": "1000.01"}, {"contrato__vinculo": "outro"},
            {"prestador__simples_nacional": "sim"}, {"prestador__simples_nacional": 1}, {"prestador__anexo_simples": "IV"},
            {"nota__emissao": "31/12/2026"}, {"contrato__inexistente": 1},
        ):
            with self.subTest(trocas), self.assertRaises(ValueError):
                operacao(op(**trocas))


class CatalogoReal(unittest.TestCase):
    """Trava: enquanto não houver conferência, nada pode ser calculado."""

    def test_nenhuma_regra_real_calcula(self):
        cat = Catalogo.carregar()
        self.assertEqual([v.regra for v in cat.versoes], ["R1", "R2", "R3", "R4", "R5", "R6"])
        for dia in ("2026-12-31", "2027-01-01", "2027-02-28", "2027-03-01"):
            r = roda(cat, pagamento__data=dia)
            self.assertIsNone(r.liquido)
            self.assertEqual({i.situacao for i in r.itens}, {"inconclusivo"})
            self.assertTrue(all(i.valor is None for i in r.itens))

    def test_csrf_troca_de_regra_na_virada(self):
        cat = Catalogo.carregar()
        for dia, nome in (("2026-12-31", "R3"), ("2027-01-01", "R4"), ("2027-02-28", "R4"), ("2027-03-01", "R5")):
            item = roda(cat, pagamento__data=dia).itens[1]
            self.assertEqual([x["regra"] for x in item.regras], [nome])
        self.assertIn("bloqueada", roda(cat, pagamento__data="2027-01-15").itens[1].motivos[0])


class ValidacaoDeRegras(unittest.TestCase):
    def test_conferida_exige_tudo(self):
        for campo in ("fonte_oficial", "conferida_por", "conferida_em", "inicio", "criterio", "base",
                      "arredondamento", "componentes", "condicoes", "dispensas", "limite"):
            r = regra()
            del r[campo]
            with self.subTest(campo), self.assertRaises(ValueError):
                catalogo(r)

    def test_pendente_nao_aceita_aliquota(self):
        with self.assertRaises(ValueError):
            catalogo(pendente(componentes=[]))

    def test_sobreposicao_e_aliquota_absurda(self):
        with self.assertRaises(ValueError):
            catalogo(regra(), regra(versao=2, inicio="2026-06-01"))
        with self.assertRaises(ValueError):
            catalogo(regra(componentes=[{"tributo": "TX", "aliquota": "7"}]))


class Motor(unittest.TestCase):
    def test_calculo_e_registro(self):
        r = roda(catalogo(regra()))
        self.assertEqual((r.itens[0].valor, r.liquido), (D("70.00"), D("930.00")))
        reg = r.itens[0].regras[0]
        self.assertEqual((reg["regra"], reg["versao"], reg["fundamento"]), ("F1", 1, "Norma fictícia, art. 1º"))
        self.assertEqual(json.loads(reg["conteudo"])["componentes"][0]["aliquota"], "0.07")

    def test_vigencia_por_criterio(self):
        def par(criterio):
            return catalogo(regra(fim="2026-11-30", criterio=criterio),
                            regra(versao=2, inicio="2026-12-01", criterio=criterio, componentes=[{"tributo": "TX", "aliquota": "0.09"}]))
        self.assertEqual(roda(par("pagamento")).itens[0].valor, D("90.00"))
        self.assertEqual(roda(par("emissao")).itens[0].valor, D("70.00"))

    def test_lacuna_e_pendencia_nao_viram_zero(self):
        self.assertIsNone(roda(catalogo(regra(fim="2026-06-30"))).liquido)
        r = roda(catalogo(regra(), pendente(grupo="G2"), grupos=("G1", "G2")))
        self.assertEqual(r.itens[0].valor, D("70.00"))
        self.assertIsNone(r.liquido)

    def test_informacao_faltante(self):
        r = roda(catalogo(regra()), prestador__simples_nacional=None)
        self.assertEqual(r.itens[0].motivos, ("Informação faltante: se o prestador é optante pelo Simples Nacional.",))
        self.assertIsNone(r.liquido)

    def test_dispensa_nao_incidencia_conflito_e_liminar(self):
        self.assertEqual(roda(catalogo(regra()), prestador__simples_nacional=True).itens[0].situacao, "dispensado")
        self.assertEqual(roda(catalogo(regra()), contrato__natureza_servico="ficticia_b").itens[0].situacao, "nao_incide")
        self.assertIsNone(roda(catalogo(regra()), contrato__natureza_servico="ficticia-a").liquido)
        self.assertIsNone(roda(catalogo(regra(), regra("F2"))).liquido)
        self.assertIsNone(roda(catalogo(regra()), nota__medida_judicial=True).liquido)

    def test_limite_e_arredondamento(self):
        # 71,42 x 7% = 4,9994; 71,43 x 7% = 5,0001; limite fictício de 5,00
        def cat(comparar, inclusive):
            return catalogo(regra(limite={"valor": "5.00", "inclusive": inclusive, "comparar": comparar, "fundamento": "F"}))
        casos = [("71.42", "antes_de_arredondar", False, "dispensado"), ("71.42", "depois_de_arredondar", False, "reter"),
                 ("71.42", "depois_de_arredondar", True, "dispensado"), ("71.43", "antes_de_arredondar", True, "reter"),
                 ("71.43", "depois_de_arredondar", True, "dispensado")]
        for bruto, comparar, inclusive, esperado in casos:
            with self.subTest(bruto=bruto, comparar=comparar, inclusive=inclusive):
                self.assertEqual(roda(cat(comparar, inclusive), nota__valor_bruto=bruto).itens[0].situacao, esperado)

    def test_arredondamentos_componentes_e_base(self):
        for modo, esperado in (("meio_para_cima", "0.13"), ("meio_para_par", "0.12"), ("truncar", "0.12")):
            c = catalogo(regra(arredondamento=modo, componentes=[{"tributo": "TX", "aliquota": "0.125"}]))
            self.assertEqual(roda(c, nota__valor_bruto="1.00").itens[0].valor, D(esperado))
        c = catalogo(regra(base="valor_bruto_menos_materiais",
                           componentes=[{"tributo": "TX", "aliquota": "0.02"}, {"tributo": "TY", "aliquota": "0.05"}]))
        r = roda(c, nota__materiais_comprovados="400.00")
        self.assertEqual((r.itens[0].base, r.itens[0].valor, r.liquido), (D("600.00"), D("42.00"), D("958.00")))


class Auditoria(unittest.TestCase):
    def test_conclusoes(self):
        r = roda(catalogo(regra()))
        for praticado, esperado, dif in (("70.00", "confere", "0.00"), ("60.00", "retido_a_menor", "-10.00"), ("80.00", "retido_a_maior", "10.00")):
            a = auditar(r, {"G1": praticado})[0]
            self.assertEqual((a["conclusao"], a["diferenca"]), (esperado, dif))
        self.assertEqual(auditar(r, {})[0]["conclusao"], "nao_informado")
        with self.assertRaises(ValueError):
            auditar(r, {"G9": "1.00"})

    def test_pendente_nao_e_auditavel(self):
        r = roda(Catalogo.carregar())
        self.assertEqual({a["conclusao"] for a in auditar(r, {"IRRF": "0.00"})}, {"nao_auditavel"})


class Armazenamento(unittest.TestCase):
    def setUp(self):
        self.b = Banco(":memory:")
        self.addCleanup(self.b.fechar)
        self.um, self.dois = self.b.criar_escritorio("Um"), self.b.criar_escritorio("Dois")

    def test_separacao_entre_escritorios(self):
        n, _ = self.b.escritorio(self.um, "ana").apurar(op(), catalogo(regra()))
        self.assertEqual(self.b.escritorio(self.um, "ana").consultar(n)["resultado"]["liquido"], "930.00")
        outro = self.b.escritorio(self.dois, "bia")
        with self.assertRaises(LookupError):
            outro.consultar(n)
        self.assertEqual([a[2] for a in outro.acessos()], ["consulta_negada"])
        with self.assertRaises(PermissionError):
            self.b.escritorio(99, "ana")
        with self.assertRaises(PermissionError):
            self.b.escritorio(self.um, "")

    def test_historico_inalteravel(self):
        self.b.escritorio(self.um, "ana").apurar(op(), catalogo(regra()))
        for comando in ("UPDATE apuracao SET resultado='{}'", "DELETE FROM apuracao", "UPDATE acesso SET por='x'", "DELETE FROM acesso"):
            with self.subTest(comando), self.assertRaises(sqlite3.IntegrityError):
                self.b._c.execute(comando)


if __name__ == "__main__":
    unittest.main()
