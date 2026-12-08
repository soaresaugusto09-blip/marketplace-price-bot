"""Item 3.1b — o que o robô lê no Mercado Livre (só leitura) e como isso vira "Não mexer".

Endereços (documentação oficial do ML, conferida em 03/12/2026, ver F3/pesquisa_api_ml_3.1b.md):
- anúncios do vendedor:   GET /users/{id}/items/search?search_type=scan (100 por página, scroll_id)
- preço de cada anúncio:  GET /items/bulk?ids=... (até 20 por chamada; o /items?ids= foi descontinuado)
- promoções do vendedor:  GET /seller-promotions/users/{id}?app_version=v2
  e os itens de cada uma: GET /seller-promotions/promotions/{id}/items?promotion_type=...&status=...
- automação de preço:     GET /pricing-automation/users/{id}/items (só os IDs com automação)
  e o estado de cada um:  GET /pricing-automation/items/{id}/automation

Regra de proteção (na dúvida, protege): o anúncio fica "Não mexer" automático quando
- está numa promoção com status "started" ou "pending" (do vendedor ou campanha do ML); ou
- tem preço original maior que o preço (desconto ativo, mesmo que a promoção não apareça na lista); ou
- tem a precificação automática do ML (ACTIVE ou PAUSED: pausada por promoção volta sozinha).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .leitura import Vinculo, preco2
from .ml import ClienteML
from .nao_mexer import NaoMexer, Regra
from .planilha import Loja, codigo_na_base

ORIGEM = "Automático ML"
STATUS_PROMO_ATIVA = ("started", "pending")
POR_LOTE = 20


@dataclass
class ItemML:
    id: str                       # MLB...
    preco: float | None           # o que o comprador paga hoje
    preco_original: float | None  # preço "de" quando há desconto; None sem desconto
    status: str                   # active, paused, closed, under_review...


@dataclass
class LeituraML:
    itens: dict[str, ItemML] = field(default_factory=dict)
    promocoes: dict[str, list[str]] = field(default_factory=dict)  # MLB -> ["DEAL started", ...]
    automacao: dict[str, str] = field(default_factory=dict)        # MLB -> "ACTIVE" / "PAUSED (PROMO)"

    def motivo(self, mlb: str) -> str | None:
        """Por que este anúncio não pode receber preço cheio. None = livre."""
        mlb = mlb.strip().upper()
        partes = []
        if self.promocoes.get(mlb):
            partes.append("promoção no ML: " + ", ".join(self.promocoes[mlb]))
        it = self.itens.get(mlb)
        if it and it.preco_original and it.preco is not None and it.preco_original > it.preco + 0.005 \
                and not self.promocoes.get(mlb):
            partes.append(f"desconto ativo no ML (de R$ {it.preco_original:.2f} por R$ {it.preco:.2f})".replace(".", ","))
        if mlb in self.automacao:
            partes.append(f"precificação automática do ML ({self.automacao[mlb]})")
        return "; ".join(partes) or None


def ler_itens(cliente: ClienteML, ids: list[str]) -> dict[str, ItemML]:
    itens = {}
    for i in range(0, len(ids), POR_LOTE):
        lote = ids[i:i + POR_LOTE]
        resp = cliente.get("/items/bulk", {"ids": ",".join(lote)}) or []
        for r in resp:
            cod = r.get("status_code", r.get("code"))
            b = r.get("body") or {}
            if cod != 200 or not b.get("id"):
                continue
            mlb = str(b["id"]).upper()
            itens[mlb] = ItemML(mlb, preco2(b.get("price")), preco2(b.get("original_price")),
                                str(b.get("status") or "?"))
    return itens


def ler_promocoes(cliente: ClienteML) -> dict[str, list[str]]:
    uid = cliente.user_id
    promos, offset = [], 0
    while True:
        r = cliente.get(f"/seller-promotions/users/{uid}", {"app_version": "v2", "offset": offset, "limit": 50}) or {}
        res = r.get("results") or []
        promos += res
        total = (r.get("paging") or {}).get("total", 0)
        offset += len(res)
        if not res or offset >= total:
            break
    por_item: dict[str, list[str]] = {}
    for p in promos:
        if str(p.get("status", "")).lower() in ("finished", "expired", "canceled", "cancelled"):
            continue
        for st in STATUS_PROMO_ATIVA:
            params = {"promotion_type": p.get("type"), "app_version": "v2", "status": st, "limit": 50}
            # sem status_item o ML só devolve itens ativos; pausados também precisam ficar protegidos
            for st_item in ("active", "paused"):
                q = {**params, "status_item": st_item}
                while True:
                    r = cliente.get(f"/seller-promotions/promotions/{p.get('id')}/items", q, ausente_ok=True) or {}
                    for it in r.get("results") or []:
                        mlb = str(it.get("id") or "").upper()
                        if mlb:
                            rot = f"{p.get('type')} {it.get('status') or st}"
                            if rot not in por_item.setdefault(mlb, []):
                                por_item[mlb].append(rot)
                    prox = (r.get("paging") or {}).get("search_after") or r.get("search_after")
                    if not prox or not r.get("results"):
                        break
                    q = {**q, "search_after": prox}
    return por_item


def ler_automacao(cliente: ClienteML) -> dict[str, str]:
    uid = cliente.user_id
    ids, offset = [], 0
    while True:
        r = cliente.get(f"/pricing-automation/users/{uid}/items", {"offset": offset, "limit": 100}) or {}
        lote = r.get("items") or []
        ids += lote
        offset += len(lote)
        if not lote or offset >= (r.get("paging") or {}).get("total", 0):
            break
    estado = {}
    for mlb in ids:
        a = cliente.get(f"/pricing-automation/items/{mlb}/automation", ausente_ok=True)
        if a is None:
            continue  # 404 automation_not_found: a automação foi tirada entre as duas leituras
        st = str(a.get("status") or "?")
        causa = (a.get("status_detail") or {}).get("cause")
        estado[str(mlb).upper()] = f"{st} ({causa})" if causa and st != "ACTIVE" else st
    return estado


def ler_tudo(cliente: ClienteML) -> LeituraML:
    ids = [str(i).upper() for i in cliente.ids_dos_anuncios()]
    return LeituraML(itens=ler_itens(cliente, ids), promocoes=ler_promocoes(cliente),
                     automacao=ler_automacao(cliente))


def regras_automaticas(leitura: LeituraML, lojas: list[Loja], vinculos: list[Vinculo], base,
                       desde: str) -> NaoMexer:
    """Uma regra "Não mexer" por anúncio protegido, só nas lojas do ML. A aba do dono não é tocada:
    estas regras vivem só na rodada e aparecem no "Relatório: não mexer" com origem "Automático ML"."""
    ml = {lj.id for lj in lojas if lj.canal == "Mercado Livre"}
    nm, vistos = NaoMexer(), set()
    for v in vinculos:
        if v.id_loja not in ml:
            continue
        mlb = str(v.codigo_no_canal or "").strip().upper()
        motivo = leitura.motivo(mlb) if mlb else None
        cod = codigo_na_base(v.codigo_produto, base)
        if not motivo or not cod or (cod, mlb) in vistos:
            continue
        vistos.add((cod, mlb))
        nm.regras.append(Regra(cod, frozenset(ml), mlb, motivo, desde, ORIGEM, 0))
    return nm
