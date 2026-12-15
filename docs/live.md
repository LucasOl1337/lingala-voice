# Conversa ao vivo

## Três testes diferentes

1. **Sem falar lingala:** em `live.html`, escolha **Teste automático**. O navegador envia gravações sintéticas em lingala. O servidor reconhece o áudio de verdade. Compare a etapa esperada com a que voltou. Para experimentar outras respostas, como dor, confiança e retirada, volte à página inicial e escolha **Testar em português**.
2. **Testar o roteiro com a sua voz:** use fones. Escolha Português ou Inglês, Local e Entrevista com regras. Inicie uma vez e autorize o microfone. Espere a abertura e diga “Sim, eu aceito participar” ou “Yes, I agree to participate”. Para este teste fictício, diga “Eu tenho vinte e cinco anos” ou “I am twenty five years old”. Quando ouvir a pergunta sobre vacinas, mencione dor. Em outra sessão, fale de confiança. Veja o que o sistema ouviu antes de avaliar a pergunta que escolheu.
3. **Conversar sem roteiro:** na instância privada, escolha Português ou Inglês e um modelo disponível. Para comparar, faça a mesma pergunta curta com dois provedores. Experimente “Que fruta começa com a letra M?” e depois “E com a letra B?”. Isso testa também se a conversa acompanha o assunto. Não use dados pessoais ou relatos clínicos.

Falar durante a reprodução corta o som para você responder. Uma interrupção de áudio não significa retirada da entrevista. Para terminar sem depender de reconhecimento, use o botão de encerrar. O microfone não é necessário no modo automático. O teste automático não mede precisão com falantes nativos, ruído ou microfone físico.

## O que cada escolha faz

| Conversa | Voz | Quem recebe o quê |
| --- | --- | --- |
| Entrevista em lingala | Local | W2V-BERT, regras de `Interview` e VITS OpenBible no servidor do app. O português da página inicial explica apenas exemplos conhecidos. |
| Entrevista em português ou inglês | Local | Whisper small reconhece a voz. Regras verificam participação e idade e escolhem a pergunta. Piper fala a resposta. |
| Entrevista em português ou inglês | ElevenLabs | A ElevenLabs transcreve o áudio e sintetiza o texto das perguntas. As regras continuam no app. |
| Livre com Gemini ou Grok | Local ou ElevenLabs | O modelo recebe a transcrição e um histórico curto de texto. A opção de voz define quem transcreve o áudio e lê as respostas. |
| Gemini Live | Gemini Live | O Google recebe áudio em fluxo e devolve áudio em fluxo. Fale primeiro. Não passa pelo reconhecimento local nem pela ElevenLabs. |

**Local significa no servidor do aplicativo.** No site, o áudio vai do navegador ao servidor por uma conexão protegida. Na instalação de loopback, o servidor fica no próprio computador. A página pública não oferece as chaves do PC. As sessões web ficam em memória e o aplicativo não cria arquivos de entrevista. Serviços externos seguem as próprias políticas de uso e retenção e podem consumir cota ou gerar custo. Uma assinatura do aplicativo do fornecedor não garante acesso à API. Não há troca automática de provedor em caso de erro.

O microfone é contínuo, mas nem todo modo é voz a voz em tempo real. O navegador detecta começo e fim de fala e envia blocos mono PCM16 a 16 kHz por `/live`. No roteiro e no chat por texto, a transcrição e a resposta acontecem depois da pausa. O áudio volta como WAV. No Gemini Live, o áudio de saída chega em blocos PCM16 a 24 kHz durante a geração. Use falas de até 20 segundos. Fones reduzem o risco de o microfone captar a própria resposta.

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
