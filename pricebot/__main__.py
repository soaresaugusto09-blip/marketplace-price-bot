"""Robô de preço multiloja — F2 (leitura) e F3 (envio com aprovação).

Sem opção: lê a planilha e o Bling e monta a Simulação e os relatórios. Não grava nada no Bling.
--previa: faz toda a conferência do envio dos itens aprovados, mas não grava (só o Histórico).
--enviar: grava no Bling os itens aprovados que passarem nas travas (ver envio.py).
--voltar ID: volta o último envio do vínculo ID ao preço antigo.

Uso:
    python -m pricebot --google                  # lê e escreve no Google Sheets (conta de serviço)
    python -m pricebot --google --previa --limite 1
    python -m pricebot --entrada DIR --saida DIR # usa cópias locais das abas (JSON)

Variáveis de ambiente:
    BLING_TOKEN_FILE            arquivo do token (padrão: .bling_token.json)
    BLING_CLIENT_ID / _SECRET   para renovar o token quando vencer
    PLANILHA_ID                 ID da planilha nova
    GOOGLE_CREDENCIAIS          caminho do JSON da conta de serviço (ou o próprio JSON)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import abas, envio, leitura, leitura_ml, nao_mexer as nm_mod, planilha, relatorios
from .bling import ClienteBling, ErroApi, GuardaTokenArquivo, GuardaTokenCifrado, TokenInvalido
from .ml import ClienteML

BRASILIA = timezone(timedelta(hours=-3))


class FonteLocal:
    def __init__(self, entrada: Path, saida: Path):
        self.entrada, self.saida = entrada, saida

    def ler(self, aba: str) -> list[list]:
        return json.loads((self.entrada / f"{aba}.json").read_text(encoding="utf-8"))

    def ler_se_existir(self, aba: str) -> list[list]:
        for pasta in (self.saida, self.entrada):
            arq = pasta / f"{aba}.json"
            if arq.exists():
                return json.loads(arq.read_text(encoding="utf-8"))
        return []

    def escrever(self, aba: str, linhas: list[list]) -> None:
        self.saida.mkdir(parents=True, exist_ok=True)
        (self.saida / f"{aba}.json").write_text(json.dumps(linhas, ensure_ascii=False, indent=0), encoding="utf-8")

    def acrescentar(self, aba: str, cab: list, linhas: list[list]) -> None:
        atuais = self.ler_se_existir(aba) or [cab]
        self.escrever(aba, atuais + linhas)

    def caixas(self, aba: str, coluna: int, linhas: list[int]) -> None:
        """No Google vira caixa de marcar; nas cópias locais não há o que fazer."""

    def formatar_simulacao(self, linhas: list[list]) -> None:
        """No Google vira cor, porcentagem e filtro; nas cópias locais não há o que fazer."""


class FonteGoogle:
    def __init__(self, planilha_id: str, credenciais: str):
        import gspread
        from google.oauth2.service_account import Credentials
        info = json.loads(credenciais) if credenciais.strip().startswith("{") else \
            json.loads(Path(credenciais).read_text(encoding="utf-8"))
        cred = Credentials.from_service_account_info(
            info, scopes=["https://www.googleapis.com/auth/spreadsheets"])
        self.doc = gspread.authorize(cred).open_by_key(planilha_id)

    def ler(self, aba: str) -> list[list]:
        return self.doc.worksheet(aba).get_all_values(value_render_option="UNFORMATTED_VALUE")

    def ler_se_existir(self, aba: str) -> list[list]:
        import gspread
        try:
            return self.ler(aba)
        except gspread.WorksheetNotFound:
            return []

    def acrescentar(self, aba: str, cab: list, linhas: list[list]) -> None:
        """Acrescenta no fim (o Histórico nunca é apagado)."""
        import gspread
        if not linhas:
            return
        try:
            ws = self.doc.worksheet(aba)
        except gspread.WorksheetNotFound:
            ws = self.doc.add_worksheet(aba, rows=200, cols=len(cab))
            ws.update([cab], "A1", value_input_option="RAW")
        ws.append_rows(linhas, value_input_option="RAW", insert_data_option="INSERT_ROWS",
                       table_range="A1")

    def guarda_token(self, chave: str, celula: str = "A1") -> GuardaTokenCifrado:
        """A1 = token do Bling; A2 = token do Mercado Livre (3.1b)."""
        import gspread
        try:
            ws = self.doc.worksheet(GuardaTokenCifrado.ABA)
        except gspread.WorksheetNotFound:
            ws = self.doc.add_worksheet(GuardaTokenCifrado.ABA, rows=5, cols=2)
            ws.hide()
        return GuardaTokenCifrado(lambda: ws.acell(celula).value or "",
                                  lambda s: ws.update([[s]], celula, value_input_option="RAW"), chave)

    def caixas(self, aba: str, coluna: int, linhas: list[int]) -> None:
        """Põe caixa de marcar (validação TRUE/FALSE) só nas `linhas` (índices, 0 = cabeçalho) da
        `coluna` (0 = A), e tira de todo o resto da coluna (rodapé e sobra de rodadas mais longas)."""
        ws = self.doc.worksheet(aba)
        faixa = lambda ini, fim: {"sheetId": ws.id, "startRowIndex": ini, "endRowIndex": fim,
                                  "startColumnIndex": coluna, "endColumnIndex": coluna + 1}
        pedidos = [{"setDataValidation": {"range": faixa(1, ws.row_count)}}]  # sem "rule" = apaga
        blocos, ini, ant = [], None, None
        for n in sorted(linhas):
            if ini is None:
                ini = ant = n
            elif n == ant + 1:
                ant = n
            else:
                blocos.append((ini, ant)); ini = ant = n
        if ini is not None:
            blocos.append((ini, ant))
        regra = {"condition": {"type": "BOOLEAN"}, "strict": True, "showCustomUi": True}
        pedidos += [{"setDataValidation": {"range": faixa(a, b + 1), "rule": regra}} for a, b in blocos]
        self.doc.batch_update({"requests": pedidos})

    def formatar_simulacao(self, linhas: list[list]) -> None:
        """3.1d: refeito a cada rodada, porque o tamanho do resumo e da tabela muda. Zera o formato da aba
        e aplica: resumo em negrito, cabeçalho fixo, R$ e % nas colunas, cor da linha pela coluna Cor
        e filtro na tabela (para filtrar por loja ou por cor). Não mexe nos valores nem nas caixas."""
        ws = self.doc.worksheet(abas.ABA_SIMULACAO)
        meta = self.doc.fetch_sheet_metadata({"fields": "sheets(properties(sheetId),conditionalFormats,basicFilter)"})
        info = next(x for x in meta["sheets"] if x["properties"]["sheetId"] == ws.id)
        cab = abas.CAB_SIMULACAO
        h, fim = abas.faixa_da_tabela(linhas)
        sid = ws.id

        def faixa(l0, l1, c0=0, c1=len(cab)):
            return {"sheetId": sid, "startRowIndex": l0, "endRowIndex": l1, "startColumnIndex": c0, "endColumnIndex": c1}

        def fmt(rng, f, campos):
            return {"repeatCell": {"range": rng, "cell": {"userEnteredFormat": f}, "fields": campos}}

        def col(nome):
            return cab.index(nome)

        cinza = {"red": 0.9, "green": 0.9, "blue": 0.9}
        pedidos = []
        if info.get("basicFilter"):
            pedidos.append({"clearBasicFilter": {"sheetId": sid}})
        pedidos += [{"deleteConditionalFormatRule": {"sheetId": sid, "index": 0}}
                    for _ in info.get("conditionalFormats", [])]
        pedidos += [
            fmt({"sheetId": sid}, {}, "userEnteredFormat"),
            {"updateSheetProperties": {"properties": {"sheetId": sid, "gridProperties": {"frozenRowCount": h + 1}},
                                       "fields": "gridProperties.frozenRowCount"}},
            fmt(faixa(0, 1), {"textFormat": {"bold": True, "fontSize": 11}}, "userEnteredFormat.textFormat"),
            fmt(faixa(h - 1, h), {"textFormat": {"italic": True}}, "userEnteredFormat.textFormat"),
            fmt(faixa(h, h + 1), {"textFormat": {"bold": True}, "backgroundColor": cinza, "wrapStrategy": "WRAP"},
                "userEnteredFormat(textFormat,backgroundColor,wrapStrategy)"),
            fmt(faixa(h, fim, col("Cor"), col("Cor") + 1), {"horizontalAlignment": "CENTER"},
                "userEnteredFormat.horizontalAlignment"),
        ]
        for nome in abas.COLUNAS_PORCENTO:
            pedidos.append(fmt(faixa(h + 1, fim, col(nome), col(nome) + 1),
                               {"numberFormat": {"type": "PERCENT", "pattern": "0.0%"}}, "userEnteredFormat.numberFormat"))
        for nome in abas.COLUNAS_REAIS:
            pedidos.append(fmt(faixa(h + 1, fim, col(nome), col(nome) + 1),
                               {"numberFormat": {"type": "CURRENCY", "pattern": "\"R$\" #,##0.00"}},
                               "userEnteredFormat.numberFormat"))
        cores = {abas.VERDE: {"red": 0.85, "green": 0.92, "blue": 0.83},
                 abas.AMARELO: {"red": 1.0, "green": 0.95, "blue": 0.8},
                 abas.VERMELHO: {"red": 0.96, "green": 0.8, "blue": 0.8}}
        for i, (emoji, rgb) in enumerate(cores.items()):
            pedidos.append({"addConditionalFormatRule": {"index": i, "rule": {
                "ranges": [faixa(h + 1, fim)],
                "booleanRule": {"condition": {"type": "CUSTOM_FORMULA",
                                              "values": [{"userEnteredValue": f'=$A{h + 2}="{emoji}"'}]},
                                "format": {"backgroundColor": rgb}}}}})
        pedidos.append({"setBasicFilter": {"filter": {"range": faixa(h, fim)}}})
        larguras = {"Cor": 55, "Loja": 150, "Código do kit": 90, "Nome": 300, "Anúncio no canal": 120,
                    "Aprovar": 70, "Alerta": 520}
        for nome, px in larguras.items():
            pedidos.append({"updateDimensionProperties": {
                "range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": col(nome), "endIndex": col(nome) + 1},
                "properties": {"pixelSize": px}, "fields": "pixelSize"}})
        self.doc.batch_update({"requests": pedidos})

    def escrever(self, aba: str, linhas: list[list]) -> None:
        import gspread
        try:
            ws = self.doc.worksheet(aba)
        except gspread.WorksheetNotFound:
            ws = self.doc.add_worksheet(aba, rows=max(len(linhas) + 50, 100), cols=12)
        larg = max(len(l) for l in linhas)
        if ws.col_count < larg or ws.row_count < len(linhas):
            ws.resize(rows=max(ws.row_count, len(linhas) + 50), cols=max(ws.col_count, larg))
        ws.batch_clear(["A2:Z"])
        ws.update([l + [""] * (larg - len(l)) for l in linhas], "A1", value_input_option="RAW")


def _ler_ml(cliente_ml, lojas, base, vinculos, agora):
    """3.1b: lê o ML (se o app do ML estiver configurado) e devolve (itens por MLB, regras automáticas,
    resumo). Falha no ML não derruba a leitura do Bling: o resumo leva o erro e a rodada termina como falha
    no fim (para o GitHub mandar o e-mail), depois de atualizar a planilha."""
    if cliente_ml is None:
        return None, nm_mod.NaoMexer(), {"lido": False, "motivo": "app do ML ainda não configurado"}
    try:
        lido = leitura_ml.ler_tudo(cliente_ml)
    except ErroApi as e:  # TokenMLInvalido e ErroML herdam de ErroApi
        return None, nm_mod.NaoMexer(), {"lido": False, "erro": str(e)}
    regras = leitura_ml.regras_automaticas(lido, lojas, vinculos, base, agora.strftime("%d/%m/%Y"))
    return lido.itens, regras, {"lido": True, "anuncios": len(lido.itens),
                                "em_promocao": len(lido.promocoes), "com_automacao": len(lido.automacao),
                                "protegidos_automatico": len(regras.regras), "chamadas_api_ml": cliente_ml.chamadas}


def _ler_tudo(fonte, cliente: ClienteBling, so_lojas_com_envio: bool = False, cliente_ml=None, agora=None):
    lojas = planilha.ler_lojas(fonte.ler("Lojas"))
    base = planilha.ler_precos(fonte.ler("Preço calculado"))
    cfg = planilha.ler_config(fonte.ler("Configuração"))
    nao_mexer = nm_mod.ler(fonte.ler("Não mexer"), lojas, base)

    produtos = leitura.ler_produtos(cliente)
    vinculos, anuncios = [], {}
    for lj in lojas:
        if lj.ativa and (not so_lojas_com_envio or lj.canal in envio.CANAIS_COM_ENVIO):
            vinculos += leitura.ler_vinculos(cliente, lj.id, produtos)
            if lj.canal in leitura.TIPO_INTEGRACAO:  # 3.1a: no ML vale o preço do anúncio
                tipo = leitura.TIPO_INTEGRACAO[lj.canal]
                anuncios[lj.id] = leitura.ler_anuncios(cliente, lj.id, tipo)
                vinculos += leitura.vinculos_de_anuncios_sem_vinculo(cliente, lj.id, tipo, anuncios[lj.id],
                                                                     vinculos, produtos)
    # No envio (só Magalu hoje), as regras do ML não valem para nenhuma loja liberada: não lê o ML de novo
    # (a leitura completa vem logo depois, no rodar), e uma falha do ML não derruba um envio da Magalu.
    ml_aqui = None if so_lojas_com_envio and "Mercado Livre" not in envio.CANAIS_COM_ENVIO else cliente_ml
    itens_ml, auto, resumo_ml = _ler_ml(ml_aqui, lojas, base, vinculos, agora or datetime.now(BRASILIA))
    nao_mexer = nao_mexer.juntar(auto)
    comp = relatorios.comparar(base, lojas, vinculos, nao_mexer, anuncios, itens_ml)
    _ler_tudo.resumo_ml = resumo_ml
    return lojas, base, cfg, nao_mexer, produtos, vinculos, comp


def enviar_aprovados(fonte, cliente: ClienteBling, agora: datetime, gravar: bool, limite: int,
                     cliente_ml=None) -> tuple[dict, set]:
    """3.2: lê as caixas Aprovar da Simulação, relê tudo e envia (ou só prevê) o que passar nas travas.
    Devolve o resumo e as chaves dos itens tentados (a marca Aprovar deles cai na reescrita)."""
    aprov = envio.ler_aprovacoes(fonte.ler_se_existir(abas.ABA_SIMULACAO))
    if not aprov:
        return {"aprovados": 0}, set()
    lojas, _, _, nao_mexer, _, _, comp = _ler_tudo(fonte, cliente, so_lojas_com_envio=True,
                                                   cliente_ml=cliente_ml, agora=agora)
    itens = envio.conferir(aprov, comp, nao_mexer, lojas)
    hist = envio.enviar(itens, cliente, agora, gravar=gravar, limite=limite)
    # Primeiro no log do GitHub: se a gravação na planilha falhar, o registro do que foi ao Bling fica lá.
    for h in hist:
        print("HISTÓRICO " + json.dumps(dict(zip(envio.CAB_HISTORICO, h)), ensure_ascii=False), file=sys.stderr)
    fonte.acrescentar(envio.ABA_HISTORICO, envio.CAB_HISTORICO, hist)
    res = {}
    for h in hist:
        res[h[9]] = res.get(h[9], 0) + 1
    return {"aprovados": len(aprov), "resultado": res}, envio.chaves_tentadas(hist)


def rodar(fonte, cliente: ClienteBling, agora: datetime, descartar: set = frozenset(), gravados: int = 0,
          cliente_ml=None) -> dict:
    lojas, base, cfg, nao_mexer, produtos, vinculos, comp = _ler_tudo(fonte, cliente, cliente_ml=cliente_ml, agora=agora)
    sim = relatorios.simulacao(comp, cfg)
    cat = relatorios.catalogo(base, produtos, lojas, vinculos)
    pul = relatorios.pulados(comp)
    sem_anuncio = relatorios.regras_sem_anuncio(nao_mexer, comp)

    linhas_sim = abas.linhas_simulacao(sim, cfg, agora, gravados)
    mantidas = envio.manter_aprovacoes(linhas_sim, fonte.ler_se_existir(abas.ABA_SIMULACAO), descartar)
    fonte.escrever(abas.ABA_SIMULACAO, linhas_sim)
    fonte.formatar_simulacao(linhas_sim)
    fonte.caixas(abas.ABA_SIMULACAO, abas.CAB_SIMULACAO.index("Aprovar"), abas.linhas_com_caixa(linhas_sim))
    fonte.escrever(abas.ABA_DIVERGENCIAS, abas.linhas_divergencias(comp, cfg, agora))
    fonte.escrever(abas.ABA_CATALOGO, abas.linhas_catalogo(cat, agora))
    fonte.escrever(abas.ABA_NAO_MEXER, abas.linhas_nao_mexer(pul, nao_mexer, sem_anuncio, agora))

    situacoes = {}
    for l in comp:
        situacoes[l.situacao] = situacoes.get(l.situacao, 0) + 1
    return {
        "produtos_no_bling": len(produtos), "vinculos_lidos": len(vinculos), "linhas_na_base": len(base),
        "comparados": len(comp), "por_situacao": situacoes,
        "preco_do_anuncio": sum(l.fonte_preco == relatorios.FONTE_ANUNCIO for l in comp),
        "anuncio_nao_achado": sum(l.aviso_anuncio == relatorios.AVISO_SEM_ANUNCIO for l in comp), "na_simulacao": len(sim),
        "aprovacoes_mantidas": mantidas,
        "nao_mexer_regras": len(nao_mexer.regras), "nao_mexer_pulados": len(pul),
        "nao_mexer_pulados_que_mudariam": sum(l.situacao == "Diverge" for l in pul),
        "nao_mexer_sem_anuncio": len(sem_anuncio), "nao_mexer_linhas_com_problema": len(nao_mexer.problemas),
        "ativos_fora_da_base": len(cat.ativos_fora_da_base), "base_com_problema": len(cat.base_com_problema),
        "chamadas_api": cliente.chamadas,
        "preco_do_portal_ml": sum(l.fonte_preco == relatorios.FONTE_ML for l in comp),
        "ml": getattr(_ler_tudo, "resumo_ml", {}),
    }


def falhas(resumo: dict) -> str | None:
    """3.6: o robô segue depois de um erro num item, mas a rodada tem de terminar como falha,
    para o GitHub mandar o e-mail. None = tudo certo."""
    erros = resumo.get("envio", {}).get("resultado", {}).get(envio.ERRO, 0)
    if erros:
        return f"{erros} item(ns) com Erro no envio: veja o motivo na aba {envio.ABA_HISTORICO!r}"
    ml = resumo.get("ml") or {}
    if ml.get("erro"):
        return f"Não consegui ler o Mercado Livre ({ml['erro']}): as proteções automáticas do ML ficaram de fora"
    volta = resumo.get("volta")
    if volta and volta.get("Resultado") != envio.ENVIADO:
        return f"A volta não foi feita ({volta.get('Resultado')}): {volta.get('Detalhe')}"
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Robô de preço multiloja — leitura (F2) e envio com aprovação (F3)")
    ap.add_argument("--google", action="store_true", help="ler e escrever direto no Google Sheets")
    ap.add_argument("--entrada", type=Path, help="pasta com as abas em JSON")
    ap.add_argument("--saida", type=Path, help="pasta onde salvar as abas geradas")
    ap.add_argument("--semear-token", type=Path,
                    help="(uma vez) copia um token local para a planilha, cifrado; exige --google")
    modo = ap.add_mutually_exclusive_group()
    modo.add_argument("--previa", action="store_true", help="confere os itens aprovados sem gravar")
    modo.add_argument("--enviar", action="store_true", help="grava no Bling os itens aprovados")
    modo.add_argument("--voltar", type=int, metavar="ID_VINCULO",
                      help="volta o último envio deste vínculo ao preço antigo")
    ap.add_argument("--limite", type=int, default=1,
                    help="no máximo N itens gravados nesta rodada (padrão 1, como no botão; 0 = sem limite)")
    a = ap.parse_args(argv)

    if a.google:
        fonte = FonteGoogle(os.environ["PLANILHA_ID"], os.environ["GOOGLE_CREDENCIAIS"])
    elif a.entrada and a.saida:
        fonte = FonteLocal(a.entrada, a.saida)
    else:
        ap.error("use --google ou --entrada/--saida")

    if a.google and os.environ.get("BLING_TOKEN_CHAVE"):
        guarda = fonte.guarda_token(os.environ["BLING_TOKEN_CHAVE"])
        if a.semear_token:
            guarda.salvar(json.loads(a.semear_token.read_text(encoding="utf-8")))
            print("Token copiado (cifrado) para a aba _robo da planilha.")
            return 0
    else:
        guarda = GuardaTokenArquivo(os.environ.get("BLING_TOKEN_FILE", ".bling_token.json"))
    cliente = ClienteBling(guarda, os.environ.get("BLING_CLIENT_ID", ""), os.environ.get("BLING_CLIENT_SECRET", ""))
    # 3.1b: o ML só entra quando o app do ML existir (segredos ML_CLIENT_ID/ML_CLIENT_SECRET) e o token
    # estiver na célula A2 da aba _robo. Sem isso, o robô segue como antes.
    cliente_ml = None
    if a.google and os.environ.get("ML_CLIENT_ID") and os.environ.get("BLING_TOKEN_CHAVE"):
        cliente_ml = ClienteML(fonte.guarda_token(os.environ["BLING_TOKEN_CHAVE"], "A2"),
                               os.environ["ML_CLIENT_ID"], os.environ.get("ML_CLIENT_SECRET", ""))
    try:
        if os.environ.get("FORCAR_RENOVACAO", "").lower() == "true":
            novo = cliente.renovar_agora()
            print(f"Token renovado e guardado (refresh novo: {'sim' if novo.get('refresh_token') else 'não'}).",
                  file=sys.stderr)
        agora = datetime.now(BRASILIA)
        if a.voltar:
            linha = envio.voltar(fonte.ler_se_existir(envio.ABA_HISTORICO), a.voltar, cliente, agora)
            fonte.acrescentar(envio.ABA_HISTORICO, envio.CAB_HISTORICO, [linha])
            resumo = {"volta": dict(zip(envio.CAB_HISTORICO, linha))}
        else:
            resumo, tentados = {}, set()
            if a.previa or a.enviar:
                resumo["envio"], tentados = enviar_aprovados(fonte, cliente, agora, gravar=a.enviar, limite=a.limite,
                                                             cliente_ml=cliente_ml)
            gravados = resumo.get("envio", {}).get("resultado", {}).get(envio.ENVIADO, 0) if a.enviar else 0
            resumo.update(rodar(fonte, cliente, agora, tentados, gravados, cliente_ml))
    except TokenInvalido as e:
        print(f"TOKEN INVÁLIDO: {e}", file=sys.stderr)
        return 2
    except ErroApi as e:
        print(f"ERRO NA API DO BLING: {e}", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"NÃO FEITO: {e}", file=sys.stderr)
        return 1
    print(json.dumps(resumo, ensure_ascii=False, indent=2))
    problema = falhas(resumo)
    if problema:
        print(f"FALHA: {problema}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
