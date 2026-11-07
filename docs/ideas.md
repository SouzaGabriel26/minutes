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
  - Ícone na barra de menus e menu no ícone do Dock, os dois com Start/Stop, e um selo *REC* no Dock durante a gravação.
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

## 6. Gravar reuniões que acontecem em outro PC

Cenário: a reunião roda no PC de trabalho, onde não posso instalar nada. O Minutes roda neste Mac e precisa receber o áudio de lá.

Fone bluetooth no próprio Mac já funciona hoje: o áudio do sistema é capturado antes de chegar ao fone, e o "modo chamada" de 16 kHz não atrapalha o Whisper. O problema de verdade é o outro PC. Um fone BT toca o áudio de um aparelho só, e o Mac não tem como ouvir o que vai para o fone ligado no outro PC.

Caminhos possíveis, do mais simples para o mais complexo:

- **A. Microfone do Mac ouvindo a sala.** O PC de trabalho fica no alto-falante, sem fone. O microfone do Mac capta tudo: a minha voz e os outros saindo da caixa de som.
  - Nada para instalar nem comprar.
  - Fica tudo num canal só, então perde a separação Me/Them. Precisa de um "modo só microfone" e de diarização para separar as vozes (liga com o item 2).
  - Reconhecer a minha voz: gravar uma amostra uma vez (enrollment) e comparar. A voz que vem da caixa de som soa diferente da voz ao vivo, o que pode até ajudar.
  - Qualidade depende de volume e ruído da sala.
- **B. Cabo.** Saída de fone do PC de trabalho → adaptador USB de áudio com entrada (line-in) no Mac.
  - "Them" = entrada USB, "Me" = microfone do Mac. Encaixa direto no modelo atual de dois canais, sem diarização para saber quem sou eu.
  - Não instala nada no PC de trabalho. Custa um adaptador barato.
  - Com um divisor (splitter), dá para ouvir no fone e mandar para o Mac ao mesmo tempo.
  - No app: deixar escolher qual dispositivo de entrada é "Them".
- **C. Pela rede, pelo navegador.** O Mac serve uma página local. No PC de trabalho, abro no navegador e compartilho o áudio da aba ou do sistema, que vai em streaming para o Mac.
  - Também não instala nada, mas é bem mais trabalho e depende de navegador e rede.

**Direção escolhida (06/11/2026): caminho A.** O Mac ouve a sala. O problema: o microfone capta a minha voz e a dos outros juntas, e o canal "Them" fica vazio, porque nada toca no Mac. Plano em etapas:

1. **Modo sala:** grava só o microfone e transcreve tudo como um canal só, sem rótulo de falante. Já serve para o resumo.
2. **Separar as vozes:** diarização no próprio Mac agrupa os trechos por voz. A ferramenta ainda está em aberto: o whisper.cpp só tem o `-tdrz`, que é limitado ao inglês. Precisa ser uma ferramenta de linha de comando do Homebrew, porque o projeto não usa pacotes Python. Uma amostra da minha voz, gravada uma vez, diz qual grupo é "Me". Os outros viram "Pessoa 1", "Pessoa 2"...
3. Atalho opcional: um microfone de lapela barato no Mac para a minha voz, e o microfone embutido para a sala. Volta a ter dois canais, e o `aec.py` pode tirar a minha voz do canal da sala.

Pontos para discutir:

- **Política da outra empresa:** posso gravar e transcrever reuniões dela num computador pessoal? Os participantes precisam saber? Isso pode decidir a questão antes da parte técnica.
- A reunião no PC de trabalho é por app (Teams, Zoom) ou pelo navegador?
- Prefiro "zero hardware" (A) ou "melhor qualidade e separação" (B)?
