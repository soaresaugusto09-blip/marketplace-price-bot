"""Leitura da planilha nova (Google Sheets) para o robô.

As funções aqui recebem as abas como listas de linhas (a primeira é o
cabeçalho), então funcionam tanto com o Google Sheets (gspread) quanto com
uma cópia exportada. Os números podem vir formatados em pt-BR ("1.234,56",
"5,2%") ou crus (1234.56, 0.052).
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Canal na aba Lojas -> prefixo das colunas na aba "Preço calculado".
PREFIXO_CANAL = {
    "Amazon DBA": "DBA",
    "Amazon FBA": "FBA",
    "Mercado Livre": "ML",
    "Magalu": "Magalu",
    "TikTok Shop": "TikTok",
    "Site e Loja": "Site e Loja",
    "Ifood": "Ifood",
}

# Q26/Q30: nestes canais o preço que vale é o do portal; o do Bling pode estar velho.
CANAIS_PRECO_NO_PORTAL = {"Amazon DBA", "Amazon FBA", "Mercado Livre", "TikTok Shop"}
# 4.1c: o Bling só manda estoque ao Ifood; o preço é mudado à mão lá.
CANAIS_SO_LISTA = {"Ifood"}


def numero(v) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("R$", "").replace(" ", "").strip()
    if not s or s in {"-", "—"}:
        return None
    pct = s.endswith("%")
    s = s.rstrip("%").strip()
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        n = float(s)
    except ValueError:
        return None
    return n / 100 if pct else n


def codigo(v) -> str:
    """Código como texto, sem '.0' de número (900002.0 -> '900002')."""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v or "").strip()


def sim(v) -> bool:
    """Caixa marcada ou "Sim" (TRUE do Google, "verdadeiro", "x", "1")."""
    if v is True:
        return True
    return str(v or "").strip().lower() in {"sim", "s", "true", "verdadeiro", "x", "1"}


def _indice(cab: list) -> dict[str, int]:
    return {str(c).strip(): i for i, c in enumerate(cab)}


def _cel(linha: list, i: int | None):
    return linha[i] if i is not None and i < len(linha) else None


@dataclass
class Loja:
    canal: str
    nome: str
    id: int
    ativa: bool
    observacao: str = ""
    envio_liberado: bool = False  # coluna "Envio liberado?" da aba Lojas (3.2): o dono liga loja por loja


@dataclass
class PrecoBase:
    codigo: str
    nome: str
    tipo: str
    cheio: dict[str, float] = field(default_factory=dict)        # canal -> preço cheio
    custo_total: dict[str, float] = field(default_factory=dict)  # canal -> custo total


@dataclass
class Config:
    alerta_variacao: float = 0.15
    alerta_margem: float = 0.10
    casas: int = 2
    limite_verde: float = 0.08  # 3.1d: variação até este valor = verde (o dono ainda vai confirmar)


def ler_lojas(linhas: list[list]) -> list[Loja]:
    ix = _indice(linhas[0])
    lojas = []
    for l in linhas[1:]:
        id_loja = numero(_cel(l, ix.get("ID da loja no Bling")))
        if not id_loja:
            continue
        lojas.append(Loja(
            canal=str(_cel(l, ix.get("Canal")) or "").strip(),
            nome=str(_cel(l, ix.get("Loja no Bling")) or "").strip(),
            id=int(id_loja),
            ativa=sim(_cel(l, ix.get("Ativa?"))),
            observacao=str(_cel(l, ix.get("Observação")) or "").strip(),
            envio_liberado=sim(_cel(l, ix.get("Envio liberado?"))),
        ))
    return lojas


def ler_precos(linhas: list[list]) -> dict[str, PrecoBase]:
    ix = _indice(linhas[0])
    base = {}
    for l in linhas[1:]:
        cod = codigo(_cel(l, ix.get("Código")))
        if not cod:
            continue
        p = PrecoBase(cod, str(_cel(l, ix.get("Nome")) or "").strip(), str(_cel(l, ix.get("Tipo")) or "").strip())
        for canal, pre in PREFIXO_CANAL.items():
            cheio = numero(_cel(l, ix.get(f"{pre}: preço cheio (R$)")))
            custo = numero(_cel(l, ix.get(f"{pre}: custo total (R$)")))
            if cheio:
                p.cheio[canal] = cheio
            if custo:
                p.custo_total[canal] = custo
        base[cod] = p
    return base


def ler_config(linhas: list[list]) -> Config:
    c = Config()
    for l in linhas[1:]:
        nome, valor = str(_cel(l, 0) or "").strip().lower(), numero(_cel(l, 1))
        if valor is None:
            continue
        if nome.startswith("alerta de variação"):
            c.alerta_variacao = valor
        elif nome.startswith("alerta de margem"):
            c.alerta_margem = valor
        elif nome.startswith("limite do verde"):
            c.limite_verde = valor
        elif nome.startswith("casas decimais"):
            c.casas = int(valor)
    return c


def codigo_na_base(cod: str, base) -> str | None:
    """Acha o código da base. Os anúncios do FBA usam o código com "a" no fim (89002a = 89002)."""
    if cod in base:
        return cod
    if cod.lower().endswith("a") and cod[:-1] in base:
        return cod[:-1]
    return None
