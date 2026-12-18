# Transcript — Entrevista técnica: engenheiro de dados sênior

Started: 2026-11-18T14:00:00Z

**[00:00:01] You:** Oi Tiago, tudo bem? Obrigada por vir. Eu sou a Camila, gerente do time de dados, e aqui comigo está o Diego, que é engenheiro senior no time.

**[00:00:12] Them (Speaker 1):** Oi Thiago, prazer.

**[00:00:14] Them (Speaker 2):** Oi, prazer, tudo ótimo. Obrigado pelo convite.

**[00:00:18] You:** A ideia é a gente conversarmos 40 minutos. Primeiro sobre a sua experiência, depois uma pergunta de desenho de sistema, e no fim você pergunta o que quiser. Pode ser?

**[00:00:31] Them (Speaker 1):** Perfeito.

**[00:00:32] You:** Então, me conta um pouco do que você fez com pipelines de streaming.

**[00:00:38] Them (Speaker 2):** Os três anos eu trabalhei numa empresa de logística, cuidando do pipelini de eventos de rastreamento. A gente processava uns dois bilhões de eventos por dia, com Kafka e Flink.

**[00:00:50] Them (Speaker 1):** Legal. E qual foi o problema mais difícil que você resolveu ali?

**[00:00:55] Them (Speaker 2):** Acho que foram os eventos chegando fora de ordem. Os caminhões ficavam sem sinal e mandavam tudo de uma vez quando voltavam. A gente teve que trabalhar com watermarks e uma janela de atraso de algumas horas.

**[00:01:09] Them (Speaker 1):** E como vocês lidavam com o estado ficando enorme com essa janela?

**[00:01:14] Them (Speaker 2):** A gente usava Hawks DB pro estado, com checkpoints e incrementais.

**[00:01:19] Them (Speaker 1):** E colocamos um tempo de expiração no estado de cada chave.

**[00:01:24] You:** Bacana, e você liderava esse time ou trabalhava mais sozinho?

**[00:01:29] Them (Speaker 1):** No último ano eu fui o líder técnico com quatro pessoas.

**[00:01:33] You:** Ótimo, vamos para a pergunta de desenho, então, Diego, quer apresentar?

**[00:01:39] Them (Speaker 1):** Claro. Imagina que a gente quer mostrar num painel o total de vendas por loja, atualizado a cada minuto, para umas 5 mil lojas. Como você desenharia isso?

**[00:01:51] Them (Speaker 2):** Primeiro eu perguntaria de onde vêm as vendas. Imagino que de um sistema de ponto de venda publicando eventos?

**[00:01:58] Them (Speaker 1):** Isso, cada venda vira um evento num tópico.

**[00:02:01] Them (Speaker 2):** Então eu faria uma agregação em janelas de um minuto por loja, num job de Stramine, e gravaria o resultado num banco que alguém te leitura rápida, tipo um banco de séries temporais. O painel só lê de lá.

**[00:02:15] Them (Speaker 1):** E se uma venda for cancelada depois?

**[00:02:18] Them (Speaker 2):** Aí eu trataria o cancelamento como um evento negativo, que corrige a janela. Se a janela já fechou, o job emite uma atualização da janela antiga.

**[00:02:29] Them (Speaker 1):** Faz sentido. E se o job cair por 10 minutos?

**[00:02:33] Them (Speaker 2):** Com o checkpoint ele volta do último ponto e reprocessa.

**[00:02:36] Them (Speaker 1):** O painel fica atrasado, mas não perde nada.

**[00:02:40] You:** Muito bom. Tiago, agora é a sua vez. O que você quer saber da gente?

**[00:02:46] Them (Speaker 2):** Queria entender como funciona o plantão e qual o tamanho do time hoje.

**[00:02:51] Them (Speaker 1):** Somos seis pessoas, e o plantão é uma semana a cada seis. Costuma ser tranquilo.

**[00:02:57] Them (Speaker 2):** E a vaga é mais pra construir coisa nova ou manter o que existe.

**[00:03:01] You:** As duas coisas, mas o foco do próximo ano é migrar os jobs em elote para streaming. Você chegaria bem no começo disso.

**[00:03:10] Them (Speaker 1):** Isso me anima bastante. Acho que é isso. Obrigado.

**[00:03:14] You:** Nós que agradecemos. Eu te dou um retorno até sexta que vem. Tchau, Thiago.

**[00:03:20] Them (Speaker 1):** Combinado. Tchau, obrigado.

**[00:03:23] You:** Diego, e aí, o que você achou?

**[00:03:26] Them (Speaker 1):** Gostei muito. Streaming e Lidomena, e a resposta do desenho foi bem madura.

**[00:03:32] You:** também achei só fiquei com dúvida sobre modelagem de dados a gente quase não falou disso

**[00:03:39] Them (Speaker 1):** Verdade. Podia ter uma etapa com a Fernanda, ela é a melhor para avaliar modelagem.

**[00:03:46] You:** Boa! Então ou está decidido, ou Tiago avança para a etapa final, com uma entrevista de modelagem com a Fernanda.

**[00:03:54] Them (Speaker 1):** Eu falo com a Fernanda hoje e vejo a agenda dela para a semana que vem.

**[00:03:59] You:** Perfeito! E eu escrevo o parecer da entrevista no sistema até amanhã.

**[00:04:04] Them (Speaker 1):** Fechado.
