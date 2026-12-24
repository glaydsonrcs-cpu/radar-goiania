#!/usr/bin/env python3
"""Sonda do SUAP público da Câmara de Goiânia (investigação, não coleta).

Roda no GitHub Actions porque o SUAP não responde de algumas redes.
Objetivo: descobrir como a consulta pública funciona (formulário, campos,
paginação, formato dos resultados) para depois implementar a coleta
estruturada no coletar.py. Salva amostras em sonda/ e imprime um resumo
no log. Coleta lenta e identificada, poucas requisições.
"""
import html, re, subprocess, time
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parent.parent
SAIDA = ROOT / "sonda"; SAIDA.mkdir(exist_ok=True)
UA = "RadarGoiania/0.1 (projeto cidadao sem fins lucrativos; sonda de consulta publica)"
BASE = "https://suap.camaragyn.go.gov.br/camara/consulta_publica/"

def baixar(url):
    r = subprocess.run(["curl", "-skL", "--compressed", "--max-time", "60",
                        "-A", UA, "-w", "\n%{http_code} %{size_download} %{time_total}", url],
                       capture_output=True)
    time.sleep(1.5)
    corpo, _, meta = r.stdout.rpartition(b"\n")
    print(f"GET {url}\n  -> {meta.decode(errors='ignore')} (curl rc={r.returncode})", flush=True)
    return corpo.decode("utf-8", "ignore") if corpo else ""

def resumir(nome, pagina):
    (SAIDA / f"{nome}.html").write_text(pagina, encoding="utf-8")
    titulo = re.search(r"<title>(.*?)</title>", pagina, re.S | re.I)
    print(f"[{nome}] título: {html.unescape(titulo.group(1)).strip() if titulo else '?'}")
    for m in re.finditer(r'<form[^>]*?(?:action="([^"]*)")?[^>]*?(?:method="([^"]*)")?', pagina, re.I):
        print(f"[{nome}] form action={m.group(1)} method={m.group(2)}")
    campos = re.findall(r'<(?:input|select|textarea)[^>]*name="([^"]+)"', pagina, re.I)
    print(f"[{nome}] campos: {sorted(set(campos))}")
    for sel in re.finditer(r'<select[^>]*name="([^"]+)"[^>]*>(.*?)</select>', pagina, re.S | re.I):
        opcoes = re.findall(r'<option[^>]*value="([^"]*)"[^>]*>([^<]*)', sel.group(2))
        print(f"[{nome}] select {sel.group(1)}: {[(v, t.strip()[:40]) for v, t in opcoes[:25]]}")
    links = sorted(set(re.findall(r'href="([^"]*(?:processo|consulta)[^"]*)"', pagina, re.I)))
    print(f"[{nome}] links processo/consulta ({len(links)}): {links[:10]}")
    texto = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", pagina))).strip()
    print(f"[{nome}] texto ({len(texto)} chars): {texto[:2500]}")
    print(flush=True)
    return texto

# 0) Diagnóstico do certificado (curl rc=60 na primeira sonda: verificação SSL falhou)
print("== certificado ==", flush=True)
r = subprocess.run("echo | openssl s_client -connect suap.camaragyn.go.gov.br:443 "
                   "-servername suap.camaragyn.go.gov.br 2>/dev/null | "
                   "openssl x509 -noout -subject -issuer -dates -ext subjectAltName,authorityInfoAccess 2>/dev/null; "
                   "echo | openssl s_client -connect suap.camaragyn.go.gov.br:443 "
                   "-servername suap.camaragyn.go.gov.br 2>&1 | grep -E 'Verify return code|verify error|depth='",
                   shell=True, capture_output=True, text=True)
print(r.stdout, r.stderr, flush=True)
print("== consultas (curl -k só na sonda, para ver o conteúdo apesar do certificado) ==", flush=True)

# 1) Página inicial da consulta (sem filtro)
resumir("01-inicial", baixar(BASE))

# 2) Paginação, outro ano, filtros e página de detalhe
def consulta(nome, **params):
    params["consultapublicaprocesso_form"] = "Enviar"
    return resumir(nome, baixar(f"{BASE}?{urlencode(params)}"))

consulta("04-PL-2026-p2", classificacao="PL", ano="2026", page="2")
consulta("04-PL-2025", classificacao="PL", ano="2025")
consulta("04-PL-2026-assunto", classificacao="PL", ano="2026", assunto="recapeamento")
consulta("04-PL-2026-autor", classificacao="PL", ano="2026", interessado="Igor Franco")
detalhe = baixar("https://suap.camaragyn.go.gov.br/processo_eletronico/visualizar_processo/11dc8d47-cc9b-4dfe-9f53-2cf7e5952f57/")
resumir("04-detalhe", detalhe)

# 3) Validar TLS com a intermediária oficial (AIA) em vez de -k
print("== TLS com intermediária ==", flush=True)
r = subprocess.run(
    "curl -s http://yr1.i.lencr.org/ -o /tmp/yr1.der && "
    "openssl x509 -inform DER -in /tmp/yr1.der -out /tmp/yr1.pem && "
    "cat /etc/ssl/certs/ca-certificates.crt /tmp/yr1.pem > /tmp/ca-bundle.pem && "
    "curl -s --cacert /tmp/ca-bundle.pem -o /dev/null -w 'com intermediária: %{http_code}\n' "
    "https://suap.camaragyn.go.gov.br/camara/consulta_publica/ ; "
    "openssl x509 -in /tmp/yr1.pem -noout -subject -issuer -dates",
    shell=True, capture_output=True, text=True)
print(r.stdout, r.stderr, flush=True)

print("Sonda concluída. Amostras em sonda/ (artefato do workflow).")
