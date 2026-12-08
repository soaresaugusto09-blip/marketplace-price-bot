"""Cliente da API v3 do Bling.

Leitura (GET) em qualquer caminho. Gravação: UMA função só, `gravar_vinculo_loja`,
que faz PUT em /produtos/lojas/{id} (preço do produto numa loja, item 3.2). Nada de
POST, PATCH ou DELETE em dados da loja. A única chamada POST é a de renovar o token
de acesso (OAuth), que não mexe em dados da loja.

Regras (checklist 2.2 / Q19):
- no máximo 3 requisições por segundo (uma a cada 0,4 s);
- até 3 novas tentativas em erro 429 (limite) ou 5xx (instabilidade);
- token vencido é renovado sozinho; se a renovação falhar, para com
  TokenInvalido (o aviso por e-mail fica no item 2.7).
"""

from __future__ import annotations

import base64
import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable, Iterator, Protocol

API = "https://api.bling.com.br/Api/v3"
TOKEN_URL = "https://api.bling.com.br/Api/v3/oauth/token"
INTERVALO = 0.4
NOVAS_TENTATIVAS = 3


class ErroApi(Exception):
    """Erro da API que não se resolve tentando de novo."""


class TokenInvalido(ErroApi):
    """O token não renova: é preciso autorizar o app de novo no navegador."""


class GuardaToken(Protocol):
    def ler(self) -> dict: ...
    def salvar(self, token: dict) -> None: ...


class GuardaTokenArquivo:
    """Guarda o token num arquivo JSON local (uso no computador)."""

    def __init__(self, caminho):
        from pathlib import Path
        self.caminho = Path(caminho)

    def ler(self) -> dict:
        if not self.caminho.exists():
            raise TokenInvalido(f"Arquivo de token não encontrado: {self.caminho}")
        return json.loads(self.caminho.read_text(encoding="utf-8"))

    def salvar(self, token: dict) -> None:
        self.caminho.write_text(json.dumps(token, indent=2), encoding="utf-8")


class GuardaTokenCifrado:
    """Guarda o token cifrado numa célula da planilha (aba oculta "_robo", célula A1).

    Por que: o Bling troca o refresh_token a cada renovação, então o token
    precisa morar num lugar que o robô consiga reescrever a cada execução no
    GitHub. A planilha só vê um texto embaralhado; a chave para abrir fica
    no segredo BLING_TOKEN_CHAVE do GitHub (e com o dono). Sem a chave, o
    texto não serve para nada.
    """

    ABA = "_robo"

    def __init__(self, ler_celula: Callable[[], str], gravar_celula: Callable[[str], None], chave: str):
        from cryptography.fernet import Fernet
        self._f = Fernet(chave.encode())
        self._ler, self._gravar = ler_celula, gravar_celula

    def ler(self) -> dict:
        from cryptography.fernet import InvalidToken
        txt = (self._ler() or "").strip()
        if not txt:
            raise TokenInvalido("Nenhum token guardado na planilha: rode a autorização inicial.")
        try:
            return json.loads(self._f.decrypt(txt.encode()))
        except InvalidToken as e:
            raise TokenInvalido("Não consegui abrir o token guardado (chave errada?).") from e

    def salvar(self, token: dict, tentativas: int = 4, dormir=time.sleep) -> None:
        # Crítico: depois de renovar, o token antigo morre. Se a gravação falhar, o acesso se perde.
        txt = self._f.encrypt(json.dumps(token).encode()).decode()
        for n in range(tentativas):
            try:
                self._gravar(txt)
                return
            except Exception:
                if n == tentativas - 1:
                    raise TokenInvalido("Renovei o token, mas não consegui guardá-lo na planilha.")
                dormir(5 * 2 ** n)


Transporte = Callable[[urllib.request.Request], dict]


def _transporte_padrao(req: urllib.request.Request) -> dict:
    with urllib.request.urlopen(req, timeout=30) as r:
        corpo = r.read()
        return json.loads(corpo) if corpo.strip() else {}


class ClienteBling:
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
        # Lê o guarda uma vez só por execução: na planilha, cada leitura conta na cota do Google.
        if self._tok is None:
            self._tok = self.guarda.ler()
        tok = self._tok
        vence = tok.get("obtido_em", 0) + int(tok.get("expires_in", 0)) - 60
        if self._relogio() < vence:
            return tok
        return self._renovar(tok)

    def _renovar(self, tok: dict) -> dict:
        if not (self.client_id and self.client_secret):
            raise TokenInvalido("Token vencido e sem BLING_CLIENT_ID/BLING_CLIENT_SECRET para renovar.")
        if not tok.get("refresh_token"):
            raise TokenInvalido("Token sem refresh_token: autorize o app de novo.")
        basic = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        req = urllib.request.Request(
            TOKEN_URL,
            data=urllib.parse.urlencode({"grant_type": "refresh_token",
                                         "refresh_token": tok["refresh_token"]}).encode(),
            headers={"Authorization": f"Basic {basic}",
                     "Content-Type": "application/x-www-form-urlencoded", "Accept": "1.0"},
            method="POST",
        )
        try:
            novo = self._transporte(req)
        except urllib.error.HTTPError as e:
            raise TokenInvalido(f"Renovação do token recusada ({e.code}). Autorize o app de novo.") from e
        novo["obtido_em"] = self._relogio()
        novo.setdefault("refresh_token", tok["refresh_token"])
        # O Bling devolve um refresh_token novo a cada renovação: salvar sempre.
        self.guarda.salvar(novo)
        self._tok = novo
        return novo

    # ---------- leitura ----------
    def get(self, caminho: str, params: dict | None = None) -> dict:
        return self._chamar("GET", caminho, params)

    # ---------- gravação (3.2): só o preço por loja ----------
    def gravar_vinculo_loja(self, id_vinculo: int, corpo: dict) -> dict:
        """PUT /produtos/lojas/{id}. O corpo é o vínculo inteiro (lido antes com GET), com o
        preço trocado: o PUT substitui o vínculo, então campo que faltar pode ser apagado."""
        if not isinstance(id_vinculo, int) or id_vinculo <= 0:
            raise ValueError("id do vínculo inválido")
        for campo in ("codigo", "produto", "loja"):
            if campo not in corpo:
                raise ValueError(f"corpo sem o campo obrigatório {campo!r}")
        return self._chamar("PUT", f"/produtos/lojas/{id_vinculo}", corpo=corpo)

    def _chamar(self, metodo: str, caminho: str, params: dict | None = None, corpo: dict | None = None) -> dict:
        if not caminho.startswith("/"):
            raise ValueError("caminho deve começar com /")
        if metodo not in ("GET", "PUT"):
            raise ValueError(f"método não permitido: {metodo}")
        if metodo == "PUT" and not (caminho.startswith("/produtos/lojas/") and caminho[16:].isdigit()):
            raise ValueError(f"gravação não permitida em {caminho}")
        url = API + caminho + ("?" + urllib.parse.urlencode(params, doseq=True) if params else "")
        dados = json.dumps(corpo).encode() if corpo is not None else None
        tok = self._token()
        renovou = False
        for n in range(NOVAS_TENTATIVAS + 1):
            espera = INTERVALO - (self._relogio() - self._ultima)
            if espera > 0:
                self._dormir(espera)
            self._ultima = self._relogio()
            cab = {"Authorization": f"Bearer {tok['access_token']}", "Accept": "application/json"}
            if dados is not None:
                cab["Content-Type"] = "application/json"
            req = urllib.request.Request(url, data=dados, method=metodo, headers=cab)
            self.chamadas += 1
            try:
                return self._transporte(req)
            except urllib.error.HTTPError as e:
                if e.code == 401 and not renovou:
                    tok, renovou = self._renovar(tok), True
                    continue
                if (e.code == 429 or e.code >= 500) and n < NOVAS_TENTATIVAS:
                    self._dormir(2 * (n + 1))
                    continue
                corpo = e.read().decode(errors="replace") if hasattr(e, "read") and e.fp else ""
                if e.code == 401:
                    raise TokenInvalido(f"Acesso negado (401) em {caminho}: {corpo}") from e
                raise ErroApi(f"Erro {e.code} em {caminho}: {corpo}") from e
            except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as e:
                # Tempo esgotado na leitura da resposta ou conexão cortada não viram URLError no
                # Python 3.12. Repetir um PUT é seguro: o corpo é o mesmo (o resultado também).
                if n < NOVAS_TENTATIVAS:
                    self._dormir(2 * (n + 1))
                    continue
                raise ErroApi(f"Sem conexão com o Bling em {caminho}: {getattr(e, 'reason', None) or e!r}") from e
        raise ErroApi(f"Esgotadas as tentativas em {caminho}")

    def renovar_agora(self) -> dict:
        """Força a renovação (para testar o caminho de renovação com alguém olhando)."""
        if self._tok is None:
            self._tok = self.guarda.ler()
        return self._renovar(self._tok)

    def paginar(self, caminho: str, params: dict | None = None, limite: int = 100) -> Iterator[dict]:
        pagina = 1
        while True:
            dados = self.get(caminho, {**(params or {}), "pagina": pagina, "limite": limite}).get("data", [])
            yield from dados
            if len(dados) < limite:
                return
            pagina += 1
