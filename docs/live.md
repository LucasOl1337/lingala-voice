# Conversa ao vivo

No [site público](https://lingala.symbiose.si/live.html), o **Teste automático** e a **Entrevista com regras** com voz **Local** não exigem código. **Local** significa que o servidor do aplicativo processa o áudio. No site, o áudio passa pela rede até esse servidor. Na [instalação offline](#execução-local-sem-nuvem), o servidor roda no próprio computador e, depois da preparação, funciona sem internet.

## Três testes diferentes

1. **Sem falar lingala:** em `live.html`, escolha **Teste automático**. O navegador envia gravações sintéticas em lingala. O servidor reconhece o áudio de verdade. Compare a etapa esperada com a que voltou. Para experimentar outras respostas, como dor, confiança e retirada, volte à página inicial e escolha **Testar em português**.
2. **Testar o roteiro com a sua voz:** use fones. Escolha Português ou Inglês e selecione **Local** em **Voz e transcrição**, se disponível. Confira se **Conversa** mostra **Entrevista com regras**. Inicie uma vez e autorize o microfone. Espere a abertura e diga “Sim, eu aceito participar” ou “Yes, I agree to participate”. Para este teste fictício, diga “Eu tenho vinte e cinco anos” ou “I am twenty five years old”. Quando ouvir a pergunta sobre vacinas, mencione dor. Em outra sessão, fale de confiança. Veja o que o sistema ouviu antes de avaliar a pergunta que escolheu.
3. **Conversar sem roteiro no site:** siga os passos abaixo. Você fala primeiro. Experimente “Que fruta começa com a letra M?” e depois “E com a letra B?”. Não use dados pessoais ou relatos clínicos.

O teste automático sempre usa lingala e regras locais, mesmo com uma IA selecionada. Não usa o microfone nem mede precisão com falantes nativos, ruído ou microfone físico.

## Conversa livre no site público

1. **Escolha antes de liberar o acesso.** A página abre em Português com Gemini Live. Em Lingala, Português ou Inglês, mude **Voz e transcrição** ou **Conversa**. O outro menu acompanha a escolha: **Gemini Live** nos dois menus ou **ElevenLabs** com **Livre com Gemini**. Para a entrevista, escolha **Local**.
2. **Libere o acesso.** Se solicitado, preencha **Código privado** e clique em **Liberar IA**. Escolher ou liberar uma IA não inicia a transmissão. Sem acesso, os testes locais continuam disponíveis.
3. **Autorize cada conversa.** Confira quem recebe o áudio e o texto, marque a autorização de envio a terceiros e clique em **Iniciar com microfone**. Se mudar a seleção, confirme novamente. Aguarde “Microfone ligado. Pode falar.”
4. **Encerre a conversa** com **Encerrar e limpar**. Isso não revoga o acesso às IAs. Para revogá-lo antes que expire, use **Sair** ao voltar aos menus.

**Para testar em lingala:** diga “Mbote, mibale bakisa mibale ezali boni?” (Olá, quanto é dois mais dois?). Procure “minei” (quatro) na resposta. A transcrição pode errar. O [Gemini Live](https://ai.google.dev/gemini-api/docs/live-api/capabilities#supported-languages) em lingala é experimental: o Google não lista esse idioma. Na opção ElevenLabs com Gemini, a voz em lingala usa [Eleven v3](https://elevenlabs.io/docs/overview/models#eleven-v3) em vez de Flash. A resposta começa a ser sintetizada após o Gemini terminar a frase. Isso pode aumentar a espera.

**Medição de 15/12/2026 (v1.3.0).** O modo contínuo usa o Gemini 4 Live (`gemini-4-live`) com um guia de lingala no prompt de sistema (números, perguntas, confusões comuns do reconhecimento e exemplos), vocabulário para as legendas e voz condicionada a `ln`. Teste com 20 perguntas faladas em lingala por voz sintética (VITS OpenBible, conferidas pelo reconhecedor local W2V-BERT), 12 da base e 8 fora do guia, enviadas em tempo real ao relay do servidor:

| Configuração | Respostas certas | Primeiro áudio após a última sílaba (mediana) |
| --- | ---: | ---: |
| v1.2.0 (3.1 Flash Live, prompt curto) | 16 a 18 de 20 | 1,19 a 1,27 s |
| v1.3.0 (4 Live, guia de lingala) | 19 a 20 de 20 | 1,05 a 1,07 s |
| v1.3.0 com ElevenLabs v3 lendo a resposta | 18 de 20 | 4,5 s |

A legenda do que a pessoa disse errou 43% das palavras na v1.2.0 e 7% na v1.3.0. É voz sintética, não falante nativo com ruído, e a medida começa no servidor, sem a rede do usuário. Em cerca de 1 a cada 100 perguntas o Gemini 4 Live ficou em silêncio; repetir a pergunta resolveu. `GEMINI_LIVE_MODEL` troca o modelo do modo contínuo.

**No modo contínuo, o microfone envia áudio inclusive nas pausas e enquanto a resposta toca.** Isso pode incluir vozes próximas. Use fones para reduzir o eco. O indicador do microfone mostra o nível do som captado, não se o serviço entendeu a fala. Você pode interromper uma resposta falando, mas isso não desliga o microfone nem retira o consentimento da entrevista. Para parar o envio, use **Encerrar e limpar**.

## O que cada escolha faz

| Conversa | Voz | Quem recebe o quê |
| --- | --- | --- |
| Entrevista em lingala | Local | W2V-BERT, regras de `Interview` e VITS OpenBible no servidor do app. O português da página inicial explica apenas exemplos conhecidos. |
| Entrevista em português ou inglês | Local | Whisper small reconhece a voz. Regras verificam participação e idade e escolhem a pergunta. Piper fala a resposta. |
| Entrevista em português ou inglês (só na instância privada) | ElevenLabs | A ElevenLabs transcreve o áudio e sintetiza o texto das perguntas. As regras continuam no app. |
| Livre por turnos com Gemini ou Grok (só na instância privada) | Local ou ElevenLabs | O modelo recebe a transcrição e um histórico curto de texto. A opção de voz define quem transcreve o áudio e lê as respostas. |
| Gemini Live em lingala (experimental) | ElevenLabs | O Google recebe áudio contínuo e gera a resposta. A ElevenLabs recebe só o texto da resposta e o sintetiza com Eleven v3. A voz do Google não é reproduzida. |
| Gemini em modo contínuo em português ou inglês | ElevenLabs | A ElevenLabs recebe o áudio contínuo para transcrever e o texto da resposta para sintetizar. O Gemini recebe a conversa em texto, não o áudio do microfone. |
| Gemini Live | Gemini Live | O Google recebe o áudio e devolve a resposta em áudio. Não passa pelo reconhecimento local nem pela ElevenLabs. |

As sessões web ficam em memória e o aplicativo não cria arquivos de entrevista. Serviços externos seguem as próprias políticas de uso e retenção e podem consumir cota ou gerar custo. Uma assinatura do aplicativo do fornecedor não garante acesso à API. Não há troca automática de provedor em caso de erro.

## Rotas do domínio e negociação de áudio

A interface só oferece a IA hospedada na origem exata `https://lingala.symbiose.si`. O proxy do domínio deve preservar `Host` e `Origin` e separar dois serviços:

- **Entrevista local (`lingala.web`):** `GET /live/options` lista as opções locais, sem `streams`. O WebSocket `/live` atende a entrevista e o teste automático. O guia em `/` usa `/ws`. Esse serviço funciona sem provedores externos.
- **IA hospedada (`lingala.hosted`):** apenas `/live/access` e `/live/cloud` vão para este serviço. Em `/live/access`, `GET` consulta o estado do acesso (`authorized`), as vozes contínuas (`streams`) e os idiomas dessas vozes (`streamLanguages`), `POST` com código válido abre uma sessão temporária e `DELETE` a revoga. A lista de vozes não indica autorização. O WebSocket `/live/cloud` exige acesso válido e só aceita os dois pares contínuos abaixo, com autorização explícita a cada conexão.

Na **instância privada em loopback** com nuvem opcional, o próprio `GET /live/options` pode incluir `streams` com as vozes contínuas disponíveis. Nesse caso a conexão usa `/live`, não `/live/cloud`.

Com autorização explícita para a sessão, envie uma destas configurações como primeira mensagem do WebSocket, antes de qualquer áudio. Em ambas, `lang` aceita `pt` ou `en`.

```json
{"lang":"ln","voice":"gemini-live","brain":"gemini-live","cloud":true,"stream":true}
```

```json
{"lang":"ln","voice":"elevenlabs","brain":"gemini","cloud":true,"stream":true,"audioTo":"gemini"}
```

Em lingala com voz ElevenLabs, exija `lingalaInput: "gemini"` em `/live/access` e inclua `audioTo: "gemini"` depois de autorizar o envio do áudio ao Google. Omita esse campo em todos os outros casos, inclusive em `pt` e `en`. Na instância privada em loopback, a voz contínua continua limitada a `pt` e `en`. O servidor confere a disponibilidade de novo. Se o par não estiver mais disponível, responde `unavailable` e fecha a conexão, sem trocar de provedor ou passar para turnos. Combinações inválidas ou valores como `stream: false` e `cloud: 1` geram `invalid`.

### Com `stream: true`

Aguarde `{"event":"ready"}`. Envie áudio mono PCM16LE a 16 kHz em blocos de 20 ms (640 bytes), inclusive silêncio, sem sinal de fim de fala. O provedor detecta as pausas. A resposta chega em blocos binários PCM16LE mono a 24 kHz, salvo indicação de outra taxa em `ready.rate`.

O evento `partial` pode antecipar a transcrição. Em `interrupted`, descarte o áudio pendente da resposta interrompida. `turn` indica uma resposta concluída, não uma ordem para reiniciar o microfone. O fluxo tem limite de 12 respostas ou 10 minutos, o que vier primeiro, e pode encerrar após cerca de 90 segundos sem interação.

### Sem `stream`

Só o WebSocket `/live` aceita este modo, inclusive para clientes antigos do Gemini Live na instância privada. O navegador delimita cada fala de até 20 segundos com `{"action":"end"}`. A resposta vem em WAV no roteiro e no chat por turnos, ou em blocos PCM no Gemini Live. Não envie `stream` para entrevistas, voz local ou Grok.

## Execução local sem nuvem

Em Linux x86-64, prepare o ambiente Python 3.11 com `requirements.lock` como no projeto. As dependências de voz adicionais ficam em um diretório separado, fora de `web/`. A preparação baixa os pesos uma vez. Para verificar uma cópia sem baixar, use `python tools/prepare_live_models.py "$LIVE_MODELS" --check`.

```sh
export HF_HOME="$PWD/models" LIVE_MODELS="$PWD/models/live"
python -m lingala.speech
uv pip install --python "$(command -v python)" --target "$PWD/.venv/live" --no-deps --only-binary=:all: -r requirements-live.txt
python tools/prepare_live_models.py "$LIVE_MODELS"
export PYTHONPATH="$PWD/.venv/live" HF_HUB_OFFLINE=1 LIVE_CLOUD=0
LIVE_TEST_MODELS=1 LINGALA_TEST_MODELS=1 python -m unittest discover -s tests -v
python -m lingala.web
```

Abra `http://127.0.0.1:8765/live.html`. Não exponha esta instância na rede. Os complementos de PT e EN usam Whisper small, Piper cadu e LJSpeech. Pesos e bibliotecas não são incluídos no repositório. Antes de redistribuir binários ou modelos, confira as licenças específicas dos componentes, incluindo Piper e a distribuição do FFmpeg.

## Nuvem opcional na instância privada

Esta configuração de `lingala.web` é exclusiva de loopback. Não publique a instância privada atrás de um proxy. O domínio usa o serviço separado `lingala.hosted` para a nuvem e mantém `lingala.web` sem chaves, sem acesso externo e sem `LIVE_CLOUD`.

Na instância privada, injete credenciais apenas no processo. Use `LIVE_CLOUD=1` e `WEB_ORIGIN` idêntico à URL local de loopback, com a porta. Nunca coloque chaves em JavaScript, query strings ou arquivos estáticos. A presença de um provedor em `GET /live/options` não comprova saldo ou permissão para gerar uma resposta. O cliente precisa autorizar terceiros a cada nova sessão externa.

| Provedor opcional | Configuração do processo |
| --- | --- |
| ElevenLabs | `ELEVENLABS_STT_API_KEY` e `ELEVENLABS_TTS_API_KEY`, ou `ELEVENLABS_API_KEY` com ambas as permissões. `ELEVENLABS_VOICE_ID` é opcional. Use uma voz autorizada. |
| Gemini | `GEMINI_API_KEY`, com `GEMINI_MODEL` ou `GEMINI_LIVE_MODEL` opcionais conforme o modo. |
| Grok | `XAI_API_KEY` da API xAI e, opcionalmente, `GROK_MODEL`. Não use credenciais de login do site. |

Para custos e limites, consulte [Google](https://ai.google.dev/gemini-api/docs/pricing), [ElevenLabs](https://elevenlabs.io/pricing/api) e [xAI](https://docs.x.ai/). A conversa livre é um teste de voz, não uma entrevista com consentimento e controle de idade. Não use esta demonstração para pesquisa com participantes.
