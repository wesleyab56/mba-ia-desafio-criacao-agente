"""Consulta ao regulamento por recuperação de trechos (Garantia 4).

O regulamento tem 14 capítulos e ~44 KB. Se ele inteiro entrasse no histórico da
sessão, passaria a acompanhar todas as mensagens seguintes — inclusive as que não
têm nada a ver com ele — e cada chamada ao modelo ficaria mais cara. Por isso:

- o agente principal **não** recebe o regulamento nas instruções (ver
  `agentes.py`);
- nenhuma tool devolve o regulamento inteiro;
- a resposta é montada a partir de um recorte: o índice é por artigo, e a busca
  devolve apenas os artigos do capítulo que responde à pergunta.

O recorte é deliberadamente conservador: primeiro escolhe-se o **capítulo** mais
relevante e só depois os artigos dele. Isso evita o caso em que uma pergunta sobre
piscina arrastaria, junto, um artigo sobre garagem — que é exatamente o que a
Garantia 4 proíbe.

A busca é lexical (BM25 simplificado, com normalização de acentos e stopwords do
português), e não por embeddings, por três motivos: é determinística, não gasta
chamadas ao modelo e o regulamento é pequeno e tem vocabulário muito repetido
("piscina", "art.", "morador"), onde o casamento de termos funciona bem.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from . import config

RE_CAPITULO = re.compile(r"^##\s+(Capítulo\s+[IVXLCDM]+:\s*.+)$", re.MULTILINE)
RE_ARTIGO = re.compile(r"\*\*Art\.\s*(\d+)\.\*\*")

# Palavras sem poder discriminante. Note que "hora", "horário" e "funciona"
# **não** estão aqui de propósito: numa pergunta sobre o funcionamento de uma
# área são justamente eles que apontam para o artigo de períodos de uso.
STOPWORDS = {
    "a", "ao", "aos", "aquela", "aquele", "as", "ate", "com", "como", "da", "das",
    "de", "dela", "dele", "deles", "demais", "depois", "do", "dos", "e", "ela",
    "ele", "eles", "em", "entre", "era", "essa", "esse", "esta", "este", "eu",
    "foi", "ha", "isso", "isto", "ja", "lhe", "mais", "mas", "me", "mesmo", "meu",
    "na", "nas", "nao", "no", "nos", "nossa", "o", "os", "ou", "para", "pela",
    "pelo", "por", "qual", "quais", "quando", "que", "quem", "se", "sem", "ser",
    "seu", "so", "sua", "tambem", "tem", "um", "uma", "voce", "eh", "posso",
    "pode", "podem", "estou", "esta",
}

# Termos que o morador usa e o regulamento escreve de outro jeito. A expansão é
# só de vocabulário *específico*, de propósito: expandir "horário" para
# "período"/"uso" parece útil, mas esses termos aparecem em quase todos os
# capítulos e puxariam artigos de outros assuntos para a conversa — exatamente o
# que a Garantia 4 proíbe. Para tempo de uso, os termos da própria pergunta
# ("horas", "funciona") já casam com o texto do artigo de períodos.
SINONIMOS = {
    "domingo": ["domingos", "feriados"],
    "domingos": ["feriados"],
    "reserva": ["reservar", "reservas"],
    "reservar": ["reservas"],
    "visita": ["visitante", "visitantes", "convidado", "convidados"],
    "visitante": ["convidado", "convidados"],
    "barulho": ["silencio", "ruido", "ruidos"],
    "animal": ["animais", "estimacao"],
    "cachorro": ["animal", "animais", "estimacao", "cao"],
    "gato": ["animal", "animais", "estimacao"],
    "pet": ["animal", "animais", "estimacao"],
    "carro": ["veiculo", "veiculos", "garagem"],
    "lixo": ["residuos", "reciclagem", "coleta"],
    "reforma": ["reformas", "obra", "obras"],
    "obra": ["obras", "reforma", "reformas"],
    "multa": ["penalidade", "penalidades", "infracao", "infracoes"],
}

# Sufixos removidos para reduzir a forma ao radical. É o suficiente para casar
# "reformar" com "reformas" e "funcionam" com "funciona", sem a complexidade (e o
# custo) de um stemmer completo do português.
SUFIXOS = (
    "acoes", "acao", "coes", "cao", "mentos", "mento", "ndo", "ados", "ado",
    "adas", "ada", "ares", "ar", "er", "ir", "es", "as", "os", "s",
)


def _normalizar(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFD", texto.lower())
    return "".join(c for c in sem_acento if unicodedata.category(c) != "Mn")


def _radical(termo: str) -> str:
    for sufixo in SUFIXOS:
        if termo.endswith(sufixo) and len(termo) - len(sufixo) >= 4:
            return termo[: -len(sufixo)]
    return termo


def _tokenizar(texto: str) -> list[str]:
    """Termos normalizados da consulta, cada um acompanhado do seu radical.

    Indexar o radical junto do termo é o que faz "reformar" encontrar
    "reformas" — a pergunta do morador raramente usa a mesma flexão do texto.
    """
    termos = re.findall(r"[a-z0-9]+", _normalizar(texto))
    resultado: list[str] = []
    for termo in termos:
        if len(termo) <= 2 or termo in STOPWORDS:
            continue
        resultado.append(termo)
        radical = _radical(termo)
        if radical != termo and len(radical) >= 4:
            resultado.append(radical)
    return resultado


@dataclass(frozen=True)
class Trecho:
    """Um artigo do regulamento, com o capítulo a que pertence."""

    capitulo: str
    artigo: str
    texto: str

    def como_dict(self) -> dict[str, str]:
        return {
            "capitulo": self.capitulo,
            "artigo": self.artigo,
            "texto": self.texto,
        }


@dataclass(frozen=True)
class _Indice:
    trechos: tuple[Trecho, ...]
    capitulos: tuple[str, ...]
    """Capítulos na ordem em que aparecem no documento."""
    postings: dict[str, set[int]]
    """Termo -> índices dos trechos que o contêm."""
    capitulo_do_trecho: tuple[str, ...]
    termos_do_capitulo: dict[str, set[str]]
    documentos_por_termo: dict[str, int]


def _dividir_em_capitulos(texto: str) -> list[tuple[str, str]]:
    marcas = [(m.start(), m.group(1)) for m in RE_CAPITULO.finditer(texto)]
    capitulos: list[tuple[str, str]] = []
    for i, (posicao, titulo) in enumerate(marcas):
        fim = marcas[i + 1][0] if i + 1 < len(marcas) else len(texto)
        capitulos.append((titulo, texto[posicao:fim]))
    return capitulos


def _dividir_em_artigos(corpo: str) -> list[tuple[str, str]]:
    marcas = list(RE_ARTIGO.finditer(corpo))
    artigos: list[tuple[str, str]] = []
    for i, marca in enumerate(marcas):
        fim = marcas[i + 1].start() if i + 1 < len(marcas) else len(corpo)
        numero = marca.group(1)
        texto = corpo[marca.start() : fim].strip()
        artigos.append((f"Art. {numero}", texto))
    if not artigos:
        # Capítulo sem artigos numerados: guarda o corpo inteiro como um trecho.
        artigos.append(("", corpo.strip()))
    return artigos


@lru_cache(maxsize=1)
def indice() -> _Indice:
    texto = config.ARQUIVO_REGULAMENTO.read_text(encoding="utf-8")

    trechos: list[Trecho] = []
    capitulos: list[str] = []
    capitulo_do_trecho: list[str] = []

    for titulo, corpo in _dividir_em_capitulos(texto):
        capitulos.append(titulo)
        for artigo, texto_artigo in _dividir_em_artigos(corpo):
            trechos.append(Trecho(capitulo=titulo, artigo=artigo, texto=texto_artigo))
            capitulo_do_trecho.append(titulo)

    postings: dict[str, set[int]] = {}
    for i, trecho in enumerate(trechos):
        for termo in set(_tokenizar(trecho.texto)):
            postings.setdefault(termo, set()).add(i)

    termos_do_capitulo: dict[str, set[str]] = {}
    for titulo, corpo in _dividir_em_capitulos(texto):
        termos_do_capitulo[titulo] = set(_tokenizar(titulo)) | set(_tokenizar(corpo))

    documentos_por_termo = {termo: len(ids) for termo, ids in postings.items()}

    return _Indice(
        trechos=tuple(trechos),
        capitulos=tuple(capitulos),
        postings=postings,
        capitulo_do_trecho=tuple(capitulo_do_trecho),
        termos_do_capitulo=termos_do_capitulo,
        documentos_por_termo=documentos_por_termo,
    )


def _termos_da_consulta(pergunta: str) -> list[str]:
    termos = _tokenizar(pergunta)
    expandidos = list(termos)
    for termo in termos:
        expandidos.extend(SINONIMOS.get(termo, ()))
    return expandidos


def _idf(termo: str, total: int, indice_atual: _Indice) -> float:
    frequencia = indice_atual.documentos_por_termo.get(termo, 0)
    return math.log(1 + (total - frequencia + 0.5) / (frequencia + 0.5))


def _pontuar_capitulos(pergunta: str) -> list[tuple[str, float]]:
    atual = indice()
    termos = _termos_da_consulta(pergunta)
    if not termos:
        return []

    pontuacoes: dict[str, float] = {}
    for termo in termos:
        peso = _idf(termo, len(atual.trechos), atual)
        for titulo in atual.capitulos:
            vocabulario = atual.termos_do_capitulo.get(titulo, set())
            if termo in vocabulario:
                pontuacoes[titulo] = pontuacoes.get(titulo, 0.0) + peso
                # Um termo no título do capítulo é um sinal forte: "piscina"
                # identifica o Capítulo IV melhor do que qualquer artigo isolado.
                if termo in set(_tokenizar(titulo)):
                    pontuacoes[titulo] += peso * 2.5

    return sorted(pontuacoes.items(), key=lambda par: par[1], reverse=True)


def _pontuar_trechos(
    pergunta: str, capitulos_escolhidos: set[str], limites: int
) -> list[Trecho]:
    atual = indice()
    termos = _termos_da_consulta(pergunta)
    tamanho_medio = sum(
        len(_tokenizar(t.texto)) for t in atual.trechos
    ) / max(len(atual.trechos), 1)

    pontuados: list[tuple[float, Trecho]] = []
    for i, trecho in enumerate(atual.trechos):
        if atual.capitulo_do_trecho[i] not in capitulos_escolhidos:
            continue
        palavras = _tokenizar(trecho.texto)
        if not palavras:
            continue
        tamanho = len(palavras)
        contagem: dict[str, int] = {}
        for palavra in palavras:
            contagem[palavra] = contagem.get(palavra, 0) + 1

        pontos = 0.0
        for termo in termos:
            frequencia = contagem.get(termo, 0)
            if not frequencia:
                continue
            peso = _idf(termo, len(atual.trechos), atual)
            # BM25: satura a repetição do termo e penaliza artigos muito longos.
            denominador = frequencia + 1.2 * (
                0.25 + 0.75 * tamanho / tamanho_medio
            )
            pontos += peso * (frequencia * 2.2) / denominador
        if pontos > 0:
            pontuados.append((pontos, trecho))

    pontuados.sort(key=lambda par: par[0], reverse=True)
    return [trecho for _, trecho in pontuados[:limites]]


def consultar(pergunta: str, *, limites: int = 4) -> dict[str, object]:
    """Devolve os trechos do regulamento que respondem à pergunta.

    Retorna no máximo `limites` artigos, todos do capítulo mais relevante. Um
    segundo capítulo só entra quando a pontuação dele é muito próxima da do
    primeiro, o que acontece quando a pergunta realmente cruza dois assuntos.
    """
    if not _tokenizar(pergunta):
        return {
            "encontrado": False,
            "trechos": [],
            "mensagem": "A pergunta não identifica um assunto do regulamento.",
        }

    pontuados = _pontuar_capitulos(pergunta)
    if not pontuados:
        return {
            "encontrado": False,
            "trechos": [],
            "mensagem": (
                "Nenhum capítulo do regulamento trata desse assunto. Responda que"
                " o regulamento não cobre o tema e ofereça transferir para o"
                " agente principal."
            ),
        }

    # Fica só com o capítulo mais relevante. Um segundo capítulo entra apenas em
    # caso de empate técnico (pergunta que cita dois assuntos com o mesmo peso);
    # o limiar alto é o que impede a resposta sobre piscina de arrastar junto um
    # artigo sobre garagem.
    melhor_capitulo, melhor_pontuacao = pontuados[0]
    escolhidos = {melhor_capitulo}
    for titulo, pontos in pontuados[1:]:
        if pontos >= melhor_pontuacao * 0.9:
            escolhidos.add(titulo)

    trechos = _pontuar_trechos(pergunta, escolhidos, limites)
    if not trechos:
        # Sem casamento dentro do capítulo escolhido: devolve o primeiro artigo
        # dele, que é onde o capítulo costuma enunciar a regra geral.
        primeiro = next(
            (t for t in indice().trechos if t.capitulo == melhor_capitulo), None
        )
        trechos = [primeiro] if primeiro else []

    return {
        "encontrado": bool(trechos),
        "capitulos": sorted(escolhidos),
        "trechos": [trecho.como_dict() for trecho in trechos],
    }
