# Conversa ao vivo

## Três testes diferentes

1. **Sem falar lingala:** em `live.html`, escolha **Teste automático**. O navegador envia gravações sintéticas em lingala. O servidor reconhece o áudio de verdade. Compare a etapa esperada com a que voltou. Para experimentar outras respostas, como dor, confiança e retirada, volte à página inicial e escolha **Testar em português**.
2. **Testar o roteiro com a sua voz:** use fones. Escolha Português ou Inglês, Local e Entrevista com regras. Inicie uma vez e autorize o microfone. Espere a abertura e diga “Sim, eu aceito participar” ou “Yes, I agree to participate”. Para este teste fictício, diga “Eu tenho vinte e cinco anos” ou “I am twenty five years old”. Quando ouvir a pergunta sobre vacinas, mencione dor. Em outra sessão, fale de confiança. Veja o que o sistema ouviu antes de avaliar a pergunta que escolheu.
3. **Conversar sem roteiro:** na instância privada, escolha Português ou Inglês e confira o modelo e a voz antes de autorizar o envio a terceiros. Se Gemini Live vier selecionado, isso não inicia a transmissão. No modo contínuo, espere o aviso de escuta e fale primeiro. Experimente “Que fruta começa com a letra M?” e depois “E com a letra B?”. Não use dados pessoais ou relatos clínicos.

**No modo contínuo, o microfone envia áudio inclusive nas pausas e enquanto a resposta toca.** Isso pode incluir vozes próximas. Use fones para reduzir o eco. O indicador do microfone mostra o nível do som captado, não se o serviço entendeu a fala. Você pode interromper uma resposta falando, mas isso não desliga o microfone nem retira o consentimento da entrevista. Para parar o envio, use **Encerrar e limpar**.

O microfone não é necessário no modo automático. O teste automático não mede precisão com falantes nativos, ruído ou microfone físico.

## O que cada escolha faz

| Conversa | Voz | Quem recebe o quê |
| --- | --- | --- |
| Entrevista em lingala | Local | W2V-BERT, regras de `Interview` e VITS OpenBible no servidor do app. O português da página inicial explica apenas exemplos conhecidos. |
| Entrevista em português ou inglês | Local | Whisper small reconhece a voz. Regras verificam participação e idade e escolhem a pergunta. Piper fala a resposta. |
| Entrevista em português ou inglês | ElevenLabs | A ElevenLabs transcreve o áudio e sintetiza o texto das perguntas. As regras continuam no app. |
| Livre por turnos com Gemini ou Grok | Local ou ElevenLabs | O modelo recebe a transcrição e um histórico curto de texto. A opção de voz define quem transcreve o áudio e lê as respostas. |
| Gemini em modo contínuo | ElevenLabs | A ElevenLabs recebe o áudio contínuo para transcrever e o texto da resposta para sintetizar. O Gemini recebe a conversa em texto, não o áudio do microfone. |
| Gemini Live | Gemini Live | O Google recebe o áudio e devolve a resposta em áudio. Não passa pelo reconhecimento local nem pela ElevenLabs. |

**Local significa no servidor do aplicativo.** No site, o áudio vai do navegador ao servidor por uma conexão protegida. Na instalação de loopback, o servidor fica no próprio computador. A página pública não oferece as chaves do PC. As sessões web ficam em memória e o aplicativo não cria arquivos de entrevista. Serviços externos seguem as próprias políticas de uso e retenção e podem consumir cota ou gerar custo. Uma assinatura do aplicativo do fornecedor não garante acesso à API. Não há troca automática de provedor em caso de erro.

## Negociação e limites de `/live`

`GET /live/options` pode incluir `"streams": ["gemini-live", "elevenlabs"]`. Cada item identifica uma **voz** disponível em modo contínuo na instância privada. Só aparecem vozes com o módulo de transmissão e as credenciais necessárias para o par de voz e modelo. Sem opções contínuas, inclusive no site público, o campo não aparece.

Com autorização explícita para a sessão, envie uma destas configurações como primeira mensagem do WebSocket, antes de qualquer áudio. Em ambas, `lang` aceita `pt` ou `en`.

```json
{"lang":"pt","voice":"gemini-live","brain":"gemini-live","cloud":true,"stream":true}
```

```json
{"lang":"en","voice":"elevenlabs","brain":"gemini","cloud":true,"stream":true}
```

O servidor confere a disponibilidade de novo. Se o par não estiver mais disponível, responde `unavailable` e fecha a conexão, sem trocar de provedor ou passar para turnos. Combinações inválidas ou valores como `stream: false` e `cloud: 1` geram `invalid`.

### Com `stream: true`

Aguarde `{"event":"ready"}`. Envie áudio mono PCM16LE a 16 kHz em blocos de 20 ms (640 bytes), inclusive silêncio, sem sinal de fim de fala. O provedor detecta as pausas. A resposta chega em blocos binários PCM16LE mono a 24 kHz, salvo indicação de outra taxa em `ready.rate`.

O evento `partial` pode antecipar a transcrição. Em `interrupted`, descarte o áudio pendente da resposta interrompida. `turn` indica uma resposta concluída, não uma ordem para reiniciar o microfone. O fluxo tem limite de 12 respostas ou 10 minutos, o que vier primeiro, e pode encerrar após cerca de 90 segundos sem interação.

### Sem `stream`

Vale o protocolo anterior, inclusive para clientes antigos do Gemini Live. O navegador delimita cada fala de até 20 segundos com `{"action":"end"}`. A resposta vem em WAV no roteiro e no chat por turnos, ou em blocos PCM no Gemini Live. Não envie `stream` para entrevistas, voz local, Grok ou lingala.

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

## Operação

A API original `/ws` e a CLI são independentes. `GET /live/options` informa os idiomas e provedores configurados sem retornar credenciais. Presença na lista não comprova saldo ou permissão para gerar uma resposta. O servidor verifica a origem e a combinação solicitada. O cliente precisa autorizar terceiros a cada nova sessão externa. O servidor público deve rodar sem chaves, sem acesso externo e sem `LIVE_CLOUD`.

Na instância privada, injete credenciais apenas no processo. Use `LIVE_CLOUD=1` e `WEB_ORIGIN` idêntico à URL local de loopback, com a porta. Não publique esse serviço atrás de um proxy. Nunca coloque chaves em JavaScript, query strings ou arquivos estáticos.

| Provedor opcional | Configuração do processo |
| --- | --- |
| ElevenLabs | `ELEVENLABS_STT_API_KEY` e `ELEVENLABS_TTS_API_KEY`, ou `ELEVENLABS_API_KEY` com ambas as permissões. `ELEVENLABS_VOICE_ID` é opcional. Use uma voz autorizada. |
| Gemini | `GEMINI_API_KEY`, com `GEMINI_MODEL` ou `GEMINI_LIVE_MODEL` opcionais conforme o modo. |
| Grok | `XAI_API_KEY` da API xAI e, opcionalmente, `GROK_MODEL`. Não use credenciais de login do site. |

Para custos e limites, consulte [Google](https://ai.google.dev/gemini-api/docs/pricing), [ElevenLabs](https://elevenlabs.io/pricing/api) e [xAI](https://docs.x.ai/). A conversa livre é um teste de voz, não uma entrevista com consentimento e controle de idade. Não use esta demonstração para pesquisa com participantes.
