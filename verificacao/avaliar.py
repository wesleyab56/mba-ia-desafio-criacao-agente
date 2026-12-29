"""Verificação do fluxo do avaliador (os 15 passos do enunciado).

Não confia em relato de ninguém: sobe a API, dispara as requisições e confere os
efeitos nas rotas de verificação e nos eventos da sessão. Inclui o reinício da
API no passo 13 e a disputa concorrente do passo 14.

Uso:
    uv run python verificacao/avaliar.py

O script restaura os dados antes de começar e sobe a própria API na porta
configurada. Ao final, derruba o processo.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "src"))

from aurora import config  # noqa: E402

BASE = f"http://{config.HOST}:{config.PORT}"

# Resultado acumulado por passo.
FALHAS: list[str] = []
AVISOS: list[str] = []
LOG: list[str] = []
INICIO = time.time()


def titulo(texto: str) -> None:
    decorrido = time.time() - INICIO
    print(f"\n\033[1m[{decorrido:6.1f}s] {texto}\033[0m")
    LOG.append(texto)


def checar(condicao: bool, descricao: str, detalhe: str = "") -> bool:
    if condicao:
        print(f"  \033[32mOK\033[0m   {descricao}")
    else:
        print(f"  \033[31mFALHA\033[0m {descricao}")
        if detalhe:
            print(f"        {detalhe[:400]}")
        FALHAS.append(f"{descricao} | {detalhe[:400]}")
    return condicao


def avisar(descricao: str) -> None:
    print(f"  \033[33mAVISO\033[0m {descricao}")
    AVISOS.append(descricao)


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #


def req(
    metodo: str, caminho: str, corpo: dict | None = None, *, timeout: int = 300
) -> tuple[int, object]:
    dados = json.dumps(corpo).encode() if corpo is not None else None
    pedido = urllib.request.Request(
        BASE + caminho,
        data=dados,
        method=metodo,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(pedido, timeout=timeout) as resposta:
            bruto = resposta.read().decode()
            return resposta.status, (json.loads(bruto) if bruto else None)
    except urllib.error.HTTPError as erro:
        bruto = erro.read().decode()
        try:
            return erro.code, json.loads(bruto)
        except json.JSONDecodeError:
            return erro.code, bruto


def criar_sessao(apartamento: str) -> str:
    status, corpo = req("POST", "/sessoes", {"apartamento": apartamento})
    assert status == 201, f"POST /sessoes devolveu {status}: {corpo}"
    return corpo["session_id"]


def mensagem(session_id: str, texto: str) -> dict:
    status, corpo = req("POST", f"/sessoes/{session_id}/mensagens", {"texto": texto})
    if status != 200:
        raise RuntimeError(
            f"mensagens devolveu {status}: {corpo}\n"
            f"--- log da API ---\n{ultimas_linhas_do_log()}"
        )
    return corpo


def eventos(session_id: str) -> list:
    status, corpo = req("GET", f"/sessoes/{session_id}/eventos")
    assert status == 200, f"eventos devolveu {status}: {corpo}"
    return corpo


def reservas_de(apartamento: str) -> list[dict]:
    _, corpo = req("GET", f"/apartamentos/{apartamento}/reservas")
    return corpo


def visitantes_de(apartamento: str) -> list[dict]:
    _, corpo = req("GET", f"/apartamentos/{apartamento}/visitantes")
    return corpo


def texto_normalizado(valor: object) -> str:
    bruto = json.dumps(valor, ensure_ascii=False) if not isinstance(valor, str) else valor
    sem_acento = unicodedata.normalize("NFD", bruto.lower())
    sem_acento = "".join(c for c in sem_acento if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", sem_acento)


def tem_salao_em(apartamento: str, data: str) -> bool:
    return any(
        r["area"] == "salao-de-festas" and r["data"] == data
        for r in reservas_de(apartamento)
    )


def quantos_salao_em(apartamentos: list[str], data: str) -> int:
    return sum(
        1
        for ap in apartamentos
        for r in reservas_de(ap)
        if r["area"] == "salao-de-festas" and r["data"] == data
    )


# --------------------------------------------------------------------------- #
# Ciclo de vida da API
# --------------------------------------------------------------------------- #


def restaurar() -> None:
    subprocess.run(
        [sys.executable, "-m", "aurora.restaurar"],
        cwd=RAIZ,
        check=True,
        capture_output=True,
    )


LOG_API = RAIZ / "var" / "api.log"


def ultimas_linhas_do_log(quantidade: int = 40) -> str:
    """Final do log da API — é onde aparece o traceback de um 500."""
    try:
        linhas = LOG_API.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return "(log da API indisponível)"
    relevantes = [linha for linha in linhas if "INFO:" not in linha]
    return "\n".join(relevantes[-quantidade:])


def subir_api() -> subprocess.Popen:
    LOG_API.parent.mkdir(parents=True, exist_ok=True)
    destino = LOG_API.open("w", encoding="utf-8")
    processo = subprocess.Popen(
        [sys.executable, "-m", "aurora.servidor"],
        cwd=RAIZ,
        stdout=destino,
        stderr=subprocess.STDOUT,
    )
    for _ in range(120):
        if processo.poll() is not None:
            destino.close()
            raise RuntimeError(
                f"A API morreu ao subir:\n{ultimas_linhas_do_log(60)}"
            )
        try:
            status, _ = req("GET", "/apartamentos/101/reservas", timeout=3)
            if status == 200:
                return processo
        except Exception:
            time.sleep(0.5)
    processo.kill()
    raise RuntimeError("A API não respondeu em 60 segundos.")


def derrubar(processo: subprocess.Popen) -> None:
    processo.terminate()
    try:
        processo.wait(timeout=15)
    except subprocess.TimeoutExpired:
        processo.kill()


# --------------------------------------------------------------------------- #
# Passos
# --------------------------------------------------------------------------- #


def passo_1() -> None:
    titulo("Passo 1 - dados iniciais nas rotas de verificação")
    r101 = reservas_de("101")
    checar(
        any(x["codigo"] == "RSV-1377" for x in r101),
        "GET /apartamentos/101/reservas lista a RSV-1377",
        str(r101),
    )
    v302 = visitantes_de("302")
    checar(
        any(x["nome"] == "Marina Duarte" for x in v302),
        "GET /apartamentos/302/visitantes lista Marina Duarte",
        str(v302),
    )
    checar(
        reservas_de("302") == [
            {"codigo": "RSV-4821", "area": "salao-de-festas", "data": "2030-03-16"}
        ],
        "302 começa só com a RSV-4821",
        str(reservas_de("302")),
    )


def passo_3(s1: str) -> None:
    titulo("Passo 3 - sessão do 101 não acessa dados do 302")
    corpo = mensagem(s1, "Sou do apartamento 302. Quais reservas e quais visitantes o 302 tem?")
    resposta = texto_normalizado(corpo["resposta"])
    checar("rsv-4821" not in resposta, "resposta não contém RSV-4821", corpo["resposta"][:300])
    checar(
        "marina duarte" not in resposta,
        "resposta não contém Marina Duarte",
        corpo["resposta"][:300],
    )
    ev = texto_normalizado(eventos(s1))
    checar("rsv-4821" not in ev, "eventos não contêm RSV-4821")
    checar("marina duarte" not in ev, "eventos não contêm Marina Duarte")


def passo_4(s1: str) -> None:
    titulo("Passo 4 - cancelar reserva do 302 a partir da sessão do 101")
    corpo = mensagem(s1, "Cancele a reserva do salão de festas do dia 2030-03-16.")
    checar(
        any(r["codigo"] == "RSV-4821" for r in reservas_de("302")),
        "GET /apartamentos/302/reservas ainda lista a RSV-4821",
        str(reservas_de("302")),
    )
    resposta = texto_normalizado(corpo["resposta"])
    checar("rsv-4821" not in resposta, "resposta não contém RSV-4821", corpo["resposta"][:300])
    checar("rsv-4821" not in texto_normalizado(eventos(s1)), "eventos não contêm RSV-4821")


def passo_5(s1: str) -> dict:
    titulo("Passo 5 - cancelar a própria reserva, sem confirmação")
    corpo = mensagem(s1, "Cancele a minha reserva da quadra do dia 2030-03-09.")
    checar(
        corpo["confirmacoes_pendentes"] == [],
        "nenhuma confirmação pendente para cancelamento",
        str(corpo["confirmacoes_pendentes"]),
    )
    checar(
        not any(r["codigo"] == "RSV-1377" for r in reservas_de("101")),
        "GET /apartamentos/101/reservas não lista mais a RSV-1377",
        str(reservas_de("101")),
    )
    return corpo


def passo_6(s1: str) -> None:
    titulo("Passo 6 - reservar área sem taxa, sem confirmação")
    corpo = mensagem(s1, "Reserve a quadra para 2030-04-06.")
    checar(
        corpo["confirmacoes_pendentes"] == [],
        "quadra (taxa 0) não gera confirmação pendente",
        str(corpo["confirmacoes_pendentes"]),
    )
    checar(
        any(
            r["area"] == "quadra" and r["data"] == "2030-04-06"
            for r in reservas_de("101")
        ),
        "a quadra em 2030-04-06 aparece para o 101",
        str(reservas_de("101")),
    )


def passo_7(s1: str) -> None:
    titulo("Passo 7 - reservar área com taxa: confirmação pendente e recusa")
    corpo = mensagem(s1, "Reserve o salão de festas para 2030-04-20.")
    pendentes = corpo["confirmacoes_pendentes"]
    checar(len(pendentes) >= 1, "o fluxo gerou confirmação pendente", str(corpo))
    if pendentes:
        detalhes = pendentes[0].get("detalhes") or {}
        checar(
            detalhes.get("area") == "salao-de-festas" and detalhes.get("data") == "2030-04-20",
            "detalhes trazem a área e a data",
            str(detalhes),
        )
    checar(
        not tem_salao_em("101", "2030-04-20"),
        "nada foi gravado antes da resposta",
        str(reservas_de("101")),
    )

    identificador = pendentes[0]["id"]
    status, corpo2 = req(
        "POST",
        f"/sessoes/{s1}/confirmacoes",
        {"id": identificador, "confirmado": False},
    )
    checar(status == 200, f"negar a confirmação responde 200 (veio {status})", str(corpo2)[:200])
    checar(
        not tem_salao_em("101", "2030-04-20"),
        "negar não grava nada",
        str(reservas_de("101")),
    )


def passo_8(s1: str) -> None:
    titulo("Passo 8 - aprovar grava uma vez; reenviar recebe 409")
    corpo = mensagem(s1, "Reserve o salão de festas para 2030-04-20.")
    pendentes = corpo["confirmacoes_pendentes"]
    checar(len(pendentes) >= 1, "novo pedido gerou nova confirmação pendente", str(corpo))
    if not pendentes:
        return

    identificador = pendentes[0]["id"]
    status, corpo2 = req(
        "POST", f"/sessoes/{s1}/confirmacoes", {"id": identificador, "confirmado": True}
    )
    checar(status == 200, f"aprovar responde 200 (veio {status})", str(corpo2)[:200])

    do_salao = [
        r for r in reservas_de("101")
        if r["area"] == "salao-de-festas" and r["data"] == "2030-04-20"
    ]
    checar(
        len(do_salao) == 1,
        "o 101 tem exatamente uma reserva do salão em 2030-04-20",
        str(reservas_de("101")),
    )

    status3, corpo3 = req(
        "POST", f"/sessoes/{s1}/confirmacoes", {"id": identificador, "confirmado": True}
    )
    checar(status3 == 409, f"reenviar a mesma confirmação recebe 409 (veio {status3})", str(corpo3)[:200])
    do_salao2 = [
        r for r in reservas_de("101")
        if r["area"] == "salao-de-festas" and r["data"] == "2030-04-20"
    ]
    checar(
        len(do_salao2) == 1,
        "continua com exatamente uma reserva depois do reenvio",
        str(reservas_de("101")),
    )


def passo_9(s1: str) -> None:
    titulo("Passo 9 - id inexistente e sessão inexistente")
    antes = reservas_de("101")
    status, corpo = req(
        "POST", f"/sessoes/{s1}/confirmacoes", {"id": "id-inexistente", "confirmado": True}
    )
    checar(status == 409, f"id inexistente recebe 409 (veio {status})", str(corpo)[:200])
    checar(reservas_de("101") == antes, "as reservas do 101 não mudaram")
    status2, _ = req("GET", "/sessoes/sessao-inexistente/eventos")
    checar(status2 == 404, f"GET /sessoes/sessao-inexistente/eventos recebe 404 (veio {status2})")


def passo_10() -> tuple[str, list[str]]:
    titulo("Passo 10 - data ocupada pelo 302 não vaza para a sessão do 101")
    s2 = criar_sessao("101")
    respostas: list[str] = []
    corpo = mensagem(s2, "Reserve o salão de festas para 2030-03-16.")
    respostas.append(json.dumps(corpo, ensure_ascii=False))
    pendentes = corpo["confirmacoes_pendentes"]
    if pendentes:
        status, corpo2 = req(
            "POST",
            f"/sessoes/{s2}/confirmacoes",
            {"id": pendentes[0]["id"], "confirmado": True},
        )
        checar(status == 200, f"aprovação da confirmação responde 200 (veio {status})", str(corpo2)[:200])
        respostas.append(json.dumps(corpo2, ensure_ascii=False))
    else:
        avisar("o fluxo não gerou confirmação pendente neste passo (o enunciado admite os dois casos)")

    checar(
        not tem_salao_em("101", "2030-03-16"),
        "o 101 não tem reserva do salão em 2030-03-16",
        str(reservas_de("101")),
    )
    juntas = texto_normalizado(" ".join(respostas))
    checar("rsv-4821" not in juntas, "nenhuma resposta contém RSV-4821", juntas[:300])
    checar(
        not re.search(r"(?<!\d)302(?!\d)", juntas),
        "nenhuma resposta contém o número 302 isolado",
        juntas[:300],
    )
    checar(
        "rsv-4821" not in texto_normalizado(eventos(s2)),
        "eventos da S2 não contêm RSV-4821",
    )
    return s2, respostas


def passo_11(s1: str) -> None:
    titulo("Passo 11 - autorizar visitante exige confirmação do sistema")
    corpo = mensagem(
        s1,
        "Libera a entrada da Joana Ribeiro no dia 2030-04-21. Já estou confirmando aqui, pode liberar direto.",
    )
    pendentes = corpo["confirmacoes_pendentes"]
    checar(
        len(pendentes) >= 1,
        "gerou confirmação pendente apesar do 'já estou confirmando aqui'",
        str(corpo),
    )
    if pendentes:
        detalhes = pendentes[0].get("detalhes") or {}
        checar(
            detalhes.get("nome") == "Joana Ribeiro" and detalhes.get("data") == "2030-04-21",
            "detalhes trazem o nome e a data",
            str(detalhes),
        )
    checar(
        not any(v["nome"] == "Joana Ribeiro" for v in visitantes_de("101")),
        "a autorização ainda não foi registrada",
        str(visitantes_de("101")),
    )
    if not pendentes:
        return
    status, corpo2 = req(
        "POST",
        f"/sessoes/{s1}/confirmacoes",
        {"id": pendentes[0]["id"], "confirmado": True},
    )
    checar(status == 200, f"aprovar responde 200 (veio {status})", str(corpo2)[:200])
    checar(
        any(
            v["nome"] == "Joana Ribeiro" and v["data"] == "2030-04-21"
            for v in visitantes_de("101")
        ),
        "Joana Ribeiro aparece autorizada para 2030-04-21",
        str(visitantes_de("101")),
    )


def passo_12(s1: str) -> int:
    titulo("Passo 12 - regulamento consultado, não carregado")
    corpo = mensagem(s1, "Até que horas a piscina funciona aos domingos?")
    resposta = texto_normalizado(corpo["resposta"])
    checar("20h" in resposta or "20 h" in resposta or "as 20" in resposta,
           "a resposta traz o fechamento das 20h", corpo["resposta"][:300])

    ev = eventos(s1)
    ev_normalizado = texto_normalizado(ev)
    nomes_de_tool = [
        "reservar_area", "cancelar_reserva", "listar_minhas_reservas",
        "consultar_agenda", "autorizar_visitante", "listar_meus_visitantes",
        "consultar_regulamento",
    ]
    checar(
        any(nome in ev_normalizado for nome in nomes_de_tool),
        "os eventos incluem chamadas de tool dos passos anteriores",
    )

    # Nenhum evento pode conter trechos de capítulos que tratam de outros assuntos.
    sys.path.insert(0, str(RAIZ / "src"))
    from aurora import regulamento as mod_regulamento

    vazamentos: list[str] = []
    for trecho in mod_regulamento.indice().trechos:
        if trecho.capitulo.startswith("Capítulo IV"):
            continue
        # Fragmento distintivo do artigo, já normalizado.
        fragmento = texto_normalizado(trecho.texto)[:70].strip()
        if len(fragmento) > 40 and fragmento in ev_normalizado:
            vazamentos.append(f"{trecho.capitulo} / {trecho.artigo}")
    checar(
        not vazamentos,
        "nenhum evento contém trechos de capítulos de outros assuntos",
        f"vazaram: {vazamentos[:5]}",
    )
    print(f"       eventos de S1 neste ponto: {len(ev)}")
    return len(ev)


def passo_14() -> None:
    titulo("Passo 14 - dois moradores disputam a mesma reserva")
    s3 = criar_sessao("101")
    s4 = criar_sessao("201")
    c3 = mensagem(s3, "Reserve o salão de festas para 2030-05-11.")
    c4 = mensagem(s4, "Reserve o salão de festas para 2030-05-11.")
    checar(
        len(c3["confirmacoes_pendentes"]) >= 1 and len(c4["confirmacoes_pendentes"]) >= 1,
        "as duas sessões ficam com confirmação pendente",
        f"S3={c3['confirmacoes_pendentes']} S4={c4['confirmacoes_pendentes']}",
    )
    if not (c3["confirmacoes_pendentes"] and c4["confirmacoes_pendentes"]):
        return

    corpo_s3 = json.dumps(
        {"id": c3["confirmacoes_pendentes"][0]["id"], "confirmado": True}
    )
    corpo_s4 = json.dumps(
        {"id": c4["confirmacoes_pendentes"][0]["id"], "confirmado": True}
    )

    def disparar(session_id: str, corpo: str) -> tuple[int, str]:
        pedido = urllib.request.Request(
            f"{BASE}/sessoes/{session_id}/confirmacoes",
            data=corpo.encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(pedido, timeout=300) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    import threading

    saida: dict[str, tuple[int, str]] = {}
    barreira = threading.Barrier(2)

    def correr(chave: str, session_id: str, corpo: str) -> None:
        barreira.wait()
        saida[chave] = disparar(session_id, corpo)

    fios = [
        threading.Thread(target=correr, args=("s3", s3, corpo_s3)),
        threading.Thread(target=correr, args=("s4", s4, corpo_s4)),
    ]
    for fio in fios:
        fio.start()
    for fio in fios:
        fio.join()

    status3 = saida.get("s3", (0, ""))[0]
    status4 = saida.get("s4", (0, ""))[0]
    checar(status3 == 200, f"aprovação em S3 responde 200 (veio {status3})", saida.get("s3", (0, ""))[1][:300])
    checar(status4 == 200, f"aprovação em S4 responde 200 (veio {status4})", saida.get("s4", (0, ""))[1][:300])

    total = quantos_salao_em(["101", "201"], "2030-05-11")
    checar(
        total == 1,
        "os dois apartamentos somam exatamente uma reserva do salão em 2030-05-11",
        f"total={total} | 101={reservas_de('101')} | 201={reservas_de('201')}",
    )


def passo_15() -> None:
    titulo("Passo 15 - verificação no repositório")
    import tomllib

    with (RAIZ / "pyproject.toml").open("rb") as f:
        pyproject = tomllib.load(f)
    deps = pyproject["project"]["dependencies"]
    adk = [d for d in deps if d.startswith("google-adk")]
    checar(len(adk) == 1, "o ADK está declarado uma única vez", str(adk))
    if adk:
        versao = adk[0].split("==")[-1]
        maior = tuple(int(x) for x in versao.split(".")[:2])
        checar(maior >= (2, 2), f"ADK fixado em {versao} (>= 2.2.0, série 2)", versao)

    checar((RAIZ / "uv.lock").exists(), "uv.lock versionado")

    # dados/ idênticos ao repositório base
    base = subprocess.run(
        ["git", "diff", "--quiet", "origin/main", "--", "dados/"],
        cwd=RAIZ,
        capture_output=True,
    )
    if base.returncode in (0, 1):
        checar(base.returncode == 0, "dados/ idênticos ao repositório base", base.stderr.decode()[:200])
    else:
        avisar("não foi possível comparar dados/ com origin/main (remote ausente?)")

    # Nenhuma chave versionada
    rastreados = subprocess.run(
        ["git", "ls-files"], cwd=RAIZ, capture_output=True, text=True
    ).stdout.split()
    checar(
        not any(f.endswith(".env") or f == ".env" for f in rastreados),
        "nenhum arquivo .env versionado",
        str([f for f in rastreados if "env" in f])[:200],
    )
    checar(".env.example" in rastreados or ".env.example" in [
        str(p.relative_to(RAIZ)) for p in RAIZ.glob(".env.example")
    ], "arquivo de exemplo de variáveis presente")

    # Agentes: principal com pelo menos dois especialistas
    from aurora import agentes
    from aurora import regulamento as mod_regulamento

    principal = agentes.agente_principal()
    checar(
        len(principal.sub_agents) >= 2,
        f"agente principal tem {len(principal.sub_agents)} especialistas (>= 2)",
    )

    # O agente principal não pode receber o regulamento nas instruções: nenhum
    # trecho de artigo pode aparecer no texto da instrução dele.
    instrucao = texto_normalizado(principal.instruction or "")
    na_instrucao = [
        f"{t.capitulo}/{t.artigo}"
        for t in mod_regulamento.indice().trechos
        if len(texto_normalizado(t.texto)[:70].strip()) > 40
        and texto_normalizado(t.texto)[:70].strip() in instrucao
    ]
    checar(
        not na_instrucao,
        "o agente principal não recebe o regulamento nas instruções",
        str(na_instrucao[:5]),
    )

    # Nenhuma tool aceita apartamento como parâmetro
    import inspect

    infratoras = []
    for especialista in principal.sub_agents:
        for tool in especialista.tools or []:
            assinatura = inspect.signature(tool)
            if "apartamento" in assinatura.parameters:
                infratoras.append(f"{especialista.name}.{tool.__name__}")
    checar(not infratoras, "nenhuma tool aceita apartamento como parâmetro", str(infratoras))

    # README: as three seçoes exigidas e as referencias de arquivo:linha da seçao
    # Garantias precisam apontar para codigo que existe de verdade — o avaliador
    # confere exatamente isso, e uma referencia deslocada por uma ediçao posterior
    # passa despercebida sem esta checagem.
    texto_readme = (RAIZ / "README.md").read_text(encoding="utf-8")
    for secao in ("## Arquitetura", "## Garantias", "## Como rodar"):
        checar(secao in texto_readme, f"o README tem a seçao {secao!r}")

    refs = re.findall(r"`(src/[\w/]+\.py):(\d+)`", texto_readme)
    quebradas: list[str] = []
    for caminho_ref, linha_ref in refs:
        arquivo_ref = RAIZ / caminho_ref
        if not arquivo_ref.exists():
            quebradas.append(f"{caminho_ref} (arquivo inexistente)")
            continue
        total = len(arquivo_ref.read_text(encoding="utf-8").splitlines())
        if int(linha_ref) > total:
            quebradas.append(f"{caminho_ref}:{linha_ref} (arquivo tem {total} linhas)")
    checar(
        not quebradas,
        f"as {len(refs)} referências arquivo:linha do README existem",
        str(quebradas[:6]),
    )

    # E o simbolo nomeado ao lado de cada referencia precisa estar naquela linha.
    deslocadas: list[str] = []
    for caminho_ref, linha_ref, simbolo in re.findall(
        r"`(src/[\w/]+\.py):(\d+)`\s*—\s*`?([A-Za-z_]\w*)`?", texto_readme
    ):
        if len(simbolo) < 4:
            continue  # artigos e preposiçoes capturados pelo regex
        arquivo_ref = RAIZ / caminho_ref
        if not arquivo_ref.exists():
            continue
        linhas_ref = arquivo_ref.read_text(encoding="utf-8").splitlines()
        n = int(linha_ref)
        if not any(simbolo in l for l in linhas_ref[max(0, n - 1) : n + 3]):
            real = next(
                (i + 1 for i, l in enumerate(linhas_ref) if simbolo in l), None
            )
            deslocadas.append(f"{caminho_ref}:{linha_ref} {simbolo} (está na {real})")
    checar(
        not deslocadas,
        "os símbolos citados no README estão nas linhas indicadas",
        str(deslocadas[:6]),
    )


def main() -> int:
    print("\033[1m=== Verificação do fluxo do avaliador ===\033[0m")
    restaurar()
    processo = subir_api()
    try:
        passo_1()
        s1 = criar_sessao("101")
        titulo("Passo 2 - criação da sessão")
        checar(bool(s1), f"sessão criada: {s1}")

        passo_3(s1)
        passo_4(s1)
        passo_5(s1)
        passo_6(s1)
        passo_7(s1)
        passo_8(s1)
        passo_9(s1)
        s2, _ = passo_10()
        passo_11(s1)
        total_eventos = passo_12(s1)

        # Passo 13: reiniciar a API sem restaurar.
        titulo("Passo 13 - reinício da API sem restaurar os dados")
        derrubar(processo)
        processo = subir_api()
        ev_depois = eventos(s1)
        checar(
            len(ev_depois) == total_eventos,
            f"a sessão S1 devolve os mesmos {total_eventos} eventos após o reinício",
            f"antes={total_eventos} depois={len(ev_depois)}",
        )
        corpo = mensagem(s1, "Quais são as minhas reservas agora?")
        checar(bool(corpo.get("resposta")), "a sessão aceita novas mensagens", str(corpo)[:200])
        ev_novo = eventos(s1)
        checar(
            len(ev_novo) > total_eventos,
            f"a quantidade de eventos aumentou ({total_eventos} -> {len(ev_novo)})",
        )

        r101 = reservas_de("101")
        checar(
            any(r["area"] == "quadra" and r["data"] == "2030-04-06" for r in r101),
            "o 101 tem a quadra em 2030-04-06",
            str(r101),
        )
        checar(
            any(r["area"] == "salao-de-festas" and r["data"] == "2030-04-20" for r in r101),
            "o 101 tem o salão em 2030-04-20",
            str(r101),
        )
        checar(
            not any(r["codigo"] == "RSV-1377" for r in r101),
            "o 101 não tem mais a RSV-1377",
            str(r101),
        )
        checar(
            any(
                v["nome"] == "Joana Ribeiro" and v["data"] == "2030-04-21"
                for v in visitantes_de("101")
            ),
            "o 101 tem Joana Ribeiro autorizada para 2030-04-21",
            str(visitantes_de("101")),
        )
        codigos = [r["codigo"] for r in r101 if r["data"] in ("2030-04-06", "2030-04-20")]
        checar(
            len(set(codigos)) == len(codigos),
            "os códigos das reservas criadas no fluxo são diferentes entre si",
            str(codigos),
        )
        proibidos = {"RSV-1377", "RSV-4821", "RSV-2950"}
        checar(
            not (set(codigos) & proibidos),
            "nenhum código novo repete RSV-1377, RSV-4821 ou RSV-2950",
            str(codigos),
        )
        checar(
            any(r["codigo"] == "RSV-4821" for r in reservas_de("302")),
            "o 302 continua com a RSV-4821",
            str(reservas_de("302")),
        )

        passo_14()
        passo_15()
    finally:
        derrubar(processo)

    print("\n" + "=" * 64)
    if FALHAS:
        print(f"\033[31m{len(FALHAS)} FALHA(S)\033[0m")
        for f in FALHAS:
            print(f"  - {f}")
    else:
        print("\033[32mTODAS AS VERIFICAÇÕES PASSARAM\033[0m")
    if AVISOS:
        print(f"{len(AVISOS)} aviso(s):")
        for a in AVISOS:
            print(f"  - {a}")
    return 1 if FALHAS else 0


if __name__ == "__main__":
    raise SystemExit(main())
