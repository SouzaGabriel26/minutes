# Transcript — Revisão de arquitetura - posições

Started: 2026-10-09T18:00:00Z

**[00:00:00] You:** Oi, gente. Hoje eu apresento a proposta da API de posições e depois a gente discute. Davi, obrigada por vir.

**[00:00:09] Them (Speaker 1):** Imagina. Eu li o documento por cima, mas prefiro ouvir de você.

**[00:00:15] You:** Então vamos. O problema é simples de dizer: o aplicativo do entregador manda uma posição de tempos em tempos, e a página do cliente precisa da última. Só que são dois usos bem diferentes do mesmo dado. A página quer uma resposta rápida e só se importa com o agora. Já o suporte e a Harbor querem o histórico, pra resolver reclamação, e podem esperar um segundo a mais. Por isso eu separei em dois caminhos. No caminho quente, a última posição de cada entregador fica no Redis, uma chave por entregador, sempre sobrescrita. A página lê só dali e nunca encosta no banco. No caminho frio, toda posição vai pra uma tabela no Postgres, particionada por dia. A Harbor nos disse que o acordo com o sindicato só permite guardar trinta dias, então todo dia a gente apaga a partição mais velha, o que é instantâneo, em vez de rodar um delete gigante. Entre os dois, o servidor recebe a posição, grava no Redis na hora e coloca numa fila, e um processo separado grava no Postgres em lotes. Se o Postgres cair, a fila segura e a página do cliente continua funcionando. O que eu não resolvi é o intervalo: hoje está em dez segundos, porque foi o que a gente combinou no kickoff, e eu queria a opinião de vocês.

**[00:01:45] Them (Speaker 1):** Olha, eu gostei bastante. Separar o quente do frio é o que eu faria, e apagar por partição é elegante. Você me poupou metade das perguntas.

**[00:01:56] Them (Speaker 1):** O que me preocupa é o volume. Com os quarenta e cinco entregadores da Harbor, dez segundos não é nada. Mas o plano comercial fala em dois mil entregadores no ano que vem, e aí são duzentas gravações por segundo, o dia inteiro.

**[00:02:14] You:** Com os lotes o Postgres aguenta, mas concordo que é desperdício. Ninguém precisa de um ponto a cada dez segundos num histórico.

**[00:02:24] Them (Speaker 2):** E tem a bateria. Chegaram os aparelhos usados e eu medi ontem. Com dez segundos, o aplicativo gasta dezoito por cento da bateria num turno. Com trinta segundos, cai pra sete.

**[00:02:37] Them (Speaker 3):** Dezoito por cento é muito, com os aparelhos velhos que eles têm.

**[00:02:43] Them (Speaker 1):** Com trinta segundos vocês resolvem os dois problemas de uma vez. E na página dá pra animar o carrinho entre um ponto e outro, ninguém percebe.

**[00:02:54] You:** Então eu fecho assim: o intervalo passa de dez pra trinta segundos, e a página anima o movimento. Alguém discorda?

**[00:03:03] Them (Speaker 2):** Por mim, perfeito.

**[00:03:05] Them (Speaker 3):** De acordo.

**[00:03:07] Them (Speaker 1):** Uma pergunta: por que não gravar direto no Postgres e pronto? O Redis é mais uma peça pra cuidar.

**[00:03:16] You:** Eu pensei nisso. Pro piloto daria. Mas a página recarrega muito, e eu prefiro que o acesso do público nunca chegue no banco principal.

**[00:03:27] Them (Speaker 1):** É um bom motivo. Escreve isso no documento, porque alguém vai perguntar de novo daqui a seis meses.

**[00:03:35] You:** Escrevo. Eu atualizo o documento com o intervalo e com esse motivo até terça.

**[00:03:42] Them (Speaker 1):** E eu reviso o script das partições quando você tiver, já apaguei tabela errada na vida.

**[00:03:49] Them (Speaker 2):** Eu mudo o intervalo no aplicativo na quarta, quando voltar do feriado.

**[00:03:55] Them (Speaker 3):** Helena, ótima condução. Encerramos.
