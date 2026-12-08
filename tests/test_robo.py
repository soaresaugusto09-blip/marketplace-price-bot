import io
import json
import unittest
import urllib.error
from pathlib import Path

from datetime import datetime

from pricebot import abas, bling, leitura, nao_mexer, planilha, relatorios
from pricebot.bling import ClienteBling, ErroApi, TokenInvalido

RAIZ = Path(__file__).resolve().parents[1] / "pricebot"


class GuardaMemoria:
    def __init__(self, tok):
        self.tok, self.salvos = tok, []

    def ler(self):
        return dict(self.tok)

    def salvar(self, t):
        self.tok = t
        self.salvos.append(t)


def http_erro(codigo):
    return urllib.error.HTTPError("u", codigo, "x", {}, io.BytesIO(b"{}"))


def cliente(respostas, tok=None, relogio=1000.0, **kw):
    """respostas: lista de dicts (sucesso) ou ints (erro HTTP), consumidas em ordem."""
    feitas = []

    def transporte(req):
        feitas.append(req)
        r = respostas.pop(0)
        if isinstance(r, int):
            raise http_erro(r)
        return r

    tok = tok or {"access_token": "A", "refresh_token": "R", "expires_in": 21600, "obtido_em": relogio}
    c = ClienteBling(GuardaMemoria(tok), "id", "seg", transporte=transporte,
                     dormir=lambda s: None, relogio=lambda: relogio, **kw)
    return c, feitas


class TestSoLeitura(unittest.TestCase):
    def test_codigo_nao_tem_metodo_de_escrita(self):
        """F3: a única gravação é PUT em /produtos/lojas/{id}, dentro de bling.py. Nada de PATCH/DELETE."""
        for arq in RAIZ.glob("*.py"):
            txt = arq.read_text(encoding="utf-8")
            for metodo in ('"PATCH"', '"DELETE"', "'PUT'", "'PATCH'", "'DELETE'"):
                self.assertNotIn(metodo, txt, f"{arq.name} contém {metodo}")
            if arq.name != "bling.py":
                self.assertNotIn('"PUT"', txt, f"{arq.name} contém PUT")
                self.assertNotIn("_chamar(", txt, f"{arq.name} chama _chamar direto")
            if arq.name not in ("bling.py", "envio.py"):
                self.assertNotIn("gravar_vinculo_loja", txt, f"{arq.name} grava no Bling")

    def test_put_so_em_produtos_lojas(self):
        c, feitas = cliente([{"data": {"id": 5}}])
        for caminho in ("/produtos/5", "/produtos/lojas", "/produtos/lojas/5/x", "/anuncios/5", "/produtos/lojas/abc"):
            with self.assertRaises(ValueError):
                c._chamar("PUT", caminho, corpo={})
        with self.assertRaises(ValueError):
            c._chamar("DELETE", "/produtos/lojas/5")
        with self.assertRaises(ValueError):
            c.gravar_vinculo_loja(5, {"preco": 1})  # sem codigo/produto/loja
        self.assertEqual(feitas, [])
        c.gravar_vinculo_loja(5, {"codigo": "X", "produto": {"id": 1}, "loja": {"id": 2}, "preco": 9.9})
        self.assertEqual(feitas[0].get_method(), "PUT")
        self.assertTrue(feitas[0].full_url.endswith("/produtos/lojas/5"))
        self.assertEqual(json.loads(feitas[0].data)["preco"], 9.9)

    def test_unico_post_e_o_do_token(self):
        txt = (RAIZ / "bling.py").read_text(encoding="utf-8")
        self.assertEqual(txt.count('method="POST"'), 1)
        c, feitas = cliente([{"data": []}])
        c.get("/produtos")
        self.assertEqual(feitas[0].get_method(), "GET")


class TestClienteBling(unittest.TestCase):
    def test_tenta_de_novo_ate_3_vezes_no_429(self):
        c, feitas = cliente([429, 429, 429, {"data": [1]}])
        self.assertEqual(c.get("/x"), {"data": [1]})
        self.assertEqual(len(feitas), 4)

    def test_desiste_depois_de_3_novas_tentativas(self):
        c, _ = cliente([500, 500, 500, 500])
        with self.assertRaises(ErroApi):
            c.get("/x")

    def test_tempo_esgotado_e_conexao_cortada_tentam_de_novo(self):
        """No Python 3.12, tempo esgotado na leitura vira TimeoutError (não URLError)."""
        erros = [TimeoutError("The read operation timed out"), ConnectionResetError(104, "reset")]
        feitas = []

        def transporte(req):
            feitas.append(req)
            if erros:
                raise erros.pop(0)
            return {"data": [1]}

        tok = {"access_token": "A", "refresh_token": "R", "expires_in": 21600, "obtido_em": 1000.0}
        c = ClienteBling(GuardaMemoria(tok), "id", "seg", transporte=transporte,
                         dormir=lambda s: None, relogio=lambda: 1000.0)
        self.assertEqual(c.get("/x"), {"data": [1]})
        self.assertEqual(len(feitas), 3)

    def test_404_nao_tenta_de_novo(self):
        c, feitas = cliente([404])
        with self.assertRaises(ErroApi):
            c.get("/x")
        self.assertEqual(len(feitas), 1)

    def test_token_vencido_renova_e_salva_refresh_novo(self):
        velho = {"access_token": "A", "refresh_token": "R1", "expires_in": 100, "obtido_em": 0}
        c, feitas = cliente([{"access_token": "B", "refresh_token": "R2", "expires_in": 21600}, {"data": []}],
                            tok=velho, relogio=5000.0)
        c.get("/x")
        self.assertEqual(c.guarda.tok["refresh_token"], "R2")
        self.assertEqual(feitas[1].headers["Authorization"], "Bearer B")

    def test_renovacao_sem_refresh_novo_mantem_o_antigo(self):
        velho = {"access_token": "A", "refresh_token": "R1", "expires_in": 100, "obtido_em": 0}
        c, _ = cliente([{"access_token": "B", "expires_in": 21600}, {"data": []}], tok=velho, relogio=5000.0)
        c.get("/x")
        self.assertEqual(c.guarda.tok["refresh_token"], "R1")

    def test_renovar_agora(self):
        c, feitas = cliente([{"access_token": "B", "refresh_token": "R2", "expires_in": 21600}])
        c.renovar_agora()
        self.assertEqual(c.guarda.tok["refresh_token"], "R2")
        self.assertEqual(feitas[0].get_method(), "POST")

    def test_renovacao_recusada_para_com_token_invalido(self):
        velho = {"access_token": "A", "refresh_token": "R1", "expires_in": 100, "obtido_em": 0}
        c, _ = cliente([400], tok=velho, relogio=5000.0)
        with self.assertRaises(TokenInvalido):
            c.get("/x")

    def test_401_renova_uma_vez_so(self):
        c, feitas = cliente([401, {"access_token": "B", "refresh_token": "R2", "expires_in": 9}, 401])
        with self.assertRaises(TokenInvalido):
            c.get("/x")
        self.assertEqual(len(feitas), 3)

    def test_sem_segredo_nao_renova(self):
        velho = {"access_token": "A", "refresh_token": "R1", "expires_in": 100, "obtido_em": 0}
        c = ClienteBling(GuardaMemoria(velho), relogio=lambda: 5000.0)
        with self.assertRaises(TokenInvalido):
            c.get("/x")

    def test_respeita_3_por_segundo(self):
        esperas, t = [], [0.0]
        c = ClienteBling(GuardaMemoria({"access_token": "A", "expires_in": 10**9, "obtido_em": 0}),
                         transporte=lambda r: {"data": []}, dormir=esperas.append, relogio=lambda: t[0])
        c.get("/x")
        c.get("/x")
        self.assertAlmostEqual(sum(esperas), bling.INTERVALO, places=3)

    def test_le_o_guarda_uma_vez_so(self):
        """A planilha tem cota de leituras: o token não pode ser relido a cada chamada."""
        leituras = []

        class Contador(GuardaMemoria):
            def ler(self):
                leituras.append(1)
                return super().ler()

        c = ClienteBling(Contador({"access_token": "A", "expires_in": 10**9, "obtido_em": 0}),
                         transporte=lambda r: {"data": []}, dormir=lambda s: None, relogio=lambda: 1.0)
        for _ in range(50):
            c.get("/x")
        self.assertEqual(len(leituras), 1)

    def test_paginar_para_na_pagina_incompleta(self):
        c, feitas = cliente([{"data": list(range(100))}, {"data": [1, 2]}])
        self.assertEqual(len(list(c.paginar("/produtos"))), 102)
        self.assertIn("pagina=2", feitas[1].full_url)


class TestGuardaCifrado(unittest.TestCase):
    def test_ida_e_volta_e_texto_nao_tem_o_token(self):
        from cryptography.fernet import Fernet
        cel = {"v": ""}
        g = bling.GuardaTokenCifrado(lambda: cel["v"], lambda s: cel.update(v=s), Fernet.generate_key().decode())
        with self.assertRaises(TokenInvalido):
            g.ler()
        g.salvar({"access_token": "SEGREDO123", "refresh_token": "R"})
        self.assertNotIn("SEGREDO123", cel["v"])
        self.assertEqual(g.ler()["access_token"], "SEGREDO123")

    def test_gravacao_tenta_de_novo_e_avisa_se_falhar(self):
        from cryptography.fernet import Fernet
        falhas = {"n": 2}
        cel = {"v": ""}

        def gravar(s):
            if falhas["n"]:
                falhas["n"] -= 1
                raise RuntimeError("429 do Google")
            cel["v"] = s

        k = Fernet.generate_key().decode()
        g = bling.GuardaTokenCifrado(lambda: cel["v"], gravar, k)
        g.salvar({"a": 1}, dormir=lambda s: None)
        self.assertEqual(g.ler(), {"a": 1})
        ruim = bling.GuardaTokenCifrado(lambda: "", lambda s: (_ for _ in ()).throw(RuntimeError()), k)
        with self.assertRaises(TokenInvalido):
            ruim.salvar({"a": 1}, dormir=lambda s: None)

    def test_chave_errada(self):
        from cryptography.fernet import Fernet
        cel = {"v": ""}
        bling.GuardaTokenCifrado(lambda: cel["v"], lambda s: cel.update(v=s),
                                 Fernet.generate_key().decode()).salvar({"a": 1})
        outra = bling.GuardaTokenCifrado(lambda: cel["v"], lambda s: None, Fernet.generate_key().decode())
        with self.assertRaises(TokenInvalido):
            outra.ler()


class TestNaoMexer(unittest.TestCase):
    def test_formas_de_escrever_a_loja(self):
        nm = nao_mexer.ler([["Código do kit", "Loja", "Motivo", "Desde"],
                            ["1", "Mercado Livre", "", ""], ["2", 100003.0, "", ""], ["3", "", "", ""],
                            ["4", "Todas", "", ""], ["5", "magazine luiza", "", ""]], LOJAS, {})
        lojas = {r.codigo: r.lojas for r in nm.regras}
        todas = frozenset(lj.id for lj in LOJAS)
        self.assertEqual(lojas["1"], frozenset({100001, 100002}))  # canal = todas as lojas dele
        self.assertEqual(lojas["2"], frozenset({100003}))
        self.assertEqual(lojas["3"], todas)
        self.assertEqual(lojas["4"], todas)
        self.assertEqual(lojas["5"], frozenset({100003}))

    def test_na_duvida_protege(self):
        nm = nao_mexer.ler([["Código do kit", "Loja", "Motivo"], ["900002", "Amazn", ""],
                            ["900003", "999", ""], ["", "Magalu", "sem código"]], LOJAS, PRECOS)
        todas = frozenset(lj.id for lj in LOJAS)
        self.assertEqual([r.lojas for r in nm.regras], [todas, todas])  # loja errada e ID que não existe
        self.assertEqual([n for _, n, _ in nm.problemas], [2, 3, 4])

    def test_codigo_do_fba_com_a(self):
        nm = nao_mexer.ler([["Código do kit", "Loja"], ["900002a", ""], ["123", ""]], LOJAS, PRECOS)
        self.assertEqual(nm.regras[0].codigo, "900002")
        self.assertTrue(nm.bloqueia("900002", 100003))
        self.assertIn("não está na planilha", nm.problemas[0][2])

    def test_aba_vazia(self):
        self.assertEqual(nao_mexer.ler([], LOJAS, PRECOS).regras, [])
        self.assertEqual(nao_mexer.ler([["Código do kit", "Loja", "Motivo", "Desde"]], LOJAS, PRECOS).regras, [])


class TestPlanilha(unittest.TestCase):
    def test_numero_pt_br_e_cru(self):
        self.assertEqual(planilha.numero("1.234,56"), 1234.56)
        self.assertAlmostEqual(planilha.numero("5,2%"), 0.052)
        self.assertEqual(planilha.numero(32.47), 32.47)
        self.assertIsNone(planilha.numero(""))
        self.assertEqual(planilha.codigo(900002.0), "900002")

    def test_preco_bling_arredonda(self):
        self.assertEqual(leitura.preco2(45.2799987793), 45.28)

    def test_config_e_nao_mexer(self):
        cfg = planilha.ler_config([["P", "V"], ["Alerta de variação", "20%"], ["Alerta de margem baixa", 0.08]])
        self.assertAlmostEqual(cfg.alerta_variacao, 0.20)
        self.assertAlmostEqual(cfg.alerta_margem, 0.08)


LOJAS = planilha.ler_lojas([
    ["Canal", "Loja no Bling", "ID da loja no Bling", "Ativa?"],
    ["Mercado Livre", "LOJA ML 1", "100001", "Sim"],
    ["Mercado Livre", "Faturador ML", "100002", "Não"],
    ["Magalu", "Magazine Luiza", "100003", "Sim"],
])

PRECOS = planilha.ler_precos([
    ["Código", "Nome", "Tipo", "ML: preço cheio (R$)", "ML: custo total (R$)",
     "Magalu: preço cheio (R$)", "Magalu: custo total (R$)"],
    ["900002", "Kit 2 Óleo", "Kit", "47,15", "37,72", "48,33", "38,66"],
    ["900003", "Kit 3 Óleo", "Kit", "60,00", "57,00", "65,00", "52,00"],
    ["700", "Sem cadastro", "Unidade", "10,00", "8,00", "", ""],
])

PRODUTOS = {
    1: leitura.ProdutoBling(1, "900002", "Kit 2", "Ativo", "E"),
    2: leitura.ProdutoBling(2, "900003", "Kit 3", "Ativo", "E"),
    3: leitura.ProdutoBling(3, "999", "Fora da base", "Ativo", "S"),
    4: leitura.ProdutoBling(4, "888", "Inativo fora", "Inativo", "S"),
}


def vinc(id_loja, idp, preco, canal="MLB1"):
    return leitura.Vinculo(id_loja, idp, PRODUTOS[idp].codigo, canal, preco, preco)


class TestRelatorios(unittest.TestCase):
    def setUp(self):
        self.vinculos = [
            vinc(100001, 1, 45.28),                 # ML diverge (−1,87 → calc 47,15)
            vinc(100003, 1, 48.33),                 # Magalu bate
            vinc(100003, 2, 50.00),                 # Magalu diverge 30%
            vinc(100002, 2, 10.00),                 # loja inativa: ignorado
            vinc(100003, 3, 12.00),                 # fora da base
        ]
        self.cfg = planilha.Config()

    def test_divergencias(self):
        comp = relatorios.comparar(PRECOS, LOJAS, self.vinculos, set())
        sit = {(l.codigo, l.loja.nome): l.situacao for l in comp}
        self.assertEqual(sit[("900002", "LOJA ML 1")], "Diverge")
        self.assertEqual(sit[("900002", "Magazine Luiza")], "Bate")
        self.assertEqual(len(comp), 3)  # loja inativa e produto fora da base não entram

    def test_codigo_fba_com_a_no_fim(self):
        self.assertEqual(relatorios.codigo_na_base("900002a", PRECOS), "900002")
        self.assertIsNone(relatorios.codigo_na_base("999a", PRECOS))
        prods = {**PRODUTOS, 9: leitura.ProdutoBling(9, "900002a", "Kit 2 FBA", "Ativo", "E")}
        v = [leitura.Vinculo(100001, 9, "900002a", "X", 47.15, 47.15)]
        self.assertEqual(relatorios.comparar(PRECOS, LOJAS, v, set())[0].codigo, "900002")
        cat = relatorios.catalogo(PRECOS, prods, LOJAS, v)
        self.assertNotIn("900002a", [p.codigo for p, _ in cat.ativos_fora_da_base])

    def test_tolerancia_um_centavo(self):
        v = [vinc(100003, 1, 48.32)]
        self.assertEqual(relatorios.comparar(PRECOS, LOJAS, v, set())[0].situacao, "Bate")

    def test_simulacao_e_alertas(self):
        comp = relatorios.comparar(PRECOS, LOJAS, self.vinculos)
        sim = relatorios.simulacao(comp, self.cfg)
        self.assertEqual({(l.codigo, l.loja.canal) for l in sim}, {("900002", "Mercado Livre"), ("900003", "Magalu")})
        ml = next(l for l in sim if l.loja.canal == "Mercado Livre")
        self.assertIn(relatorios.AVISO_PORTAL, relatorios.alertas(ml, self.cfg))
        mg = next(l for l in sim if l.loja.canal == "Magalu")
        a = relatorios.alertas(mg, self.cfg)
        self.assertTrue(any(x.startswith("Variação") for x in a))   # 50 -> 65 = 30%
        self.assertAlmostEqual(mg.margem_nova, (65 - 52) / 65)

    def test_caixa_aprovar_so_onde_o_envio_vale_e_rodape(self):
        lojas = planilha.ler_lojas([
            ["Canal", "Loja no Bling", "ID da loja no Bling", "Ativa?", "Envio liberado?"],
            ["Mercado Livre", "LOJA ML 1", "100001", "Sim", "Sim"],   # canal fora do código
            ["Magalu", "Magazine Luiza", "100003", "Sim", "Sim"],
        ])
        sim = relatorios.simulacao(relatorios.comparar(PRECOS, lojas, self.vinculos), self.cfg)
        q = datetime(2026, 12, 3, 9, 0)
        linhas = abas.linhas_simulacao(sim, self.cfg, q)
        h = envio.achar_cabecalho(linhas)
        ix = {c: i for i, c in enumerate(linhas[h])}
        A, L, C = ix["Aprovar"], ix["Loja"], ix["Código do kit"]
        apr = {(l[C], l[L]): l[A] for l in linhas[h + 1:] if len(l) > A}
        self.assertIs(apr[("900003", "Magazine Luiza")], False)       # caixa desmarcada
        self.assertEqual(apr[("900002", "LOJA ML 1")], "")  # sem caixa
        self.assertEqual([linhas[n][L] for n in abas.linhas_com_caixa(linhas)], ["Magazine Luiza"])
        self.assertIn("não gravou nada", linhas[-1][0])
        self.assertIn("nesta rodada: Magazine Luiza", linhas[-1][0])
        # 50 -> 65 na Magalu: abaixo de R$ 79, o alerta avisa que não vai, e a linha fica vermelha
        mg = next(l for l in linhas[h + 1:] if len(l) > A and l[L] == "Magazine Luiza")
        self.assertIn("Abaixo de R$ 79", mg[ix["Alerta"]])
        self.assertEqual(mg[ix["Cor"]], abas.VERMELHO)
        self.assertIn("gravou 2 preço(s)", abas.linhas_simulacao(sim, self.cfg, q, gravados=2)[-1][0])
        # a caixa marcada que o robô mantém continua sendo caixa
        linhas[abas.linhas_com_caixa(linhas)[0]][A] = True
        self.assertEqual(len(abas.linhas_com_caixa(linhas)), 1)

    def test_resumo_no_topo(self):
        sim = relatorios.simulacao(relatorios.comparar(PRECOS, LOJAS, self.vinculos), self.cfg)
        linhas = abas.linhas_simulacao(sim, self.cfg, datetime(2026, 12, 3, 9, 0))
        h, fim = abas.faixa_da_tabela(linhas)
        self.assertEqual(linhas[h], abas.CAB_SIMULACAO)
        self.assertEqual(fim - h - 1, len(sim))
        self.assertIn(f"{len(sim)} preços mudariam", linhas[0][0])
        self.assertTrue(all(l[0].startswith("Por loja:") for l in linhas[1:h - 1]))
        self.assertIn("LOJA ML 1: 1", linhas[1][0])
        self.assertIn("8%", linhas[h - 1][0])   # legenda com o limite do verde da Configuração
        self.assertLessEqual(h, 6)              # o resumo preso no topo tem de ser curto

    def test_simulacao_vazia(self):
        linhas = abas.linhas_simulacao([], self.cfg, datetime(2026, 12, 3, 9, 0))
        h, fim = abas.faixa_da_tabela(linhas)
        self.assertEqual((linhas[h], fim), (abas.CAB_SIMULACAO, h + 1))
        self.assertEqual(abas.linhas_com_caixa(linhas), [])

    def test_cores(self):
        cfg = planilha.Config(limite_verde=0.05, alerta_margem=0.10)
        lj = LOJAS[0]

        def linha(atual, novo, custo, aviso=""):
            return relatorios.LinhaComparacao("1", "n", lj, vinc(lj.id, 1, atual), atual, novo, custo,
                                              aviso_anuncio=aviso)
        self.assertEqual(abas.cor(linha(100, 104, 70), cfg), abas.VERDE)      # 4%
        self.assertEqual(abas.cor(linha(100, 105, 70), cfg), abas.VERDE)      # 5% (no limite)
        self.assertEqual(abas.cor(linha(100, 106, 70), cfg), abas.AMARELO)    # 6%: acima do verde, abaixo de 15%
        self.assertEqual(abas.cor(linha(100, 80, 60), cfg), abas.AMARELO)     # −20%
        self.assertEqual(abas.cor(linha(50, 90, 60), cfg), abas.VERMELHO)     # preço de hoje abaixo do custo
        self.assertEqual(abas.cor(linha(100, 101, 95), cfg), abas.VERMELHO)   # margem nova abaixo de 10%
        self.assertEqual(abas.cor(linha(100, 101, 70, "Anúncio pausado no canal"), cfg), abas.VERMELHO)
        self.assertEqual(abas.cor(linha(100, 101, 70), cfg, faixa_bloqueada=True), abas.VERMELHO)

    def test_config_limite_do_verde(self):
        c = planilha.ler_config([["Parâmetro", "Valor"], ["Limite do verde", "8%"]])
        self.assertAlmostEqual(c.limite_verde, 0.08)
        self.assertAlmostEqual(planilha.ler_config([["Parâmetro", "Valor"]]).limite_verde, 0.08)

    def test_nao_mexer_sai_da_simulacao_e_vai_para_a_lista(self):
        nm = nao_mexer.ler([["Código do kit", "Loja", "Motivo"], ["900003", "Magalu", "Promoção"]], LOJAS, PRECOS)
        comp = relatorios.comparar(PRECOS, LOJAS, self.vinculos, nm)
        sim = relatorios.simulacao(comp, self.cfg)
        self.assertNotIn(("900003", "Magalu"), {(l.codigo, l.loja.canal) for l in sim})
        pul = relatorios.pulados(comp)
        self.assertEqual([(l.codigo, l.regra_nao_mexer.motivo) for l in pul], [("900003", "Promoção")])
        self.assertIn("Não mexer: o robô pula", relatorios.alertas(pul[0], self.cfg))
        tab = abas.linhas_nao_mexer(pul, nm, [], datetime(2026, 12, 2))
        self.assertEqual(tab[1][2], "900003")
        self.assertEqual(tab[1][-1], "Pulado: mudaria")

    def test_nao_mexer_rechecado_na_hora_de_enviar(self):
        comp = relatorios.comparar(PRECOS, LOJAS, self.vinculos)
        mg = next(l for l in comp if l.codigo == "900003" and l.loja.canal == "Magalu")
        self.assertIsNone(relatorios.motivo_para_nao_enviar(mg, nao_mexer.NaoMexer()))
        # o dono marca depois de aprovar: o envio relê a aba e barra
        nm = nao_mexer.ler([["Código do kit", "Loja", "Motivo"], ["900003", "", "Cupom"]], LOJAS, PRECOS)
        self.assertIn("Cupom", relatorios.motivo_para_nao_enviar(mg, nm))
        bate = next(l for l in comp if l.situacao == "Bate")
        self.assertEqual(relatorios.motivo_para_nao_enviar(bate, nao_mexer.NaoMexer()), "Nada a mudar")

    def test_nao_mexer_por_anuncio(self):
        v = [vinc(100001, 1, 45.28, "MLB111"), vinc(100001, 1, 45.28, "MLB222")]
        nm = nao_mexer.ler([["Código do kit", "Loja", "Anúncio no canal"], ["900002", "LOJA ML", ""],
                            ["900002", "LOJA ML 1", "mlb222 "]], LOJAS, PRECOS)
        comp = relatorios.comparar(PRECOS, LOJAS, v, nao_mexer.ler(
            [["Código do kit", "Loja", "Anúncio no canal"], ["900002", "LOJA ML 1", "mlb222 "]],
            LOJAS, PRECOS))
        self.assertEqual([l.vinculo.codigo_no_canal for l in relatorios.pulados(comp)], ["MLB222"])
        self.assertEqual([l.vinculo.codigo_no_canal for l in relatorios.simulacao(comp, self.cfg)], ["MLB111"])
        # "LOJA ML" não é o nome exato: protege em todas as lojas e avisa
        self.assertEqual(nm.regras[0].lojas, frozenset(lj.id for lj in LOJAS))
        self.assertTrue(any("não reconhecida" in p for _, _, p in nm.problemas))

    def test_regra_sem_anuncio_e_listada(self):
        nm = nao_mexer.ler([["Código do kit", "Loja", "Anúncio no canal"], ["900002", "Magalu", "MLB999"]],
                           LOJAS, PRECOS)
        comp = relatorios.comparar(PRECOS, LOJAS, self.vinculos, nm)
        self.assertEqual([r.linha for r in relatorios.regras_sem_anuncio(nm, comp)], [2])

    def test_margem_baixa(self):
        v = [vinc(100001, 2, 59.00)]  # ML: 60 com custo 57 = 5% de margem
        l = relatorios.comparar(PRECOS, LOJAS, v, set())[0]
        a = relatorios.alertas(l, self.cfg)
        self.assertIn("Margem nova abaixo do limite", a)
        self.assertIn("Preço atual com margem abaixo do limite", a)  # 59 com custo 57 = 3%

    def test_preco_atual_abaixo_do_custo(self):
        v = [vinc(100001, 2, 50.00)]  # ML: custo total 57
        l = relatorios.comparar(PRECOS, LOJAS, v, set())[0]
        self.assertLess(l.margem_atual, 0)
        self.assertIn("Preço atual abaixo do custo", relatorios.alertas(l, self.cfg))

    def test_catalogo_dois_sentidos(self):
        cat = relatorios.catalogo(PRECOS, PRODUTOS, LOJAS, self.vinculos)
        self.assertEqual([p.codigo for p, _ in cat.ativos_fora_da_base], ["999"])
        motivos = {pb.codigo: m for pb, m in cat.base_com_problema}
        self.assertEqual(motivos, {"700": "Não existe no Bling com este código"})

    def test_catalogo_sem_loja_ativa(self):
        v = [vinc(100002, 2, 10.0)]  # só na loja inativa
        cat = relatorios.catalogo(PRECOS, PRODUTOS, LOJAS, v)
        self.assertIn("900003", {pb.codigo for pb, _ in cat.base_com_problema})


# ---------------- F3: envio (3.2) ----------------
from pricebot import envio  # noqa: E402

LOJAS_ENVIO = planilha.ler_lojas([
    ["Canal", "Loja no Bling", "ID da loja no Bling", "Ativa?", "Envio liberado?"],
    ["Mercado Livre", "LOJA ML 1", "100001", "Sim", "Sim"],
    ["Magalu", "Magazine Luiza", "100003", "Sim", True],
])

CAB_SIM = ["Código do kit", "Nome", "Loja", "Anúncio no canal", "Preço atual (R$)", "Preço novo (R$)",
           "Variação", "Margem atual (aprox.)", "Margem nova", "Alerta", "Aprovar"]


def vinc_mg(idp, preco, promo=None, id_v=77, canal="MGL1"):
    # Como na Magalu de verdade: sem preço promocional (0).
    return leitura.Vinculo(100003, idp, PRODUTOS[idp].codigo, canal, preco,
                           0.0 if promo is None else promo, id_v)


def sim_linha(cod, loja, anuncio, atual, novo, aprovar=True):
    return [cod, "n", loja, anuncio, atual, novo, "", "", "", "", aprovar]


class ClienteFalso:
    """Imita o Bling: guarda o vínculo e registra GET/PUT."""

    def __init__(self, preco=50.0, falhar_put=False):
        self.vinc = {"id": 77, "codigo": "MGL1", "preco": preco, "precoPromocional": 0,
                     "produto": {"id": 2}, "loja": {"id": 100003}, "fornecedorLoja": {"id": 0}}
        self.feitas, self.falhar_put = [], falhar_put

    def get(self, caminho, params=None):
        self.feitas.append(("GET", caminho))
        return {"data": dict(self.vinc)}

    def gravar_vinculo_loja(self, id_v, corpo):
        self.feitas.append(("PUT", id_v, corpo))
        if self.falhar_put:
            raise ErroApi("Erro 400 em /produtos/lojas/77: {}")
        self.vinc.update(corpo)
        return {}


class TestEnvio(unittest.TestCase):
    QUANDO = datetime(2026, 12, 3, 9, 0)

    def setUp(self):
        # Os preços dos exemplos (50 -> 65) ficam abaixo de R$ 79; a trava da faixa tem teste próprio.
        self._faixa = dict(envio.FAIXA_SEM_REGRA)
        envio.FAIXA_SEM_REGRA.clear()

    def tearDown(self):
        envio.FAIXA_SEM_REGRA.clear()
        envio.FAIXA_SEM_REGRA.update(self._faixa)

    def comp(self, *vinculos, nm=None):
        return relatorios.comparar(PRECOS, LOJAS_ENVIO, list(vinculos), nm)

    def itens(self, sim_linhas, *vinculos, nm=None):
        aprov = envio.ler_aprovacoes([CAB_SIM] + sim_linhas)
        return envio.conferir(aprov, self.comp(*vinculos, nm=nm), nm or nao_mexer.NaoMexer())

    def test_le_so_caixas_marcadas(self):
        linhas = [CAB_SIM, sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65, "TRUE"),
                  sim_linha("900002", "Magazine Luiza", "X", 1, 2, False), [], ["Gerado pelo robô..."]]
        a = envio.ler_aprovacoes(linhas)
        self.assertEqual([(x.codigo, x.preco_novo, x.linha) for x in a], [("900003", 65.0, 2)])

    def test_cabecalho_abaixo_do_resumo_e_formato_antigo(self):
        """3.1d: o resumo empurra o cabeçalho para baixo. A primeira rodada depois da mudança lê o
        formato antigo (cabeçalho na linha 1) para manter as caixas marcadas."""
        resumo = [["Resumo da rodada"], ["Loja", "🟢 Verde"], ["Magazine Luiza", 1], [], []]
        cab_novo = abas.CAB_SIMULACAO
        linha_nova = ["🟢", "Magazine Luiza", "900003", "n", "MGL1", 50, 65, "", "", "", "TRUE", ""]
        a = envio.ler_aprovacoes(resumo + [cab_novo, linha_nova, [], ["rodapé"]])
        self.assertEqual([(x.codigo, x.loja, x.preco_novo, x.linha) for x in a],
                         [("900003", "Magazine Luiza", 65.0, 7)])   # linha 7 da aba
        antigas = [CAB_SIM, sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65)]   # formato antigo
        novas = resumo + [cab_novo, linha_nova[:10] + [False, ""], [], ["rodapé"]]
        self.assertEqual(envio.manter_aprovacoes(novas, antigas), 1)
        self.assertIs(novas[6][10], True)
        self.assertEqual(envio.ler_aprovacoes([["sem cabeçalho"]]), [])

    def test_manter_aprovacoes_so_se_os_dois_precos_forem_os_mesmos(self):
        antigas = [CAB_SIM, sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65),
                   sim_linha("900002", "Magazine Luiza", "MGL2", 40, 48.33),
                   sim_linha("900002", "Magazine Luiza", "MGL3", 40, 48.33)]
        antigas.append(sim_linha("900002", "LOJA ML 1", "MLB1", 40, 48.33))
        novas = [CAB_SIM, sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65, False),
                 sim_linha("900002", "Magazine Luiza", "MGL2", 40, 49.00, False),
                 sim_linha("900002", "Magazine Luiza", "MGL3", 42, 48.33, False),
                 sim_linha("900002", "LOJA ML 1", "MLB1", 40, 48.33, ""), [], ["rodapé"]]
        self.assertEqual(envio.manter_aprovacoes(novas, antigas), 1)
        self.assertIs(novas[1][-1], True)
        self.assertIs(novas[2][-1], False)  # preço novo mudou: a marca cai
        self.assertIs(novas[3][-1], False)  # preço atual mudou: a marca cai
        self.assertEqual(novas[4][-1], "")  # linha sem caixa (canal sem envio): não ganha marca

    def test_item_tentado_perde_a_marca(self):
        """3.6: deu erro (ou foi enviado) e continua divergindo: não pode ir de novo sem nova aprovação."""
        sim_l = [sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65)]
        it = self.itens(sim_l, vinc_mg(2, 50.0))
        hist = envio.enviar(it, ClienteFalso(50.0, falhar_put=True), self.QUANDO, gravar=True)
        self.assertEqual(hist[0][9], envio.ERRO)
        novas = [CAB_SIM, sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65, False)]
        self.assertEqual(envio.manter_aprovacoes(novas, [CAB_SIM] + sim_l, envio.chaves_tentadas(hist)), 0)
        self.assertIs(novas[1][-1], False)
        self.assertEqual(envio.manter_aprovacoes(novas, [CAB_SIM] + sim_l), 1)   # sem descartar, mantém
        # a prévia não consome a aprovação
        prev = envio.enviar(it, ClienteFalso(50.0), self.QUANDO, gravar=False)
        self.assertEqual(envio.chaves_tentadas(prev), set())

    def test_codigo_com_a_nao_vai(self):
        """A regra "código + a" do FBA vale nos relatórios, mas não para gravar."""
        prods = {**PRODUTOS, 9: leitura.ProdutoBling(9, "900003a", "Outro", "Ativo", "S")}
        v = leitura.Vinculo(100003, 9, prods[9].codigo, "MGL1", 50.0, 50.0, 77)
        it = self.itens([sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65)], v)
        self.assertIn("diferente do código da planilha", it[0].motivo)

    def test_magalu_aprovado_passa(self):
        it = self.itens([sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65)], vinc_mg(2, 50.0))
        self.assertIsNone(it[0].motivo)

    def test_travas(self):
        casos = [
            # canal fora da lista do código, mesmo com a loja liberada
            ([sim_linha("900002", "LOJA ML 1", "MLB1", 45.28, 47.15)],
             [vinc(100001, 1, 45.28)], "Envio ainda não liberado"),
            # preço calculado mudou desde a aprovação
            ([sim_linha("900003", "Magazine Luiza", "MGL1", 50, 64)], [vinc_mg(2, 50.0)], "preço calculado mudou"),
            # preço no Bling mudou desde a aprovação
            ([sim_linha("900003", "Magazine Luiza", "MGL1", 49, 65)], [vinc_mg(2, 50.0)], "preço no Bling mudou"),
            # anúncio em promoção
            ([sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65)], [vinc_mg(2, 50.0, promo=45.0)], "Em promoção"),
            # promocional igual ao preço: o PUT deixaria o promocional com o valor velho
            ([sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65)], [vinc_mg(2, 50.0, promo=50.0)],
             "promocional no Bling igual ao preço"),
            # dois vínculos com o mesmo código, loja e anúncio
            ([sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65)], [vinc_mg(2, 50.0), vinc_mg(2, 50.0, id_v=78)],
             "2 vínculos"),
            # anúncio sumiu
            ([sim_linha("900003", "Magazine Luiza", "OUTRO", 50, 65)], [vinc_mg(2, 50.0)], "não encontrado"),
            # sem id do vínculo
            ([sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65)], [vinc_mg(2, 50.0, id_v=0)], "Sem o ID"),
        ]
        for sim_l, vincs, esperado in casos:
            with self.subTest(esperado=esperado):
                self.assertIn(esperado, self.itens(sim_l, *vincs)[0].motivo)

    def test_faixa_sem_regra_na_magalu(self):
        """Mensagem 3, pergunta 2: abaixo de R$ 79 na Magalu nada vai, nem o que cruza a faixa."""
        envio.FAIXA_SEM_REGRA.update(self._faixa)
        self.assertEqual(envio.FAIXA_SEM_REGRA, {"Magalu": 79.0})
        it = self.itens([sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65)], vinc_mg(2, 50.0))
        self.assertIn("Abaixo de R$ 79", it[0].motivo)
        self.assertIn("Abaixo de R$ 79", envio.faixa_sem_regra("Magalu", 85.0, 76.0))   # cruza a faixa
        self.assertIsNone(envio.faixa_sem_regra("Magalu", 923.79, 876.61))
        self.assertIsNone(envio.faixa_sem_regra("Site e Loja", 50.0, 65.0))

    def test_item_de_canal_sem_envio_diz_o_motivo_certo(self):
        """O envio só lê os vínculos dos canais com envio: um item do ML aprovado não é "não encontrado"."""
        aprov = envio.ler_aprovacoes([CAB_SIM, sim_linha("900002", "LOJA ML 1", "MLB1", 45.28, 47.15)])
        it = envio.conferir(aprov, self.comp(vinc_mg(2, 50.0)), nao_mexer.NaoMexer(), LOJAS_ENVIO)
        self.assertIn("Envio ainda não liberado para o canal Mercado Livre", it[0].motivo)

    def test_falha_inesperada_vira_erro_e_nao_perde_o_que_ja_foi(self):
        """Tempo esgotado (TimeoutError não é ErroApi) no 2º item: o 1º continua no Histórico."""
        sim_l = [sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65),
                 sim_linha("900003", "Magazine Luiza", "MGL9", 50, 65)]
        it = self.itens(sim_l, vinc_mg(2, 50.0), vinc_mg(2, 50.0, canal="MGL9", id_v=78))

        class Cai(ClienteFalso):
            def get(self, caminho, params=None):
                r = super().get(caminho, params)
                if caminho.endswith("/78"):
                    r["data"].update(id=78, codigo="MGL9", preco=50.0)
                return r

            def gravar_vinculo_loja(self, id_v, corpo):
                if id_v == 78:
                    raise TimeoutError("The read operation timed out")
                return super().gravar_vinculo_loja(id_v, corpo)

        c = Cai(50.0)
        hist = envio.enviar(it, c, self.QUANDO, gravar=True)
        self.assertEqual([h[9] for h in hist], [envio.ENVIADO, envio.ERRO])
        self.assertIn("TimeoutError", hist[1][10])
        self.assertEqual(len(envio.chaves_tentadas(hist)), 2)   # as duas marcas caem

    def test_sem_acesso_ao_bling_para_a_rodada(self):
        sim_l = [sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65),
                 sim_linha("900003", "Magazine Luiza", "MGL9", 50, 65)]
        it = self.itens(sim_l, vinc_mg(2, 50.0), vinc_mg(2, 50.0, canal="MGL9", id_v=78))

        class SemAcesso(ClienteFalso):
            def get(self, caminho, params=None):
                raise TokenInvalido("Renovação do token recusada (400)")

        hist = envio.enviar(it, SemAcesso(50.0), self.QUANDO, gravar=True)
        self.assertEqual([h[9] for h in hist], [envio.ERRO, envio.NAO_ENVIADO])
        self.assertIn("acesso ao Bling caiu", hist[1][10])

    def test_rodada_com_erro_termina_como_falha(self):
        """3.6: o GitHub só manda e-mail se a rodada falhar."""
        from pricebot.__main__ import falhas
        self.assertIsNone(falhas({"envio": {"aprovados": 1, "resultado": {envio.ENVIADO: 1}}}))
        self.assertIsNone(falhas({"envio": {"aprovados": 0}}))
        self.assertIsNone(falhas({}))
        self.assertIn("1 item(ns) com Erro", falhas({"envio": {"resultado": {envio.ERRO: 1, envio.ENVIADO: 2}}}))
        self.assertIsNone(falhas({"volta": {"Resultado": envio.ENVIADO}}))
        self.assertIn("não foi feita", falhas({"volta": {"Resultado": envio.NAO_ENVIADO, "Detalhe": "x"}}))

    def test_loja_sem_envio_liberado(self):
        global LOJAS_ENVIO
        guardado = LOJAS_ENVIO
        LOJAS_ENVIO = [planilha.Loja("Magalu", "Magazine Luiza", 100003, True, "", False)]
        try:
            it = self.itens([sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65)], vinc_mg(2, 50.0))
        finally:
            LOJAS_ENVIO = guardado
        self.assertIn("Envio liberado", it[0].motivo)

    def test_nao_mexer_marcado_depois_de_aprovar(self):
        nm = nao_mexer.ler([["Código do kit", "Loja", "Motivo"], ["900003", "Magalu", "Cupom"]], LOJAS_ENVIO, PRECOS)
        it = self.itens([sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65)], vinc_mg(2, 50.0), nm=nm)
        self.assertIn("Cupom", it[0].motivo)

    def test_abaixo_do_custo_nao_vai(self):
        precos = planilha.ler_precos([["Código", "Nome", "Tipo", "Magalu: preço cheio (R$)", "Magalu: custo total (R$)"],
                                      ["900003", "K", "Kit", "65,00", "70,00"]])
        comp = relatorios.comparar(precos, LOJAS_ENVIO, [vinc_mg(2, 50.0)])
        aprov = envio.ler_aprovacoes([CAB_SIM, sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65)])
        self.assertIn("abaixo do custo", envio.conferir(aprov, comp, nao_mexer.NaoMexer())[0].motivo)

    def test_envia_relendo_antes_e_depois_e_mantem_o_promocional(self):
        it = self.itens([sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65)], vinc_mg(2, 50.0))
        c = ClienteFalso(50.0)
        hist = envio.enviar(it, c, self.QUANDO, gravar=True)
        self.assertEqual([f[0] for f in c.feitas], ["GET", "PUT", "GET"])
        corpo = c.feitas[1][2]
        self.assertEqual(corpo["preco"], 65.0)
        self.assertEqual(corpo["precoPromocional"], 0)   # o promocional não é mexido
        self.assertNotIn("id", corpo)
        self.assertEqual(hist[0][1], "Envio")
        self.assertEqual(hist[0][7:10], [50.0, 65.0, envio.ENVIADO])

    def test_previa_nao_grava(self):
        it = self.itens([sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65)], vinc_mg(2, 50.0))
        c = ClienteFalso(50.0)
        hist = envio.enviar(it, c, self.QUANDO, gravar=False)
        self.assertEqual([f[0] for f in c.feitas], ["GET"])
        self.assertEqual(hist[0][9], envio.PREVIA)
        self.assertEqual(json.loads(hist[0][10])["preco"], 65.0)

    def test_preco_mudou_na_hora_nao_grava(self):
        it = self.itens([sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65)], vinc_mg(2, 50.0))
        c = ClienteFalso(52.0)  # alguém mexeu entre a leitura e o envio
        hist = envio.enviar(it, c, self.QUANDO, gravar=True)
        self.assertEqual([f[0] for f in c.feitas], ["GET"])
        self.assertEqual(hist[0][9], envio.NAO_ENVIADO)

    def test_erro_vira_linha_e_nao_para_os_outros(self):
        sim_l = [sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65),
                 sim_linha("900003", "Magazine Luiza", "MGL9", 50, 65)]
        it = self.itens(sim_l, vinc_mg(2, 50.0), vinc_mg(2, 50.0, canal="MGL9", id_v=78))
        hist = envio.enviar(it, ClienteFalso(50.0, falhar_put=True), self.QUANDO, gravar=True)
        self.assertEqual([h[9] for h in hist], [envio.ERRO, envio.ERRO])

    def test_limite(self):
        sim_l = [sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65),
                 sim_linha("900003", "Magazine Luiza", "MGL9", 50, 65)]
        it = self.itens(sim_l, vinc_mg(2, 50.0), vinc_mg(2, 50.0, canal="MGL9", id_v=78))
        c = ClienteFalso(50.0)
        hist = envio.enviar(it, c, self.QUANDO, gravar=True, limite=1)
        self.assertEqual([h[9] for h in hist], [envio.ENVIADO, envio.NAO_ENVIADO])
        self.assertIn("Limite", hist[1][10])
        self.assertEqual(sum(f[0] == "PUT" for f in c.feitas), 1)

    def test_voltar(self):
        it = self.itens([sim_linha("900003", "Magazine Luiza", "MGL1", 50, 65)], vinc_mg(2, 50.0))
        c = ClienteFalso(50.0)
        hist = [envio.CAB_HISTORICO] + envio.enviar(it, c, self.QUANDO, gravar=True)
        linha = envio.voltar(hist, 77, c, self.QUANDO)
        self.assertEqual(linha[1], "Volta")
        self.assertEqual(linha[7:10], [65.0, 50.0, envio.ENVIADO])
        self.assertEqual(c.vinc["preco"], 50.0)
        # se alguém mexeu depois do envio, não volta
        c.vinc["preco"] = 70.0
        self.assertEqual(envio.voltar(hist, 77, c, self.QUANDO)[9], envio.NAO_ENVIADO)
        with self.assertRaises(ValueError):
            envio.voltar(hist, 999, c, self.QUANDO)


class PaginadorFalso:
    """Imita cliente.paginar: devolve os itens e guarda os parâmetros pedidos."""

    def __init__(self, itens):
        self.itens, self.pedidos = itens, []

    def paginar(self, caminho, params=None, limite=100):
        self.pedidos.append((caminho, dict(params or {})))
        yield from self.itens


def anuncio(cod, preco, sit="Publicado"):
    return leitura.Anuncio(1, cod.upper(), preco, sit)


class TestAnuncios(unittest.TestCase):
    """3.1a: no ML, o preço atual vem do anúncio (Gestão de anúncios), não do vínculo."""

    def setUp(self):
        self.cfg = planilha.Config()

    def comp(self, anuncios_ml, preco_vinculo=45.28, cod_canal="MLB1"):
        v = [vinc(100001, 1, preco_vinculo, cod_canal)]
        return relatorios.comparar(PRECOS, LOJAS, v, None, {100001: anuncios_ml})[0]

    def test_le_anuncios_da_api(self):
        c = PaginadorFalso([
            {"id": 71040400, "situacao": 3, "anuncioLoja": {"id": "MLB0000000001"}, "preco": 131.39999389648438},
            {"id": 71039391, "situacao": 1, "anuncioLoja": {"id": "mlb0000000002"}, "preco": 43.79999923706055},
            {"id": 5, "situacao": 1, "anuncioLoja": {}, "preco": 10},  # sem código: ignorado
        ])
        a = leitura.ler_anuncios(c, 100001, "MercadoLivre")
        self.assertEqual(c.pedidos, [("/anuncios", {"idLoja": 100001, "tipoIntegracao": "MercadoLivre"})])
        self.assertEqual(set(a), {"MLB0000000001", "MLB0000000002"})
        self.assertEqual(a["MLB0000000001"][0].preco, 131.4)
        self.assertEqual(a["MLB0000000001"][0].situacao, "Com problema")
        self.assertEqual(a["MLB0000000002"][0].preco, 43.8)

    def test_preco_do_anuncio_substitui_o_do_vinculo(self):
        # Kit 900002 de verdade: R$ 45,28 no vínculo, R$ 47,15 no anúncio (= calculado): passa a bater.
        l = self.comp({"MLB1": [anuncio("MLB1", 47.15)]})
        self.assertEqual((l.preco_bling, l.fonte_preco, l.situacao), (47.15, relatorios.FONTE_ANUNCIO, "Bate"))
        al = relatorios.alertas(l, self.cfg)
        self.assertIn(relatorios.AVISO_ANUNCIO, al)
        self.assertNotIn(relatorios.AVISO_PORTAL, al)

    def test_codigo_do_anuncio_sem_diferenca_de_maiusculas(self):
        l = self.comp({"MLB1": [anuncio("MLB1", 47.15)]}, cod_canal="mlb1")
        self.assertEqual(l.fonte_preco, relatorios.FONTE_ANUNCIO)

    def test_anuncio_nao_achado_usa_vinculo_e_avisa(self):
        l = self.comp({"MLB9": [anuncio("MLB9", 47.15)]})
        self.assertEqual((l.preco_bling, l.fonte_preco), (45.28, relatorios.FONTE_VINCULO))
        al = relatorios.alertas(l, self.cfg)
        self.assertIn(relatorios.AVISO_SEM_ANUNCIO, al)
        self.assertIn(relatorios.AVISO_PORTAL, al)

    def test_anuncio_repetido_com_precos_diferentes_nao_escolhe(self):
        l = self.comp({"MLB1": [anuncio("MLB1", 47.15), anuncio("MLB1", 50.0)]})
        self.assertEqual((l.preco_bling, l.aviso_anuncio), (45.28, relatorios.AVISO_ANUNCIO_DUPLO))
        l = self.comp({"MLB1": [anuncio("MLB1", 47.15), anuncio("MLB1", 47.15)]})
        self.assertEqual(l.fonte_preco, relatorios.FONTE_ANUNCIO)

    def test_anuncio_pausado_avisa(self):
        l = self.comp({"MLB1": [anuncio("MLB1", 40.0, "Pausado")]})
        self.assertIn("Anúncio pausado no canal", relatorios.alertas(l, self.cfg))

    def test_loja_sem_anuncios_lidos_fica_como_antes(self):
        v = [vinc(100003, 1, 48.33)]  # Magalu
        l = relatorios.comparar(PRECOS, LOJAS, v, None, {100001: {}})[0]
        self.assertEqual((l.fonte_preco, l.aviso_anuncio), (relatorios.FONTE_VINCULO, ""))

    def test_divergencias_mostram_a_fonte(self):
        l = self.comp({"MLB1": [anuncio("MLB1", 40.0)]})
        linhas = abas.linhas_divergencias([l], self.cfg, datetime(2026, 12, 3, 9, 0))
        self.assertEqual(linhas[0][-1], "Fonte do preço no Bling")
        self.assertEqual(linhas[1][-1], relatorios.FONTE_ANUNCIO)

    def test_anuncio_sem_vinculo_vira_vinculo_de_leitura(self):
        class C:
            def __init__(self):
                self.feitas = []

            def get(self, caminho, params=None):
                self.feitas.append(caminho)
                return {"data": {"produto": {"id": 1}}}
        c = C()
        anuncios = {"MLB1": [anuncio("MLB1", 45.28)], "MLB0000000001": [leitura.Anuncio(58, "MLB0000000001", 47.15, "Publicado")]}
        existentes = [vinc(100001, 1, 45.28, "mlb1")]
        novos = leitura.vinculos_de_anuncios_sem_vinculo(c, 100001, "MercadoLivre", anuncios, existentes, PRODUTOS)
        self.assertEqual(c.feitas, ["/anuncios/58"])  # só o anúncio sem vínculo pede o detalhe
        self.assertEqual([(v.codigo_produto, v.codigo_no_canal, v.preco, v.id) for v in novos],
                         [("900002", "MLB0000000001", 47.15, 0)])
        comp = relatorios.comparar(PRECOS, LOJAS, existentes + novos, None, {100001: anuncios})
        sit = {l.vinculo.codigo_no_canal.upper(): (l.fonte_preco, l.situacao) for l in comp}
        self.assertEqual(sit["MLB0000000001"], (relatorios.FONTE_ANUNCIO, "Bate"))
        self.assertEqual(sit["MLB1"], (relatorios.FONTE_ANUNCIO, "Diverge"))

    def test_envio_nunca_grava_no_vinculo_um_preco_que_veio_do_anuncio(self):
        from pricebot import envio
        lojas = [planilha.Loja("Mercado Livre", "LOJA ML 1", 100001, True, "", True)]
        canais, faixa = set(envio.CANAIS_COM_ENVIO), dict(envio.FAIXA_SEM_REGRA)
        envio.CANAIS_COM_ENVIO.add("Mercado Livre")  # finge o ML liberado
        envio.FAIXA_SEM_REGRA.clear()
        try:
            comp = relatorios.comparar(PRECOS, lojas, [vinc(100001, 1, 45.28)], None,
                                       {100001: {"MLB1": [anuncio("MLB1", 40.0)]}})
            aprov = envio.ler_aprovacoes([CAB_SIM, sim_linha("900002", "LOJA ML 1", "MLB1", 40.0, 47.15, "TRUE")])
            it = envio.conferir(aprov, comp, nao_mexer.NaoMexer())
            self.assertIn("o envio por anúncio ainda não existe", it[0].motivo)
        finally:
            envio.CANAIS_COM_ENVIO.clear(); envio.CANAIS_COM_ENVIO.update(canais)
            envio.FAIXA_SEM_REGRA.clear(); envio.FAIXA_SEM_REGRA.update(faixa)


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------- 3.1b: Mercado Livre (só leitura)
from pricebot import leitura_ml, ml  # noqa: E402


def cliente_ml(respostas, tok=None, relogio=1000.0):
    """respostas: dict caminho -> resposta (ou int = erro HTTP) ou lista consumida em ordem."""
    feitas = []

    def transporte(req):
        feitas.append(req)
        caminho = req.full_url.split("api.mercadolibre.com", 1)[1].split("?")[0]
        r = respostas[caminho]
        if isinstance(r, list):
            r = r.pop(0)
        if isinstance(r, int):
            raise http_erro(r)
        return r

    tok = tok or {"access_token": "A", "refresh_token": "R", "expires_in": 21600, "obtido_em": relogio, "user_id": 9}
    c = ml.ClienteML(GuardaMemoria(tok), "id", "seg", transporte=transporte,
                     dormir=lambda s: None, relogio=lambda: relogio)
    return c, feitas


class TestML(unittest.TestCase):
    def test_ml_so_le(self):
        """O cliente do ML não tem gravação: só GET, e o único POST é o de renovar o token."""
        for nome in ("ml.py", "leitura_ml.py"):
            txt = (RAIZ / nome).read_text(encoding="utf-8")
            for proibido in ('"PUT"', '"PATCH"', '"DELETE"', "gravar"):
                self.assertNotIn(proibido, txt, f"{nome} contém {proibido}")
        self.assertEqual((RAIZ / "ml.py").read_text(encoding="utf-8").count('method="POST"'), 1)
        self.assertEqual((RAIZ / "leitura_ml.py").read_text(encoding="utf-8").count("method="), 0)

    def test_token_vencido_renova_e_salva_o_refresh_novo(self):
        c, feitas = cliente_ml({"/oauth/token": {"access_token": "B", "refresh_token": "R2", "expires_in": 21600},
                                "/users/9/items/search": {"results": [], "scroll_id": None}},
                               tok={"access_token": "A", "refresh_token": "R", "expires_in": 21600,
                                    "obtido_em": 0, "user_id": 9}, relogio=50000.0)
        list(c.ids_dos_anuncios())
        self.assertEqual(feitas[0].get_method(), "POST")
        self.assertIn(b"grant_type=refresh_token", feitas[0].data)
        self.assertEqual(c.guarda.tok["refresh_token"], "R2")
        self.assertEqual(c.guarda.tok["user_id"], 9)  # o ML não devolve sempre; não pode perder
        self.assertEqual(feitas[1].get_method(), "GET")
        self.assertEqual(feitas[1].headers["Authorization"], "Bearer B")

    def test_renovacao_recusada_para_com_token_invalido(self):
        c, _ = cliente_ml({"/oauth/token": 400}, tok={"access_token": "A", "refresh_token": "R",
                                                      "expires_in": 1, "obtido_em": 0, "user_id": 9})
        with self.assertRaises(ml.TokenMLInvalido):
            c.get("/users/me")

    def test_404_com_ausente_ok_e_none(self):
        c, _ = cliente_ml({"/pricing-automation/items/MLB1/automation": 404})
        self.assertIsNone(c.get("/pricing-automation/items/MLB1/automation", ausente_ok=True))
        c, _ = cliente_ml({"/x": 404})
        with self.assertRaises(ml.ErroML):
            c.get("/x")

    def test_scan_segue_o_scroll_id(self):
        c, feitas = cliente_ml({"/users/9/items/search": [
            {"results": ["MLB1", "MLB2"], "scroll_id": "s1"},
            {"results": ["mlb3"], "scroll_id": "s2"},
            {"results": [], "scroll_id": "s3"}]})
        self.assertEqual(list(c.ids_dos_anuncios()), ["MLB1", "MLB2", "mlb3"])
        self.assertIn("scroll_id=s1", feitas[1].full_url)

    def test_itens_em_lotes_de_20(self):
        ids = [f"MLB{i}" for i in range(45)]
        resp = [[{"status_code": 200, "body": {"id": i, "price": 10.0, "original_price": None, "status": "active"}}
                 for i in ids[n:n + 20]] for n in (0, 20, 40)]
        resp[0][0] = {"status_code": 404, "body": {}}
        c, feitas = cliente_ml({"/items/bulk": resp})
        itens = leitura_ml.ler_itens(c, ids)
        self.assertEqual(len(feitas), 3)
        self.assertEqual(len(itens), 44)

    def test_promocoes_started_e_pending_ativos_e_pausados(self):
        def itens(*mlbs, prox=None):
            r = {"results": [{"id": m, "status": "started"} for m in mlbs]}
            if prox:
                r["paging"] = {"search_after": prox}
            return r
        c, feitas = cliente_ml({
            "/seller-promotions/users/9": {"results": [
                {"id": "P-1", "type": "DEAL", "status": "started"},
                {"id": "P-2", "type": "SMART", "status": "finished"}], "paging": {"total": 2}},
            "/seller-promotions/promotions/P-1/items": [
                itens("MLB1", prox="x"), itens("MLB2"),  # started, ativos (2 páginas)
                itens("MLB3"),                           # started, pausados
                itens(), itens()],                       # pending
        })
        p = leitura_ml.ler_promocoes(c)
        self.assertEqual(set(p), {"MLB1", "MLB2", "MLB3"})
        self.assertFalse(any("P-2" in f.full_url for f in feitas))  # promoção encerrada não é lida
        self.assertTrue(any("search_after=x" in f.full_url for f in feitas))

    def test_automacao_le_so_os_automatizados(self):
        c, feitas = cliente_ml({
            "/pricing-automation/users/9/items": {"items": ["MLB1", "MLB2"], "paging": {"total": 2}},
            "/pricing-automation/items/MLB1/automation": {"status": "ACTIVE"},
            "/pricing-automation/items/MLB2/automation": {"status": "PAUSED", "status_detail": {"cause": "PROMO"}},
        })
        self.assertEqual(leitura_ml.ler_automacao(c), {"MLB1": "ACTIVE", "MLB2": "PAUSED (PROMO)"})
        self.assertEqual(len(feitas), 3)

    def leitura(self):
        return leitura_ml.LeituraML(
            itens={"MLB1": leitura_ml.ItemML("MLB1", 40.0, 50.0, "active"),   # desconto sem promoção listada
                   "MLB2": leitura_ml.ItemML("MLB2", 47.15, None, "active"),
                   "MLB3": leitura_ml.ItemML("MLB3", 30.0, None, "paused")},
            promocoes={"MLB3": ["DEAL started"]}, automacao={"MLB4": "ACTIVE"})

    def test_motivo_de_protecao(self):
        lido = self.leitura()
        self.assertIn("desconto ativo", lido.motivo("mlb1"))
        self.assertIsNone(lido.motivo("MLB2"))
        self.assertIn("DEAL started", lido.motivo("MLB3"))
        self.assertIn("precificação automática", lido.motivo("MLB4"))

    def test_regras_automaticas_so_no_ml_e_somadas_as_do_dono(self):
        v = [vinc(100001, 1, 45.28, "MLB1"), vinc(100001, 1, 45.28, "MLB2"),
             vinc(100003, 1, 48.33, "MLB1")]  # mesmo código em outra loja (Magalu): não vale
        auto = leitura_ml.regras_automaticas(self.leitura(), LOJAS, v, PRECOS, "03/12/2026")
        self.assertEqual([(r.anuncio, r.origem) for r in auto.regras], [("MLB1", "Automático ML")])
        ml_ids = {lj.id for lj in LOJAS if lj.canal == "Mercado Livre"}
        self.assertEqual(auto.regras[0].lojas, frozenset(ml_ids))
        # as linhas do dono continuam, na frente das automáticas
        dono = nao_mexer.ler([["Código do kit", "Loja", "Motivo"], [PRODUTOS[2].codigo, "Todas", "liquidação"]],
                             LOJAS, PRECOS)
        junto = dono.juntar(auto)
        self.assertEqual([r.origem for r in junto.regras], ["Dono", "Automático ML"])
        comp = relatorios.comparar(PRECOS, LOJAS, v, junto)
        self.assertTrue(comp[0].nao_mexer or comp[1].nao_mexer)
        self.assertEqual(sum(l.nao_mexer for l in comp if l.loja.id == 100001), 1)

    def test_preco_do_portal_ml_vence_o_do_bling(self):
        lido = self.leitura()
        v = [vinc(100001, 1, 45.28, "MLB2")]
        l = relatorios.comparar(PRECOS, LOJAS, v, None, {100001: {"MLB2": [anuncio("MLB2", 44.0)]}}, lido.itens)[0]
        self.assertEqual((l.preco_bling, l.fonte_preco, l.aviso_anuncio), (47.15, relatorios.FONTE_ML, ""))
        self.assertEqual(l.situacao, "Bate")
        self.assertNotIn(relatorios.AVISO_ANUNCIO, relatorios.alertas(l, planilha.Config()))
        # com desconto: compara o preço original e avisa quanto o comprador paga
        l = relatorios.comparar(PRECOS, LOJAS, [vinc(100001, 1, 45.28, "MLB1")], None, None, lido.itens)[0]
        self.assertEqual(l.preco_bling, 50.0)
        self.assertIn("R$ 40,00", l.aviso_anuncio)
        # anúncio que o ML não devolveu: fica como antes (Bling)
        l = relatorios.comparar(PRECOS, LOJAS, [vinc(100001, 1, 45.28, "MLB9")], None, None, lido.itens)[0]
        self.assertEqual(l.fonte_preco, relatorios.FONTE_VINCULO)

    def test_portal_ml_so_vale_nas_lojas_do_ml(self):
        lido = self.leitura()
        l = relatorios.comparar(PRECOS, LOJAS, [vinc(100003, 1, 48.33, "MLB2")], None, None, lido.itens)[0]
        self.assertEqual(l.fonte_preco, relatorios.FONTE_VINCULO)

    def test_envio_nunca_grava_preco_lido_no_ml(self):
        from pricebot import envio
        self.assertIn("if l.fonte_preco != FONTE_VINCULO", (RAIZ / "envio.py").read_text(encoding="utf-8"))

    def test_falha_no_ml_vira_falha_da_rodada_mas_sem_ml_configurado_nao(self):
        from pricebot.__main__ import falhas, _ler_ml
        self.assertIsNone(falhas({"ml": {"lido": False, "motivo": "app do ML ainda não configurado"}}))
        self.assertIn("Mercado Livre", falhas({"ml": {"lido": False, "erro": "401"}}))

        class Quebra:
            chamadas = 0
            def ids_dos_anuncios(self):
                raise ml.TokenMLInvalido("vencido")
        itens, regras, res = _ler_ml(Quebra(), LOJAS, PRECOS, [], datetime(2026, 12, 3))
        self.assertIsNone(itens)
        self.assertEqual(regras.regras, [])
        self.assertIn("vencido", res["erro"])
