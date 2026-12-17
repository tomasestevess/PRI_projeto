# M3
## Propostas de Melhoria
- motivação: o que motiva a usar determinada solução, qual o racional, se houve algo no M2 que motivou a proposta
- objetivos: o que se pretende atingir com a proposta, o que se pretende validar
- design overview: como funciona a solução, quais os query parsers envolvidos, etc
- métricas: como validar a solução

Para cada proposta de cada elemento do grupo, tocar nos 4 pontos acima.

## Cenários e Alternativas
- reformulação de queries
- relevance feedback: explícito (o user marca resultados relevantes, ex: checkboxes, e o sistema dá uma nova lista) ou pseudo-relevance feedback (o sistema assume que o top k é relevante e expande a query com os termos dele, sem intervenção do user; 00b, pipeline 3)
- dense retrieval (pesquisa vetorial/semântica): não limitar ao conteúdo do tutorial 7, expandi-lo
- reranking (bi encoder, cross encoder)
- hybrid retrieval (semantica + lexical)
- chunking
- document expansion (sinonimos, sumário de campos de texto, etc)
- entity linking
- document signals: usar outros sinais que não o texto estruturado
- learning to rank: modelo de ranking treinado para reordenar a lista de resultados

Cada um propoe uma melhoria, mas pode haver um sistema único que combine várias destas ideias. Não é obrigatório fazer uma fusão de todas as propostas.

Não é preciso limitar a proposta a uma das ideias acima nem às dos slides, mas é preciso explicar e justificar a escolha.

Para negação, usar nlp e scoring [-1, 1]? → integrado na P1 (variante por regras) e na P4 (sinal por aspeto).

ver o D:\FEUP\PRI\slides\pri2627-00b-ir-pipelines.pdf

---

## Plano de ação do M3 (27/11)

Fontes: `desc/M3.pdf`, `desc/Project Rules`, slides 00, 00b e 10–12, tutorial `PRI_tutorials/07-semantic-search`, `docs/M2/report-53.pdf`, estatísticas do `data/processed/documents.jsonl` (revisto a 27/11).

**Factos da coleção** (`documents.jsonl`): 30 590 listings (Lisboa 18 872, Porto 11 718); 2 403 239 reviews (mediana 34 por listing, 360 sem reviews; mediana 37 palavras por review; 57% em EN, depois FR, PT, ES, DE); 74 253 reviews por traduzir (1 027 328 não EN, 953 075 em `reviews_en.jsonl`); nome + descrição + amenities com mediana de 140 palavras (p90 202, máx. 487); 7 402 listings com "Elevator" nas amenities; rating mediano 4,79; POIs só até 500 m e no máximo 5 por categoria (exceto os que têm artigo da Wikipedia); 782 artigos da Wikipedia (com `qid`) e 1 150 IDs Wikidata distintos no OSM. **Não existem** `host_response_time`, `host_response_rate` nem `neighborhood_overview`: o `data_processing.py` remove-os e no raw deste snapshot estão vazios em todos os 40 154 listings. **Existem**, sem nulos nos 30 590 listings, `review_scores_checkin` (mediana 4,88), `review_scores_communication` (mediana 4,90) e `number_of_reviews` (mediana 39): são sinais estruturados que o M2 não usa (só o rating e o log do nº de reviews).

### O que o M3 pede

- **Hipótese central** clara (é critério de avaliação).
- **Pesquisa semântica** implementada pelo grupo e comparada com o melhor setup do M2, nas mesmas queries e qrels.
- **Uma exploração individual por pessoa**, cada uma com uma pergunta experimental diferente e motivada pela coleção, pelas INs ou pelas limitações do M2. Não têm de entrar no sistema final, mas vão todas para o relatório (mesmo que em pouco espaço).
- **Avaliação:** avaliações individuais (RNRRR...), setups comparados, INs revistas se preciso, processo de avaliação descrito, P@ e MAP, curvas PR, ablation e discussão. Os listings novos que as runs trouxerem têm de ser avaliados.
- **Entrega:** relatório até 12 páginas (revisão de M1 + M2), slides, **vídeo de demo (~2 min, com legendas e áudio opcional, a mostrar interações com o sistema; slide 00, p. 47)**, anexo de IA e, provavelmente, `code-53.zip`. O vídeo obriga na prática a ter uma interface, mas um frontend sozinho "não é suficiente" como exploração. Pesos: melhorias 40%, avaliação 40% e relatório 20% do trabalho; a apresentação vale 15% da nota.
- **Baseline:** setup 2 final do relatório (MAP 0.423, P@50 0.61, AUC 0.451), contra o setup 1 (0.352, 0.53, 0.377). A tabela "Resultados finais" mais acima (0.427 e 0.465) usa os qrels antigos e não serve como referência.

### Lacunas do M2

| # | Lacuna | Evidência | Pista para o M3 |
|---|---|---|---|
| 1 | Negação (descrição e reviews) | IN4: AP 0.307 no setup 2 contra 0.490 no setup 1; dos 23 não relevantes do top 50, **17 têm "no elevator"/"without an elevator" na própria descrição** e 16 têm uma review do tipo "no lift" (sobrepõem-se). Só 65 dos 72 relevantes têm `Elevator` nas amenities | Filtro/boost por amenity, regras na descrição, e só depois reranking que lê a review |
| 2 | Vocabulário e língua | Sem sinónimos (lift/elevator); Wikipedia 98% em PT para queries em EN; 74 253 reviews por traduzir | Sinónimos num só recurso, embeddings multilingues |
| 3 | Revocação | As curvas caem em 0.5–0.6: há relevantes do pool fora do top 1000 de cada setup | Dense, hybrid |
| 4 | Filtros de POI escritos à mão para cada IN | IN2: o filtro de praia repete o critério (P@50 0.06 → 0.48) e enviesa a comparação | Tirar a condição da própria query (entidades) ou usar a distância como sinal |
| 5 | O boost de qualidade não faz nada | Rating mediano 4.8; sem o boost, MAP 0.428 (contra 0.423 com ele). No pool, o nº de reviews separa melhor que o rating (AUC 0.83 na IN3, 0.72 na IN2; rating 0.72 e 0.64) | Sinais estruturais (nº de reviews, `review_scores_communication`/`checkin`) e sinais tirados das reviews |
| 6 | A IN3 não distingue os setups | 94 de 118 relevantes (80%); o critério "host answered quickly" é largo e a query não o cobre; `host_response_time` não existe, mas `review_scores_communication` sim (AUC 0.73 na IN3) | Rever o critério ou a query |
| 7 | A IN2 é pouco fiável | κ de Fleiss 0.057; um avaliador marcou 96 de 138 como relevantes e outro marcou 1 | Guia mais preciso e reavaliar a IN2 |
| 7b | A geografia e a "praia" da IN2 não estão definidas | `city:lisboa` é o distrito quase todo: por município (`neighbourhood_group_cleansed`), os julgados da IN2 (não rel./rel.) são Cascais 45/41, Oeiras 6/3, Mafra (Ericeira) 10/1, Lisboa cidade 11/0, Sintra 7/0, Torres Vedras 6/0. Só 6 dos 13 286 listings de Lisboa cidade têm praia a 500 m (contra 12 643 com POI histórico); no Porto cidade são 131 de 8 538 com praia e 7 867 com POI histórico. Nos qrels finais os 46 relevantes têm todos um POI de praia a 500 m, mas no pooling os raters deram mais peso às reviews e à descrição | Pesquisa restrita ao município da query, com alargamento (fallback) à área envolvente só quando o município quase não tem o que se procura; definir por escrito o critério de "perto da praia"; calcular a distância à praia; reavaliar a IN2 |
| 8 | Protocolo | `sow=true` foi decidido depois de ver os resultados (ganho otimista); o `judgements_B.csv` é uma cópia de A, C e D; as runs não estão no git | Fixar as configs antes de avaliar; avaliações individuais reais |

### Hipótese central (proposta)

> A evidência que decide estas INs está nas reviews e na envolvente, mas o setup 2 só a apanha por correspondência lexical. Juntar recuperação semântica multilingue ao setup 2 (hybrid) e um reranking que lê o texto e as reviews (com a negação tratada) sobe o MAP, resolve a negação da IN4 e não piora as INs em que o lexical já funciona.

### Sistema semântico (do grupo, obrigatório)

Segue o tutorial 07 (encoder fora do Solr, `DenseVectorField` de 384 dimensões, cosseno, HNSW, `{!knn f=vector topK=…}` por POST) e expande-o (00b, pipelines 7, 8, 11 e 12). Carregar o modelo uma só vez, e não em cada query como no `query_embedding.py` do tutorial.

- **Setup 3 (dense do listing):** bi-encoder sobre o nome, as amenities e a descrição de cada listing (30 590 vetores), no Solr 10.1, com `{!knn f=vector topK=1000}` e `fq=doc_type:listing`.
  - **Truncagem:** o texto tem mediana de 140 palavras (p90 202, máx. 487), e o excedente é cortado sem aviso (slide 10). O `paraphrase-multilingual-MiniLM-L12-v2` só lê 128 tokens e o `all-MiniLM-L6-v2` do tutorial 256, por isso as amenities (onde está o "Elevator" da IN4) ficavam cortadas. Usar o `intfloat/multilingual-e5-small` (512 tokens, com os prefixos `query: ` e `passage: `), pôr as amenities antes da descrição ou dar-lhes um vetor próprio (pipeline 8).
  - **Ablation de modelos:** `all-MiniLM-L6-v2` (o do tutorial, só EN) contra o multilingue.
- **Setup 3b (dense das reviews):** a hipótese diz que a evidência está nas reviews, e a IN3 depende só delas, por isso o dense só do listing não a testa. Usar vetores de reviews como filhos de cada listing (pipeline 8; agrupar por listing com o máximo), limitados a 50 por listing (≤ 1,5 M vetores contra 2,4 M; `BYTE` para poupar memória; confirmar o knn em filhos no Solr 10.1). Alternativa mais barata: um resumo das reviews por listing, embedado (pipeline 4).
- **Setup 4 (hybrid):** fusão do setup 2 com o dense por RRF (k = 60), feita em Python sobre as duas runs (ou nativa no Solr, se a 10.1 a tiver; a confirmar). Variantes nativas do slide 10, baratas como setups extra: `bool should` lexical + knn (os scores são somados, por isso é preciso normalizá-los) e reranking do top 100 lexical pelo vetor com `rq={!rerank reRankQuery=$vq reRankDocs=100}` (pipeline 12). Ablation do k ou do peso de cada parte.
- **Custo das reviews:** embeddar as 2,4 M reviews leva horas em CPU e dá ~3,7 GB de vetores `float32` (384 × 4 B). Daí o limite de 50 por listing, ou embeddar só as reviews dos top 100 candidatos de cada query, que também servem para o reranking e para mostrar a melhor review (liga com a P1).
- **Métricas:** MAP, P@10, P@50, AUC e curvas PR de todos os setups; latência.

### Propostas individuais (uma por pessoa)

**P1. Negação: amenities, regras e reranking** (00b, pipeline 13)
- Motivação: lacuna 1. Na IN4, 17 dos 23 não relevantes do top 50 do setup 2 dizem "no elevator" na própria descrição, e o lexical casa com "elevator" dentro da frase negada. O M2 não usa a amenity `Elevator`. Nas reviews também há negação, mas uma regex simples falha: 8 dos 74 relevantes têm "lift didn't work" e foram julgados relevantes porque o host resolveu.
- Objetivo: ver quanto da falha da IN4 se resolve com cada nível de tratamento, e se um modelo lê a negação melhor do que as regras, sem perder nas outras INs.
- Design (três braços, nada afinado na IN4):
  1. **Amenity:** ordenar ou filtrar por `Elevator`. Em dados já vistos dá AP 0.565 (setup 2: 0.307). O valor é otimista, mas é o baseline que os outros têm de bater.
  2. **Regras:** negação perto de elevator/lift ("no", "without", "not working", "broken"), na descrição e nas reviews, com score em [-1, 1].
  3. **Cross-encoder** (ms-marco ou o multilingue mmarco) sobre a descrição, as amenities e as melhores reviews, no top 100, em Python. O ms-marco só lê EN: usar o `reviews_en.jsonl` e dizer o que se faz às 74 253 reviews sem tradução. Estes modelos costumam ser fracos com negação (NevIR; confirmar a fonte), por isso é uma hipótese a testar.
- Métricas: AP da IN4, listings com negação no top 50, MAP nas 4 INs, latência. Ablation: cada braço sozinho e juntos.

**P2. Reformulação da query e sinónimos** (00b, pipelines 2 e 10)
- Motivação: lacuna 2. Nenhum setup do M2 usa sinónimos, e nos testes mudavam muito o top 50 (IN1: 13 de 50 em comum; IN4: 2 de 50), mas nunca foram avaliados.
- Objetivo: ver se expandir ou reescrever a query sobe a revocação sem baixar a precisão.
- Design: (a) uma só lista de sinónimos em EN (lift⇔elevator, kids⇔children⇔family, quiet⇔peaceful⇔calm, check-in⇔lockbox⇔key box), só na query; (b) tradução da query para PT nos campos da Wikipedia; (c) opcional: reescrita por LLM (query2doc). O HyDE fica no dense do grupo.
- Limites: na IN4, 65 dos 72 relevantes já têm `Elevator` nas amenities, e na IN3 80% do pool é relevante (P@50 já 0.74), por isso há pouco espaço para subir.
- Métricas: MAP e P@50 por IN. A recall@1000 é só indicativa, porque o pool veio dos setups do M2. Os listings novos têm de ser julgados.

**P3. Entidades e envolvente tiradas da query** (00b, pipeline 5)
- Motivação: lacuna 4. Os filtros de POI da IN1 e da IN2 foram escritos à mão, e o de praia repete o critério.
- Objetivo: o sistema tirar sozinho as condições sobre a envolvente (e o sítio) a partir da query, e comparar filtro rígido com boost por distância, em 4–6 queries novas (praia, rio, estacionamento...) definidas antes de correr o sistema e com julgamentos próprios.
- Design: ligar a query às categorias e tipos de POI (6 categorias, ~30 tipos: "beach" → `leisure/beach`) e ao município (`neighbourhood_group_cleansed`), por dicionário ou LLM com saída estruturada. Daí sai o filtro de block join ou um boost pela distância (p.e. `1/(1+d/200)`). Ideia: usar clustering de POI's.
- **Três situações que é preciso conhecer:**
  1. **Nas INs a comparação é circular.** O critério de relevância da IN1 e da IN2 é o próprio filtro de POI (os 77 relevantes da IN1 e os 46 da IN2 passam todos o filtro manual). Um filtro automático igual dá o mesmo resultado, por isso o ganho só se vê em queries novas.
  2. **"Perto da praia" não é só o POI a 500 m.** No pooling, muitos listings estavam perto de uma praia sem POI a 500 m (as reviews e a descrição diziam-no), e os raters deram-lhes peso. Os POIs só vão até 500 m, no máximo 5 por categoria, e a coordenada de uma praia no OSM pode não estar na areia. Por isso, calcular a distância às 239 praias do `pois_clean.csv` (haversine; testar 500 m, 1 km e 1,5 km) e definir por escrito o critério.
  3. **"Lisboa" e "Porto" são as áreas metropolitanas** (só 13 286 dos 18 872 listings de `city:lisboa` estão na cidade; os outros são Cascais, Sintra, Mafra...), e a IN2 trouxe listings da Ericeira. A regra é um **fallback**: pesquisar só no município nomeado e, se nele quase não há o que se pede, alargar aos vizinhos mais próximos do centro. Lisboa cidade tem 6 de 13 286 listings com praia a 500 m, por isso "praia em Lisboa" alarga a Oeiras e Cascais antes de Mafra/Ericeira. O Porto cidade tem 7 867 de 8 538 com POI histórico, por isso "monumentos no Porto" fica no Porto. O limiar (proposta: <1% de listings com a condição) fixa-se antes de avaliar.
- Métricas: P@10 e AP nas queries novas (filtro automático, boost, sem envolvente); concordância com o filtro manual nas IN1 e IN2.

**P4. Sinais das reviews e Learning to Rank** (00b, pipelines 15 e 16)
- Motivação: lacunas 5 e 6. O boost de rating não faz nada (mediana 4,8). O `host_response_time` não existe, mas `review_scores_communication`, `review_scores_checkin` e `number_of_reviews` existem em todos os listings. No pool, o nº de reviews e a comunicação separam melhor que o rating (IN3, AUC: 0.83 e 0.73 contra 0.72), mas são só indícios, porque o pool veio dos setups do M2.
- Objetivo: ver se sinais por listing ordenam melhor que o boost atual.
- Design: (a) sinais estruturais: comunicação, check-in e log do nº de reviews; (b) sinais das reviews: % que diz "check-in fácil" (AUC 0.89 na IN3), % que fala de família e % com queixas de ruído (esta ainda não está provada: AUC 0.51 na IN1). Entram num boost por aspeto, só quando a query o menciona. Como extra, um modelo LTR do Solr, treinado nos 515 qrels com leave-one-IN-out; com 4 INs é frágil, e isso tem de ser dito.
- Métricas: MAP com leave-one-IN-out; comparação com o boost manual e com cada sinal sozinho.

### Avaliação

- **INs:** manter as 4. Rever a IN3 (pôr a resposta do host na query ou tirá-la do critério) e escrever para a IN2 um guia com exemplos do que conta como "família". Reavaliar só essas duas.
- **IN2 (revisão):** escrever, antes de reavaliar, (1) a regra geográfica com fallback (município nomeado; se quase não tem praias, alargar a Oeiras e Cascais antes dos restantes, e não à Ericeira, Sintra ou Torres Vedras) e (2) o critério de "perto da praia" (só POI, ou POI ou texto das reviews/descrição, com exemplos). Reportar a avaliação com o critério estrito e com o lenient sobre os mesmos julgamentos, para ver se o setup que ganha depende do critério. Conferir em `conflicts.csv` e `resolutions.csv` como foram resolvidos os casos "perto da praia sem POI a 500 m". Documentar como revisão de IN (a rubrica pede "Information needs reviewed"), com a regra escrita antes de ver os resultados novos.
- **Protocolo:** fixar os parâmetros de todos os setups novos antes de avaliar. Afinar só em 2–3 queries de desenvolvimento, que ficam fora do relatório, para não repetir o caso do `sow=true`. Para um componente entrar no sistema final, usar a mesma regra do `tie`: tem de subir o MAP em mais de 0.01.
- **Pool incremental:** top 50 de cada setup e variante nova, com o `make pool` (`--keep`); só se avaliam os listings novos, e todas as runs usam os mesmos qrels.
- **Avaliações individuais reais:** cada pessoa avalia todo o pool novo com `make judge`, sem ver as respostas dos outros; κ por IN e desempates em grupo. A rubrica pede avaliações individuais, por isso o caso do B no M2 não se pode repetir.
- **Opcional:** um LLM como avaliador para alargar o pool, validado por κ contra os humanos numa amostra (pipeline 18) e nunca o mesmo LLM usado no sistema.
- **Métricas:** P@10, P@50, AP/MAP, curva PR de 11 pontos por IN e média, AUC, recall@1000 relativa ao pool, ablation de cada componente do sistema final e latência.
- **Reprodutibilidade:** guardar as runs usadas (o `runs/` está no `.gitignore` e no M2 já deu métricas desatualizadas) e só confiar em métricas com judged@50 = 1.0.

### Sistema final (proposta)

Objetivo: ser melhor na maioria das queries, não só nas 4 INs. Nada se afina nas INs (RRF k = 60, profundidade 100, modelos pré-treinados, tudo fixado antes de avaliar). O sistema final sai da avaliação das explorações individuais: cada camada só entra se subir o MAP em mais de 0.01 (a regra do `tie`), e as que não entram vão para o relatório na mesma.

**Núcleo (obrigatório):** hybrid do setup 2 com o dense do listing (setup 4), por RRF. Apoio: noutros anos, o hybrid foi o melhor de três formas de juntar lexical e semântico, e o semântico sozinho perdeu para o lexical com boosts. O ganho depende da IN, por isso discutir por IN e não só a média. O semântico também pode alargar o pool de julgamentos.

**Camadas (cada uma com ablation):**
1. **Negação (P1):** primeiro amenity e regras na descrição; o cross-encoder só fica se subir o MAP em mais de 0.01 sobre isso. O baseline de amenity foi visto com os dados da IN4, por isso é exploratório.
2. **Envolvente e geografia (P3):** condições de POI e município tiradas da query, com fallback à área envolvente. Filtros simples (cidade, pessoas, preço) por regras; o LLM só se justifica para queries novas.
3. **Sinais por aspeto (P4):** sinais estruturais (comunicação, check-in, nº de reviews) e das reviews, só quando a query menciona o aspeto; substituem o boost de rating.
4. **Sinónimos (P2):** uma lista EN só na query. Noutros anos tiveram impacto desprezável, por isso a expectativa é ficar de fora.

**Opcional:** dense das reviews (setup 3b), como filhos de cada listing, limitado a 50 por listing e com o knn em filhos por confirmar no Solr 10.1. Alternativa mais barata: embedar só as reviews dos top candidatos no reranking.

**Sempre:** mostrar a frase que justifica cada resultado e uma interface mínima para a demo (o vídeo de ~2 min obriga a ela, mas não conta como exploração).

Fica fora do sistema final por defeito o LTR, porque com 4 INs sobreajusta. O re-ranking por cliques não se aplica (não há logs).

**Generalização:** 6–8 queries de teste novas (estacionamento, vista para o rio, animais, uma em PT, um sítio pelo nome, uma com fallback geográfico como "praia em Lisboa" e uma sem, como "monumentos no Porto"), definidas antes de correr o sistema e avaliadas com P@10; reportar ganha/empata/perde por query e ablation por camada. Medir a latência: o objetivo é < 2 s por query, e o cross-encoder (300–500 pares em CPU) e o LLM podem não o cumprir; reduzir a 30–50 candidatos e pré-escolher as frases das reviews se for preciso.

### Roadmap (datas a ajustar à entrega; confirmar no plano da UC)

| Semana | Até | Tarefas |
|---|---|---|
| 1 | 4/12 | Escolher as propostas e a hipótese; rever a IN2 e a IN3; queries de desenvolvimento; escolher o modelo de embeddings; campo `vector` no schema, `make embed` e setup 3 indexado |
| 2 | 11/12 | Cada pessoa implementa a sua proposta com a config fixa; hybrid; todas as runs no mesmo formato TREC |
| 3 | 15/12 | Pool incremental, avaliações individuais, qrels, métricas e ablation; escolher o sistema final |
| 4 | Véspera da apresentação | Relatório, slides, vídeo de demo (~2 min, legendado), ensaio da demo, `code-53.zip`; entrega no Moodle até às 18:00 |

### Relatório

- Limite de 12 páginas, e hoje já tem 9 (8 + referências). A secção 4 (M3) precisa de ~3 páginas, por isso é preciso encurtar as secções 2.2–2.4 (Tabela 1, Figuras 3 e 4) e a 3.2 (Tabela 3).
- Secção 4: hipótese; sistema semântico; as explorações individuais (motivação, objetivo, design, métricas e resultado, mesmo as que não entram); avaliação (pool, κ, métricas); sistema final e ablation; conclusões.
- Atualizar o abstract e a introdução; anexo de IA.
