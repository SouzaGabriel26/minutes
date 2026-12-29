# Revisão de arquitetura - posições

## TL;DR
Helena apresentou a arquitetura de posições: última posição no Redis, histórico no Postgres particionado por dia e uma fila entre os dois. Davi aprovou o desenho, e o intervalo de envio passou de 10 para 30 segundos por causa do volume e da bateria.

## Meus destaques

### Proposta
A última posição fica no Redis, o histórico no Postgres particionado por dia e apagado após 30 dias, com uma fila entre os dois para a página continuar no ar se o banco cair.

### Avaliação do Davi
Davi gostou da separação entre os dois caminhos e do descarte por partição. A preocupação dele é o volume com dois mil entregadores: 200 gravações por segundo a cada 10 segundos.

### Bateria
Medido por Igor em aparelhos usados: 18% da bateria por turno com intervalo de 10 segundos e 7% com 30.

### Intervalo de envio
O intervalo passa de 10 para 30 segundos, e a página anima o movimento entre os pontos.

## Outros tópicos discutidos
- O Redis foi mantido, em vez de gravar só no Postgres, para que o acesso público nunca chegue ao banco principal.

## Itens de ação
- [ ] Me — Atualizar o documento com o novo intervalo e o motivo do Redis (até terça)
- [ ] Davi Rocha — Revisar o script das partições
- [ ] Igor Tanaka — Mudar o intervalo no aplicativo (quarta)
