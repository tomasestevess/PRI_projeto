# P1 — Avaliação e conclusões

Este documento descreve como foi avaliada a feature P1 (negação do elevador, amenidade, regras e cross-encoder) sobre o setup 2 do Solr, no âmbito do Milestone #3, e resume o que os resultados nos dizem. Os dados detalhados estão em `evaluation/p1/` (`metrics.csv`, `comparison.csv` e figuras) e os resumos em `evaluation/p1_summary.{csv,md}`.

## Resumo executivo

- A P1 é uma melhoria clara e cirúrgica sobre o setup 2 na necessidade **IN4** (`apartment with a functioning elevator`).
- As regras P1 (`p1-rules`) aumentam o AP de IN4 de **0.3399 para 0.4559** (+0.1161) e reduzem os resultados negados no top-50 de **20 para 13** segundo o audit independente.
- O cross-encoder (`p1-xenc`) é a variante com maior **MAP global: 0.5858** (+0.1073 sobre o baseline), melhorando o AP em **4/4** necessidades. É o principal contributo semântico para a relevância geral.
- A combinação `p1-all` é a melhor em **IN4 AP (0.5236)**, **IN4 nDCG@50 (0.8146)** e **IN4 P@50 (0.76)**, mantendo um MAP global de **0.5403** (+0.0618) e igualando `p1-rules` no audit@50 de IN4 (13).
- O custo do cross-encoder é elevado: a mediana do rerank é cerca de **32.7–33.5 s** por query, contra **81 ms** em `p1-rules`, fazendo subir a mediana total para **73.8–85.8 s**.
- Para o sistema final, `p1-all` é a melhor configuração em qualidade para IN4 e a mais equilibrada; `p1-xenc` maximiza o MAP global; `p1-rules` é a opção eficiente. Antes de decidir, é recomendável reduzir a profundidade do cross-encoder (por exemplo, top-50/100 em vez de top-1000) e voltar a medir o trade-off qualidade/latência.

## 1. Como foi feita a avaliação

### 1.1 Pipeline experimental

A avaliação foi feita em seis etapas:

1. **Indexação do setup 2 com os campos da P1.** O setup 2 do Solr foi reindexado com os campos auxiliares `has_elevator`, `elevator_desc_score`, `elevator_review_score` e `elevator_score`. A reindexação é obrigatória sempre que as regras de scoring ou o schema mudam, porque estes campos são calculados durante a indexação.
2. **Retrieval dos candidatos.** Para cada uma das quatro necessidades (IN1–IN4), o setup 2 devolve até 1000 listings usando a query definida em `scripts/queries/in*.setup2.json`. A P1 não altera a query nem o índice do Solr: atua apenas sobre essa lista de candidatos.
3. **Reranking em Python.** Cada variante reordena os candidatos — ou mantém a ordem base, no caso de `p1-baseline` — e escreve um ficheiro TREC (`runs/p1-<variante>.run`) com uma linha por resultado, incluindo rank e score.
4. **Construção do pool e julgamento.** `make p1-pool` adiciona ao pool os top-50 de `runs/setup1.run`, `runs/setup2.run` e de todas as runs `runs/p1-*.run`, preservando o pool e os julgamentos anteriores. O pool builder acrescenta ainda, por necessidade, até 10 candidatos escolhidos por TF-IDF entre os ranks 51–200 dos runs principais, para reduzir o risco de deixar fora listings relevantes. Os listings são mostrados aos avaliadores sem indicar a run ou o rank de origem; a proveniência fica em `evaluation/pool_sources.csv`.
5. **Qrels.** Quatro avaliadores (A–D) julgam os listings do pool com relevância binária (0/1). `make qrels` combina os julgamentos por maioria; quando só existe um julgamento, usa esse julgamento. Os casos sem unanimidade vão para `evaluation/conflicts.csv`; empates não resolvidos contam como não relevantes até serem decididos em `evaluation/resolutions.csv`.
6. **Cálculo das métricas e relatório.** `scripts/evaluation/evaluate.py` lê os qrels e as runs, calcula as métricas por necessidade e a média (`all` = MAP), compara cada run com `p1-baseline`, gera curvas precisão–recall e escreve `evaluation/p1/metrics.csv`, `evaluation/p1/comparison.csv` e as figuras. `scripts/p1/p1_report.py` junta essas métricas ao audit de negação e à latência em `evaluation/p1_summary.{csv,md}`.

### 1.2 Como cada variante reordena

- **`p1-baseline`:** mantém exatamente a ordem e os scores do setup 2. Serve de referência para todas as comparações.
- **`p1-amenity`:** soma um sinal binário `has_elevator` (0 ou 1) ao score de rank do setup 2, mas apenas em queries identificadas como relacionadas com elevador (`elevator`, `lift`, `ascensor`, `elevador` e plurais).
- **`p1-rules-desc`:** aplica a regra de polaridade da descrição (`elevator_desc_score`, em `[-1, 1]`) apenas em queries de elevador.
- **`p1-rules`:** aplica a regra combinada de descrição e reviews (`elevator_score`), com precedência da review mais recente que menciona o elevador, também apenas em queries de elevador.
- **`p1-xenc`:** usa o cross-encoder `cross-encoder/ms-marco-MiniLM-L-6-v2` para pontuar os 1000 candidatos e reordena-os pela pontuação semântica. Ao contrário das variantes de amenidade e regras, é aplicado a todas as queries.
- **`p1-all`:** funde o rank do setup 2 com o sinal de amenidade, a regra de polaridade (ambos só em queries de elevador) e o rank do cross-encoder (em todas as queries), usando fusão de ranks recíprocos limitada.

A fusão usa `(k + 1) / (k + rank)` com `k=60` em vez de normalização min–max por query, para que o peso de cada sinal tenha um significado estável entre necessidades. Os pesos por omissão são `amenity_weight=0.15`, `rules_weight=0.20`, `xenc_weight=0.20`, `description_weight=0.60`; são valores iniciais, não valores tunados.

### 1.3 Métricas e validação

- **Relevância binária:** um listing é relevante (1) ou não relevante (0). Listings ausentes dos qrels são tratados como não relevantes pelo avaliador.
- **P@k:** proporção de resultados relevantes nos primeiros k (k = 10, 20, 50).
- **R@k:** proporção dos listings relevantes julgados que aparecem nos primeiros k.
- **nDCG@k:** qualidade da ordem dos resultados, com desconto logarítmico pela posição e ganho binário; é normalizado pelo ranking ideal.
- **AP:** precisão média nos ranks em que aparecem listings relevantes; relevantes não recuperados contam como 0.
- **MAP:** média de AP pelas quatro necessidades.
- **RR, R-Precision e AUC:** reciprocidade do primeiro resultado relevante, precisão no rank igual ao número de relevantes e área da curva precisão–recall interpolada em 11 níveis de recall.
- **judged@k:** fração dos primeiros k resultados que têm julgamento no qrels. Valores abaixo de 1 indicam que P@k e nDCG@k podem ser subestimados, porque os não julgados contam como não relevantes.
- **Verificação:** as métricas principais são calculadas com `trec_eval` através de `pytrec_eval`, com uma implementação independente em Python para AUC, `judged@k` e validação cruzada; o script avisa se houver diferenças acima de `1e-3`. Também são verificados duplicados nas runs, necessidades sem resultados e relevantes que não aparecem em nenhuma run.
- **Audit de negação:** o `audit@50` é um detetor independente de superfície que procura negações do elevador nas descrições e reviews dos 50 primeiros resultados. Não é o mesmo detetor usado pelo reranker; por isso é útil como controlo externo, mas continua a ser um proxy e não ground truth. A contagem do detetor de regra é mostrada separadamente.
- **Latência:** `solr_ms` mede o tempo do pedido ao Solr, `rerank_ms` inclui o pós-processamento em Python (incluindo filtragem de amenidade quando aplicável) e `total_ms` é o tempo total sem contar a escrita dos ficheiros de saída. O carregamento do modelo do cross-encoder não entra na latência por query. Cada variante foi executada uma vez por necessidade; os valores apresentados são medianas sobre as quatro necessidades.

## 2. Configuração experimental

- **Retrieval base:** setup 2 do Solr (listings com reviews e POIs aninhados), com reranking em Python sobre o top-1000 de candidatos.
- **Baseline:** `p1-baseline`, equivalente à ordenação do setup 2 sem sinais adicionais. As métricas de `setup2` são iguais às de `p1-baseline`.
- **Variantes avaliadas:** `p1-baseline`, `p1-amenity`, `p1-rules-desc`, `p1-rules`, `p1-xenc` e `p1-all`.
- **Pool e qrels:** `evaluation/qrels.txt` tem 589 listings do pool. Houve 181 listings sem unanimidade entre os quatro raters (0 empates por resolver) e 74 listings com menos de quatro julgamentos.
- **Métricas reportadas:** AP por necessidade, MAP, P@k, nDCG@k, recall, audit independente de negação no top-50 e latência (`solr_ms`, `rerank_ms`, `total_ms`), com k = 10, 20 e 50.
- **Pesos por omissão:** `amenity_weight=0.15`, `rules_weight=0.20`, `xenc_weight=0.20`, `description_weight=0.60`, `fusion_k=60` e `xenc-depth=1000`. Estes valores são pontos de partida, não resultados de tuning.

## 3. Resultados principais

### 3.1 Métricas globais e latência

| Run | MAP | Δ MAP | P@10 médio | nDCG@10 médio | R@50 médio | IN4 AP | IN4 nDCG@50 | IN4 P@50 | Audit@50 IN4 | Mediana total | Mediana rerank |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `p1-baseline` | 0.4785 | — | 0.525 | 0.567 | 0.353 | 0.3399 | 0.5643 | 0.54 | 20 | 32 902 ms | 134 ms |
| `p1-amenity` | 0.5012 | +0.0227 | 0.650 | 0.669 | 0.373 | 0.4307 | 0.7206 | 0.68 | 15 | 38 252 ms | 144 ms |
| `p1-rules-desc` | 0.5081 | +0.0296 | 0.625 | 0.649 | 0.376 | 0.4581 | 0.7377 | 0.70 | 14 | 62 597 ms | 142 ms |
| `p1-rules` | 0.5075 | +0.0290 | 0.625 | 0.655 | 0.376 | 0.4559 | 0.7463 | 0.70 | 13 | 32 452 ms | 81 ms |
| `p1-xenc` | **0.5858** | **+0.1073** | **0.850** | **0.870** | **0.447** | 0.4391 | 0.7434 | 0.74 | 15 | 73 821 ms | 32 696 ms |
| `p1-all` | 0.5403 | +0.0618 | 0.700 | 0.742 | 0.389 | **0.5236** | **0.8146** | **0.76** | **13** | 85 801 ms | 33 501 ms |

### 3.2 AP por necessidade

| Run | IN1 | IN2 | IN3 | IN4 | MAP |
|---|---:|---:|---:|---:|---:|
| `p1-baseline` | 0.6397 | 0.4555 | 0.4790 | 0.3399 | 0.4785 |
| `p1-amenity` | 0.6397 | 0.4555 | 0.4790 | 0.4307 | 0.5012 |
| `p1-rules-desc` | 0.6397 | 0.4555 | 0.4790 | 0.4581 | 0.5081 |
| `p1-rules` | 0.6397 | 0.4555 | 0.4790 | 0.4559 | 0.5075 |
| `p1-xenc` | 0.7531 | 0.6254 | 0.5255 | 0.4391 | 0.5858 |
| `p1-all` | 0.6584 | 0.4910 | 0.4881 | 0.5236 | 0.5403 |

### 3.3 Negação no top-50 (audit independente)

Contagens de listings com negação do elevador no top-50. As colunas de descrição e reviews podem sobrepor-se, por isso `either` não é a soma das duas. A coluna `regra` é o detetor usado pelo reranker; o audit é um detetor independente e funciona apenas como diagnóstico.

| Run | IN1 audit | IN2 audit | IN3 audit | IN4 audit | IN4 descrição | IN4 reviews | IN4 regra |
|---|---:|---:|---:|---:|---:|---:|---:|
| `p1-baseline` | 2 | 1 | 2 | 20 | 17 | 15 | 19 |
| `p1-amenity` | 2 | 1 | 2 | 15 | 11 | 11 | 14 |
| `p1-rules-desc` | 2 | 1 | 2 | 14 | 10 | 10 | 12 |
| `p1-rules` | 2 | 1 | 2 | 13 | 10 | 9 | 11 |
| `p1-xenc` | 4 | 4 | 0 | 15 | 10 | 12 | 14 |
| `p1-all` | 3 | 1 | 2 | 13 | 9 | 9 | 10 |

## 4. O que a avaliação nos diz

Em síntese, a avaliação responde a quatro perguntas:

1. **A feature P1 melhora a necessidade para que foi desenhada?** Sim. Em IN4, `p1-rules` sobe o AP de 0.3399 para 0.4559, o P@50 de 0.54 para 0.70, o nDCG@50 de 0.5643 para 0.7463 e o R@50 de 0.3214 para 0.4167, ao mesmo tempo que reduz os negados no top-50 de 20 para 13. O ganho não é só em quantidade de relevantes: a ordem dos resultados também melhora.
2. **A P1 melhora o sistema global?** Depende da variante. `p1-rules` é cirúrgica: melhora IN4 sem alterar IN1–IN3, por isso o MAP global sobe apenas +0.0290. `p1-xenc` melhora todas as necessidades e sobe o MAP em +0.1073. `p1-all` melhora todas as necessidades em AP, mas o MAP (+0.0618) fica entre `p1-rules` e `p1-xenc`.
3. **Qual é a melhor configuração?** Depende do objetivo. `p1-all` é a melhor para IN4; `p1-xenc` é a melhor para relevância global; `p1-rules` é a melhor relação qualidade/custo para o problema do elevador. Nenhuma variante domina em todas as métricas.
4. **O que a avaliação ainda não prova?** Que os ganhos são estatisticamente significativos ou generalizáveis além destas quatro necessidades. Também não prova que o cross-encoder é a única causa dos ganhos de `p1-xenc`/`p1-all`, nem que a componente semântica cumpre sozinha o requisito de semantic retrieval do Milestone #3.

### 4.1 Amenidade e regras: melhoria concentrada em IN4

`p1-amenity`, `p1-rules-desc` e `p1-rules` só aplicam os respetivos sinais em queries relacionadas com elevador. Por isso, IN1–IN3 ficam exatamente iguais ao baseline e o ganho aparece todo em IN4:

- `p1-amenity`: AP de IN4 `0.3399 → 0.4307` (+0.0908).
- `p1-rules-desc`: AP de IN4 `0.3399 → 0.4581` (+0.1182).
- `p1-rules`: AP de IN4 `0.3399 → 0.4559` (+0.1161).

A maior parte do ganho de IN4 já vem da amenidade; as regras de negação acrescentam uma melhoria adicional pequena em AP, mas reduzem mais os negados no top-50 (15 com `amenity` para 13 com `rules`). `rules-desc` e `rules` ficam praticamente empatados em AP e MAP, com `rules` ligeiramente melhor em nDCG@50 (0.7463 vs 0.7377) e no audit@50 (13 vs 14).

O padrão "só IN4 muda" é o comportamento esperado de uma feature desenhada para uma necessidade específica: não há degradação mensurável nas outras três necessidades, mas também não há ganho fora de IN4.

### 4.2 Cross-encoder: ganho semântico global

`p1-xenc` melhora o AP em todas as necessidades:

- IN1: `0.6397 → 0.7531` (+0.1134)
- IN2: `0.4555 → 0.6254` (+0.1699)
- IN3: `0.4790 → 0.5255` (+0.0465)
- IN4: `0.3399 → 0.4391` (+0.0992)

O MAP sobe para 0.5858 (+0.1073), o P@10 médio para 0.850 e o nDCG@10 médio para 0.870. Isto mostra que o reranker semântico melhora sobretudo a relevância geral e a ordem dos primeiros resultados.

Em IN4, contudo, `p1-xenc` fica abaixo de `p1-rules` em AP (0.4391 vs 0.4559) e tem mais negados no audit@50 (15 vs 13). Ou seja, o cross-encoder sozinho não resolve tão bem a negação do elevador como as regras construídas para o efeito.

O cross-encoder altera também o top-50 de IN1–IN3 (audit 4/4/0 em vez de 2/1/2). Para estas necessidades, o audit@50 não mede qualidade de ranking, porque não pedem elevador; serve apenas para mostrar que o cross-encoder está a mudar os resultados de forma substancial.

### 4.3 `p1-all`: melhor qualidade em IN4 e melhor equilíbrio

`p1-all` combina o ranking base com amenidade, regras e cross-encoder:

- Melhor **IN4 AP: 0.5236** (+0.1838 sobre o baseline e +0.0677 sobre `p1-rules`).
- Melhor **IN4 nDCG@50: 0.8146** e **IN4 P@50: 0.76**.
- Melhor **R@50 de IN4: 0.4524** e P@10/nDCG@10 de IN4 iguais a 1.0 nos qrels atuais.
- Audit@50 de IN4: 13, igual a `p1-rules`; contagem do detetor de regra: 10, a melhor de todas as variantes.
- MAP global: 0.5403 (+0.0618), com melhoria em 4/4 necessidades.

`p1-all` não domina `p1-xenc` em todas as métricas: `p1-xenc` tem MAP 0.5858 vs 0.5403 e P@10 médio 0.850 vs 0.700. Há, portanto, um trade-off claro:

- **`p1-xenc`**: melhor relevância global (MAP, P@10, nDCG@10), pior em IN4 do que as regras.
- **`p1-all`**: melhor desempenho específico em IN4, com ganho global mais moderado.
- **`p1-rules`**: ganho específico em IN4 quase igual ao de `p1-all` em AP, com custo muito menor.

### 4.4 Latência e custo computacional

O Solr domina o tempo total e apresentou grande variabilidade entre execuções (21–75 s por query). Por isso, os valores de latência total devem ser lidos como indicativos, não como uma medição estável.

Ainda assim, a diferença introduzida pelo cross-encoder é inequívoca:

- `p1-rules`: rerank entre 10 e 358 ms por query.
- `p1-xenc`: rerank entre 21.7 e 49.0 s por query.
- `p1-all`: rerank entre 22.8 e 45.4 s por query.

Neste ambiente, o overhead do cross-encoder é de cerca de 20–50 segundos por query, provavelmente devido à inferência sobre até 1000 candidatos. Para um sistema final, é difícil justificar este custo sem um ganho grande em qualidade ou sem otimização. Reduzir `xenc-depth` para 50–100 candidatos é a primeira experiência a fazer, seguida de medição repetida de latência.

### 4.5 Sinal de negação residual

As regras reduzem os negados no top-50 de IN4 de 20 para 13. Ainda restam 13 resultados sinalizados pelo audit independente (e 11 pelo detetor de regra em `p1-rules`; 10 em `p1-all`). Isto justifica uma análise de erros manual para perceber se são:

- falsos positivos do audit;
- negações que as regras não capturam;
- casos de resolução/recência mal classificados.

A diferença entre audit (13) e regra (11) em `p1-rules`, e entre audit (13) e regra (10) em `p1-all`, é um bom ponto de partida para essa análise.

## 5. Limitações e ameaças à validade

- **Apenas quatro necessidades.** Os resultados são descritivos; não há poder estatístico para testes de significância.
- **IN4 é exploratória.** A proposta da P1 foi motivada pela observação de IN4. Não se deve fazer tuning de pesos em IN4; os pesos por omissão não foram tunados e devem ser selecionados em queries de desenvolvimento independentes, idealmente com avaliação em necessidades held-out.
- **Qualidade dos qrels.** 181 listings tiveram desacordo entre raters e 74 têm menos de quatro julgamentos. É aconselhável correr `make agreement` e rever os conflitos antes de tratar os números como finais. A concordância deve ser analisada por necessidade, porque pode variar bastante entre IN1–IN4.
- **Pool e julgamentos.** A avaliação usa os listings do pool; resultados fora do pool não foram julgados. A comparação entre runs é justa porque todas usam os mesmos qrels, mas a cobertura dos julgamentos limita a interpretação.
- **Audit@50 é um proxy.** O audit independente não é ground truth e só olha para o top-50. Em IN1–IN3 não deve ser interpretado como métrica de qualidade.
- **Latência.** As medições são de uma execução e incluem grande ruído do Solr; o carregamento do modelo do cross-encoder não entra na latência por query. É necessário repetir as medições com o sistema aquecido.
- **Alcance do reranking.** A P1 só reordena o top-1000 devolvido pelo setup 2; não consegue recuperar listings que não estejam nesse conjunto de candidatos. Isto aplica-se sobretudo ao cross-encoder.

## 6. Estado face ao Milestone #3 e próximos passos

O que a P1 já cobre:

- É uma iteração sobre a abordagem do Milestone #2 (setup 2), usando os seus candidatos e reranking.
- Tem uma avaliação experimental completa para as quatro necessidades: baseline, ablations, métricas de ranking, ordem dos resultados, audit e latência.
- Fornece uma comparação clara entre variantes e uma análise de trade-offs.
- Pode constituir o contributo individual de um membro do grupo.

O que ainda falta ou deve ser completado:

1. **Semantic retrieval em sentido estrito.** O `xenc` é reranking semântico sobre candidatos lexicais do Solr, não retrieval semântico sobre a coleção. Se o requisito for interpretado como dense retrieval, falta uma abordagem com bi-encoder e índice vetorial (por exemplo, embeddings + FAISS) ou retrieval híbrido denso + lexical. Se o grupo assumir o cross-encoder como abordagem semântica de reranking, isso deve ser explicitado e justificado no relatório.
2. **Comparação com o setup 1.** A avaliação atual compara P1 com o setup 2; o relatório final do milestone deve incluir o setup 1 (ou justificar porque é omitido) e comparar as abordagens dos vários membros.
3. **Otimização de latência.** Testar `xenc-depth` menor (50/100/200), medir novamente qualidade e latência, e considerar batch/infraestrutura adequada.
4. **Análise de erros em IN4.** Inspecionar manualmente os 13 negados residuais no top-50 e os casos em que audit e regra discordam.
5. **Consolidação dos qrels.** Correr `make agreement` e verificar a cobertura dos raters antes de fechar os números.
6. **Escolha fundamentada da configuração final.** Com os dados atuais:
   - qualidade máxima em IN4 e equilíbrio: `p1-all`;
   - MAP global máximo: `p1-xenc`;
   - eficiência: `p1-rules`.
   A decisão final deve ter em conta o custo do cross-encoder e os resultados dos outros membros do grupo.

## 7. Reprodução

```bash
cd /home/joanadcarvalhal/pri/PRI_projeto
source .venv/bin/activate

make p1-test
make p1
.venv/bin/python -m pip install -r scripts/requirements-p1.txt
make p1-xenc

.venv/bin/python -m pip install pytrec_eval-terrier
make p1-pool
make judge RATER=A
make qrels
make p1-evaluate

cat evaluation/p1_summary.md
```

Ficheiros produzidos:

- `runs/p1-*.run`
- `evaluation/p1_latency.csv`
- `evaluation/p1_top50_signals.csv`
- `evaluation/p1/metrics.csv`
- `evaluation/p1/comparison.csv`
- `evaluation/p1/figures/pr_*.png|pdf`
- `evaluation/p1_summary.csv`
- `evaluation/p1_summary.md`
