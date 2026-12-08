"""Item 3.2 — envio ao Bling só dos itens aprovados na Simulação.

Travas, todas checadas de novo na hora de gravar:
1. só canais desta lista no código (CANAIS_COM_ENVIO) E lojas com "Envio liberado?" = Sim na aba Lojas;
2. a aba "Não mexer" é relida (`motivo_para_nao_enviar`);
3. o preço novo e o preço atual têm de ser os mesmos que a Simulação mostrou quando o dono
   aprovou (até R$ 0,01). Se algo mudou, o item não vai e pede aprovação de novo (3.6);
4. nunca abaixo do custo total do canal;
5. anúncio com preço promocional no Bling não vai (promoção do dono, ou promocional igual ao preço:
   o PUT só troca o `preco`, e o promocional ficaria com o valor velho);
6. o código do produto no Bling tem de ser o da planilha (a regra "código + a" do FBA não vale aqui);
7. logo antes do PUT, o vínculo é relido no Bling, e só vai se o preço ainda for o aprovado;
8. item já tentado (enviado ou com erro) perde a marca Aprovar: nada é reenviado sem nova aprovação;
9. faixas de preço com regra de taxa ainda não confirmada pelo dono (FAIXA_SEM_REGRA) não vão;
10. dois vínculos com o mesmo código, loja e anúncio: não vai (não dá para saber qual gravar).

O PUT manda o vínculo inteiro de volta, só com o `preco` trocado (o promocional fica como está).
Cada tentativa vira uma linha na aba Histórico de envios, com o preço antigo para poder voltar.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime

from .bling import ClienteBling, TokenInvalido
from .leitura import preco2
from .nao_mexer import NaoMexer
from .planilha import codigo, numero, sim
from .relatorios import FONTE_VINCULO, LinhaComparacao, motivo_para_nao_enviar

# 3.M (02/12): Magalu primeiro. O site (Tray) espera a resposta do dono sobre os 24% acima.
CANAIS_COM_ENVIO = {"Magalu"}
TOL = 0.01

# Mensagem 3 ao dono (pergunta 2): na Magalu, abaixo de R$ 79 a taxa ainda não foi confirmada
# ("4% do preço" ou "8% do custo"). Até ele responder, nada abaixo disso é enviado, nem o que
# cruza a faixa (preço atual ou novo abaixo). Para liberar: tirar o canal daqui.
FAIXA_SEM_REGRA = {"Magalu": 79.0}

ABA_HISTORICO = "Histórico de envios"
CAB_HISTORICO = ["Data e hora", "Ação", "Código do kit", "Nome", "Loja", "Anúncio no canal",
                 "ID do vínculo", "Preço antigo (R$)", "Preço novo (R$)", "Resultado", "Detalhe"]

ENVIADO = "Enviado"
PREVIA = "Prévia: seria enviado"
NAO_ENVIADO = "Não enviado"
ERRO = "Erro"


@dataclass
class Aprovacao:
    codigo: str
    loja: str          # nome da loja como aparece na Simulação
    anuncio: str
    preco_atual: float | None
    preco_novo: float | None
    linha: int         # linha na Simulação (1 = cabeçalho)

    @property
    def chave(self) -> tuple:
        return chave(self.codigo, self.loja, self.anuncio, self.preco_atual, self.preco_novo)


def chave(cod, loja, anuncio, preco_atual, preco_novo) -> tuple:
    """Uma aprovação vale para este anúncio, saindo deste preço atual e indo para este preço novo.
    Se qualquer um dos dois preços mudar, a aprovação cai."""
    r = lambda v: None if v is None else round(v, 2)
    return (codigo(cod), str(loja or "").strip(), str(anuncio or "").strip(), r(preco_atual), r(preco_novo))


def chaves_tentadas(historico: list[list]) -> set[tuple]:
    """Itens que o robô tentou gravar (deu certo ou deu erro): a marca Aprovar deles cai,
    para nada ser reenviado sem nova aprovação (3.6)."""
    return {chave(h[2], h[4], h[5], numero(h[7]), numero(h[8])) for h in historico
            if h[1] == "Envio" and h[9] in (ENVIADO, ERRO)}


def _ix(cab: list) -> dict[str, int]:
    return {str(c).strip(): i for i, c in enumerate(cab)}


def _c(linha: list, i):
    return linha[i] if i is not None and i < len(linha) else None


def achar_cabecalho(linhas: list[list]) -> int | None:
    """3.1d: a Simulação tem um resumo no topo, então o cabeçalho não fica na linha 1. Acha a linha
    que tem "Código do kit" e "Aprovar" (serve também para o formato antigo, com o cabeçalho na linha 1)."""
    for n, l in enumerate(linhas):
        cels = {str(c).strip() for c in l}
        if "Aprovar" in cels and "Código do kit" in cels:
            return n
    return None


def ler_aprovacoes(linhas: list[list]) -> list[Aprovacao]:
    """Linhas da Simulação com a caixa Aprovar marcada."""
    h = achar_cabecalho(linhas or [])
    if h is None:
        return []
    ix = _ix(linhas[h])
    saida = []
    for n, l in enumerate(linhas[h + 1:], start=h + 2):
        if not sim(_c(l, ix["Aprovar"])) or not codigo(_c(l, ix.get("Código do kit"))):
            continue
        saida.append(Aprovacao(
            codigo=codigo(_c(l, ix.get("Código do kit"))),
            loja=str(_c(l, ix.get("Loja")) or "").strip(),
            anuncio=str(_c(l, ix.get("Anúncio no canal")) or "").strip(),
            preco_atual=numero(_c(l, ix.get("Preço atual (R$)"))),
            preco_novo=numero(_c(l, ix.get("Preço novo (R$)"))),
            linha=n,
        ))
    return saida


def manter_aprovacoes(novas: list[list], antigas: list[list], descartar: set[tuple] = frozenset()) -> int:
    """A Simulação é refeita a cada rodada: remarca as caixas que o dono já tinha marcado,
    desde que o preço atual e o preço novo sejam os mesmos e a linha ainda tenha caixa. Se um deles mudou, ou se o item já
    foi tentado (`descartar`), a marca cai. Altera `novas` no lugar e devolve quantas foram mantidas."""
    marcadas = {a.chave for a in ler_aprovacoes(antigas)} - set(descartar)
    h = achar_cabecalho(novas or [])
    if not marcadas or h is None:
        return 0
    ix = _ix(novas[h])
    i_apr = ix["Aprovar"]
    mantidas = 0
    for l in novas[h + 1:]:
        if len(l) <= i_apr:
            continue
        k = chave(_c(l, ix["Código do kit"]), _c(l, ix["Loja"]), _c(l, ix["Anúncio no canal"]),
                  numero(_c(l, ix["Preço atual (R$)"])), numero(_c(l, ix["Preço novo (R$)"])))
        if k in marcadas and isinstance(l[i_apr], bool):  # só onde há caixa (envio liberado)
            l[i_apr] = True
            mantidas += 1
    return mantidas


@dataclass
class Item:
    aprovacao: Aprovacao
    linha: LinhaComparacao | None
    motivo: str | None  # None = pode enviar


def _r(v) -> str:
    return "—" if v is None else f"R$ {v:.2f}".replace(".", ",")


def conferir(aprovacoes: list[Aprovacao], comparacao: list[LinhaComparacao], nao_mexer: NaoMexer,
             lojas=None) -> list[Item]:
    """`lojas` (opcional): todas as lojas da aba, para dizer por que um item de canal sem envio não vai
    (o envio só lê no Bling os vínculos dos canais com envio)."""
    por_chave: dict[tuple, list[LinhaComparacao]] = {}
    for l in comparacao:
        por_chave.setdefault((l.codigo, l.loja.nome, l.vinculo.codigo_no_canal), []).append(l)
    canal_da_loja = {lj.nome: lj.canal for lj in (lojas or [])}
    itens = []
    for a in aprovacoes:
        achados = por_chave.get((a.codigo, a.loja, a.anuncio), [])
        if len(achados) > 1:
            itens.append(Item(a, None, f"{len(achados)} vínculos com o mesmo código, loja e anúncio no Bling: "
                                       "conferir à mão"))
            continue
        l = achados[0] if achados else None
        canal = canal_da_loja.get(a.loja)
        if l is None and canal and canal not in CANAIS_COM_ENVIO:
            itens.append(Item(a, None, f"Envio ainda não liberado para o canal {canal}"))
            continue
        itens.append(Item(a, l, _motivo(a, l, nao_mexer)))
    return itens


def _motivo(a: Aprovacao, l: LinhaComparacao | None, nao_mexer: NaoMexer) -> str | None:
    if l is None:
        return "Anúncio não encontrado agora no Bling (ou loja inativa)"
    if l.loja.canal not in CANAIS_COM_ENVIO:
        return f"Envio ainda não liberado para o canal {l.loja.canal}"
    if not l.loja.envio_liberado:
        return "Loja sem \"Envio liberado?\" = Sim na aba Lojas"
    m = motivo_para_nao_enviar(l, nao_mexer)
    if m:
        return m
    if l.fonte_preco != FONTE_VINCULO:
        # 3.1a: o preço atual veio do anúncio; gravar no vínculo (/produtos/lojas) não muda o anúncio.
        return "O preço deste canal está no anúncio: o envio por anúncio ainda não existe"
    if not l.vinculo.id:
        return "Sem o ID do vínculo no Bling"
    if l.vinculo.codigo_produto != l.codigo:
        # A regra "código + a" (FBA) serve aos relatórios; para gravar, o produto tem de ser o mesmo.
        return (f"Código no Bling ({l.vinculo.codigo_produto}) diferente do código da planilha "
                f"({l.codigo}): conferir à mão")
    if a.preco_novo is None or l.preco_calculado is None or abs(l.preco_calculado - a.preco_novo) > TOL:
        return f"O preço calculado mudou (aprovado {_r(a.preco_novo)}, agora {_r(l.preco_calculado)}): aprovar de novo"
    if a.preco_atual is None or l.preco_bling is None or abs(l.preco_bling - a.preco_atual) > TOL:
        return f"O preço no Bling mudou desde a Simulação (era {_r(a.preco_atual)}, agora {_r(l.preco_bling)}): aprovar de novo"
    if l.custo_total is None or l.preco_calculado < l.custo_total - TOL:
        return f"Preço novo abaixo do custo total ({_r(l.custo_total)})"
    pp = l.vinculo.preco_promocional
    if pp:
        if l.preco_bling and abs(pp - l.preco_bling) > TOL:
            return f"Em promoção no Bling (promocional {_r(pp)}): conferir à mão"
        return (f"Preço promocional no Bling igual ao preço ({_r(pp)}): o robô só troca o preço, "
                "então o promocional ficaria com o valor velho. Conferir à mão")
    return faixa_sem_regra(l.loja.canal, a.preco_atual, a.preco_novo)


def faixa_sem_regra(canal: str, *precos) -> str | None:
    """Trava 9. Também usada no Alerta da Simulação."""
    piso = FAIXA_SEM_REGRA.get(canal)
    if piso is not None and any(p is not None and p < piso for p in precos):
        return (f"Abaixo de R$ {piso:.0f} na {canal}: a regra da taxa nesta faixa ainda não foi "
                "confirmada pelo dono. O robô não envia")
    return None


def _linha_hist(quando: datetime, acao: str, l: LinhaComparacao | None, a: Aprovacao | None,
                antigo, novo, resultado: str, detalhe: str = "", id_vinculo=None) -> list:
    return [f"{quando:%d/%m/%Y %H:%M}", acao,
            l.codigo if l else (a.codigo if a else ""),
            l.nome if l else "",
            l.loja.nome if l else (a.loja if a else ""),
            l.vinculo.codigo_no_canal if l else (a.anuncio if a else ""),
            id_vinculo or (l.vinculo.id if l else ""),
            "" if antigo is None else round(antigo, 2),
            "" if novo is None else round(novo, 2),
            resultado, detalhe]


def _trocar_preco(cliente: ClienteBling, id_vinculo: int, esperado: float, novo: float,
                  gravar: bool) -> tuple[str, str]:
    """Relê o vínculo, confere o preço e (se gravar) faz o PUT e relê para confirmar."""
    atual = (cliente.get(f"/produtos/lojas/{id_vinculo}") or {}).get("data") or {}
    p = preco2(atual.get("preco"))
    if p is None or abs(p - esperado) > TOL:
        return NAO_ENVIADO, f"Na hora de gravar, o preço no Bling era {_r(p)}, não {_r(esperado)}"
    corpo = {k: v for k, v in atual.items() if k != "id"}
    corpo["preco"] = round(novo, 2)
    if not gravar:
        return PREVIA, json.dumps(corpo, ensure_ascii=False)
    cliente.gravar_vinculo_loja(id_vinculo, corpo)
    depois = preco2(((cliente.get(f"/produtos/lojas/{id_vinculo}") or {}).get("data") or {}).get("preco"))
    if depois is not None and abs(depois - novo) <= TOL:
        return ENVIADO, "Conferido no Bling depois do envio"
    return ERRO, f"Enviado, mas a releitura mostra {_r(depois)}"


def enviar(itens: list[Item], cliente: ClienteBling, quando: datetime, gravar: bool,
           limite: int = 0) -> list[list]:
    """Executa (ou só simula, se gravar=False). Devolve as linhas do Histórico.
    Um erro num item não para os outros, e nada é reenviado sem nova aprovação."""
    hist, feitos, parou = [], 0, None
    acao = "Envio" if gravar else "Prévia"
    for it in itens:
        a, l = it.aprovacao, it.linha
        if parou:
            hist.append(_linha_hist(quando, acao, l, a, a.preco_atual, a.preco_novo, NAO_ENVIADO, parou))
            continue
        if it.motivo:
            hist.append(_linha_hist(quando, acao, l, a, a.preco_atual, a.preco_novo, NAO_ENVIADO, it.motivo))
            continue
        if limite and feitos >= limite:
            hist.append(_linha_hist(quando, acao, l, a, a.preco_atual, a.preco_novo, NAO_ENVIADO,
                                    f"Limite de {limite} item(ns) nesta rodada: fica para a próxima"))
            continue
        feitos += 1
        try:
            res, det = _trocar_preco(cliente, l.vinculo.id, a.preco_atual, a.preco_novo, gravar)
        except TokenInvalido as e:
            # Sem acesso, nenhum outro item vai conseguir: para aqui. ERRO tira a marca deste item.
            res, det = ERRO, f"Acesso ao Bling: {e}"[:300]
            parou = "O acesso ao Bling caiu nesta rodada: fica para a próxima"
        except Exception as e:  # noqa: BLE001 — qualquer falha vira linha no Histórico, e o resto segue
            # Resultado incerto (o PUT pode ter chegado): ERRO, para a marca cair e nada ir de novo sozinho.
            res, det = ERRO, f"{type(e).__name__}: {e}"[:300]
        hist.append(_linha_hist(quando, acao, l, a, a.preco_atual, a.preco_novo, res, det))
    return hist


def voltar(historico: list[list], id_vinculo: int, cliente: ClienteBling, quando: datetime,
           gravar: bool = True) -> list:
    """Volta o último envio feito para um vínculo ao preço antigo. Só volta se o preço no
    Bling ainda for o que o robô gravou (ninguém mexeu depois)."""
    ix = _ix(historico[0]) if historico else {}
    ultimo = None
    for l in historico[1:]:
        if (str(_c(l, ix.get("Ação"))) == "Envio" and str(_c(l, ix.get("Resultado"))) == ENVIADO
                and codigo(_c(l, ix.get("ID do vínculo"))) == str(id_vinculo)):
            ultimo = l
    if ultimo is None:
        raise ValueError(f"Nenhum envio feito com sucesso para o vínculo {id_vinculo} no Histórico")
    antigo = numero(_c(ultimo, ix["Preço antigo (R$)"]))
    novo = numero(_c(ultimo, ix["Preço novo (R$)"]))
    try:
        res, det = _trocar_preco(cliente, id_vinculo, novo, antigo, gravar)
    except Exception as e:  # noqa: BLE001 — a linha vai para o Histórico de qualquer jeito
        res, det = ERRO, f"{type(e).__name__}: {e}"[:300]
    linha = [f"{quando:%d/%m/%Y %H:%M}", "Volta" if gravar else "Prévia da volta"] + \
        [_c(ultimo, ix[c]) for c in CAB_HISTORICO[2:7]] + [novo, antigo, res, det]
    return linha
