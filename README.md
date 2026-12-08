# marketplace-price-bot

A small, safety-first pricing robot for sellers who list the same products on several marketplaces (Mercado Livre, Magalu, Amazon, TikTok Shop) through the Bling ERP.

It reads a pricing spreadsheet and the current prices in Bling, writes a **simulation** (current vs. calculated price, margin, alerts), and only sends a price to Bling after a human ticks an approval box. Design rules: dry-run by default, per-item approval, hard price floors, a "do not touch" list, a change log with the old price, encrypted token storage, and retries with the API rate limit respected.

Built with Claude Code. Documentation below is in Portuguese (original working language). Customer-specific data was removed: store names, product codes and listing IDs in the tests are fake. MIT licensed.

---

# Robô de preço multiloja

Lê a planilha "Preço Multiloja" e o Bling, e escreve na planilha:

- **Simulação**: o que mudaria (preço atual no Bling × preço calculado), com variação, margem e alertas;
- **Relatório: divergências**: todos os produtos × lojas ativas, batendo ou não;
- **Relatório: catálogo**: ativos no Bling fora da base, e produtos da base inativos, sumidos ou sem loja.

- **Relatório: não mexer**: o que a aba "Não mexer" protegeu;
- **Histórico de envios**: cada preço gravado (ou tentado) no Bling, com o preço antigo para voltar.

**Fase atual (F3): envio com aprovação, só Magalu.** A rodada diária só lê. Gravar no Bling só
acontece pelo botão **Run workflow** com a opção `enviar`, e só nos itens com a caixa Aprovar marcada
na Simulação. Antes de gravar, o robô confere tudo de novo (lista de travas no topo de
`pricebot/envio.py`). A única gravação possível é o preço de um produto numa loja
(`PUT /produtos/lojas/{id}`); um teste automático (`test_put_so_em_produtos_lojas`) falha se alguém
incluir outra.

Opções do botão: `ler` (padrão), `previa` (confere sem gravar), `enviar` (grava, no máximo `limite`
itens) e `voltar` (volta o último envio do `id_vinculo` ao preço antigo).

## Como roda
- No GitHub Actions, 1 vez por dia entre 7h e 8h (Brasília), disparado pelo gatilho do Apps Script da planilha (`apps_script/gatilho_diario.gs`), ou pelo botão **Run workflow**. O agendamento do GitHub (cron) não é usado: não disparou nesta conta.
- Segredos do repositório: `PLANILHA_ID`, `GOOGLE_CREDENCIAIS` (JSON da conta de serviço),
  `BLING_CLIENT_ID`, `BLING_CLIENT_SECRET`, `BLING_TOKEN_CHAVE` (chave que abre o token guardado).
- O token do Bling fica **cifrado** na aba oculta `_robo` da planilha, porque o Bling troca o
  token a cada renovação e o robô precisa regravá-lo.
- Se o acesso ao Bling vencer, a execução falha e o GitHub manda e-mail ao dono do repositório.

## No computador
```
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m unittest discover -s tests -t .
.venv\Scripts\python -m pricebot --google
```
No computador não há o segredo que renova o token do Bling: rode pelo GitHub.

## Partes
| Arquivo | O que faz |
|---|---|
| `pricebot/bling.py` | conversa com a API do Bling: token, limite de 3 por segundo, novas tentativas |
| `pricebot/leitura.py` | lê produtos e vínculos por loja |
| `pricebot/planilha.py` | lê as abas Preço calculado, Lojas, Configuração e Não mexer |
| `pricebot/relatorios.py` | compara, monta a Simulação e o relatório de catálogo |
| `pricebot/nao_mexer.py` | lê a aba Não mexer (na dúvida, protege) |
| `pricebot/envio.py` | confere as travas, grava o preço aprovado e volta um envio |
| `pricebot/abas.py` | formata o que vai para cada aba |
| `tests/` | testes automáticos (rodam sem internet) |
