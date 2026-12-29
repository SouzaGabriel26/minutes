# Revisão do incidente das posições

## TL;DR
As posições ficaram 47 minutos paradas no ambiente de teste na noite de 26 de outubro porque a memória do Redis encheu com chaves que não expiravam. As chaves agora expiram em 24 horas, dois alertas serão criados, e o piloto continua em 3 de novembro.

## Meus destaques

### Linha do tempo
Em 26 de outubro, as posições pararam das 20h10 às 20h57, 47 minutos, no ambiente de teste.

### Causa
As chaves do Redis não expiravam, e quase duas semanas de testes de carga criaram quase dois milhões delas, até encher a memória.

### Alertas
Haverá um alerta quando a memória do Redis passar de 70% e outro após cinco minutos sem nenhuma posição.

### Posições perdidas
O aplicativo vai guardar até duas horas de posições e reenviá-las quando o servidor voltar.

## Outros tópicos discutidos
- A chave de cada entregador passa a expirar 24 horas depois da última posição, e a correção já está no ar.
- O piloto continua marcado para 3 de novembro.

## Itens de ação
- [ ] Me — Criar os alertas de memória do Redis e de falta de posições (amanhã)
- [ ] Igor Tanaka — Guardar até duas horas de posições no aparelho e reenviar (até sexta)
- [ ] Me — Escrever o relatório do incidente e mandar no canal (até sexta)
