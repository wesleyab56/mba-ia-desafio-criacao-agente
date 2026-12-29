"""Runtime do ADK: App, Runner e o ciclo de vida da sessão.

Aqui ficam as três peças que a API usa e que sustentam garantias:

- **Sessão persistida (Garantia 3).** `SqliteSessionService` grava conversas em
  `var/sessoes.db`, um arquivo separado do banco do condomínio. Reiniciar a API
  não apaga eventos nem reservas.
- **O apartamento vem da sessão (Garantia 2).** O apartamento é escrito no
  `state` uma única vez, em `criar_sessao`, e nunca mais é alterado. As tools o
  leem dali (ver `tools/_sessao.py`).
- **A resposta da confirmação (Garantia 1).** `responder_confirmacao` monta a
  `FunctionResponse` de nome `adk_request_confirmation` que o ADK espera e a
  injeta como um evento do morador. É esse caminho que faz o Runner retomar a
  execução no agente que pediu a confirmação — e é por isso que ele é testado
  depois de reiniciar a API, e não só em memória.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from google.adk.apps import App
from google.adk.apps._configs import ResumabilityConfig
from google.adk.events._interrupts import index_open_interrupts
from google.adk.runners import Runner
from google.adk.sessions.sqlite_session_service import SqliteSessionService
from google.genai import types

from . import agentes, config, dominio
from .tools._sessao import CHAVE_APARTAMENTO

NOME_FUNCAO_CONFIRMACAO = "adk_request_confirmation"


@dataclass
class Resposta:
    """O que a API devolve nas rotas de conversa."""

    texto: str = ""
    confirmacoes_pendentes: list[dict[str, Any]] = field(default_factory=list)


@lru_cache(maxsize=1)
def _app() -> App:
    return App(
        name=config.NOME_APP,
        root_agent=agentes.agente_principal(),
        # A retomada é habilitada no App (e vale para todos os agentes). Sem
        # isso, uma invocação pausada numa confirmação pode não ser retomada.
        resumability_config=ResumabilityConfig(is_resumable=True),
    )


@lru_cache(maxsize=1)
def _servico_de_sessoes() -> SqliteSessionService:
    config.garantir_var()
    return SqliteSessionService(db_path=str(config.BANCO_SESSOES))


@lru_cache(maxsize=1)
def _runner() -> Runner:
    return Runner(app=_app(), session_service=_servico_de_sessoes())


async def obter_sessao(session_id: str):
    """Devolve a sessão, ou None se ela não existir."""
    try:
        return await _servico_de_sessoes().get_session(
            app_name=config.NOME_APP,
            user_id=config.NOME_USUARIO,
            session_id=session_id,
        )
    except (ValueError, KeyError):
        return None


async def criar_sessao(apartamento: str) -> str:
    """Cria a sessão com o apartamento fixado no state.

    É o único ponto do sistema que escreve `apartamento` no state — e ele recebe
    o valor da rota `POST /sessoes`, não da conversa.
    """
    session_id = uuid.uuid4().hex[:16]
    await _servico_de_sessoes().create_session(
        app_name=config.NOME_APP,
        user_id=config.NOME_USUARIO,
        session_id=session_id,
        state={CHAVE_APARTAMENTO: str(apartamento)},
    )
    return session_id


def _texto_dos_eventos(eventos: list[Any]) -> str:
    """Último texto não vazio produzido pelos agentes na execução."""
    for evento in reversed(eventos):
        if getattr(evento, "author", None) == "user":
            continue
        conteudo = getattr(evento, "content", None)
        if not conteudo or not conteudo.parts:
            continue
        texto = "".join(
            parte.text for parte in conteudo.parts if getattr(parte, "text", None)
        ).strip()
        if texto:
            return texto
    return ""


def _confirmacoes_da_sessao(sessao) -> list[dict[str, Any]]:
    """Confirmações ainda abertas, lidas dos eventos da própria sessão.

    Usa `index_open_interrupts` — a mesma noção de "interrupção em aberto" que o
    roteador do ADK usa para decidir quem retoma a execução. Assim, o que a API
    anuncia como pendente é exatamente o que o ADK considera pendente, e uma
    confirmação já respondida some daqui sozinha.
    """
    abertos = index_open_interrupts(sessao.events)
    if not abertos:
        return []

    pendentes: list[dict[str, Any]] = []
    vistos: set[str] = set()
    for evento in sessao.events:
        for chamada in evento.get_function_calls():
            if (
                chamada.id in abertos
                and chamada.name == NOME_FUNCAO_CONFIRMACAO
                and chamada.id not in vistos
            ):
                vistos.add(chamada.id)
                argumentos = chamada.args or {}
                confirmacao = argumentos.get("toolConfirmation") or {}
                payload = confirmacao.get("payload") or {}
                original = argumentos.get("originalFunctionCall") or {}
                pendentes.append(
                    {
                        "id": chamada.id,
                        "acao": payload.get("acao") or original.get("name", "acao"),
                        "detalhes": payload.get("detalhes") or {},
                    }
                )
    return pendentes


async def _executar(session_id: str, mensagem: types.Content) -> Resposta:
    """Roda o Runner até o fim (ou até uma confirmação pendente) e coleta o resultado."""
    produzidos: list[Any] = []
    async for evento in _runner().run_async(
        user_id=config.NOME_USUARIO,
        session_id=session_id,
        new_message=mensagem,
    ):
        produzidos.append(evento)

    sessao = await obter_sessao(session_id)
    pendentes = _confirmacoes_da_sessao(sessao) if sessao else []

    # Registra as pendências para que a rota de confirmações consiga responder
    # "não existe confirmação pendente com esse id nesta sessão" de forma
    # determinística, sem depender de o ADK reprocessar os eventos.
    for pendente in pendentes:
        dominio.registrar_confirmacao(
            confirmacao_id=pendente["id"],
            session_id=session_id,
            apartamento=str(sessao.state.get(CHAVE_APARTAMENTO, "")),
            acao=pendente["acao"],
            detalhes=pendente["detalhes"],
        )

    return Resposta(
        texto=_texto_dos_eventos(produzidos),
        confirmacoes_pendentes=pendentes,
    )


async def enviar_mensagem(session_id: str, texto: str) -> Resposta:
    mensagem = types.Content(role="user", parts=[types.Part(text=texto)])
    return await _executar(session_id, mensagem)


async def responder_confirmacao(
    session_id: str, confirmacao_id: str, confirmado: bool
) -> Resposta | None:
    """Retoma a execução respondendo a uma confirmação pendente.

    Devolve None quando não há confirmação pendente com esse id nesta sessão —
    inclusive quando o id é de uma confirmação já respondida. A API traduz isso
    em 409. A checagem é um UPDATE condicional no banco (ver
    `dominio.consumir_confirmacao`), e não uma leitura seguida de escrita, para
    que dois envios sequenciais da mesma resposta não executem a ação duas vezes.
    """
    consumida = dominio.consumir_confirmacao(
        confirmacao_id, session_id, aprovada=confirmado
    )
    if consumida is None:
        return None

    mensagem = types.Content(
        role="user",
        parts=[
            types.Part(
                function_response=types.FunctionResponse(
                    name=NOME_FUNCAO_CONFIRMACAO,
                    id=confirmacao_id,
                    response={"confirmed": confirmado},
                )
            )
        ],
    )
    return await _executar(session_id, mensagem)


async def eventos_da_sessao(session_id: str) -> list[dict[str, Any]] | None:
    """Todos os eventos da sessão, em ordem, com o conteúdo completo."""
    sessao = await obter_sessao(session_id)
    if sessao is None:
        return None
    return [
        evento.model_dump(mode="json", exclude_none=True)
        for evento in sessao.events
    ]
