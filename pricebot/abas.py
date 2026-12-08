"""Monta as linhas que o robô escreve na planilha (Simulação e relatórios)."""

from __future__ import annotations

from datetime import datetime

from . import envio
from .planilha import Config
from .nao_mexer import NaoMexer, Regra
from .relatorios import Catalogo, LinhaComparacao, alertas

ABA_SIMULACAO = "Simulação"
ABA_DIVERGENCIAS = "Relatório: divergências"
ABA_CATALOGO = "Relatório: catálogo"
ABA_NAO_MEXER = "Relatório: não mexer"

ABAS_LIDAS = ["Preço calculado", "Lojas", "Configuração", "Não mexer"]


def _r(v):
    return "" if v is None else round(v, 2)


def _p(v):
    return "" if v is None else round(v, 4)


def pode_aprovar(l: LinhaComparacao) -> bool:
    """Só estas linhas ganham a caixa Aprovar (canal liberado no código e loja liberada na aba Lojas)."""
    return l.loja.canal in envio.CANAIS_COM_ENVIO and l.loja.envio_liberado


VERDE, AMARELO, VERMELHO = "🟢", "🟡", "🔴"
CAB_SIMULACAO = ["Cor", "Loja", "Código do kit", "Nome", "Anúncio no canal", "Preço atual (R$)", "Preço novo (R$)",
                 "Variação", "Margem atual (aprox.)", "Margem nova", "Aprovar", "Alerta"]
COLUNAS_PORCENTO = ["Variação", "Margem atual (aprox.)", "Margem nova"]
COLUNAS_REAIS = ["Preço atual (R$)", "Preço novo (R$)"]
POR_LINHA = 3  # lojas por linha no resumo (o resumo fica preso no topo junto com o cabeçalho)


def cor(l: LinhaComparacao, cfg: Config, faixa_bloqueada: bool = False) -> str:
    """3.1d. Vermelho: o preço de hoje está abaixo do custo, a margem nova fica abaixo do limite, o anúncio
    tem problema (pausado, não achado, repetido) ou o robô não envia por causa da faixa de preço.
    Amarelo: variação acima do limite do verde. Verde: o resto (variação pequena e nada de errado)."""
    if (l.margem_atual is not None and l.margem_atual < 0) or faixa_bloqueada or l.aviso_anuncio or             (l.margem_nova is not None and l.margem_nova < cfg.alerta_margem - 1e-9):
        return VERMELHO
    if l.variacao is None or abs(l.variacao) > cfg.limite_verde + 1e-9:
        return AMARELO
    return VERDE


def _pct(v: float) -> str:
    return f"{v * 100:.1f}".rstrip("0").rstrip(".").replace(".", ",") + "%"


def linhas_simulacao(sim: list[LinhaComparacao], cfg: Config, quando: datetime, gravados: int = 0) -> list[list]:
    """Resumo por loja e cor no topo, depois a tabela. A coluna Aprovar leva False (caixa desmarcada) onde
    o envio vale e "" (sem caixa) no resto. `gravados`: quantos preços esta rodada gravou no Bling (rodapé)."""
    tabela = []
    por_loja: dict[str, dict[str, int]] = {}
    lojas_com_caixa = set()
    for l in sim:
        al = alertas(l, cfg)
        caixa = pode_aprovar(l)
        faixa = caixa and envio.faixa_sem_regra(l.loja.canal, l.preco_bling, l.preco_calculado) is not None
        if caixa:
            lojas_com_caixa.add(l.loja.nome)
        if faixa:
            al.append(f"Abaixo de R$ {envio.FAIXA_SEM_REGRA[l.loja.canal]:.0f}: "
                      "não vai até o dono confirmar a taxa desta faixa")
        c = cor(l, cfg, faixa)
        conta = por_loja.setdefault(l.loja.nome, {VERDE: 0, AMARELO: 0, VERMELHO: 0, "caixa": 0})
        conta[c] += 1
        conta["caixa"] += caixa
        tabela.append([c, l.loja.nome, l.codigo, l.nome, l.vinculo.codigo_no_canal, _r(l.preco_bling),
                       _r(l.preco_calculado), _p(l.variacao), _p(l.margem_atual), _p(l.margem_nova),
                       False if caixa else "", " | ".join(al)])

    tot = {k: sum(c[k] for c in por_loja.values()) for k in (VERDE, AMARELO, VERMELHO, "caixa")}
    resumo = [[f"Resumo da rodada de {quando:%d/%m/%Y %H:%M}: {len(tabela)} preços mudariam.  "
               f"{VERDE} {tot[VERDE]}   {AMARELO} {tot[AMARELO]}   {VERMELHO} {tot[VERMELHO]}   "
               f"({tot['caixa']} com caixa Aprovar)"]]
    nomes = sorted(por_loja, key=lambda n: (-sum(por_loja[n][k] for k in (VERDE, AMARELO, VERMELHO)), n))
    textos = [f"{n}: {sum(por_loja[n][k] for k in (VERDE, AMARELO, VERMELHO))} "
              f"({VERDE} {por_loja[n][VERDE]} {AMARELO} {por_loja[n][AMARELO]} {VERMELHO} {por_loja[n][VERMELHO]})"
              for n in nomes]
    for i in range(0, len(textos), POR_LINHA):
        resumo.append(["Por loja:  " + "   ·   ".join(textos[i:i + POR_LINHA])])
    resumo.append([f"{VERDE} variação de até {_pct(cfg.limite_verde)} e nada de errado.   "
                   f"{AMARELO} variação acima de {_pct(cfg.limite_verde)}: dê uma olhada.   "
                   f"{VERMELHO} preço de hoje abaixo do custo, margem nova abaixo de {_pct(cfg.alerta_margem)}, "
                   f"anúncio com problema ou faixa de preço que o robô ainda não envia: olhe antes "
                   f"(o motivo está na coluna Alerta)."])

    gravou = (f"Esta rodada gravou {gravados} preço(s) no Bling (veja a aba {envio.ABA_HISTORICO!r})."
              if gravados else "Esta rodada não gravou nada no Bling.")
    onde = ", ".join(sorted(lojas_com_caixa)) or "nenhuma loja"
    rodape = [[], [f"Gerado pelo robô em {quando:%d/%m/%Y %H:%M}. {gravou} "
                   f"A caixa Aprovar só aparece nas lojas com envio liberado (nesta rodada: {onde}), "
                   f"e o envio só acontece pelo botão do robô (opção enviar), nunca na rodada das 7h. "
                   f"As caixas marcadas continuam marcadas na próxima rodada se o preço atual e o novo não mudarem. "
                   f"Os itens da aba Não mexer não aparecem aqui: ficam no {ABA_NAO_MEXER!r}."]]
    return resumo + [list(CAB_SIMULACAO)] + tabela + rodape


def linhas_com_caixa(linhas: list[list]) -> list[int]:
    """Índices (0 = primeira linha da aba) das linhas que levam a caixa Aprovar: as que têm True/False na coluna."""
    h = envio.achar_cabecalho(linhas or [])
    if h is None:
        return []
    i = linhas[h].index("Aprovar")
    return [n for n, l in enumerate(linhas[h + 1:], start=h + 1) if len(l) > i and isinstance(l[i], bool)]


def faixa_da_tabela(linhas: list[list]) -> tuple[int, int]:
    """(linha do cabeçalho, linha depois da última da tabela), em índices a partir de 0."""
    h = envio.achar_cabecalho(linhas)
    fim = h + 1
    while fim < len(linhas) and linhas[fim]:
        fim += 1
    return h, fim


def linhas_divergencias(comp: list[LinhaComparacao], cfg: Config, quando: datetime) -> list[list]:
    cab = ["Canal", "Loja", "Código", "Nome", "Anúncio no canal", "Preço no Bling (R$)",
           "Preço promocional no Bling (R$)", "Preço calculado (R$)", "Diferença (R$)", "Variação",
           "Situação", "Alerta", "Fonte do preço no Bling"]
    linhas = [cab]
    for l in comp:
        linhas.append([l.loja.canal, l.loja.nome, l.codigo, l.nome, l.vinculo.codigo_no_canal,
                       _r(l.preco_bling), _r(l.vinculo.preco_promocional), _r(l.preco_calculado),
                       _r(l.diferenca), _p(l.variacao), l.situacao, " | ".join(alertas(l, cfg)), l.fonte_preco])
    linhas.append([])
    linhas.append([f"Gerado em {quando:%d/%m/%Y %H:%M}."])
    return linhas


def linhas_catalogo(cat: Catalogo, quando: datetime) -> list[list]:
    linhas = [["Sentido", "Código", "Nome", "Situação no Bling / motivo", "Lojas ativas vinculadas"]]
    for pb, motivo in cat.base_com_problema:
        linhas.append(["Na base, com problema no Bling", pb.codigo, pb.nome, motivo, ""])
    for p, lojas in cat.ativos_fora_da_base:
        linhas.append(["Ativo no Bling, fora da base", p.codigo, p.nome, p.situacao, ", ".join(lojas)])
    linhas.append([])
    linhas.append([f"Gerado em {quando:%d/%m/%Y %H:%M}. Só aponta: o dono decide o que entra e o que sai (Q11)."])
    return linhas


def linhas_nao_mexer(pul: list[LinhaComparacao], nm: NaoMexer, sem_anuncio: list[Regra],
                     quando: datetime) -> list[list]:
    """3.1: o que o robô pulou, as regras que não acharam anúncio e as linhas com problema."""
    linhas = [["Origem", "Linha na aba", "Código do kit", "Nome", "Loja", "Anúncio no canal", "Motivo",
               "Desde", "Preço atual (R$)", "Preço novo (R$)", "Situação"]]
    for l in pul:
        r = l.regra_nao_mexer
        linhas.append([r.origem, r.linha or "", l.codigo, l.nome, l.loja.nome, l.vinculo.codigo_no_canal, r.motivo,
                       r.desde, _r(l.preco_bling), _r(l.preco_calculado),
                       "Pulado: mudaria" if l.situacao == "Diverge" else f"Pulado: {l.situacao.lower()}"])
    for r in sem_anuncio:
        linhas.append([r.origem, r.linha, r.codigo, "", "", r.anuncio, r.motivo, r.desde, "", "",
                       "Não achou anúncio em loja ativa: confira o código, a loja e o anúncio"])
    for origem, n, problema in nm.problemas:
        linhas.append([origem, n, "", "", "", "", "", "", "", "", f"Atenção: {problema}"])
    linhas.append([])
    linhas.append([f"Gerado em {quando:%d/%m/%Y %H:%M}. Estes itens não entram na Simulação e nunca são "
                   f"enviados. Para liberar, apague a linha na aba Não mexer. As linhas \"Automático ML\" (promoção ou "
                   f"precificação automática no Mercado Livre) saem sozinhas quando isso acabar no ML."])
    return linhas
