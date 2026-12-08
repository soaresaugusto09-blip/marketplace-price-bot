"""Item 2.3 — leitura dos produtos e dos vínculos por loja no Bling (só leitura)."""

from __future__ import annotations

from dataclasses import dataclass

from .bling import ClienteBling

SITUACAO = {"A": "Ativo", "I": "Inativo", "E": "Excluído"}

# 3.1a: canais em que o preço que vale está no anúncio (Gestão de anúncios do Bling), não no vínculo
# produto × loja. Canal da aba Lojas -> tipoIntegracao da API.
TIPO_INTEGRACAO = {"Mercado Livre": "MercadoLivre"}
SITUACAO_ANUNCIO = {1: "Publicado", 2: "Rascunho", 3: "Com problema", 4: "Pausado"}


@dataclass
class ProdutoBling:
    id: int
    codigo: str
    nome: str
    situacao: str  # Ativo / Inativo / Excluído
    formato: str   # S simples, E com composição (kit), V com variação


@dataclass
class Vinculo:
    id_loja: int
    id_produto: int
    codigo_produto: str  # código (SKU) do produto no Bling; "" se o produto não veio na lista
    codigo_no_canal: str
    preco: float | None
    preco_promocional: float | None
    id: int = 0  # ID do vínculo produto × loja no Bling (o envio, 3.2, grava por ele)


def preco2(v) -> float | None:
    """O Bling devolve floats como 45.2799987793: arredonda para 2 casas."""
    if v in (None, ""):
        return None
    return round(float(v) + 1e-9, 2)


def ler_produtos(cliente: ClienteBling) -> dict[int, ProdutoBling]:
    """Todos os produtos (ativos, inativos e excluídos), indexados pelo ID do Bling."""
    produtos = {}
    for p in cliente.paginar("/produtos", {"criterio": 5}):
        produtos[int(p["id"])] = ProdutoBling(
            id=int(p["id"]),
            codigo=str(p.get("codigo") or "").strip(),
            nome=str(p.get("nome") or "").strip(),
            situacao=SITUACAO.get(p.get("situacao"), p.get("situacao") or "?"),
            formato=p.get("formato") or "",
        )
    return produtos


def ler_vinculos(cliente: ClienteBling, id_loja: int, produtos: dict[int, ProdutoBling]) -> list[Vinculo]:
    vinculos = []
    for v in cliente.paginar("/produtos/lojas", {"idLoja": id_loja}):
        idp = int((v.get("produto") or {}).get("id") or 0)
        prod = produtos.get(idp)
        vinculos.append(Vinculo(
            id_loja=int((v.get("loja") or {}).get("id") or id_loja),
            id_produto=idp,
            codigo_produto=prod.codigo if prod else "",
            codigo_no_canal=str(v.get("codigo") or ""),
            preco=preco2(v.get("preco")),
            preco_promocional=preco2(v.get("precoPromocional")),
            id=int(v.get("id") or 0),
        ))
    return vinculos


@dataclass
class Anuncio:
    id: int
    codigo_no_canal: str  # ex.: MLB0000000001 (é o "Anúncio no canal" do vínculo)
    preco: float | None
    situacao: str         # Publicado / Rascunho / Com problema / Pausado


def ler_anuncios(cliente: ClienteBling, id_loja: int, tipo_integracao: str) -> dict[str, list[Anuncio]]:
    """3.1a: anúncios de uma loja na Gestão de anúncios (GET /anuncios), indexados pelo código do
    anúncio no canal, em maiúsculas. Uma lista por código, porque o mesmo código pode repetir."""
    anuncios: dict[str, list[Anuncio]] = {}
    for a in cliente.paginar("/anuncios", {"idLoja": id_loja, "tipoIntegracao": tipo_integracao}):
        cod = str((a.get("anuncioLoja") or {}).get("id") or "").strip().upper()
        if not cod:
            continue
        sit = a.get("situacao")
        anuncios.setdefault(cod, []).append(Anuncio(
            id=int(a.get("id") or 0), codigo_no_canal=cod, preco=preco2(a.get("preco")),
            situacao=SITUACAO_ANUNCIO.get(int(sit), str(sit)) if str(sit or "").isdigit() else str(sit or "?"),
        ))
    return anuncios


def vinculos_de_anuncios_sem_vinculo(cliente: ClienteBling, id_loja: int, tipo_integracao: str,
                                     anuncios: dict[str, list[Anuncio]], vinculos: list[Vinculo],
                                     produtos: dict[int, ProdutoBling]) -> list[Vinculo]:
    """3.1a: há anúncios na Gestão de anúncios sem vínculo produto × loja (ex.: kit 900002 no ML,
    anúncio MLB0000000001 a R$ 47,15). A lista de anúncios não traz o produto; o detalhe traz.
    Cada um vira um vínculo "de leitura": sem ID (o envio, que grava por ID, nunca o usa)."""
    ja = {str(v.codigo_no_canal or "").strip().upper() for v in vinculos if v.id_loja == id_loja}
    novos = []
    for cod, lista in sorted(anuncios.items()):
        if cod in ja:
            continue
        for a in lista:
            d = cliente.get(f"/anuncios/{a.id}", {"tipoIntegracao": tipo_integracao, "idLoja": id_loja}).get("data") or {}
            idp = int((d.get("produto") or {}).get("id") or 0)
            prod = produtos.get(idp)
            novos.append(Vinculo(id_loja=id_loja, id_produto=idp, codigo_produto=prod.codigo if prod else "",
                                 codigo_no_canal=cod, preco=a.preco, preco_promocional=None, id=0))
    return novos
