"""Confere o app publicado no Streamlit Community Cloud (issue #138, spec.md §9.4 e §9.5).

Abre a raiz num navegador headless, acorda o app se ele estiver hibernado e visita as 7 páginas. Sai com
código 1 se alguma mostrar uma exceção do Streamlit ou não mostrar o próprio título, que é o que acontece
numa página em branco, fora do menu ou sem banco.

Uso: ``python -m src.conferir_app [--url http://localhost:8501]``. Precisa do Playwright, que não está nos
``requirements*.txt``: só o ``conferir_app.yml`` o instala, e o Streamlit Cloud instalaria à toa.
"""

import argparse
import sys
import time

URL_APP = "https://expansion-radar.streamlit.app"

# Caminho na URL pública -> título (st.title) da página. Um teste confere com src/app/.
PAGINAS = {
    "": "Radar Expansão",
    "Ranking": "Ranking de expansão",
    "Mercado_da_UF": "Mercado da UF",
    "Municipios": "Municípios",
    "Brasil_por_Regiao": "Brasil por região",
    "Termometro": "Termômetro econômico",
    "Status": "Status do pipeline",
}

BOTAO_ACORDAR = "get this app back up"  # "Yes, get this app back up!", só na raiz de um app hibernado
SEGUNDOS_ACORDAR = 300
SEGUNDOS_PAGINA = 60
TENTATIVAS = 2  # a segunda cobre falha passageira; o erro da #108 não some sozinho
SEGUNDOS_ENTRE_TENTATIVAS = 20
TAMANHO_MAX_TEXTO = 600

# Lido de uma vez só, para título e exceção serem do mesmo instante. No Cloud o app fica num iframe.
JS_LER_TELA = """() => {
    const app = document.querySelector('[data-testid="stApp"]');
    if (!app) return null;
    const textos = (seletor) => [...app.querySelectorAll(seletor)].map((e) => e.innerText.trim());
    return {
        pronto: app.dataset.testConnectionState === 'CONNECTED' && app.dataset.testScriptState === 'notRunning',
        titulos: textos('[data-testid="stMain"] h1'),
        excecoes: textos('[data-testid="stException"]'),
        texto: textos('[data-testid="stMain"]').join(' '),
    };
}"""


def diagnosticar(titulo: str, tela: dict | None) -> str | None:
    """O problema da página, ou ``None`` se ela está certa. ``tela`` é o retorno de ``JS_LER_TELA``."""
    if tela is None:
        return "o app não carregou"
    if tela["excecoes"]:
        return f"exceção na tela: {tela['excecoes'][0][:TAMANHO_MAX_TEXTO]}"
    if titulo not in tela["titulos"]:
        return f"sem o título {titulo!r}; na tela: {tela['texto'][:TAMANHO_MAX_TEXTO] or '(vazia)'}"
    if not tela["pronto"]:
        return f"ainda carregando depois de {SEGUNDOS_PAGINA} s"
    return None


def ler_tela(pagina) -> dict | None:
    from playwright.sync_api import Error

    for frame in pagina.frames:
        try:
            tela = frame.evaluate(JS_LER_TELA)
        except Error:  # o frame foi trocado no meio da leitura: a próxima volta lê o novo
            continue
        if tela is not None:
            return tela
    return None


def acordar_app(pagina, url: str) -> bool:
    """Espera o app responder na raiz, clicando no botão se ele estiver hibernado. ``False`` = não respondeu."""
    pagina.goto(url, wait_until="domcontentloaded")
    botao = pagina.get_by_role("button", name=BOTAO_ACORDAR)
    limite = time.monotonic() + SEGUNDOS_ACORDAR
    clicou = False
    while time.monotonic() < limite:
        if ler_tela(pagina) is not None:
            return True
        if not clicou and botao.count():
            print("App hibernado: acordando", flush=True)
            botao.first.click()
            clicou = True
        pagina.wait_for_timeout(1000)
    return False


def conferir_pagina(pagina, url: str, titulo: str) -> str | None:
    """Abre a URL e espera o script terminar. Só aceita duas leituras seguidas com o mesmo resultado final,
    porque o Streamlit também fica ``notRunning`` por um instante antes de começar."""
    pagina.goto(url, wait_until="domcontentloaded")
    limite = time.monotonic() + SEGUNDOS_PAGINA
    tela, estaveis = None, 0
    while time.monotonic() < limite:
        pagina.wait_for_timeout(1000)
        tela = ler_tela(pagina)
        conclusiva = tela is not None and tela["pronto"] and (tela["excecoes"] or titulo in tela["titulos"])
        estaveis = estaveis + 1 if conclusiva else 0
        if estaveis == 2:
            break
    return diagnosticar(titulo, tela)


def conferir_app(url: str) -> dict[str, str]:
    """Visita todas as páginas, mesmo depois de uma falhar. Devolve ``{página: problema}``."""
    from playwright.sync_api import Error, sync_playwright

    url = url.rstrip("/")
    problemas = {}
    with sync_playwright() as playwright:
        navegador = playwright.chromium.launch()
        pagina = navegador.new_page()
        try:
            problema = None if acordar_app(pagina, url) else f"o app não respondeu em {SEGUNDOS_ACORDAR} s"
        except Error as erro:
            problema = f"a raiz não abriu: {erro}"
        if problema is not None:  # sem o app, visitar as páginas só gastaria tempo
            print(problema, flush=True)
            return dict.fromkeys((caminho or "Início" for caminho in PAGINAS), problema)
        for caminho, titulo in PAGINAS.items():
            nome = caminho or "Início"
            for tentativa in range(1, TENTATIVAS + 1):
                try:
                    problema = conferir_pagina(pagina, f"{url}/{caminho}", titulo)
                except Error as erro:  # rede, DNS, timeout do navegador
                    problema = f"não abriu: {erro}"
                print(f"{nome} (tentativa {tentativa}): {problema or 'ok'}", flush=True)
                if problema is None:
                    break
                if tentativa < TENTATIVAS:
                    pagina.wait_for_timeout(SEGUNDOS_ENTRE_TENTATIVAS * 1000)
            if problema is not None:
                problemas[nome] = problema
        navegador.close()
    return problemas


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Confere as páginas do app publicado.")
    parser.add_argument("--url", default=URL_APP, help="raiz do app (padrão: o app publicado)")
    url = parser.parse_args(argv).url
    problemas = conferir_app(url)
    if not problemas:
        print(f"As {len(PAGINAS)} páginas de {url} abriram sem erro.")
        return 0
    print(f"{len(problemas)} de {len(PAGINAS)} páginas com problema em {url}: {', '.join(problemas)}.")
    print("AttributeError ou ImportError de um módulo de src/ depois de um push: recrie o app (spec §9.5, item 6).")
    return 1


if __name__ == "__main__":
    sys.exit(main())
