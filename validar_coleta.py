"""Teste de estabilidade da coleta: bate em todas as fontes repetidamente por um tempo fixo.

Cada fonte roda no seu próprio laço, em paralelo, até o prazo acabar. Em cada rodada mede
a conexão (DNS, TCP e TLS até o host) e depois executa o motor de coleta de verdade,
anotando tempo, quantidade de itens e erro. No fim, mostra por fonte a taxa de sucesso,
a latência e se o conjunto de editais se manteve estável entre as rodadas.

Rodar:  python validar_coleta.py                 (3 minutos, pausa de 15 s entre rodadas)
        python validar_coleta.py --segundos 60 --pausa 10 --json saida.json
Não toca no banco nem envia e-mail.
"""
import argparse
import json
import socket
import ssl
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from urllib.parse import urlparse

from app.services.scraper import ENGINES
from app.services.scraping.engine_estatico import CA_BUNDLE
from app.services.scraping.fontes import FONTES, FonteEdital

_impressao = threading.Lock()


def medir_conexao(url: str, timeout: float = 10.0) -> dict:
    """DNS, TCP e TLS até o host da fonte, em milissegundos (só IPv4, como os motores)."""
    host = urlparse(url).hostname
    r: dict = {"dns_ms": None, "tcp_ms": None, "tls_ms": None, "erro": None}
    try:
        t0 = time.perf_counter()
        ip = str(socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)[0][4][0])
        r["dns_ms"] = (time.perf_counter() - t0) * 1000

        t1 = time.perf_counter()
        bruto = socket.create_connection((ip, 443), timeout=timeout)
        r["tcp_ms"] = (time.perf_counter() - t1) * 1000

        contexto = ssl.create_default_context(cafile=CA_BUNDLE)
        t2 = time.perf_counter()
        with contexto.wrap_socket(bruto, server_hostname=host):
            r["tls_ms"] = (time.perf_counter() - t2) * 1000
    except ssl.SSLCertVerificationError as e:
        r["erro"] = f"TLS: {e.verify_message}"
    except Exception as e:
        r["erro"] = f"{type(e).__name__}: {str(e)[:80]}"
    return r


def laco_da_fonte(fonte: FonteEdital, prazo: float, pausa: float) -> list[dict]:
    coletar = ENGINES[fonte.engine]
    rodadas = []
    while time.time() < prazo:
        rodada = {"inicio": datetime.now().isoformat(timespec="seconds"),
                  "conexao": medir_conexao(fonte.url)}
        t0 = time.perf_counter()
        try:
            itens = coletar(fonte)
            rodada.update(ok=True, itens=len(itens), links=sorted({l for _, l in itens}), erro=None)
        except Exception as e:
            rodada.update(ok=False, itens=0, links=[], erro=f"{type(e).__name__}: {str(e)[:100]}")
        rodada["tempo_s"] = time.perf_counter() - t0
        rodadas.append(rodada)

        with _impressao:
            estado = f"{rodada['itens']:4} itens" if rodada["ok"] else f"FALHOU ({rodada['erro'][:50]})"
            print(f"  [{rodada['inicio'][11:]}] {fonte.nome[:44]:44} {rodada['tempo_s']:6.1f}s  {estado}",
                  flush=True)

        if time.time() + pausa >= prazo:
            break
        time.sleep(pausa)
    return rodadas


def _mediana(valores):
    valores = [v for v in valores if v is not None]
    return statistics.median(valores) if valores else None


def _fmt(v, casas=0):
    return "—" if v is None else f"{v:.{casas}f}"


def resumir(fonte: FonteEdital, rodadas: list[dict]) -> dict:
    sucessos = [r for r in rodadas if r["ok"]]
    tempos = sorted(r["tempo_s"] for r in rodadas)
    conjuntos = [set(r["links"]) for r in sucessos if r["links"]]
    # Estabilidade: interseção / união dos links entre todas as rodadas bem-sucedidas.
    # 1.0 = toda rodada trouxe exatamente os mesmos editais.
    estabilidade = (len(set.intersection(*conjuntos)) / len(set.union(*conjuntos))) if conjuntos else None
    erros_conexao = [r["conexao"]["erro"] for r in rodadas if r["conexao"]["erro"]]
    return {
        "fonte": fonte.nome,
        "universidade": fonte.universidade,
        "motor": fonte.engine,
        "rodadas": len(rodadas),
        "sucessos": len(sucessos),
        "taxa_sucesso": len(sucessos) / len(rodadas) if rodadas else 0,
        "itens_min": min((r["itens"] for r in sucessos), default=0),
        "itens_max": max((r["itens"] for r in sucessos), default=0),
        "estabilidade": estabilidade,
        "tempo_mediano_s": _mediana(tempos),
        "tempo_max_s": max(tempos) if tempos else None,
        "dns_ms": _mediana(r["conexao"]["dns_ms"] for r in rodadas),
        "tcp_ms": _mediana(r["conexao"]["tcp_ms"] for r in rodadas),
        "tls_ms": _mediana(r["conexao"]["tls_ms"] for r in rodadas),
        "erros_conexao": sorted(set(erros_conexao)),
        "erros_coleta": sorted({r["erro"] for r in rodadas if r["erro"]}),
        "links_unicos": len(set().union(*conjuntos)) if conjuntos else 0,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--segundos", type=int, default=180, help="duração do teste (padrão: 180)")
    parser.add_argument("--pausa", type=float, default=15, help="pausa entre rodadas da mesma fonte (padrão: 15)")
    parser.add_argument("--json", help="grava as rodadas e o resumo neste arquivo")
    args = parser.parse_args()

    inicio = time.time()
    prazo = inicio + args.segundos
    print(f"Coletando {len(FONTES)} fontes em paralelo por {args.segundos} s "
          f"(pausa de {args.pausa:.0f} s entre rodadas)...\n", flush=True)

    with ThreadPoolExecutor(max_workers=len(FONTES)) as pool:
        futuros = {f: pool.submit(laco_da_fonte, f, prazo, args.pausa) for f in FONTES}
        rodadas = {f: fut.result() for f, fut in futuros.items()}

    duracao = time.time() - inicio
    resumo = [resumir(f, rodadas[f]) for f in FONTES]

    print(f"\nDuração real: {duracao:.0f} s\n")
    print("| Fonte | Motor | Rodadas | Sucesso | Itens (mín–máx) | Estabilidade | Tempo med./máx (s) "
          "| DNS / TCP / TLS (ms) |")
    print("|---|---|---|---|---|---|---|---|")
    for r in resumo:
        itens = f"{r['itens_min']}" if r["itens_min"] == r["itens_max"] else f"{r['itens_min']}–{r['itens_max']}"
        estab = "—" if r["estabilidade"] is None else f"{r['estabilidade']:.0%}"
        print(f"| {r['fonte']} | {r['motor']} | {r['rodadas']} | {r['sucessos']}/{r['rodadas']} "
              f"| {itens} | {estab} | {_fmt(r['tempo_mediano_s'], 1)} / {_fmt(r['tempo_max_s'], 1)} "
              f"| {_fmt(r['dns_ms'])} / {_fmt(r['tcp_ms'])} / {_fmt(r['tls_ms'])} |")

    total_rodadas = sum(r["rodadas"] for r in resumo)
    total_ok = sum(r["sucessos"] for r in resumo)
    sempre_ok = sum(r["sucessos"] == r["rodadas"] for r in resumo)
    nunca_ok = [r["fonte"] for r in resumo if r["sucessos"] == 0]
    vazias = [r["fonte"] for r in resumo if r["sucessos"] and r["itens_max"] == 0]
    instaveis = [r["fonte"] for r in resumo if 0 < r["sucessos"] < r["rodadas"]]

    print(f"\nRodadas: {total_rodadas}; bem-sucedidas: {total_ok} ({total_ok / max(total_rodadas, 1):.1%})")
    print(f"Fontes 100% estáveis: {sempre_ok}/{len(resumo)}")
    print(f"Links únicos coletados: {sum(r['links_unicos'] for r in resumo)}")
    if instaveis:
        print(f"Falharam em parte das rodadas: {', '.join(instaveis)}")
    if nunca_ok:
        print(f"Falharam em todas as rodadas: {', '.join(nunca_ok)}")
    if vazias:
        print(f"Responderam, mas sem itens: {', '.join(vazias)}")

    erros = [(r["fonte"], e) for r in resumo for e in r["erros_coleta"] + r["erros_conexao"]]
    if erros:
        print("\nErros observados:")
        for fonte, erro in erros:
            print(f"  - {fonte}: {erro}")

    if args.json:
        with open(args.json, "w", encoding="utf-8") as saida:
            json.dump({
                "inicio": datetime.fromtimestamp(inicio).isoformat(timespec="seconds"),
                "duracao_s": duracao,
                "pausa_s": args.pausa,
                "resumo": resumo,
                "rodadas": {f.nome: [{k: v for k, v in r.items() if k != "links"} for r in rodadas[f]]
                            for f in FONTES},
            }, saida, ensure_ascii=False, indent=2)
        print(f"\nDetalhes em {args.json}")


if __name__ == "__main__":
    main()
