# Notes — Revisão de arquitetura - posições

- [00:01:44] proposta: Redis = última posição, Postgres particionado por dia = histórico, fila no meio
- [00:02:13] Davi gostou; preocupação dele é o volume com 2 mil entregadores
- [00:02:36] bateria: 10 s = 18% por turno, 30 s = 7%
- [00:03:05] DECIDIDO: intervalo de 30 s
