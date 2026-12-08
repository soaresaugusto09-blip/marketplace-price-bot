"""Itens 2.4, 2.5 e 2.6 — relatórios e Simulação. Funções puras: não leem nem gravam nada."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .leitura import Anuncio, ProdutoBling, Vinculo
from .nao_mexer import NaoMexer, Regra
from .planilha import CANAIS_PRECO_NO_PORTAL, CANAIS_SO_LISTA, Config, Loja, PrecoBase, codigo_na_base

TOLERANCIA = 0.01  # Q15: diferença de até R$ 0,01 conta como "bate"

AVISO_PORTAL = "Preço do Bling pode estar desatualizado: neste canal vale o do portal"
AVISO_IFOOD = "Ifood: atualizar à mão (o Bling não envia preço)"
AVISO_ANUNCIO = "Preço do anúncio no Bling: se o dono mudou direto no portal, pode estar diferente"
AVISO_SEM_ANUNCIO = "Anúncio não achado na Gestão de anúncios: preço do vínculo, que pode estar velho"
AVISO_ANUNCIO_DUPLO = "Mais de um anúncio com este código e preços diferentes: preço do vínculo"

FONTE_VINCULO = "Vínculo da loja"
FONTE_ANUNCIO = "Anúncio"
FONTE_ML = "Portal do ML"  # 3.1b: lido no próprio Mercado Livre (o que vale de verdade)
AVISO_ML_PROMO = "Em desconto no ML: o comprador paga R$ {:.2f}; a comparação usa o preço original"


@dataclass
class LinhaComparacao:
    codigo: str
    nome: str
    loja: Loja
    vinculo: Vinculo
    preco_bling: float | None
    preco_calculado: float | None
    custo_total: float | None
    regra_nao_mexer: Regra | None = None
    fonte_preco: str = FONTE_VINCULO  # 3.1a: de onde veio o preco_bling
    aviso_anuncio: str = ""           # 3.1a: anúncio não achado, duplicado, pausado...

    @property
    def nao_mexer(self) -> bool:
        return self.regra_nao_mexer is not None

    @property
    def diferenca(self) -> float | None:
        if self.preco_bling is None or self.preco_calculado is None:
            return None
        return round(self.preco_calculado - self.preco_bling, 2)

    @property
    def variacao(self) -> float | None:
        d = self.diferenca
        if d is None or not self.preco_bling:
            return None
        return d / self.preco_bling

    @property
    def margem_nova(self) -> float | None:
        """Sobra sobre o preço novo depois do custo total do canal (custo, taxas e imposto)."""
        if not self.preco_calculado or self.custo_total is None:
            return None
        return (self.preco_calculado - self.custo_total) / self.preco_calculado

    @property
    def margem_atual(self) -> float | None:
        """Sobra sobre o preço que está no Bling hoje. Aproximada: o custo total do canal foi
        calculado na faixa de taxa do preço novo, e a taxa fixa muda com a faixa de preço."""
        if not self.preco_bling or self.custo_total is None:
            return None
        return (self.preco_bling - self.custo_total) / self.preco_bling

    @property
    def situacao(self) -> str:
        if self.preco_calculado is None:
            return "Sem preço calculado neste canal"
        if self.preco_bling is None:
            return "Sem preço no Bling"
        return "Bate" if abs(self.diferenca) <= TOLERANCIA else "Diverge"


def preco_do_anuncio(v: Vinculo, anuncios_loja: dict[str, list[Anuncio]] | None,
                     itens_ml: dict | None = None) -> tuple[float | None, str, str]:
    """3.1a: (preço atual, fonte, aviso). Nas lojas com anúncios lidos, o preço que vale é o do anúncio
    (Gestão de anúncios); o do vínculo produto × loja fica velho. Sem anúncios lidos, vale o vínculo.
    3.1b: se o anúncio foi lido no próprio ML (`itens_ml`, por MLB), vale o preço do portal."""
    it = (itens_ml or {}).get(str(v.codigo_no_canal or "").strip().upper())
    if it is not None and it.preco is not None:
        aviso = "" if it.status == "active" else f"Anúncio {it.status} no ML"
        if it.preco_original and it.preco_original > it.preco + 0.005:
            aviso = "; ".join(x for x in (AVISO_ML_PROMO.format(it.preco).replace(".", ","), aviso) if x)
            return it.preco_original, FONTE_ML, aviso
        return it.preco, FONTE_ML, aviso
    if anuncios_loja is None:
        return v.preco, FONTE_VINCULO, ""
    achados = [a for a in anuncios_loja.get(str(v.codigo_no_canal or "").strip().upper(), []) if a.preco is not None]
    if not achados:
        return v.preco, FONTE_VINCULO, AVISO_SEM_ANUNCIO
    if len({a.preco for a in achados}) > 1:
        return v.preco, FONTE_VINCULO, AVISO_ANUNCIO_DUPLO
    a = achados[0]
    aviso = "" if a.situacao == "Publicado" else f"Anúncio {a.situacao.lower()} no canal"
    return a.preco, FONTE_ANUNCIO, aviso


def comparar(base: dict[str, PrecoBase], lojas: list[Loja], vinculos: list[Vinculo],
             nao_mexer: NaoMexer | None = None,
             anuncios: dict[int, dict[str, list[Anuncio]]] | None = None,
             itens_ml: dict | None = None) -> list[LinhaComparacao]:
    """2.4: cruza cada vínculo (produto × loja ativa) da base com o preço calculado.
    3.1a: `anuncios` (por ID da loja) troca o preço do vínculo pelo do anúncio nessas lojas."""
    anuncios = anuncios or {}
    por_id = {lj.id: lj for lj in lojas if lj.ativa}
    nao_mexer = nao_mexer or NaoMexer()
    linhas = []
    for v in vinculos:
        loja = por_id.get(v.id_loja)
        cod = codigo_na_base(v.codigo_produto, base)
        p = base.get(cod) if cod else None
        if loja is None or p is None:
            continue
        preco_atual, fonte, aviso = preco_do_anuncio(
            v, anuncios.get(loja.id), itens_ml if loja.canal == "Mercado Livre" else None)
        linhas.append(LinhaComparacao(
            codigo=p.codigo, nome=p.nome, loja=loja, vinculo=v,
            preco_bling=preco_atual, fonte_preco=fonte, aviso_anuncio=aviso,
            preco_calculado=p.cheio.get(loja.canal),
            custo_total=p.custo_total.get(loja.canal),
            regra_nao_mexer=nao_mexer.bloqueia(p.codigo, loja.id, v.codigo_no_canal),
        ))
    linhas.sort(key=lambda l: (l.loja.canal, l.codigo, l.vinculo.codigo_no_canal))
    return linhas


def alertas(l: LinhaComparacao, cfg: Config) -> list[str]:
    a = []
    if l.nao_mexer:
        a.append("Não mexer: o robô pula")
    if l.variacao is not None and abs(l.variacao) >= cfg.alerta_variacao - 1e-9:
        a.append(f"Variação de {abs(l.variacao):.0%} ou mais".replace(".", ","))
    if l.margem_nova is not None and l.margem_nova < cfg.alerta_margem - 1e-9:
        a.append("Margem nova abaixo do limite")
    if l.margem_atual is not None and l.margem_atual < cfg.alerta_margem - 1e-9:
        a.append("Preço atual com margem abaixo do limite" if l.margem_atual >= 0
                 else "Preço atual abaixo do custo")
    if l.fonte_preco == FONTE_ML:
        pass  # preço lido no próprio ML: não há o que avisar sobre preço velho
    elif l.fonte_preco == FONTE_ANUNCIO:
        a.append(AVISO_ANUNCIO)
    elif l.loja.canal in CANAIS_PRECO_NO_PORTAL:
        a.append(AVISO_PORTAL)
    if l.aviso_anuncio:
        a.append(l.aviso_anuncio)
    if l.loja.canal in CANAIS_SO_LISTA:
        a.append(AVISO_IFOOD)
    return a


def simulacao(comparacao: list[LinhaComparacao], cfg: Config) -> list[LinhaComparacao]:
    """2.6: só o que mudaria (diverge). 3.1: os itens "Não mexer" ficam de fora (sem caixa
    Aprovar) e vão para o relatório de pulados."""
    return [l for l in comparacao if l.situacao == "Diverge" and not l.nao_mexer]


def pulados(comparacao: list[LinhaComparacao]) -> list[LinhaComparacao]:
    """3.1: anúncios protegidos pela aba "Não mexer" (mudariam ou não)."""
    return [l for l in comparacao if l.nao_mexer]


def regras_sem_anuncio(nao_mexer: NaoMexer, comparacao: list[LinhaComparacao]) -> list[Regra]:
    """Regras que não acharam nenhum anúncio em loja ativa (ex.: anúncio digitado errado)."""
    return [r for r in nao_mexer.regras
            if not any(r.vale_para(l.codigo, l.loja.id, l.vinculo.codigo_no_canal) for l in comparacao)]


def motivo_para_nao_enviar(l: LinhaComparacao, nao_mexer: NaoMexer) -> str | None:
    """Para o envio (3.2): checa de novo na hora de gravar, com a aba "Não mexer" relida,
    porque o dono pode marcar um item depois de aprová-lo. None = pode enviar."""
    r = nao_mexer.bloqueia(l.codigo, l.loja.id, l.vinculo.codigo_no_canal)
    if r:
        return f"Não mexer ({r.origem}, linha {r.linha})" + (f": {r.motivo}" if r.motivo else "")
    if l.loja.canal in CANAIS_SO_LISTA:
        return "Canal atualizado à mão"
    if l.situacao != "Diverge":
        return "Nada a mudar"
    return None


@dataclass
class Catalogo:
    ativos_fora_da_base: list[tuple[ProdutoBling, list[str]]]  # (produto, lojas ativas vinculadas)
    base_com_problema: list[tuple[PrecoBase, str]]             # (produto da base, motivo)


def catalogo(base: dict[str, PrecoBase], produtos: dict[int, ProdutoBling], lojas: list[Loja],
             vinculos: list[Vinculo]) -> Catalogo:
    """2.5: os dois sentidos (Q11). Só aponta; quem decide é o dono."""
    ativas = {lj.id: lj.nome for lj in lojas if lj.ativa}
    lojas_por_id_prod: dict[int, set[str]] = defaultdict(set)
    for v in vinculos:
        if v.id_loja in ativas:
            lojas_por_id_prod[v.id_produto].add(ativas[v.id_loja])

    por_codigo: dict[str, list[ProdutoBling]] = defaultdict(list)
    for p in produtos.values():
        if p.codigo:
            por_codigo[p.codigo].append(p)

    fora = [(p, sorted(lojas_por_id_prod.get(p.id, ())))
            for p in produtos.values()
            if p.situacao == "Ativo" and p.codigo and codigo_na_base(p.codigo, base) is None]
    fora.sort(key=lambda t: (-len(t[1]), t[0].codigo))

    problemas = []
    for cod, pb in sorted(base.items()):
        achados = por_codigo.get(cod, [])
        ativos = [p for p in achados if p.situacao == "Ativo"]
        if not achados:
            problemas.append((pb, "Não existe no Bling com este código"))
        elif not ativos:
            problemas.append((pb, f"{achados[0].situacao} no Bling"))
        elif len(ativos) > 1:
            problemas.append((pb, f"Código repetido no Bling ({len(ativos)} produtos ativos)"))
        elif not lojas_por_id_prod.get(ativos[0].id):
            problemas.append((pb, "Ativo no Bling, mas sem vínculo com nenhuma loja ativa"))
    return Catalogo(fora, problemas)


def situacao_no_bling(base: dict[str, PrecoBase], produtos: dict[int, ProdutoBling]) -> dict[str, str]:
    """Para a coluna "Ativo?" da aba Produtos (pendência do item 1.2)."""
    por_codigo: dict[str, set[str]] = defaultdict(set)
    for p in produtos.values():
        if p.codigo:
            por_codigo[p.codigo].add(p.situacao)
    saida = {}
    for cod in base:
        s = por_codigo.get(cod)
        saida[cod] = "Não encontrado" if not s else ("Ativo" if "Ativo" in s else sorted(s)[0])
    return saida
