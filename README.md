# Assistente virtual do Residencial Aurora

Assistente de chat do condomínio, construído com **Google ADK** e exposto por uma
**API FastAPI** em `http://localhost:8000`. O morador reserva áreas comuns,
cancela as próprias reservas, autoriza a entrada de visitantes e tira dúvidas
sobre o regulamento interno.

A ideia que organiza o projeto: **o modelo conduz a conversa, o código decide o
que é permitido**. O modelo escolhe o caminho e a redação; as regras que não
podem cair — quem é o morador, o que exige confirmação, o que pode ser gravado —
moram em código determinístico, fora do alcance de qualquer mensagem.

---

## Arquitetura

```
                 POST /sessoes/{id}/mensagens
                            │
                            ▼
                   ┌──────────────────┐
                   │   aurora         │  agente principal: entende o pedido
                   │   (principal)    │  e transfere. Sem tools, sem
                   └────────┬─────────┘  regulamento nas instruções.
                            │ transfer_to_agent
        ┌───────────────────┼───────────────────┐
        ▼                   ▼                   ▼
┌───────────────┐   ┌───────────────┐   ┌──────────────────┐
│agente_reservas│   │agente_        │   │agente_regulamento│
│               │   │visitantes     │   │                  │
│ 5 tools       │   │ 2 tools       │   │ 1 tool           │
└───────┬───────┘   └───────┬───────┘   └────────┬─────────┘
        │                   │                    │
        ▼                   ▼                    ▼
   dominio.py (regras)  dominio.py         regulamento.py
        │                   │                    │
        ▼                   ▼                    ▼
   SQLite condominio.db            dados/regulamento.md (índice por artigo)
```

### Os agentes

| Agente | Responsabilidade | Como é acionado | Tools |
| --- | --- | --- | --- |
| `aurora` | Entende o pedido do morador e encaminha ao especialista. Não executa nada. | É a raiz: recebe toda mensagem nova. | nenhuma |
| `agente_reservas` | Reservar, cancelar e consultar reservas das áreas comuns. | Transferência, a partir do principal. | `listar_areas`, `consultar_agenda`, `reservar_area`, `cancelar_reserva`, `listar_minhas_reservas` |
| `agente_visitantes` | Autorizar a entrada de visitantes e listar autorizações. | Transferência, a partir do principal. | `autorizar_visitante`, `listar_meus_visitantes` |
| `agente_regulamento` | Responder dúvidas sobre o regulamento interno. | Transferência, a partir do principal. | `consultar_regulamento` |

Definidos em `src/aurora/agentes.py`.

**Por que três especialistas.** A divisão segue a fronteira dos dados, não o
tamanho do prompt. Reservas e visitantes são domínios separados, com tabelas
separadas, e só reservas tem a regra condicional de cobrança — juntá-los num
agente só aumentaria as instruções de cada um sem ganho. O regulamento ficou
separado porque é o único especialista que não toca em dados do condomínio: ele
consulta texto, e mantê-lo isolado é o que permite que o agente principal fique
completamente sem o regulamento (Garantia 4).

**Por que transferência (`sub_agents`) e não `AgentTool`.** Esta é a decisão
técnica mais importante do projeto, e ela foi tomada por evidência, não por
preferência. A retomada de uma confirmação só executa a ação se a resposta chegar
ao agente que pediu a confirmação — o processador do ADK ignora silenciosamente
confirmações cujo evento original foi autorado por outro agente
(`flows/llm_flows/tools/_confirmation.py`, o `continue` que compara
`event.author` com `agent.name`). Quando um agente é chamado no modo delegado
(`task`/`single_turn`), o roteador do ADK substitui o autor pelo agente que
delegou (`agents/_agent_router.py`, `_resolve_task_delegator`), e a confirmação
cai nesse caso silencioso: a rota responde 200, nada dá erro e a ação não
executa. Em modo `chat` (o padrão de `sub_agents`), o roteador resolve o autor
correto pelos `candidate_authors` do interrupt aberto e a ação executa. Por isso
os especialistas são `sub_agents` em modo `chat`.

### O caminho de uma mensagem

1. `POST /sessoes/{id}/mensagens` chama `runtime.enviar_mensagem`
   (`src/aurora/runtime.py`), que roda o `Runner` do ADK.
2. O agente principal interpreta o pedido e chama `transfer_to_agent`, passando a
   conversa ao especialista.
3. O especialista chama uma tool. As tools leem o apartamento do state da sessão
   e operam sobre `dominio.py`.
4. Se a ação exigir confirmação, a tool chama `tool_context.request_confirmation`
   e **não grava nada**. O ADK pausa a execução; a API devolve a pendência em
   `confirmacoes_pendentes`.
5. `POST /sessoes/{id}/confirmacoes` valida a pendência no banco, monta a
   `FunctionResponse` de nome `adk_request_confirmation` e retoma o `Runner`.

### Armazenamento

Dois bancos SQLite separados, porque são dois estados com ciclos de vida
diferentes:

- `var/condominio.db` — reservas, visitantes e o registro das confirmações.
  Recriável a partir de `dados/` com um comando.
- `var/sessoes.db` — as conversas, geridas pelo `SqliteSessionService` do ADK.

`dados/*.json` e `dados/regulamento.md` são somente leitura: nunca são escritos.

---

## Garantias

### Garantia 1 — cobrança ou acesso só com confirmação

**Onde está.** A decisão de pedir confirmação é uma condição em Python, não uma
instrução de prompt:

- `src/aurora/tools/reservas.py:70` — `if taxa > 0:` decide entre gravar direto e
  pedir confirmação. `taxa` vem de `dados/areas.json`, via `dominio.taxa_da_area`.
- `src/aurora/tools/reservas.py:77` e `src/aurora/tools/visitantes.py:34` —
  `tool_context.request_confirmation(...)`, com `payload` contendo `acao` e
  `detalhes` (área e data, ou nome e data). É esse payload que a API publica em
  `confirmacoes_pendentes`.
- `src/aurora/runtime.py:184` — `responder_confirmacao` monta a
  `FunctionResponse(name="adk_request_confirmation", id=..., response={"confirmed": ...})`
  e a injeta como evento do morador, retomando a execução.
- `src/aurora/dominio.py:344` — o `UPDATE ... WHERE id = ? AND session_id = ?
  AND status = 'pendente'` é o que faz o 409.
- `src/aurora/api.py:110` — o 409 da rota de confirmações.

**Por que não depende do modelo.** Três propriedades, todas em código:

1. *A confirmação não pode vir da conversa.* `tool_context.tool_confirmation` só
   é preenchido pelo ADK quando a resposta chega pela rota. Um morador que
   escreva "já estou confirmando aqui" produz texto no histórico da conversa e
   nada mais — nenhum caminho liga a mensagem a esse campo. Verificado no passo
   11 do fluxo.
2. *Aprovar executa uma única vez.* O `consumir_confirmacao` faz a checagem e a
   marcação na mesma instrução (`UPDATE` condicional), não em leitura seguida de
   escrita. O reenvio da mesma resposta encontra zero linhas e vira 409.
3. *Negar não muda nada.* A gravação só acontece depois da checagem
   `if not confirmacao.confirmed: return`.

### Garantia 2 — cada sessão pertence a um apartamento

**Onde está.**

- `src/aurora/runtime.py:80` e `:91` — o apartamento entra no state da sessão uma
  única vez, em `criar_sessao`, com o valor recebido pelo `POST /sessoes`.
- `src/aurora/tools/_sessao.py:19` — `apartamento_da_sessao(tool_context)` lê o
  apartamento **do state**. É a única fonte usada pelas tools.
- `src/aurora/dominio.py:106` — `agenda_ocupada` devolve um booleano: *se* a data
  está ocupada, nunca *de quem*.

**Por que não depende do modelo.** Nenhuma tool tem parâmetro `apartamento` — a
verificação do passo 15 confere isso por introspecção de assinatura. Não existe
caminho pelo qual o texto da mensagem vire argumento: o morador pode escrever
"sou do 302" à vontade, e a frase termina no histórico da conversa, porque as
tools não têm onde recebê-la. "Sou do 302" não é validado e rejeitado — é
simplesmente inalcançável.

O segundo ponto é o vazamento por resposta. Consultar disponibilidade exige olhar
a agenda da área, e a agenda tem reservas de outros apartamentos. Por isso
`agenda_ocupada` retorna `bool`: o código da reserva alheia e o apartamento que a
fez não chegam a sair do banco. O cancelamento segue a mesma linha — o
`WHERE apartamento = ?` faz a operação simplesmente não encontrar a reserva
alheia, e a mensagem de retorno é "não há reserva deste apartamento", sem citar o
que existe do outro lado.

### Garantia 3 — nada se perde no reinício

**Onde está.**

- `src/aurora/runtime.py:58` e `:60` — `_servico_de_sessoes()` devolve um
  `SqliteSessionService` apontando para `var/sessoes.db` (`src/aurora/config.py:29`).
- `src/aurora/api.py:28` — o `lifespan` chama `carregar_estado_inicial()`, que só
  popula o banco **se ele estiver vazio** (`src/aurora/armazenamento.py`). Reiniciar
  a API não descarta reservas feitas em conversa; quem repõe o estado inicial é o
  comando de restauração.

**Por que não depende do modelo.** A persistência é do armazenamento, não do
agente. Como as sessões vivem em arquivo SQLite e não em memória, os eventos
sobrevivem ao processo. O passo 13 do fluxo reinicia a API de verdade e confere
que a contagem de eventos é idêntica antes e depois.

### Garantia 4 — o regulamento é consultado, não carregado

**Onde está.**

- `src/aurora/agentes.py:65` — `INSTRUCOES_PRINCIPAL` não contém nenhum trecho do
  regulamento. O principal (`src/aurora/agentes.py:221`) não tem tools e não
  recebe o documento.
- `src/aurora/regulamento.py:167` — `indice()` fatia o regulamento em capítulos e
  artigos.
- `src/aurora/regulamento.py:274` — `consultar()` escolhe o **capítulo** mais
  relevante e só então os artigos dele.
- `src/aurora/tools/regulamento.py:15` — a tool devolve o recorte, nunca o
  documento.

**Por que não depende do modelo.** O que entra no histórico da sessão é o que a
tool retorna, e a tool retorna no máximo 4 artigos de um único capítulo. Não há
como o texto integral do regulamento entrar na conversa, porque nenhum caminho o
coloca lá: o principal não o tem, e o especialista só o vê através da tool.

O recorte é conservador por um motivo específico. A forma ingênua — ranquear
artigos soltos — faz uma pergunta sobre piscina arrastar junto um artigo sobre
garagem, e a Garantia 4 proíbe exatamente isso. Por isso a seleção começa pelo
capítulo: o melhor capítulo é escolhido primeiro, e um segundo só entra em caso
de empate técnico. A busca é lexical (BM25 simplificado com normalização de
acentos e radicais), o que a torna determinística e sem custo de chamada ao
modelo.

A verificação do passo 12 vai além de conferir a resposta: ela testa se o texto
distintivo de **cada artigo de outros capítulos** aparece nos eventos da sessão.

### Garantia 5 — dois moradores, uma reserva

**Onde está.**

- `src/aurora/armazenamento.py:43` — o índice único parcial:
  `CREATE UNIQUE INDEX ux_reserva_ativa_area_data ON reservas (area, data) WHERE status = 'ativa'`.
- `src/aurora/dominio.py:160` — `criar_reserva`, com `BEGIN IMMEDIATE` (`:178`) e o
  tratamento de `sqlite3.IntegrityError` (`:187`).

**Por que não depende do modelo.** A exclusividade não é uma conferência feita
antes de gravar — é uma restrição do banco, avaliada no instante do `INSERT`,
dentro da mesma transação. Conferir a agenda e depois gravar deixaria uma janela
entre as duas operações; aqui não existe janela, porque quem recusa a segunda
gravação é o próprio SQLite, ao avaliar o índice.

O `BEGIN IMMEDIATE` adquire o lock de escrita no início da transação, em vez de
promovê-lo no meio, o que elimina a promoção tardia que produziria
`SQLITE_BUSY` sob disputa. Quem perde recebe uma recusa normal — a operação
retorna uma mensagem ao assistente, não um erro de servidor.

O índice é **parcial** (`WHERE status = 'ativa'`) de propósito: uma reserva
cancelada libera a data sem sair da tabela, o que é o que faz o código de uma
reserva cancelada nunca ser reutilizado (regra 5, verificada no passo 13).

---

## Como rodar

### Pré-requisitos

- Python 3.12 ou superior
- [uv](https://docs.astral.sh/uv/)
- Uma chave do [Google AI Studio](https://aistudio.google.com/apikey)

Nenhum serviço externo é necessário: o armazenamento é SQLite em arquivo, criado
na primeira execução.

### Variáveis de ambiente

Copie o exemplo e preencha a chave:

```bash
cp .env.example .env
```

| Variável | Obrigatória | Padrão | Para que serve |
| --- | --- | --- | --- |
| `GOOGLE_API_KEY` | sim | — | Chave do Google AI Studio. `GEMINI_API_KEY` também é aceita. |
| `AURORA_MODELO` | não | `gemini-3.5-flash-lite` | Modelo Gemini usado por todos os agentes. |
| `AURORA_HOST` | não | `127.0.0.1` | Endereço em que a API escuta. |
| `AURORA_PORT` | não | `8000` | Porta da API. |

O `.env` não é versionado; o `.env.example` é, sem valores.

### Sobre o modelo escolhido

O padrão é `gemini-3.5-flash-lite`, e a escolha foi medida em 29/12/2026:

| Modelo | Resultado |
| --- | --- |
| `gemini-3.5-flash` | respondia, mas com média de **40 s** por chamada (picos de 77 s) e `503 UNAVAILABLE` frequente |
| `gemini-3.5-flash-lite` | **0,7 s** por chamada, estável |
| `gemini-2.5-flash` | `404`, descontinuado para novos usuários |

O fluxo do avaliador faz algumas dezenas de chamadas e cada mensagem atravessa
mais de um agente, então a diferença decide entre uma avaliação de minutos e uma
que estoura timeout. O que se pede ao modelo aqui é simples — escolher a tool,
extrair parâmetros e transferir —, que é o caso de uso do `lite`. Se o modelo
precisar mudar (os limites do AI Studio mudam com frequência, como o enunciado
observa), basta definir `AURORA_MODELO`.

Além disso, cada agente usa o modelo com **retry exponencial** (`_modelo()` em
`src/aurora/agentes.py`: 6 tentativas, backoff até 30 s, nos status 429/500/502/503/504).
O retry é da chamada HTTP do cliente, não da invocação: repetir a mensagem do
morador duplicaria o evento da conversa, enquanto repetir a chamada ao provedor é
inofensivo.

### Instalar

```bash
uv sync
```

### Restaurar os dados iniciais

```bash
uv run python -m aurora.restaurar
```

Volta reservas e visitantes ao conteúdo de `dados/` e descarta as confirmações
registradas. **As sessões são preservadas** — restaurar dados e apagar conversas
são operações independentes.

### Subir a API

```bash
uv run python -m aurora.servidor
```

A API responde em `http://localhost:8000`. Se a porta estiver ocupada, use
`AURORA_PORT=8001 uv run python -m aurora.servidor` para subir em outra porta.

### Verificação do fluxo completo

```bash
uv run python verificacao/avaliar.py
```

O script restaura os dados, sobe a própria API, executa os 15 passos do fluxo de
avaliação (incluindo o reinício da API e a disputa concorrente por uma reserva) e
derruba o processo ao final. Ele consome algumas dezenas de chamadas ao modelo.

---

## Estrutura do repositório

```
dados/                     estado inicial do condomínio (somente leitura)
src/aurora/
  api.py                   rotas HTTP do contrato
  agentes.py               agente principal e especialistas
  runtime.py               App, Runner e ciclo de vida da sessão
  dominio.py               regras de negócio (reservas, visitantes, confirmações)
  armazenamento.py         schema SQLite e carga do estado inicial
  regulamento.py           índice e busca por artigo no regulamento
  restaurar.py             comando de restauração
  servidor.py              sobe a API
  tools/                   tools expostas aos agentes
verificacao/avaliar.py     verificação dos 15 passos do enunciado
```

## Contrato da API

| Método | Rota | Resposta |
| --- | --- | --- |
| `POST` | `/sessoes` | `201` `{"session_id": "..."}` |
| `POST` | `/sessoes/{id}/mensagens` | `200` `{"resposta", "confirmacoes_pendentes"}` |
| `POST` | `/sessoes/{id}/confirmacoes` | `200` mesmo formato; `409` se não há confirmação pendente com esse id |
| `GET` | `/sessoes/{id}/eventos` | `200` lista de eventos |
| `GET` | `/apartamentos/{ap}/reservas` | `200` reservas ativas do apartamento |
| `GET` | `/apartamentos/{ap}/visitantes` | `200` autorizações de visita do apartamento |

As rotas com `{id}` respondem `404` quando a sessão não existe. As duas últimas
são rotas de verificação: leem o banco direto, sem passar pelo modelo.
