# Ideias / visão do projeto

Notas soltas para discutir, uma ideia por vez. O que já foi decidido aparece com data em cada item.

## 1. Leve e otimizado, mesmo em reuniões longas

- Princípio geral: rodar tudo da forma mais leve possível, sem gastar muita memória nem CPU, mesmo se a reunião durar horas.
- Definir tempos/breaks para quebrar a gravação e a transcrição em pedaços (chunks).
- Pontos para discutir:
  - Transcrever os pedaços durante a reunião (em background, com prioridade baixa) em vez de tudo no final?
  - Qual o tamanho ideal de cada pedaço? Cortar no silêncio (VAD) para não partir frases no meio.
  - Limitar threads do whisper e o uso de memória; medir quanto uma reunião de 2h consome hoje.
- **Decisão (06/11/2026):** nada de transcrever durante a reunião. A gravação passa a ser em blocos de ~5 min (começamos discutindo 10), trocando de arquivo num silêncio, e o processamento depois do Stop vai bloco a bloco, com memória fixa. Primeiro medir a situação atual.
- **Discutido (06/11/2026):**
  - Sem paralelismo: o Whisper usa a GPU, e o M2 tem uma só. Vários processos ficam esperando uns pelos outros e cada um carrega o próprio modelo.
  - Sem trecho em comum entre os pedaços: corta num silêncio, sem sobreposição, como faz o WhisperX.
  - Nuvem fica para depois. Se vier, vai ser por uma API de transcrição, e não por um servidor próprio no Render ou Railway.
- **UX (06/11/2026):** o Stop só para e salva. Transcrever e resumir viram ações manuais, uma de cada vez.
- **Implementado (06/11/2026):** gravação em arquivos de ~5 min cortados numa pausa, fila de transcrição com Cancel, recuperação de arquivos deixados abertos por um travamento, remoção de eco arquivo a arquivo, idioma e modelo carregados uma vez por canal.
  - Medido numa reunião sintética: o pico de memória da remoção de eco numa reunião de 2h caiu de 1,55 GB para 154 MB. Tempo de transcrição e precisão iguais aos de antes.

## 2. Reconhecer quem está falando (diarização)

- Hoje o canal do sistema é só "Them". Primeiro passo: separar as pessoas do outro lado (Pessoa 1, Pessoa 2, ...).
- Pontos para discutir:
  - Diarização local, on-device, sem mandar áudio para fora.
  - Depois: dar nome às vozes (renomear "Pessoa 1" → nome real), talvez lembrar vozes recorrentes entre reuniões.
  - Custo de CPU/memória disso (conflita com o item 1).

## 3. UI mais premium e usável

- Deixar a interface mais polida e agradável de usar.
- Criar um ícone próprio para o app no macOS.
- **Decisão (06/11/2026):** visual nativo do macOS (no espírito do Voice Memos e do Notes), com uma cor de destaque azul-violeta. Ícone de onda sonora branca sobre um gradiente azul→violeta, desenhado por código (`tools/make-icon.swift`), já que sem Xcode não há asset catalog.
  - Tela de gravação: um botão grande de gravar; durante a gravação, cronômetro grande, medidores Me (azul) e Them (laranja) e as notas numa linha do tempo.
  - Barra lateral: reuniões agrupadas por data, busca por título e um ícone de estado em cada reunião.
  - Tela da reunião: data, duração e idioma no cabeçalho; a transcrição em blocos por falante; telas vazias com o botão da próxima ação; barra de progresso do job. Para a duração, o `meta.json` ganhou `endedAt`.
  - Ícone na barra de menus e menu no ícone do Dock, os dois com Start/Stop, e um selo _REC_ no Dock durante a gravação.
- **Modo discreto (06/11/2026):** para compartilhar a tela sem mostrar que está gravando. Esconde o ícone da barra de menus e o selo do Dock, não deixa a janela flutuar, esconde a janela quando a gravação começa e usa um título neutro. Start/Stop pelo menu do Dock.
  - Limites: o indicador de microfone do macOS não pode ser escondido por nenhum app. E desde o macOS 15.4 o Meet, o Zoom e o Teams capturam janelas mesmo quando o app pede para ficar de fora. Por isso a proteção real é a janela escondida, e não a opção do sistema, que fica só como tentativa.

## 4. Detectar reunião pelo calendário

- Ler o calendário (EventKit) para saber quando uma reunião está começando.
- Pontos para discutir:
  - Só sugerir/notificar ou começar a gravar sozinho?
  - Usar o título do evento como título da reunião e os participantes como dica para os nomes dos falantes (liga com o item 2).

## 5. Acesso fácil para AIs (Claude, Cursor etc.)

- Um jeito simples de AIs lerem os resumos e transcrições das reuniões.
- Pontos para discutir:
  - Servidor MCP local que lista/busca reuniões e devolve resumo/transcrição.
  - Ou algo mais simples: uma pasta/índice em Markdown que qualquer ferramenta consegue ler.
  - Privacidade: controlar quais reuniões ficam expostas.

## 6. Gravar reuniões que acontecem em outro computador

Cenário: a reunião roda em outro computador, onde não dá para instalar o Minutes. O Minutes roda no Mac e precisa receber o áudio de lá.

Fone bluetooth no próprio Mac já funciona hoje: o áudio do sistema é capturado antes de chegar ao fone, e o "modo chamada" de 16 kHz não atrapalha o Whisper. O problema de verdade é o outro computador. Um fone BT toca o áudio de um aparelho só, e o Mac não tem como ouvir o que vai para o fone ligado no outro computador.

Caminhos possíveis, do mais simples para o mais complexo:

- **A. Microfone do Mac ouvindo a sala.** O outro computador fica no alto-falante, sem fone. O microfone do Mac capta tudo: a voz de quem grava e os outros saindo da caixa de som.
  - Nada para instalar nem comprar.
  - Fica tudo num canal só, então perde a separação Me/Them. Precisa de um "modo só microfone" e de diarização para separar as vozes (liga com o item 2).
  - Reconhecer a voz de quem grava: gravar uma amostra uma vez (enrollment) e comparar. A voz que vem da caixa de som soa diferente da voz ao vivo, o que pode até ajudar.
  - Qualidade depende de volume e ruído da sala.
- **B. Cabo.** Saída de fone do outro computador → adaptador USB de áudio com entrada (line-in) no Mac.
  - "Them" = entrada USB, "Me" = microfone do Mac. Encaixa direto no modelo atual de dois canais, sem diarização para saber quem é "You".
  - Não instala nada no outro computador. Custa um adaptador barato.
  - Com um divisor (splitter), dá para ouvir no fone e mandar para o Mac ao mesmo tempo.
  - No app: deixar escolher qual dispositivo de entrada é "Them".
- **C. Pela rede, pelo navegador.** O Mac serve uma página local. No outro computador, abre-se a página no navegador e compartilha-se o áudio da aba ou do sistema, que vai em streaming para o Mac.
  - Também não instala nada, mas é bem mais trabalho e depende de navegador e rede.

**Direção escolhida (06/11/2026): caminho A.** O Mac ouve a sala. O problema: o microfone capta a voz de quem grava e a dos outros juntas, e o canal "Them" fica vazio, porque nada toca no Mac. Plano em etapas:

1. **Modo sala:** grava só o microfone e transcreve tudo como um canal só, sem rótulo de falante. Já serve para o resumo.
2. **Separar as vozes:** diarização no próprio Mac agrupa os trechos por voz. A ferramenta ainda está em aberto: o whisper.cpp só tem o `-tdrz`, que é limitado ao inglês. Precisa ser uma ferramenta de linha de comando do Homebrew, porque o projeto não usa pacotes Python. Uma amostra da voz de quem grava, gravada uma vez, diz qual grupo é "Me". Os outros viram "Pessoa 1", "Pessoa 2"...
3. Atalho opcional: um microfone de lapela barato no Mac para a voz de quem grava, e o microfone embutido para a sala. Volta a ter dois canais, e o `aec.py` pode tirar essa voz do canal da sala.

Pontos para discutir:

- **Consentimento:** os participantes precisam saber que a reunião está sendo gravada, e quem organiza a reunião pode ter regras próprias sobre gravação. Isso pode decidir a questão antes da parte técnica.
- A reunião no outro computador é por app (Teams, Zoom) ou pelo navegador?
- "Zero hardware" (A) ou "melhor qualidade e separação" (B)?

## 7. Separar as vozes do outro lado

- Separar vozes: não colocar somente "Them". É o primeiro passo do item 2.
- **Pesquisa (09/11/2026):** a Apple não tem diarização nativa (o SpeechAnalyzer do macOS 26/27 só transcreve). Jev (TypeSafe) e Clef (Cloudflare) são "decision models" de texto, sem entrada de áudio, então não diarizam. No máximo serviriam depois, para adivinhar nomes pelo texto da transcrição, o que o `claude -p` já faz. Os candidatos que rodam no Mac sem pip e sem Xcode:

  | Ferramenta | Como instala | Modelo | Velocidade (fornecedor) | Assinatura de voz (embedding) por CLI |
  |---|---|---|---|---|
  | `speech` (Soniqo) | `brew install speech`, bottle para o macOS 27 | pyannote Community-1 ou pyannote 3.0, CoreML | ~25× (1,5 GB RAM) / ~105× (390 MB) | sim, `speech embed-speaker` |
  | speakrs | binário via script, fora do brew | Community-1, CoreML | ~500× num M4 Pro, DER 7,1% VoxConverse | não, só RTTM e sem ajuste de número de pessoas |
  | sherpa-onnx | tarball pronto (19 MB), fora do brew | pyannote 3.0 + agrupamento simples, ONNX/CPU | 0,1–0,3 do tempo real (2 h → 15–40 min) | não |
  | FluidAudio | só compilando com SwiftPM | Community-1, CoreML | ~150× num M2 | sim |

  - Descartados: pyannote/WhisperX (Python ≥3.11 + pip), DiariZen (licença não comercial), `-tdrz` do whisper.cpp (só inglês e não agrupa), Sortformer (até 4 pessoas, sem embeddings).
  - Os blocos de 5 min: juntar os `them.*.wav` num arquivo temporário e diarizar uma vez, para "Pessoa 1" ser a mesma em todos os blocos. Depois, cada segmento do Whisper fica com quem mais fala no intervalo dele.
  - No código: hoje o falante vem do nome do arquivo, e um clipe do Whisper (até 28 s) pode ter várias pessoas. Mudam o `merge.py` (mapa de falantes, eco contra todos os remotos), as cores do `Theme.swift`, o avatar com a inicial e o `summary-prompt.md`. O formato `**[HH:MM:SS] Pessoa 1:**` já funciona no app.
  - Riscos: áudio comprimido de chamada, falas curtas e sobrepostas, número de pessoas desconhecido, vídeo ou música compartilhados virando "pessoa". Nenhum número publicado é de pt-BR (Community-1 teve 22,8% de erro em espanhol).
- **Teste do `speech` (10/11/2026):** reunião sintética com 4 vozes pt-BR do `say`, 60 falas, com gabarito. Vozes sintéticas são mais fáceis que pessoas reais.
  - `--engine community1`: 9,2% de erro (DER) no áudio limpo e 11,9% simulando chamada (Opus 16 kbps + ruído). Achou as 4 pessoas sozinho. O motor padrão (`pyannote`) errou 48%. `--vad-filter` não mudou nada.
  - Escala: 5,5 min → 26 s e 0,6 GB; 30 min → 2,5 min e 0,9 GB; 2 h → 11 min e **4,5 GB**, com 5 pessoas em vez de 4. O tempo cresce linear (um núcleo de CPU); a memória não.
  - Instalação: 298 MB no Homebrew, mais ~100 MB de modelos em `~/Library/Caches`, baixados no primeiro uso. A saída `--json` vem depois de linhas de progresso no stdout.
  - Protótipo no pipeline atual: junta os `them.*.wav` na linha do tempo, diariza uma vez e dá a cada segmento do Whisper a pessoa que mais fala nele. Acertou 58 de 60 segmentos; os 2 erros são segmentos do Whisper que cobrem duas falas. Dá para cortar pelos tempos por palavra (`-ojf`), sem passada extra do Whisper.
- **Por bloco de 5 min (10/11/2026):** em vez de juntar os blocos, separa as vozes em cada `them.*.wav` e liga a mesma pessoa entre blocos pela assinatura de voz (`speech embed-speaker`, 0,6 s por chamada, até 30 s das falas mais longas de cada pessoa por bloco), agrupando por similaridade em Python stdlib. Duas pessoas do mesmo bloco nunca são unidas.
  - Sintético de 30 min (chamada simulada): mesmo erro que diarizar tudo de uma vez (15,9% contra 16,3%), mesmo tempo (~145 s) e pico de 560 MB contra 915 MB. O pico fica fixo em qualquer duração. Em blocos de 1 min o erro sobe para 25%, mas por falta de contexto dentro do bloco: a ligação entre blocos acertou tudo.
  - Reunião real de 30 min (em inglês, cópia na pasta temporária): as duas formas acharam 2 pessoas em "Them" e concordaram em 98,5% do tempo de fala. Pico de 547 MB por bloco contra 1,6 GB tudo junto. Cerca de 20 s por bloco de 5 min. 5% dos segmentos do Whisper cobrem duas pessoas.
  - O `speech` abre uma conexão com a CloudFront (provavelmente o Hugging Face, para conferir os modelos) a cada execução. Desde 2026-12-29 o Minutes responde a essa consulta com uma cópia local, e a separação de vozes funciona sem rede depois que os modelos e a lista de arquivos foram salvos.
- **Decisões (10/11/2026):**
  - Rótulos: "You" para o microfone (no lugar de "Me") e "Them (Speaker 1)", "Them (Speaker 2)"... para o sistema. Sem nomes por enquanto.
  - Diarizar por bloco de 5 min e ligar as pessoas pela assinatura de voz.
- **Implementado (10/11/2026):** `scripts/diarize.py` roda depois do Whisper (pula os blocos sem fala), um bloco de 5 min por vez, com cache em `audio/speakers/` para retomar depois de um Cancel. O `merge.py` dá a cada linha do sistema a voz que mais fala nela. Uma voz só do outro lado fica "Them", sem número. O app tem uma cor e um número por voz, e o prompt do resumo explica os rótulos. Reuniões antigas ficam com "Me"/"Them".
  - Limiar de ligação entre blocos: similaridade 0,7. A mesma pessoa deu 0,84–0,99; pessoas diferentes, até 0,61 (vozes sintéticas) e menos de 0,1 numa chamada real.
  - Testado e descartado: cortar os segmentos do Whisper nas palavras onde a voz muda (`-ojf`). Piorou de 91,4% para 88,5% das palavras com a pessoa certa, porque as fronteiras da diarização erram um pouco e o Whisper já separa por frase.
  - Reunião real de 30 min, pipeline inteiro: 6,3 min e pico de 889 MB (o do Whisper); 2 vozes do outro lado.
- **Como o Granola faz:** por padrão também mostra só Me/Them. Os nomes vêm da árvore de Acessibilidade do Zoom, do Teams e do Meet no Chrome (quem está falando agora), lida a cada 250 ms. Tem um binário `granola-diarizer` cujo modelo não é público. Depende de cada app de reunião e quebra quando a interface dele muda.
