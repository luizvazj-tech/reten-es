import json
import sqlite3
import unittest
from decimal import Decimal as D

from retencoes.armazenamento import Banco
from retencoes.auditoria import auditar
from retencoes.cadastros import operacao
from retencoes.motor import apurar
from retencoes.regras import Catalogo
from retencoes.prazos import dia_20_do_mes_seguinte
from retencoes.valores import cnpj, data, dinheiro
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
            {"nota__emissao": "31/12/2026"}, {"nota__emissao": "0001-12-10"}, {"pagamento__data": "9999-12-15"}, {"nota__credito_contabil": "2100-01-01"},
            {"nota__valor_bruto": "9" * 30 + ".00"}, {"nota__valor_bruto": "1000000000000.00"}, {"contrato__inexistente": 1},
        ):
            with self.subTest(trocas), self.assertRaises(ValueError):
                operacao(op(**trocas))


class CatalogoReal(unittest.TestCase):
    """Exemplos do documento-base e casos de fronteira do parecer de 30/12/2026."""

    @classmethod
    def setUpClass(cls):
        cls.cat = Catalogo.carregar()

    BASE = dict(
        tomador__simples_nacional=False, prestador__simples_nacional=False, prestador__regime_especial=False,
        prestador__sociedade_ligada=False, prestador__imune_ou_isento=False, tomador__condominio=False, tomador__fundo_de_investimento=False,
        contrato__conservacao_de_imovel=False, prestador__cprb=False, contrato__monitoramento_eletronico=False,
        contrato__nas_dependencias_da_contratada=False, contrato__construcao_excluida=False, contrato__saude_em_hospital=False, contrato__incorporado_ao_imovel=False,
        prestador__servico_pessoal_dos_socios=False, prestador__possui_empregados=True,
        contrato__natureza_servico="consultoria", contrato__atividade_especial=False, nota__materiais_comprovados="0.00",
        nota__valor_bruto="10000.00", nota__emissao="2026-12-10", nota__credito_contabil="2026-12-10", pagamento__data="2026-12-15")

    def nota(self, **trocas):
        return roda(self.cat, **{**self.BASE, **trocas})

    def valores(self, r):
        return [i.valor for i in r.itens]

    def test_exemplos_do_documento(self):
        r = self.nota()
        self.assertEqual((self.valores(r), r.liquido), ([D("150"), D("465"), D("0")], D("9385.00")))
        marco = dict(nota__emissao="2027-03-02", nota__credito_contabil="2027-03-02", pagamento__data="2027-03-10")
        r = self.nota(**marco)
        self.assertEqual((self.valores(r), r.liquido), ([D("150"), D("100"), D("0")], D("9750.00")))
        self.assertEqual([i.vencimento for i in r.itens], ["2027-04-20", "2027-04-20", None])
        r = self.nota(contrato__natureza_servico="Limpeza", contrato__vinculo="cessao_de_mao_de_obra")
        self.assertEqual((self.valores(r), r.liquido), ([D("100"), D("465"), D("1100")], D("8335.00")))
        self.assertEqual({i.vencimento for i in r.itens}, {"2027-01-20"})

    def test_tres_criterios_de_data_e_r4(self):
        r = self.nota(contrato__natureza_servico="vigilância", contrato__vinculo="cessao_de_mao_de_obra", pagamento__data="2027-01-15")
        irrf, csrf, inss = r.itens
        self.assertEqual([i.vencimento for i in r.itens], ["2027-01-20", "2027-02-19", "2027-01-20"])
        self.assertEqual((irrf.regras[0]["regra"], irrf.regras[0]["versao"]), ("R2", 1))
        self.assertEqual((csrf.regras[0]["regra"], csrf.valor), ("R4", D("465.00")))
        self.assertIn("interpretação", csrf.aviso)
        self.assertTrue(all(c["codigo_receita"] is None and c["codigo_pendente"] for c in csrf.componentes))
        self.assertEqual(inss.valor, D("1100.00"))

    def test_viradas_de_vigencia(self):
        for dia, nome, valor in (("2026-12-31", "R3", "465"), ("2027-01-01", "R4", "465"), ("2027-02-28", "R4", "465"), ("2027-03-01", "R5", "100")):
            item = self.nota(pagamento__data=dia, prestador__declaracao_simples_valida=True).itens[1]
            self.assertEqual((item.regras[0]["regra"], item.valor), (nome, D(valor)))

    def limpeza(self, bruto, **t):
        return self.nota(nota__valor_bruto=bruto, pagamento__outros_na_ocasiao=False, contrato__natureza_servico="limpeza",
                         contrato__vinculo="cessao_de_mao_de_obra", **t)

    def test_truncamento_e_limite_de_dez_reais(self):
        # 11% de 918,18 = 100,9998: exemplo da Receita (EFD-Reinf, 7.9).
        self.assertEqual(self.limpeza("918.18").itens[2].valor, D("100.99"))
        profissional = lambda bruto: self.nota(nota__valor_bruto=bruto, pagamento__outros_na_ocasiao=False).itens[0]
        for item, situacao, valor in (
            (profissional("667.33"), "dispensado", "0"), (profissional("667.34"), "reter", "10.01"),
            (self.limpeza("1000.99").itens[0], "dispensado", "0"), (self.limpeza("1001.00").itens[0], "reter", "10.01"),
            (self.limpeza("215.26").itens[1], "dispensado", "0"), (self.limpeza("215.27").itens[1], "reter", "10.01"),
            (self.limpeza("90.90").itens[2], "dispensado", "0"), (self.limpeza("90.91").itens[2], "reter", "10.00"),
        ):
            self.assertEqual((item.situacao, item.valor), (situacao, D(valor)))

    def test_irrf_soma_o_dia(self):
        for outros, esperado in ((None, "dado"), (True, "analise"), (False, None)):
            self.assertEqual(self.nota(nota__valor_bruto="666.66", pagamento__outros_na_ocasiao=outros).itens[0].causa, esperado)

    def com_destaque(self, bruto, destaque, **t):
        dados = self.limpeza_dados(bruto, **t)
        resultado = apurar(operacao(dados), self.cat, {"INSS": destaque})
        return resultado, auditar(resultado, {"INSS": destaque})[2]

    def limpeza_dados(self, bruto, **t):
        return op(**{**self.BASE, "nota__valor_bruto": bruto, "contrato__natureza_servico": "limpeza",
                     "contrato__vinculo": "cessao_de_mao_de_obra", "pagamento__outros_na_ocasiao": False, **t})

    def test_tolerancia_de_um_centavo(self):
        for destaque, valor, conclusao in (("100.99", "100.99", "confere"), ("101.00", "101.00", "confere"),
                                           ("101.01", "100.99", "retido_a_maior"), ("100.98", "100.99", "retido_a_menor")):
            r, achado = self.com_destaque("918.18", destaque)
            self.assertEqual((r.itens[2].valor, achado["conclusao"]), (D(valor), conclusao))
            self.assertEqual(r.liquido, D("918.18") - sum(i.valor for i in r.itens))
        # Contribuições: o centavo adotado também fecha com os componentes.
        r = apurar(operacao(self.limpeza_dados("918.18")), self.cat, {"CSRF": "42.70"})
        self.assertEqual((r.itens[1].valor, sum(D(c["valor"]) for c in r.itens[1].componentes)), (D("42.70"), D("42.70")))

    def test_inss_pequeno_destacado(self):
        r, achado = self.com_destaque("50.00", "5.50")
        self.assertEqual((r.itens[2].situacao, achado["conclusao"]), ("dispensado", "retido_a_maior"))
        self.assertIn("DARF", r.itens[2].aviso)
        self.assertEqual(self.com_destaque("50.00", "0.00")[0].itens[2].aviso, "")
        # Calculado 9,99 e destacado 10,00: a nota ultrapassa a dispensa.
        self.assertEqual(self.com_destaque("90.90", "10.00")[0].itens[2].causa, "analise")

    def test_simples_nacional(self):
        sit = lambda r: [i.situacao for i in r.itens]
        ano27 = dict(nota__emissao="2027-03-02", nota__credito_contabil="2027-03-02", pagamento__data="2027-03-10",
                     contrato__natureza_servico="limpeza", contrato__vinculo="cessao_de_mao_de_obra")
        # Tomador do Simples não retém IR e CSLL, mas retém INSS.
        self.assertEqual(sit(self.nota(**ano27, tomador__simples_nacional=True)), ["dispensado", "dispensado", "reter"])
        prest = dict(**ano27, prestador__simples_nacional=True)
        self.assertEqual(sit(self.nota(**prest, prestador__declaracao_simples_valida=True, prestador__anexo_simples="IV")), ["dispensado", "dispensado", "reter"])
        self.assertEqual(sit(self.nota(**prest, prestador__declaracao_simples_valida=True, prestador__anexo_simples="III")), ["dispensado"] * 3)
        self.assertEqual(sit(self.nota(**prest, prestador__declaracao_simples_valida=False)), ["inconclusivo"] * 3)
        # 2026: prestador optante dispensado; tomador optante retém IRRF, mas não as contribuições.
        for natureza, valor in (("consultoria", "150"), ("limpeza", "100")):
            t = dict(contrato__natureza_servico=natureza, contrato__vinculo="sem_cessao")
            self.assertEqual(sit(self.nota(**t, prestador__simples_nacional=True))[:2], ["dispensado", "dispensado"])
            r = self.nota(**t, tomador__simples_nacional=True)
            self.assertEqual((sit(r)[:2], r.itens[0].valor), (["reter", "dispensado"], D(valor)))
        # A data que decide é a do fato gerador: crédito em dezembro, pagamento em janeiro.
        self.assertEqual(sit(self.nota(tomador__simples_nacional=True, pagamento__data="2027-01-05"))[0], "reter")
        self.assertEqual(sit(self.nota(tomador__simples_nacional=True, nota__credito_contabil="2027-01-05", pagamento__data="2027-01-05"))[0], "dispensado")

    def test_hipoteses_que_exigem_analise(self):
        for posicao, t in (
            (0, dict(prestador__sociedade_ligada=True)), (0, dict(prestador__regime_especial=True)), (1, dict(prestador__regime_especial=True)),
            (2, dict(contrato__vinculo="cessao_de_mao_de_obra")),
            (2, dict(contrato__natureza_servico="construção civil", contrato__vinculo="empreitada")),
            (2, dict(contrato__natureza_servico="limpeza", contrato__vinculo="empreitada", contrato__atividade_especial=True)),
            (2, dict(contrato__natureza_servico="limpeza", contrato__vinculo="empreitada", prestador__cprb=True)),
            (2, dict(contrato__natureza_servico="limpeza", contrato__vinculo="empreitada", prestador__possui_empregados=False)),
            (2, dict(contrato__natureza_servico="limpeza", contrato__vinculo="empreitada", nota__materiais_comprovados="1.00")),
        ):
            with self.subTest(t):
                item = self.nota(**t).itens[posicao]
                self.assertEqual((item.situacao, item.causa), ("inconclusivo", "analise"))

    def test_construcao_e_manutencao(self):
        obra = lambda v: self.nota(contrato__natureza_servico="construção civil", contrato__vinculo=v)
        self.assertEqual(self.valores(obra("empreitada_parcial")), [D("0"), D("0"), D("1100")])
        self.assertEqual(self.valores(obra("empreitada_total")), [D("0")] * 3)
        self.assertEqual(self.valores(self.nota(contrato__natureza_servico="manutenção")), [D("0"), D("465"), D("0")])

    def test_manutencao_em_2027(self):
        for natureza in ("manutenção",):
            for credito, regra_, valor in (("2026-12-31", None, "0"), ("2027-01-01", "R2-M", "100")):
                item = self.nota(contrato__natureza_servico=natureza, nota__credito_contabil=credito, pagamento__data="2027-01-05").itens[0]
                self.assertEqual(item.valor, D(valor))
                if regra_:
                    self.assertEqual(item.regras[0]["regra"], regra_)
                    self.assertIn("legalidade", item.aviso)
                    self.assertTrue(item.componentes[0]["codigo_pendente"])
        r = self.nota(contrato__natureza_servico="manutenção", contrato__vinculo="cessao_de_mao_de_obra", nota__credito_contabil="2027-01-05", pagamento__data="2027-01-05")
        self.assertEqual(self.valores(r), [D("100"), D("465"), D("1100")])

    def test_transporte_de_valores_desde_2026(self):
        for credito, versao in (("2026-12-10", 1), ("2027-01-05", 2)):
            item = self.nota(contrato__natureza_servico="transporte de valores", nota__credito_contabil=credito, pagamento__data="2027-01-05").itens[0]
            self.assertEqual((item.valor, item.aviso, item.regras[0]["regra"], item.regras[0]["versao"]), (D("100"), item.aviso, "R2-T", versao))
            self.assertEqual((item.componentes[0]["codigo_receita"], bool(item.aviso)), (("1708", False) if versao == 1 else (None, True)))

    def test_manutencao_em_2026_e_conserto_isolado(self):
        m = dict(contrato__natureza_servico="manutenção")
        self.assertEqual(self.nota(**m).itens[0].situacao, "nao_incide")
        self.assertEqual(self.nota(**m, contrato__conservacao_de_imovel=None).itens[0].causa, "dado")
        self.assertEqual(self.nota(**m, contrato__conservacao_de_imovel=True).itens[0].causa, "analise")
        # Crédito em dezembro e pagamento em janeiro: vale a hipótese de 2026.
        self.assertEqual(self.nota(**m, contrato__conservacao_de_imovel=True, pagamento__data="2027-01-05").itens[0].causa, "analise")
        i = dict(contrato__natureza_servico="conserto isolado", contrato__vinculo="sem_cessao")
        self.assertEqual(self.valores(self.nota(**i)), [D("0")] * 3)
        r = self.nota(**i, nota__credito_contabil="2027-03-05", pagamento__data="2027-03-05")
        self.assertEqual(self.valores(r), [D("0")] * 3)
        self.assertEqual(self.nota(**{**i, "contrato__vinculo": "cessao_de_mao_de_obra"}, nota__credito_contabil="2027-03-05", pagamento__data="2027-03-05").itens[0].causa, "analise")

    def test_imunes_isentas_e_tomador_condominio(self):
        imune = dict(prestador__imune_ou_isento=True)
        r = self.nota(**imune)
        self.assertEqual((r.itens[0].situacao, r.itens[1].causa), ("dispensado", "analise"))
        self.assertEqual(self.nota(**imune, contrato__natureza_servico="limpeza").itens[0].causa, "analise")
        self.assertEqual(self.nota(**imune, nota__credito_contabil="2027-01-05", pagamento__data="2027-01-05").itens[0].causa, "analise")
        r = self.nota(tomador__condominio=True)
        self.assertEqual((r.itens[0].causa, r.itens[1].valor), ("analise", D("465")))

    def test_tomador_fundo_de_investimento(self):
        fundo = dict(tomador__condominio=False, tomador__fundo_de_investimento=True)
        for dia, irrf, csrf in (("2026-12-10", self.ANALISE, self.ANALISE), ("2027-02-10", ("dispensado", None), self.ANALISE), ("2027-03-10", ("dispensado", None), ("dispensado", None))):
            datas = dict(nota__emissao=dia, nota__credito_contabil=dia, pagamento__data=dia)
            for natureza in ("consultoria", "limpeza", "vigilância", "transporte de valores"):
                self.itens_iguais(0, irrf, **fundo, **datas, contrato__natureza_servico=natureza)
                self.itens_iguais(1, csrf, **fundo, **datas, contrato__natureza_servico=natureza)
        with self.assertRaises(ValueError):
            self.nota(tomador__condominio=True, tomador__fundo_de_investimento=True)

    def test_limite_das_contribuicoes_nao_agrega_o_dia(self):
        for outros in (None, True, False):
            r = self.nota(nota__valor_bruto="215.05", pagamento__outros_na_ocasiao=outros)
            self.assertEqual(r.itens[1].situacao, "dispensado")

    def itens_iguais(self, posicao, esperado, **t):
        item = self.nota(**t).itens[posicao]
        self.assertEqual((item.situacao, item.causa), esperado, t)
        return item

    ANALISE, DADO = ("inconclusivo", "analise"), ("inconclusivo", "dado")

    def test_laudo_1_inss_de_imune_e_cooperativa(self):
        for natureza, vinculo in (("limpeza", "empreitada"), ("construção civil", "subempreitada"), ("medicina", "cessao_de_mao_de_obra")):
            for campo in ("prestador__imune_ou_isento", "prestador__regime_especial"):
                t = dict(contrato__natureza_servico=natureza, contrato__vinculo=vinculo)
                self.itens_iguais(2, self.ANALISE, **t, **{campo: True})
                self.itens_iguais(2, self.DADO, **t, **{campo: None})
                self.itens_iguais(2, ("reter", None), **t)

    def test_laudo_4_locacao_de_mao_de_obra_nunca_e_zero_no_inss(self):
        for vinculo in (None, "empreitada", "sem_cessao", "cessao_de_mao_de_obra", "empreitada_total"):
            self.itens_iguais(2, self.ANALISE, contrato__natureza_servico="locação de mão de obra", contrato__vinculo=vinculo)

    def test_laudo_5_exclusoes_do_inss(self):
        for natureza in ("vigilância", "segurança"):
            t = dict(contrato__natureza_servico=natureza, contrato__vinculo="empreitada")
            self.itens_iguais(2, self.ANALISE, **t, contrato__monitoramento_eletronico=True)
            self.itens_iguais(2, self.DADO, **t, contrato__monitoramento_eletronico=None)
        limpeza = dict(contrato__natureza_servico="limpeza", contrato__monitoramento_eletronico=None)
        self.itens_iguais(2, ("reter", None), **limpeza, contrato__vinculo="empreitada")
        self.itens_iguais(2, ("dispensado", None), **limpeza, contrato__vinculo="empreitada", contrato__nas_dependencias_da_contratada=True)
        self.itens_iguais(2, self.DADO, **limpeza, contrato__vinculo="empreitada", contrato__nas_dependencias_da_contratada=None)
        self.itens_iguais(2, ("reter", None), **limpeza, contrato__vinculo="cessao_de_mao_de_obra", contrato__nas_dependencias_da_contratada=None)
        obra = dict(contrato__natureza_servico="construção civil", contrato__vinculo="empreitada_parcial")
        self.itens_iguais(2, self.ANALISE, **obra, contrato__construcao_excluida=True)
        self.itens_iguais(2, self.DADO, **obra, contrato__construcao_excluida=None)
        for natureza in ("ensino e treinamento", "medicina"):
            aula = dict(contrato__natureza_servico=natureza, contrato__vinculo="cessao_de_mao_de_obra")
            self.itens_iguais(2, self.ANALISE, **aula, prestador__servico_pessoal_dos_socios=True)
            self.itens_iguais(2, self.DADO, **aula, prestador__servico_pessoal_dos_socios=None)

    def test_inss_de_transporte_de_valores_e_de_bem_incorporado(self):
        for vinculo in ("cessao_de_mao_de_obra", "empreitada", "empreitada_total"):
            item = self.itens_iguais(2, ("reter", None), contrato__natureza_servico="transporte de valores", contrato__vinculo=vinculo)
            self.assertEqual((item.valor, item.regras[0]["regra"]), (D("1100"), "R6-T"))
            self.assertIn("VERIFICAR FONTE OFICIAL", item.aviso)
        self.itens_iguais(2, ("nao_incide", None), contrato__natureza_servico="transporte de valores", contrato__vinculo="sem_cessao")
        for natureza in ("manutenção", "conserto isolado"):
            t = dict(contrato__natureza_servico=natureza, contrato__vinculo="empreitada_parcial")
            self.itens_iguais(2, ("nao_incide", None), **t)
            self.itens_iguais(2, self.ANALISE, **t, contrato__incorporado_ao_imovel=True)
            self.itens_iguais(2, self.DADO, **t, contrato__incorporado_ao_imovel=None)
            self.itens_iguais(2, self.ANALISE, **t, contrato__conservacao_de_imovel=True)
            self.itens_iguais(2, self.DADO, **t, contrato__conservacao_de_imovel=None)
            self.itens_iguais(2, ("nao_incide", None), contrato__natureza_servico=natureza, contrato__vinculo="sem_cessao", contrato__incorporado_ao_imovel=None)

    def test_laudo_6_saude_em_hospital(self):
        for dia in ("2026-12-10", "2027-01-10", "2027-03-10"):
            datas = dict(nota__emissao=dia, nota__credito_contabil=dia, pagamento__data=dia)
            for natureza in ("medicina", "fisioterapia", "análise clínica laboratorial", "radiologia e radioterapia"):
                for posicao in (0, 1):
                    self.itens_iguais(posicao, self.ANALISE, **datas, contrato__natureza_servico=natureza, contrato__saude_em_hospital=True)
                    self.itens_iguais(posicao, self.DADO, **datas, contrato__natureza_servico=natureza, contrato__saude_em_hospital=None)
                    self.itens_iguais(posicao, ("reter", None), **datas, contrato__natureza_servico=natureza)
            self.itens_iguais(0, ("reter", None), **datas, contrato__saude_em_hospital=None)

    def test_ressalvas_do_laudo(self):
        marco = dict(nota__emissao="2027-03-02", nota__credito_contabil="2027-03-02", pagamento__data="2027-03-10")
        self.assertIn("referendo", self.nota(**marco).itens[1].aviso)
        item = self.nota(**marco, contrato__natureza_servico="vigilância", contrato__vinculo="sem_cessao").itens[0]
        self.assertEqual((item.valor, item.regras[0]["regra"], item.componentes[0]["codigo_pendente"]), (D("100"), "R2-V", True))
        item = self.nota(**marco, contrato__natureza_servico="limpeza", contrato__vinculo="empreitada").itens[0]
        self.assertEqual((item.componentes[0]["codigo_receita"], item.aviso), ("1708", ""))
        for declaracao, avisa in ((None, True), (False, True), (True, False)):
            item = self.nota(prestador__simples_nacional=True, prestador__declaracao_simples_valida=declaracao).itens[1]
            self.assertEqual((item.situacao, "459/2004" in item.aviso), ("dispensado", avisa))
        self.assertIn("anterior à emissão", self.nota(nota__credito_contabil="2026-11-01").itens[0].aviso)

    def test_dado_ausente_nunca_vira_zero(self):
        for campo, posicao in (("nota__credito_contabil", 0), ("prestador__simples_nacional", 1), ("contrato__vinculo", 2),
                               ("prestador__regime_especial", 1), ("prestador__imune_ou_isento", 0), ("tomador__condominio", 0), ("tomador__fundo_de_investimento", 1), ("prestador__sociedade_ligada", 0)):
            t = {campo: None}
            if campo == "contrato__vinculo":
                t["contrato__natureza_servico"] = "limpeza"
            with self.subTest(campo):
                self.assertEqual(self.nota(**t).itens[posicao].causa, "dado")
        self.assertIsNone(self.nota(contrato__natureza_servico="publicidade").liquido)
        self.assertIsNone(self.nota(nota__emissao="2025-12-10").liquido)

    def test_soma_dos_componentes_fecha(self):
        for centavos in range(21600, 23600, 7):
            item = self.nota(nota__valor_bruto=f"{centavos / 100:.2f}").itens[1]
            self.assertEqual(sum(D(c["valor"]) for c in item.componentes), item.valor)
            self.assertTrue(0 <= D(centavos) / 100 * D("0.0465") - item.valor < D("0.01"))


class Prazos(unittest.TestCase):
    def test_antecipacao(self):
        for fato, esperado in (("2026-12-31", "2027-01-20"), ("2027-01-15", "2027-02-19"), ("2027-05-31", "2027-06-18"),
                               ("2026-10-01", "2026-11-19"), ("2028-03-05", "2028-04-20"), ("2030-03-01", "2030-04-18")):
            self.assertEqual(dia_20_do_mes_seguinte(data(fato)).isoformat(), esperado)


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
        r = roda(catalogo(pendente()))
        self.assertEqual(auditar(r, {"G1": "0.00"})[0]["conclusao"], "nao_auditavel")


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
        for comando in ("UPDATE apuracao SET resultado='{}'", "DELETE FROM apuracao", "UPDATE acesso SET por='x'", "DELETE FROM acesso",
                        "INSERT OR REPLACE INTO apuracao SELECT id, escritorio_id, chave, dia, mes, feita_em, 'x', operacao, praticado, resultado, auditoria FROM apuracao",
                        "INSERT OR REPLACE INTO acesso SELECT id, escritorio_id, em, 'x', acao, apuracao_id FROM acesso"):
            with self.subTest(comando), self.assertRaises(sqlite3.IntegrityError):
                self.b._c.execute(comando)


class SomaDoDia(unittest.TestCase):
    """Laudo, falhas 2 e 3: IRRF somado no dia e identidade da nota."""

    def setUp(self):
        self.cat = Catalogo.carregar()
        b = Banco(":memory:")
        self.addCleanup(b.fechar)
        self.s = b.escritorio(b.criar_escritorio("Um"), "ana")
        self.outro = b.escritorio(b.criar_escritorio("Dois"), "bia")

    def nota(self, numero, bruto="600.00", **t):
        return op(**{**CatalogoReal.BASE, "nota__numero": numero, "nota__valor_bruto": bruto, "pagamento__outros_na_ocasiao": False, **t}), {}

    def irrf(self, mes="2026-12"):
        return {n["operacao"]["nota"]["numero"]: (n["resultado"]["itens"][0]["situacao"], n["resultado"]["itens"][0]["valor"]) for n in self.s.notas(mes)}

    def test_mesmo_lote(self):
        self.s.importar([self.nota("1"), self.nota("2")], self.cat)
        self.assertEqual(self.irrf(), {"1": ("reter", "9.00"), "2": ("reter", "9.00")})
        self.assertIn("R$ 18.00", self.s.notas("2026-12")[0]["resultado"]["itens"][0]["motivos"][0])

    def test_nota_gravada_com_campo_antigo(self):
        """Até a versão 0.3.1, condomínio e fundo de investimento eram um só campo."""
        for resposta, esperado in (("false", False), ("true", None)):
            self.s.importar([self.nota(resposta, "9000.00")], self.cat)
            self.s._c.execute("INSERT INTO apuracao SELECT NULL, escritorio_id, chave, dia, mes, feita_em, feita_por, json_set(json_remove(operacao, "
                              "'$.tomador.condominio', '$.tomador.fundo_de_investimento'), '$.tomador.condominio_ou_fundo', json(?)), praticado, resultado, auditoria "
                              "FROM apuracao WHERE id = (SELECT MAX(id) FROM apuracao)", (resposta,))
            antiga = self.s.notas("2026-12")[-1]
            self.assertNotIn("condominio_ou_fundo", antiga["operacao"]["tomador"])
            self.assertEqual([antiga["operacao"]["tomador"][c] for c in ("condominio", "fundo_de_investimento")], [esperado] * 2)
        self.s.refazer("2026-12", self.cat)
        self.s.importar([self.nota("outra"), self.nota("false", "8000.00")], self.cat)
        causas = {n["operacao"]["nota"]["numero"]: n["resultado"]["itens"][0]["causa"] for n in self.s.notas("2026-12")}
        self.assertEqual(causas["true"], "dado")
        self.assertNotEqual(causas["false"], "dado")

    def test_lotes_diferentes_refazem_a_nota_anterior(self):
        self.s.importar([self.nota("1")], self.cat)
        self.assertEqual(self.irrf(), {"1": ("dispensado", "0.00")})
        numeros = self.s.importar([self.nota("2")], self.cat)
        self.assertEqual((len(numeros), self.s.refeitas), (1, 1))
        self.assertEqual(self.irrf(), {"1": ("reter", "9.00"), "2": ("reter", "9.00")})
        self.assertEqual(len(self.s.historico()), 3)
        # Repetir a importação não refaz o que não mudou.
        self.s.importar([self.nota("2")], self.cat)
        self.assertEqual(self.s.refeitas, 0)
        # Correção da data da nota 2 devolve a dispensa à nota 1.
        self.s.importar([self.nota("2", nota__credito_contabil="2026-12-11")], self.cat)
        self.assertEqual(self.irrf(), {"1": ("dispensado", "0.00"), "2": ("dispensado", "0.00")})

    def test_filiais_e_limite(self):
        filial = "12ABC345000299"
        from retencoes.valores import cnpj as valida
        for dv in range(100):
            try:
                filial = valida(f"12ABC3450002{dv:02d}")
                break
            except ValueError:
                pass
        self.s.importar([self.nota("1"), self.nota("1", tomador__cnpj=filial)], self.cat)
        self.assertEqual([n["resultado"]["itens"][0]["valor"] for n in self.s.notas("2026-12")], ["9.00", "9.00"])

    def test_nao_soma_o_que_nao_deve(self):
        self.s.importar([self.nota("1"), self.nota("2", nota__credito_contabil="2026-12-11"), self.nota("3", prestador__cnpj="19131243000197")], self.cat)
        self.outro.importar([self.nota("4")], self.cat)
        self.assertEqual(set(self.irrf().values()), {("dispensado", "0.00")})
        self.assertEqual(len(self.s.historico()), 3)

    def test_soma_usa_valores_exatos(self):
        # 3 x R$ 222,60: 1,5% de R$ 667,80 = 10,017. Truncadas uma a uma, dariam 9,99.
        self.s.importar([self.nota(str(n), "222.60") for n in (1, 2, 3)], self.cat)
        self.assertEqual(self.irrf(), {str(n): ("reter", "3.33") for n in (1, 2, 3)})
        # Alíquotas diferentes: 5,0085 + 5,0050 = 10,0135.
        outra = dict(prestador__cnpj="19131243000197")
        self.s.importar([self.nota("4", "333.90", **outra), self.nota("5", "500.50", **outra, contrato__natureza_servico="limpeza")], self.cat)
        self.assertEqual((self.irrf()["4"], self.irrf()["5"]), (("reter", "5.00"), ("reter", "5.00")))

    def test_nota_menor_que_um_centavo_conta_na_soma(self):
        self.s.importar([self.nota("1", "667.00"), self.nota("2", "0.60")], self.cat)  # 10,005 + 0,009 = 10,014
        self.assertEqual(self.irrf(), {"1": ("reter", "10.00"), "2": ("dispensado", "0.00")})

    def test_substituicao_e_informada(self):
        self.s.importar([self.nota("1", "9000.00")], self.cat)
        self.s.importar([self.nota("1", "9000.00", prestador__cprb=True)], self.cat)
        self.assertEqual(self.s.substituidas, [])
        self.s.importar([self.nota("1", "5000.00", nota__emissao="2026-12-09")], self.cat)
        self.assertEqual([(s["numero"], s["antes"][1], s["agora"][1]) for s in self.s.substituidas], [("1", D("9000.00"), D("5000.00"))])
        self.assertIn("substituir a(s) nota(s) 1", self.s.acessos()[-1][2])

    def test_soma_no_limite_e_nota_em_aberto(self):
        self.s.importar([self.nota("1", "333.34"), self.nota("2", "333.34")], self.cat)
        self.assertEqual(self.irrf(), {"1": ("dispensado", "0.00"), "2": ("dispensado", "0.00")})
        self.s.importar([self.nota("3", "100.00", prestador__sociedade_ligada=None)], self.cat)
        self.assertEqual(self.irrf()["1"][0], "inconclusivo")
        # Nota acima do limite basta para que as demais sofram retenção, mesmo com outra em aberto.
        self.s.importar([self.nota("4", "10000.00")], self.cat)
        self.assertEqual((self.irrf()["1"], self.irrf()["3"][0]), (("reter", "5.00"), "inconclusivo"))

    def test_mesmo_numero_em_outro_ano(self):
        ano27 = dict(nota__emissao="2027-01-10", nota__credito_contabil="2027-01-10", pagamento__data="2027-01-15")
        self.s.importar([self.nota("1")], self.cat)
        self.s.importar([self.nota("1", **ano27)], self.cat)
        self.assertEqual((len(self.s.notas("2026-12")), len(self.s.notas("2027-01"))), (1, 1))
        # Zeros à esquerda não criam outra nota.
        self.s.importar([self.nota("001", "700.00")], self.cat)
        self.assertEqual(self.irrf(), {"001": ("reter", "10.50")})


if __name__ == "__main__":
    unittest.main()
