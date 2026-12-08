/**
 * Gatilho diário do robô de preço (plano B do agendamento).
 *
 * Por quê: o agendamento do próprio GitHub (cron) não disparou nesta conta em nenhum
 * teste (02/12/2026). Este script fica na planilha "Preço Multiloja" e,
 * todo dia entre 7h e 8h (Brasília), aperta o botão "Run workflow" do GitHub pela API.
 *
 * Como instalar (uma vez):
 *  1. Na planilha: Extensões > Apps Script. Cole este arquivo e salve.
 *  2. Configurações do projeto (engrenagem) > Propriedades do script > Adicionar:
 *     nome GITHUB_TOKEN, valor = token fine-grained do GitHub com acesso só ao
 *     repositório marketplace-price-bot e permissão "Actions: Read and write".
 *  3. Escolha a função criarGatilho e clique em Executar (autorize quando pedir).
 *  4. Para testar na hora: escolha rodarRobo e clique em Executar. Em 1 minuto deve
 *     aparecer uma rodada nova na aba Actions do GitHub.
 *
 * Se falhar, o Google manda e-mail ao dono do script. Causa mais provável: o token venceu
 * (crie outro no GitHub e troque o valor de GITHUB_TOKEN).
 * Na entrega (F5), o cliente cria o próprio token e troca o valor.
 */

const REPOSITORIO = 'SEU-USUARIO-GITHUB/marketplace-price-bot';
const WORKFLOW = 'robo.yml';
const HORA = 7; // hora de Brasília

function rodarRobo() {
  const token = PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN');
  if (!token) throw new Error('Falta a propriedade GITHUB_TOKEN nas configurações do projeto.');
  const url = 'https://api.github.com/repos/' + REPOSITORIO + '/actions/workflows/' + WORKFLOW + '/dispatches';
  const resp = UrlFetchApp.fetch(url, {
    method: 'post',
    contentType: 'application/json',
    headers: {
      Authorization: 'Bearer ' + token,
      Accept: 'application/vnd.github+json',
      'X-GitHub-Api-Version': '2022-11-28',
    },
    payload: JSON.stringify({ ref: 'main' }),
    muteHttpExceptions: true,
  });
  const codigo = resp.getResponseCode();
  if (codigo !== 204) {
    throw new Error('O GitHub recusou (' + codigo + '): ' + resp.getContentText());
  }
}

function criarGatilho() {
  ScriptApp.getProjectTriggers()
    .filter(function (g) { return g.getHandlerFunction() === 'rodarRobo'; })
    .forEach(function (g) { ScriptApp.deleteTrigger(g); });
  ScriptApp.newTrigger('rodarRobo')
    .timeBased()
    .everyDays(1)
    .atHour(HORA)
    .inTimezone('America/Sao_Paulo')
    .create();
}
