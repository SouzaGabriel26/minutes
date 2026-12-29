# Transcript — Revisão do incidente das posições

Started: 2026-10-28T18:00:00Z

**[00:00:00] Them (Speaker 1):** Vamos entender o que aconteceu na segunda à noite, sem procurar culpado. Helena, começa pela linha do tempo?

**[00:00:08] You:** Segunda, dia vinte e seis, às oito e dez da noite, as posições pararam de atualizar no ambiente de teste. Eu recebi a mensagem do Igor às oito e meia, e voltou às oito e cinquenta e sete. Foram quarenta e sete minutos parados.

**[00:00:27] Them (Speaker 2):** E a causa?

**[00:00:29] You:** A memória do Redis encheu. Cada teste de carga cria entregadores falsos, e cada entregador vira uma chave que nunca expira. Depois de quase duas semanas de teste, eram quase dois milhões de chaves.

**[00:00:44] Them (Speaker 2):** Então em produção isso não aconteceria tão cedo, mas aconteceria um dia. Entregador que sai da empresa também deixa chave pra trás.

**[00:00:54] You:** Exato. A correção é simples: a chave passa a expirar vinte e quatro horas depois da última posição.

**[00:01:02] Them (Speaker 2):** Vinte e quatro horas é folgado, eu gosto. O que mais me incomoda é que foi o Igor que avisou, e não um alerta.

**[00:01:13] Them (Speaker 1):** Isso é o mais importante pra mim também. No dia três quem vai avisar é o cliente.

**[00:01:21] You:** Eu crio um alerta pra quando a memória do Redis passar de setenta por cento e outro pra quando ficar cinco minutos sem chegar nenhuma posição.

**[00:01:32] Them (Speaker 2):** Dois alertas bons. Não coloca mais que isso, senão ninguém olha.

**[00:01:37] Them (Speaker 3):** Do meu lado, as posições desses quarenta e sete minutos se perderam. O aplicativo tentou, falhou e jogou fora.

**[00:01:46] Them (Speaker 2):** Devia guardar e mandar depois.

**[00:01:49] Them (Speaker 3):** Eu consigo guardar até duas horas de posição no aparelho e reenviar quando o servidor voltar. Faço até sexta.

**[00:01:58] Them (Speaker 1):** Isso muda a data do piloto?

**[00:02:01] You:** Não. A expiração já está no ar desde hoje de manhã, e os alertas eu termino amanhã. O piloto continua no dia três.

**[00:02:11] Them (Speaker 2):** Concordo, eu ligaria no dia três sem medo.

**[00:02:15] Them (Speaker 1):** Ótimo. Helena, você escreve o relatório?

**[00:02:18] You:** Escrevo até sexta e mando no canal.
