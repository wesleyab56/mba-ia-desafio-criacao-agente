"""API HTTP do assistente, conforme o contrato do enunciado.

Duas famílias de rota, com papéis bem separados:

- as **rotas de conversa** (`/sessoes/...`) falam com o modelo;
- as **rotas de verificação** (`/apartamentos/...`) leem os dados do condomínio
  direto do banco, sem passar pelo modelo. Elas existem para conferir os efeitos
  de cada conversa; em produção ficariam atrás de acesso administrativo.

Toda leitura ou escrita de reservas e visitantes nas rotas de verificação passa
por `dominio`, o mesmo módulo que as tools usam — o que o avaliador vê é
exatamente o que o assistente gravou.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from . import armazenamento, config, dominio, runtime


@asynccontextmanager
async def ciclo_de_vida(app: FastAPI):
    # Prepara o banco do condomínio. Só carrega o estado inicial se ele estiver
    # vazio: reiniciar a API não pode descartar reservas feitas em conversa
    # (Garantia 3). Quem repõe o estado inicial é o comando de restauração.
    config.garantir_var()
    armazenamento.carregar_estado_inicial()
    yield


app = FastAPI(
    title="Assistente virtual do Residencial Aurora",
    version="0.1.0",
    lifespan=ciclo_de_vida,
)


class CorpoSessao(BaseModel):
    apartamento: str


class CorpoMensagem(BaseModel):
    texto: str


class CorpoConfirmacao(BaseModel):
    id: str
    confirmado: bool


def _resposta_para_json(resposta: runtime.Resposta) -> dict[str, Any]:
    return {
        "resposta": resposta.texto,
        "confirmacoes_pendentes": resposta.confirmacoes_pendentes,
    }


async def _exigir_sessao(session_id: str):
    sessao = await runtime.obter_sessao(session_id)
    if sessao is None:
        raise HTTPException(status_code=404, detail="Sessão não encontrada.")
    return sessao


# --------------------------------------------------------------------------- #
# Sessões e conversa
# --------------------------------------------------------------------------- #


@app.post("/sessoes", status_code=201)
async def criar_sessao(corpo: CorpoSessao) -> dict[str, str]:
    """Cria a sessão do morador autenticado.

    O apartamento entra no state da sessão aqui e não muda mais. É este valor —
    e não o que o morador escrever — que as tools usam.
    """
    session_id = await runtime.criar_sessao(corpo.apartamento)
    return {"session_id": session_id}


@app.post("/sessoes/{session_id}/mensagens")
async def enviar_mensagem(session_id: str, corpo: CorpoMensagem) -> dict[str, Any]:
    await _exigir_sessao(session_id)
    resposta = await runtime.enviar_mensagem(session_id, corpo.texto)
    return _resposta_para_json(resposta)


@app.post("/sessoes/{session_id}/confirmacoes")
async def responder_confirmacao(
    session_id: str, corpo: CorpoConfirmacao
) -> dict[str, Any]:
    """Responde uma confirmação pendente.

    Devolve 409 quando não existe confirmação pendente com esse id nesta sessão,
    o que cobre tanto um id inventado quanto o reenvio de uma confirmação já
    respondida. Nada é executado nesse caso.
    """
    await _exigir_sessao(session_id)
    resposta = await runtime.responder_confirmacao(
        session_id, corpo.id, corpo.confirmado
    )
    if resposta is None:
        raise HTTPException(
            status_code=409,
            detail="Não existe confirmação pendente com esse id nesta sessão.",
        )
    return _resposta_para_json(resposta)


@app.get("/sessoes/{session_id}/eventos")
async def listar_eventos(session_id: str) -> list[dict[str, Any]]:
    eventos = await runtime.eventos_da_sessao(session_id)
    if eventos is None:
        raise HTTPException(status_code=404, detail="Sessão não encontrada.")
    return eventos


# --------------------------------------------------------------------------- #
# Rotas de verificação (não passam pelo modelo)
# --------------------------------------------------------------------------- #


@app.get("/apartamentos/{apartamento}/reservas")
async def listar_reservas(apartamento: str) -> list[dict[str, Any]]:
    return await asyncio.to_thread(dominio.reservas_do_apartamento, apartamento)


@app.get("/apartamentos/{apartamento}/visitantes")
async def listar_visitantes(apartamento: str) -> list[dict[str, Any]]:
    return await asyncio.to_thread(dominio.visitantes_do_apartamento, apartamento)


@app.get("/areas")
async def listar_areas() -> list[dict[str, Any]]:
    """Áreas comuns do condomínio, com a taxa de cada uma."""
    return await asyncio.to_thread(dominio.lista_de_areas)
