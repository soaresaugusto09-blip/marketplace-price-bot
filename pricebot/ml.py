"""Item 3.1b — cliente da API do Mercado Livre, SÓ LEITURA (conta da loja ML).

Para que serve: o dono muda o preço do ML direto no portal, então o preço do Bling
(mesmo o do anúncio, 3.1a) fica velho. Com um app próprio do ML, autorizado pelo dono,
o robô lê:
- o preço que o comprador vê em cada anúncio;
- quais anúncios estão em promoção (do vendedor ou campanhas do ML);
- quais anúncios têm a precificação automática do ML ligada.
Os dois últimos viram "Não mexer" automático (origem "Automático ML"), somados às
linhas que o dono digita na aba "Não mexer". A aba do dono nunca é reescrita.

Regras de segurança (as mesmas do Bling):
- só GET; a única chamada POST é a de renovar o token (OAuth), que não mexe em anúncio;
- o refresh_token do ML é de uso único: depois de renovar, o novo é salvo na hora
  (aba oculta _robo, célula A2, cifrado com a mesma chave do Bling);
- até 3 novas tentativas em 429 ou 5xx, com um intervalo mínimo entre chamadas.
"""

from __future__ import annotations

import http.client
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Iterator

from .bling import ErroApi, GuardaToken, TokenInvalido, Transporte, _transporte_padrao

API = "https://api.mercadolibre.com"
TOKEN_URL = "https://api.mercadolibre.com/oauth/token"
INTERVALO = 0.12          # folga bem abaixo do limite do ML
NOVAS_TENTATIVAS = 3


class ErroML(ErroApi):
    """Erro da API do Mercado Livre que não se resolve tentando de novo."""


class TokenMLInvalido(TokenInvalido):
    """O token do ML não renova: o dono precisa autorizar o app de novo."""


class ClienteML:
    def __init__(self, guarda: GuardaToken, client_id: str = "", client_secret: str = "",
                 transporte: Transporte = _transporte_padrao, dormir=time.sleep, relogio=time.time):
        self.guarda = guarda
        self.client_id = client_id
        self.client_secret = client_secret
        self._transporte = transporte
        self._dormir = dormir
        self._relogio = relogio
        self._ultima = float("-inf")
        self._tok: dict | None = None
        self.chamadas = 0

    # ---------- token ----------
    def _token(self) -> dict:
        if self._tok is None:
            self._tok = self.guarda.ler()
        tok = self._tok
        vence = tok.get("obtido_em", 0) + int(tok.get("expires_in", 0)) - 120
        if self._relogio() < vence:
            return tok
        return self._renovar(tok)

    def _renovar(self, tok: dict) -> dict:
        if not (self.client_id and self.client_secret):
            raise TokenMLInvalido("Token do ML vencido e sem ML_CLIENT_ID/ML_CLIENT_SECRET para renovar.")
        if not tok.get("refresh_token"):
            raise TokenMLInvalido("Token do ML sem refresh_token: o dono precisa autorizar o app de novo.")
        req = urllib.request.Request(
            TOKEN_URL,
            data=urllib.parse.urlencode({"grant_type": "refresh_token", "client_id": self.client_id,
                                         "client_secret": self.client_secret,
                                         "refresh_token": tok["refresh_token"]}).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            method="POST",
        )
        try:
            novo = self._transporte(req)
        except urllib.error.HTTPError as e:
            raise TokenMLInvalido(f"Renovação do token do ML recusada ({e.code}). Autorize o app de novo.") from e
        novo["obtido_em"] = self._relogio()
        novo.setdefault("refresh_token", tok["refresh_token"])
        novo.setdefault("user_id", tok.get("user_id"))
        self.guarda.salvar(novo)   # o refresh antigo já morreu: salvar sempre
        self._tok = novo
        return novo

    def renovar_agora(self) -> dict:
        if self._tok is None:
            self._tok = self.guarda.ler()
        return self._renovar(self._tok)

    @property
    def user_id(self) -> int:
        uid = self._token().get("user_id")
        if not uid:
            uid = self.get("/users/me").get("id")
            self._tok["user_id"] = uid
        return int(uid)

    # ---------- leitura ----------
    def get(self, caminho: str, params: dict | None = None, ausente_ok: bool = False):
        """GET. Com ausente_ok, 404 devolve None (ex.: anúncio sem automação de preço)."""
        if not caminho.startswith("/"):
            raise ValueError("caminho deve começar com /")
        url = API + caminho + ("?" + urllib.parse.urlencode(params, doseq=True) if params else "")
        tok = self._token()
        renovou = False
        for n in range(NOVAS_TENTATIVAS + 1):
            espera = INTERVALO - (self._relogio() - self._ultima)
            if espera > 0:
                self._dormir(espera)
            self._ultima = self._relogio()
            req = urllib.request.Request(url, method="GET", headers={
                "Authorization": f"Bearer {tok['access_token']}", "Accept": "application/json"})
            self.chamadas += 1
            try:
                return self._transporte(req)
            except urllib.error.HTTPError as e:
                if e.code == 401 and not renovou:
                    tok, renovou = self._renovar(tok), True
                    continue
                if e.code == 404 and ausente_ok:
                    return None
                if (e.code == 429 or e.code >= 500) and n < NOVAS_TENTATIVAS:
                    self._dormir(2 * (n + 1))
                    continue
                corpo = e.read().decode(errors="replace")[:300] if hasattr(e, "read") and e.fp else ""
                if e.code == 401:
                    raise TokenMLInvalido(f"Acesso negado pelo ML (401) em {caminho}: {corpo}") from e
                raise ErroML(f"Erro {e.code} do ML em {caminho}: {corpo}") from e
            except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as e:
                if n < NOVAS_TENTATIVAS:
                    self._dormir(2 * (n + 1))
                    continue
                raise ErroML(f"Sem conexão com o ML em {caminho}: {getattr(e, 'reason', None) or e!r}") from e
        raise ErroML(f"Esgotadas as tentativas em {caminho}")

    def ids_dos_anuncios(self) -> Iterator[str]:
        """Todos os anúncios do vendedor (ativos, pausados, fechados...). Usa search_type=scan,
        que não tem o teto de 1.000 resultados da busca comum."""
        params = {"search_type": "scan", "limit": 100}
        while True:
            r = self.get(f"/users/{self.user_id}/items/search", params) or {}
            ids = r.get("results") or []
            yield from ids
            if not ids or not r.get("scroll_id"):
                return
            params = {"search_type": "scan", "limit": 100, "scroll_id": r["scroll_id"]}

