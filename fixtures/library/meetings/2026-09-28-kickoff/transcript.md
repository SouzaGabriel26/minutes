# Transcript — Kickoff do rastreamento ao vivo

Started: 2026-09-28T13:00:00Z

**[00:00:00] Them (Speaker 1):** Bom dia, pessoal. Esse é o kickoff do rastreamento ao vivo. A ideia é sair daqui sabendo o que a gente vai construir, pra quem e quem faz o quê.

**[00:00:13] Them (Speaker 2):** Só pra dar o contexto, Caio, conta de onde veio essa demanda.

**[00:00:19] Them (Speaker 1):** Veio do suporte. Quatro em cada dez chamados que chegam são de gente perguntando cadê o meu pedido. O cliente final não sabe onde está o entregador, liga pra loja, e a loja liga pra gente.

**[00:00:34] Them (Speaker 1):** A meta que eu combinei com a diretoria é cortar esses chamados pela metade até março.

**[00:00:41] Them (Speaker 3):** E o cliente vai ver isso onde? No aplicativo ou numa página?

**[00:00:47] Them (Speaker 1):** Numa página. Ele recebe um link quando o pedido sai pra entrega, abre no navegador e vê o entregador no mapa. Sem instalar nada.

**[00:00:58] You:** E o link chega como? Porque a gente não tem canal de mensagem com o cliente final hoje.

**[00:01:06] Them (Speaker 1):** Por SMS. Eu olhei as opções e o SMS chega em qualquer aparelho e não depende de aprovação de ninguém. Fica decidido, o aviso sai por SMS.

**[00:01:18] Them (Speaker 4):** Beleza. Do lado do aplicativo do entregador, eu preciso mandar a posição em segundo plano. De quanto em quanto tempo?

**[00:01:27] Them (Speaker 1):** Eu queria que o mapa parecesse vivo. Dez segundos dá?

**[00:01:32] Them (Speaker 4):** Dá, mas gasta bateria. Vamos começar com dez segundos e depois a gente mede.

**[00:01:39] You:** Pra mim tudo bem começar com dez segundos. Eu deixo o intervalo configurável no servidor, assim a gente muda sem publicar versão nova.

**[00:01:49] Them (Speaker 2):** E o mapa? Da última vez a gente ficou três semanas discutindo fornecedor.

**[00:01:55] You:** Eu comparei dois, a GeoVia e a MapaUm. A GeoVia tem um mapa mais bonito, mas cobra por carregamento, e numa página que o cliente fica recarregando isso explode. A MapaUm cobra um valor fixo por mês.

**[00:02:11] Them (Speaker 3):** O mapa da MapaUm é feio, mas dá pra trocar as cores. Eu consigo viver com ele.

**[00:02:19] Them (Speaker 2):** Então vamos de MapaUm, pelo preço fixo. Fechado e não se fala mais nisso.

**[00:02:26] Them (Speaker 1):** O piloto vai ser com a Harbor Foods, aquela distribuidora de Nova Jersey. Eles entregam pra restaurante e mercadinho e toparam testar primeiro.

**[00:02:36] Them (Speaker 1):** A data que eu prometi pra eles é dezenove de outubro.

**[00:02:41] Them (Speaker 4):** Dezenove de outubro? São três semanas, Caio.

**[00:02:45] Them (Speaker 1):** Eu sei que é apertado. Por isso o piloto é só com eles e só com o básico.

**[00:02:53] Them (Speaker 2):** Fica dezenove de outubro como alvo, e a gente revisa na planning. Se o segundo plano do aplicativo atrasar, eu prefiro mudar a data do que entregar mapa parado.

**[00:03:06] You:** Por quanto tempo a gente guarda o histórico de posições? Isso muda o desenho do banco.

**[00:03:13] Them (Speaker 1):** Não sei. Vou ter que perguntar pra Harbor e pro jurídico. Deixa em aberto.

**[00:03:20] Them (Speaker 2):** Então próximos passos. Helena, você desenha a API de posições?

**[00:03:25] You:** Desenho. Eu escrevo a proposta de arquitetura e apresento pra vocês e pro Davi até o dia nove.

**[00:03:33] Them (Speaker 3):** Eu faço o protótipo da página de rastreamento até sexta.

**[00:03:38] Them (Speaker 4):** E eu começo pela permissão de localização em segundo plano, que é o maior risco.

**[00:03:45] Them (Speaker 1):** Eu marco a conversa de requisitos com a Harbor ainda essa semana. A Helena vai junto, porque vai ter pergunta técnica.

**[00:03:54] Them (Speaker 2):** Ótimo. Os próximos passos são esses, então: conversa com a Harbor, protótipo da Sofia, proposta da Helena, e na segunda que vem a gente planeja a sprint.
