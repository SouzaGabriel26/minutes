# Transcript — Revisão do incidente do checkout

Started: 2026-11-20T14:00:00Z

**[00:00:01] You:** Bom dia, gente. Vamos lá, a ideia é entender o que aconteceu ontem e no check-out e decidir o que fazer agora. Otávio, começa pela linha do tempo?

**[00:00:12] Them (Speaker 1):** Começou às 9:40 da noite. O checkout passou a devolver erro 500 pra quase todo mundo e ficou assim uns 50 minutos.

**[00:00:22] Them (Speaker 2):** 50 minutos numa quinta noite, na semana da Black Friday.

**[00:00:26] Them (Speaker 1):** A gente reverteu o deploy das 9:30 e tudo voltou às 10:30.

**[00:00:31] Them (Speaker 3):** Mas o deploy não foi a causa, eu já falei isso ontem.

**[00:00:35] Them (Speaker 1):** Voltou assim que a gente reverteu?

**[00:00:37] Them (Speaker 3):** Voltou porque a diversão reiniciou os pods, não por causa do código.

**[00:00:41] You:** Calma, calma, um de cada vez. Lucas, explica o que você acha que foi.

**[00:00:47] Them (Speaker 3):** O Deploy só mudou um texto na tela de pagamento. O que caiu foi o polo de conexões com o banco. Ele esgotou e ninguém conseguia comelinar. E por que esgotou bem na hora do Deploy? Com a campanha de e-mail que saiu às nove e meia.

**[00:01:01] Them (Speaker 2):** Ninguém me avisou de campanha nenhuma.

**[00:01:04] You:** Patrícia, a gente chega nisso. Otávio, os gráficos confirmam o que o Lucas está dizendo?

**[00:01:11] Them (Speaker 1):** Olhando agora, sim. O tráfego dobrou às 9h32. E o pólo está configurado com no máximo 50 conexões.

**[00:01:20] Them (Speaker 3):** 50 é muito pouco pra esse volume. Isso nunca foi revisado desde o lançamento.

**[00:01:26] Them (Speaker 2):** Então o problema é configuração, não o código?

**[00:01:30] Them (Speaker 3):** É configuração e falta de alerta.

**[00:01:33] Them (Speaker 1):** Isso não é verdade. O alerta de erro que eu ligar está usando demais, concordo, mas disparou.

**[00:01:41] You:** Então temos duas coisas, o puro pequeno e o alerta lento, todo mundo concorda?

**[00:01:47] Them (Speaker 1):** - Concordo. - Sim.

**[00:01:49] Them (Speaker 2):** - E agora, a gente congela os deploys até agora que brilhar? - Congelar não resolve nada, o problema não foi o deploy.

**[00:01:54] Them (Speaker 1):** - Mas eu não posso correr o risco de cair de novo na semana que mais vem. - Eu sou a favor de congelar, pelo menos as mudanças grandes.

**[00:02:00] You:** Ok, deixa eu propor uma coisa. Até a Black Friday, só sobe correções de bug pequenas, com aprovação ou minha ou do Otávio. Nada de funcionalidade nova.

**[00:02:12] Them (Speaker 2):** Isso me deixa bem mais tranquila.

**[00:02:15] Them (Speaker 3):** Tudo bem, por mim funciona.

**[00:02:17] You:** E o pulo de conexões a gente aumenta hoje mesmo, com teste de carga antes.

**[00:02:23] Them (Speaker 3):** Eu faço o teste de carga e subo a mudança do bolo hoje à tarde.

**[00:02:26] Them (Speaker 1):** E eu baixo o limiar do alerta de erro pra disparar em dois minutos, ainda hoje.

**[00:02:31] Them (Speaker 2):** E a campanha de em maio? Isso pode acontecer de novo?

**[00:02:35] You:** Boa pergunta. O marketing precisa avisar a gente antes de qualquer campanha grande.

**[00:02:42] Them (Speaker 2):** Eu falo com a diretora de marketing na segunda pra combinar o aviso com um dia de antecedência.

**[00:02:47] Them (Speaker 3):** Um dia é pouco. Tinha que ser uma semana.

**[00:02:49] Them (Speaker 2):** Uma semana eles nunca vão aceitar.

**[00:02:50] You:** Patrícia, leva as duas opções para ela e vê o que é possível.

**[00:02:55] Them (Speaker 1):** Mais uma coisa. Alguém precisa escrever o post-mortem.

**[00:02:59] You:** Eu escrevo e mando para todo mundo revisar até terça.

**[00:03:04] Them (Speaker 1):** Beleza.

**[00:03:05] You:** Então é isso. Obrigada, gente, e desculpa o clima pesado.

**[00:03:10] Them (Speaker 3):** Wowoo!
