"""Item 3.1 — aba "Não mexer": produto e loja (e, se quiser, um anúncio) que o robô deve pular.

Regra de segurança: na dúvida, protege. Uma linha com loja que o robô não reconhece
(ex.: "Amazn") passa a valer para TODAS as lojas daquele código, e aparece na lista de
linhas com problema. Assim um erro de digitação nunca deixa um item desprotegido.

A aba "Não mexer" é do dono: o robô só lê. As exclusões automáticas do ML (3.1b) vão
entrar por outra fonte, com origem "Automático", e são somadas a estas.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .planilha import Loja, _cel, _indice, codigo, codigo_na_base, numero

TODAS = {"", "todas", "todos", "*"}


@dataclass(frozen=True)
class Regra:
    codigo: str               # código na base (o "a" do FBA já tirado)
    lojas: frozenset[int]     # IDs das lojas protegidas
    anuncio: str              # código do anúncio no canal; "" = todos os anúncios do kit
    motivo: str
    desde: str
    origem: str               # "Dono" ou "Automático"
    linha: int                # linha na aba (para o dono achar)

    def vale_para(self, codigo_base: str, id_loja: int, anuncio: str = "") -> bool:
        return self.codigo == codigo_base and id_loja in self.lojas and (not self.anuncio or self.anuncio.upper() == str(anuncio).strip().upper())


@dataclass
class NaoMexer:
    regras: list[Regra] = field(default_factory=list)
    problemas: list[tuple[str, int, str]] = field(default_factory=list)  # (origem, linha, problema)

    def bloqueia(self, codigo_base: str, id_loja: int, anuncio: str = "") -> Regra | None:
        for r in self.regras:
            if r.vale_para(codigo_base, id_loja, anuncio):
                return r
        return None

    def juntar(self, outro: "NaoMexer") -> "NaoMexer":
        return NaoMexer(self.regras + outro.regras, self.problemas + outro.problemas)


def ler(linhas: list[list], lojas: list[Loja], base, origem: str = "Dono") -> NaoMexer:
    """Lê a aba. Colunas pelo nome: Código do kit, Loja, Anúncio no canal (opcional), Motivo, Desde.

    A coluna Loja aceita: vazia ou "Todas" (todas as lojas), o nome da loja no Bling,
    o nome do canal (todas as lojas dele) ou o ID da loja.
    """
    nm = NaoMexer()
    if not linhas:
        return nm
    ix = _indice(linhas[0])
    todas = frozenset(lj.id for lj in lojas)
    ids = {lj.id for lj in lojas}
    por_nome: dict[str, set[int]] = {}
    for lj in lojas:
        por_nome.setdefault(lj.nome.strip().lower(), set()).add(lj.id)
        por_nome.setdefault(lj.canal.strip().lower(), set()).add(lj.id)

    for n, l in enumerate(linhas[1:], start=2):
        cod_txt = codigo(_cel(l, ix.get("Código do kit")))
        txt_loja = str(_cel(l, ix.get("Loja")) or "").strip()
        anuncio = codigo(_cel(l, ix.get("Anúncio no canal")))
        motivo = str(_cel(l, ix.get("Motivo")) or "").strip()
        desde = str(_cel(l, ix.get("Desde")) or "").strip()
        if not cod_txt:
            if txt_loja or anuncio or motivo:
                nm.problemas.append((origem, n, "Sem código do kit: a linha não protege nada"))
            continue

        cod = codigo_na_base(cod_txt, base)
        if cod is None:
            cod = cod_txt
            nm.problemas.append((origem, n, f"Código {cod_txt} não está na planilha de preço"))

        chave = txt_loja.lower()
        id_txt = numero(txt_loja) if txt_loja.replace(".", "").isdigit() else None
        if chave in TODAS:
            lojas_regra = todas
        elif chave in por_nome:
            lojas_regra = frozenset(por_nome[chave])
        elif id_txt and int(id_txt) in ids:
            lojas_regra = frozenset({int(id_txt)})
        else:
            lojas_regra = todas
            nm.problemas.append((origem, n, f'Loja "{txt_loja}" não reconhecida: '
                                            "por segurança, o código ficou protegido em todas as lojas"))
        nm.regras.append(Regra(cod, lojas_regra, anuncio, motivo, desde, origem, n))
    return nm
