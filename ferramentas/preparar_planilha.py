"""3.1d — deixa a planilha pronta para o cliente (parte fixa, que o robô não refaz a cada rodada).

Pode rodar mais de uma vez: cada passo confere o que já existe antes de criar.
  1. Configuração: linha "Limite do verde" (8% até o dono responder).
  2. Aba "Mínimo e máximo": só fórmulas, lidas da aba "Preço calculado" (colunas BE a BJ).
  3. Leia-me reescrito em linguagem simples.
  4. Proteção só com aviso nas abas e colunas de fórmula (a conta do robô continua gravando).
  5. Abas técnicas escondidas e ordem das abas.

Uso (na pasta do robô):
    .venv\\Scripts\\python ferramentas\\preparar_planilha.py CAMINHO_CREDENCIAIS_GOOGLE PLANILHA_ID
"""

from __future__ import annotations

import sys

import gspread
from google.oauth2.service_account import Credentials

ABA_MINMAX = "Mínimo e máximo"
PC = "'Preço calculado'"
MARCA = "Robô 3.1d"  # descrição das proteções criadas aqui (para trocar sem duplicar)

ORDEM = ["Leia-me", "Simulação", ABA_MINMAX, "Não mexer", "Produtos", "Kits", "Tarifas", "Configuração",
         "Preço calculado", "Relatório: não mexer", "Relatório: catálogo", "Relatório: divergências",
         "Histórico de envios", "Lojas", "Histórico", "_robo"]
ESCONDER = ["Lojas", "Histórico", "_robo"]

# Colunas com fórmula (índice a partir de 0), conferidas na linha 2 em 03/12/2026.
FORMULAS = {"Produtos": [7, 15, 16], "Kits": [4, 5, 6, 7, 9, 10, 13, 14, 16]}
PROTEGER_INTEIRA = ["Preço calculado", ABA_MINMAX]

CAB_MINMAX = ["Código", "Nome",
              "Amazon DBA: mínimo (R$)", "Amazon DBA: máximo (R$)", "Amazon DBA: desconto máximo na promoção",
              "Mercado Livre: mínimo (R$)", "Mercado Livre: máximo (R$)", "Mercado Livre: desconto máximo na promoção",
              "Amazon FBA: mínimo (R$) (só os produtos do FBA)", "Amazon FBA: máximo (R$) (só os produtos do FBA)", "Amazon FBA: desconto máximo na promoção",
              "Atenção"]
_TEM = f"{PC}!A2:A<>\"\""
_DESCE = "=MAP({a}2:{a};{b}2:{b};LAMBDA(mn;mx;IF(OR(mn=\"\";mx=\"\";N(mx)=0);\"\";1-mn/mx)))"
FORM_MINMAX = {
    "A2": f"=FILTER({PC}!A2:B;{_TEM})",
    "C2": f"=FILTER({PC}!BE2:BF;{_TEM})",
    "E2": _DESCE.format(a="C", b="D"),
    "F2": f"=FILTER({PC}!BI2:BJ;{_TEM})",
    "H2": _DESCE.format(a="F", b="G"),
    "I2": f"=FILTER({PC}!BG2:BH;{_TEM})",
    "K2": _DESCE.format(a="I", b="J"),
    "L2": ("=MAP(A2:A;C2:C;D2:D;F2:F;G2:G;I2:I;J2:J;LAMBDA(c;a;b;d;e;f;g;IF(c=\"\";\"\";TRIM("
           "IF(N(a)>N(b);\"Amazon DBA: mínimo acima do máximo. \";\"\")&"
           "IF(N(d)>N(e);\"Mercado Livre: mínimo acima do máximo. \";\"\")&"
           "IF(N(f)>N(g);\"Amazon FBA: mínimo acima do máximo.\";\"\")))))"),
}

LEIA_ME = [
    ["Preço multiloja"],
    ["Atualizado em 03/12/2026."],
    [],
    ["O que esta planilha faz"],
    ["Você digita o custo de cada unidade (aba Produtos) e as tarifas dos canais (aba Tarifas). A planilha calcula sozinha o preço de todos os kits em todos os canais."],
    ["Uma vez por dia, entre 7h e 8h, um robô compara esses preços com os que estão no Bling e mostra na aba Simulação o que mudaria. Essa rodada só lê: não muda nenhum preço."],
    [],
    ["Seu dia a dia"],
    ["1. Mudou um custo? Atualize na aba Produtos, só na unidade. Os kits acompanham sozinhos."],
    ["2. Abra a aba Simulação. No topo há um resumo por loja e por cor. Para aprovar, veja \"Como aprovar um preço\" abaixo."],
    ["3. Para ver só uma loja ou só uma cor, use o filtro no cabeçalho da tabela (o ícone de funil em cada coluna)."],
    ["4. Mínimo e máximo para digitar nos portais do Mercado Livre e da Amazon: aba \"Mínimo e máximo\". A coluna \"desconto máximo na promoção\" mostra quantos por cento o preço pode cair numa promoção sem passar do mínimo. As colunas do FBA só valem para os produtos enviados ao FBA."],
    ["5. Algo que o robô não deve tocar (promoção, cupom, liquidação): anote na aba \"Não mexer\". Esses itens saem da Simulação."],
    [],
    ["As cores da Simulação"],
    ["🟢 Verde: o preço muda pouco (até o \"Limite do verde\" da aba Configuração) e não há nada de errado."],
    ["🟡 Amarelo: o preço muda mais do que o limite do verde. Vale dar uma olhada antes de aprovar."],
    ["🔴 Vermelho: o preço de hoje está abaixo do custo, a margem nova fica baixa, o anúncio tem problema (pausado ou não achado) ou é uma faixa de preço que o robô ainda não envia. Olhe antes."],
    ["A coluna Alerta explica o motivo de cada linha."],
    [],
    ["Como aprovar um preço (por enquanto, só na Magazine Luiza)"],
    ["Só é enviado ao Bling o que você aprovar marcando a caixa Aprovar. A cor da linha é só uma ajuda para conferir: verde não quer dizer aprovado. Linha sem caixa marcada nunca é enviada."],
    ["1. Abra a aba Simulação e filtre a coluna Loja por \"Magazine Luiza\" (ícone de funil no cabeçalho)."],
    ["2. Confira as linhas: preço de hoje, preço novo, variação, margem e a coluna Alerta."],
    ["3. Marque a caixa Aprovar (perto do fim da linha) só nas que você quer mudar. As outras ficam como estão."],
    ["4. Marcar a caixa não envia nada na hora. Por enquanto, o envio é feito pelo responsável pelo projeto, que roda o robô depois de combinar com você. Mais adiante, o envio dos aprovados vai passar a acontecer sozinho, num horário fixo do dia."],
    ["5. Na hora de enviar, o robô confere tudo de novo: se o preço mudou desde a aprovação, se o item entrou no \"Não mexer\", se o preço ficaria abaixo do custo. Se algo não bate, ele não envia e anota o motivo."],
    ["Depois do envio: a linha sai da Simulação, porque o preço do Bling passa a bater com o da planilha e não há mais nada a mudar. Ela não volta para aprovar de novo. Fica guardada na aba \"Histórico de envios\", com o preço antigo, o novo e a data, e dá para voltar ao preço antigo se precisar. Só aparece de novo na Simulação se você mudar o custo ou a tarifa daquele produto."],
    ["O que você não marcou continua na Simulação no dia seguinte. O que você marcou e ainda não foi enviado continua marcado, desde que os preços não mudem."],
    ["Linha sem caixa: o robô ainda não envia esse item. O motivo está na coluna Alerta (por exemplo, preços abaixo de R$ 79 na Magazine Luiza, até a taxa dessa faixa ser confirmada)."],
    ["Nos outros canais, a Simulação serve só para conferir, e o preço continua sendo mudado como hoje."],
    ["Achou um preço estranho, uma linha que não deveria estar ali ou algo confuso? Avise o responsável pelo projeto: é assim que a planilha vai sendo ajustada."],
    [],
    ["As abas"],
    ["Simulação: gerada pelo robô a cada rodada. Não digite nela, só marque a caixa Aprovar."],
    ["Mínimo e máximo: só fórmulas, para consulta."],
    ["Não mexer: você preenche (código do kit, loja, motivo)."],
    ["Produtos: você preenche custos e dados da unidade. As colunas de fórmula avisam se forem editadas."],
    ["Kits: gerados a partir da unidade. Exceções de custo e peso ficam nas colunas de exceção."],
    ["Tarifas: margem, comissão e taxas de cada canal. Nenhum número fica escondido nas fórmulas."],
    ["Configuração: limites (alerta de variação, limite do verde, margem baixa, mínimo e máximo)."],
    ["Preço calculado: só fórmulas. Não digitar aqui."],
    ["Relatório: não mexer, catálogo e divergências: gerados pelo robô, para consulta."],
    ["Histórico de envios: tudo o que o robô gravou no Bling."],
    ["Abas escondidas: Lojas (ligação com as lojas do Bling), _robo (acesso do robô ao Bling, não mexer) e Histórico (antiga, substituída pelo Histórico de envios)."],
    [],
    ["Proteção e cores do texto"],
    ["As abas e colunas de fórmula mostram um aviso se você tentar editar. Dá para seguir, mas o caminho certo é mudar o custo ou a tarifa, não a fórmula."],
    ["Texto azul: valor digitado. Texto preto: fórmula."],
]
TITULOS = {"Preço multiloja", "O que esta planilha faz", "Seu dia a dia", "As cores da Simulação",
           "Como aprovar um preço (por enquanto, só na Magazine Luiza)", "As abas", "Proteção e cores do texto"}


def abrir(cred_path: str, planilha_id: str) -> gspread.Spreadsheet:
    cred = Credentials.from_service_account_file(cred_path, scopes=["https://www.googleapis.com/auth/spreadsheets"])
    return gspread.authorize(cred).open_by_key(planilha_id)


def configuracao(doc) -> str:
    ws = doc.worksheet("Configuração")
    nomes = [str(x).strip().lower() for x in ws.col_values(1)]
    if any(n.startswith("limite do verde") for n in nomes):
        return "Configuração: 'Limite do verde' já existia"
    ws.append_row(["Limite do verde", "8%",
                   "Na Simulação, variação de até este valor fica verde (acima, amarelo). Provisório (decidido em 03/12): o dono ainda vai dizer o valor."],
                  value_input_option="USER_ENTERED", table_range="A1")
    return "Configuração: 'Limite do verde' = 5% acrescentado"


def minmax(doc) -> str:
    try:
        ws = doc.worksheet(ABA_MINMAX)
        criada = False
    except gspread.WorksheetNotFound:
        ws = doc.add_worksheet(ABA_MINMAX, rows=1000, cols=len(CAB_MINMAX))
        criada = True
    ws.batch_clear(["A1:Z"])
    ws.update([CAB_MINMAX], "A1", value_input_option="RAW")
    ws.batch_update([{"range": c, "values": [[f]]} for c, f in FORM_MINMAX.items()], value_input_option="USER_ENTERED")
    sid = ws.id

    def faixa(c0, c1, l0=1, l1=None):
        r = {"sheetId": sid, "startRowIndex": l0, "startColumnIndex": c0, "endColumnIndex": c1}
        if l1 is not None:
            r["endRowIndex"] = l1
        return r

    reais = {"numberFormat": {"type": "CURRENCY", "pattern": "\"R$\" #,##0.00"}}
    pct = {"numberFormat": {"type": "PERCENT", "pattern": "0.0%"}}
    pedidos = [
        {"updateSheetProperties": {"properties": {"sheetId": sid, "gridProperties": {"frozenRowCount": 1, "frozenColumnCount": 2}},
                                   "fields": "gridProperties(frozenRowCount,frozenColumnCount)"}},
        {"repeatCell": {"range": faixa(0, len(CAB_MINMAX), 0, 1),
                        "cell": {"userEnteredFormat": {"textFormat": {"bold": True}, "wrapStrategy": "WRAP",
                                                       "backgroundColor": {"red": 0.9, "green": 0.9, "blue": 0.9}}},
                        "fields": "userEnteredFormat(textFormat,wrapStrategy,backgroundColor)"}},
    ]
    for c in (2, 3, 5, 6, 8, 9):
        pedidos.append({"repeatCell": {"range": faixa(c, c + 1), "cell": {"userEnteredFormat": reais},
                                       "fields": "userEnteredFormat.numberFormat"}})
    for c in (4, 7, 10):
        pedidos.append({"repeatCell": {"range": faixa(c, c + 1), "cell": {"userEnteredFormat": pct},
                                       "fields": "userEnteredFormat.numberFormat"}})
    pedidos.append({"addConditionalFormatRule": {"index": 0, "rule": {
        "ranges": [faixa(0, len(CAB_MINMAX))],
        "booleanRule": {"condition": {"type": "CUSTOM_FORMULA", "values": [{"userEnteredValue": "=$L2<>\"\""}]},
                        "format": {"backgroundColor": {"red": 0.96, "green": 0.8, "blue": 0.8}}}}}} if criada else None)
    for c, px in ((1, 320), (11, 330)):
        pedidos.append({"updateDimensionProperties": {"range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": c, "endIndex": c + 1},
                                                      "properties": {"pixelSize": px}, "fields": "pixelSize"}})
    meta = doc.fetch_sheet_metadata({"fields": "sheets(properties(sheetId),basicFilter)"})
    if not any(s["properties"]["sheetId"] == sid and s.get("basicFilter") for s in meta["sheets"]):
        pedidos.append({"setBasicFilter": {"filter": {"range": {"sheetId": sid, "startRowIndex": 0,
                                                                "startColumnIndex": 0, "endColumnIndex": len(CAB_MINMAX)}}}})
    doc.batch_update({"requests": [p for p in pedidos if p]})
    return f"Aba '{ABA_MINMAX}' {'criada' if criada else 'refeita'}"


def leia_me(doc) -> str:
    ws = doc.worksheet("Leia-me")
    ws.batch_clear(["A1:Z"])
    ws.update(LEIA_ME, "A1", value_input_option="RAW")
    sid = ws.id
    pedidos = [{"repeatCell": {"range": {"sheetId": sid}, "cell": {"userEnteredFormat": {"wrapStrategy": "WRAP"}},
                               "fields": "userEnteredFormat"}},
               {"updateDimensionProperties": {"range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": 0, "endIndex": 1},
                                              "properties": {"pixelSize": 900}, "fields": "pixelSize"}}]
    for n, l in enumerate(LEIA_ME):
        if l and l[0] in TITULOS:
            tam = 14 if n == 0 else 11
            pedidos.append({"repeatCell": {"range": {"sheetId": sid, "startRowIndex": n, "endRowIndex": n + 1,
                                                     "startColumnIndex": 0, "endColumnIndex": 1},
                                           "cell": {"userEnteredFormat": {"textFormat": {"bold": True, "fontSize": tam},
                                                                          "wrapStrategy": "WRAP"}},
                                           "fields": "userEnteredFormat(textFormat,wrapStrategy)"}})
    doc.batch_update({"requests": pedidos})
    return f"Leia-me reescrito ({len(LEIA_ME)} linhas)"


def protecoes(doc) -> str:
    meta = doc.fetch_sheet_metadata({"fields": "sheets(properties(sheetId,title),protectedRanges(protectedRangeId,description))"})
    pedidos = [{"deleteProtectedRange": {"protectedRangeId": p["protectedRangeId"]}}
               for s in meta["sheets"] for p in s.get("protectedRanges", []) if p.get("description", "").startswith(MARCA)]
    ids = {s["properties"]["title"]: s["properties"]["sheetId"] for s in meta["sheets"]}
    for aba in PROTEGER_INTEIRA:
        pedidos.append({"addProtectedRange": {"protectedRange": {
            "range": {"sheetId": ids[aba]}, "warningOnly": True, "description": f"{MARCA}: só fórmulas"}}})
    n = 0
    for aba, cols in FORMULAS.items():
        for c in cols:
            pedidos.append({"addProtectedRange": {"protectedRange": {
                "range": {"sheetId": ids[aba], "startRowIndex": 1, "startColumnIndex": c, "endColumnIndex": c + 1},
                "warningOnly": True, "description": f"{MARCA}: coluna de fórmula"}}})
            n += 1
    doc.batch_update({"requests": pedidos})
    return f"Proteção com aviso: {len(PROTEGER_INTEIRA)} abas inteiras e {n} colunas de fórmula"


def ordem_e_esconder(doc) -> str:
    meta = doc.fetch_sheet_metadata({"fields": "sheets(properties(sheetId,title))"})
    ids = {s["properties"]["title"]: s["properties"]["sheetId"] for s in meta["sheets"]}
    nomes = [t for t in ORDEM if t in ids] + [t for t in ids if t not in ORDEM]
    pedidos = [{"updateSheetProperties": {"properties": {"sheetId": ids[t], "index": i, "hidden": t in ESCONDER},
                                          "fields": "index,hidden"}} for i, t in enumerate(nomes)]
    doc.batch_update({"requests": pedidos})
    return f"Ordem das abas acertada; escondidas: {', '.join(t for t in ESCONDER if t in ids)}"


def main(argv: list[str]) -> int:
    so_leia_me = "--so-leia-me" in argv
    argv = [a for a in argv if a != "--so-leia-me"]
    if len(argv) != 2:
        print(__doc__)
        return 1
    doc = abrir(argv[0], argv[1])
    for passo in ((leia_me,) if so_leia_me else (configuracao, minmax, leia_me, protecoes, ordem_e_esconder)):
        print(passo(doc))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
