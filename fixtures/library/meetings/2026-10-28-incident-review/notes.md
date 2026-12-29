# Notes — Revisão do incidente das posições

- [00:00:25] incidente 26/10, 20h10 a 20h57, 47 min, ambiente de teste
- [00:00:42] causa: chaves do Redis sem expiração, teste de carga criou ~2 milhões
- [00:01:31] alertas: memória > 70% e 5 min sem posição
- [00:01:56] app guarda até 2 h de posições e reenvia
