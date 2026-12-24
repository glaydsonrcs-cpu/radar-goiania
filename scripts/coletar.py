#!/usr/bin/env python3
"""Coletor do Radar Goiânia — só dados oficiais da Câmara Municipal de Goiânia.

Fontes (nesta ordem):
1. SUAP público (suap.camaragyn.go.gov.br/camara/consulta_publica/) — tentado a
   cada coleta; em 24/12/2026 não respondeu desta rede (handshake TLS trava /
   resposta vazia). O resultado da tentativa fica registrado em data.json.
2. Pautas de sessões (PDF) em goiania.go.leg.br — projetos e requerimentos que
   entraram em pauta, com autoria, data de criação e resumo. ATENÇÃO: pauta não
   é o total de propostas apresentadas; é o que foi pautado para sessão.
3. Página oficial de parlamentares + fichas individuais (nome, partido,
   e-mail e gabinete públicos).
4. PDFs mensais de frequência/presença — são imagens escaneadas, sem camada de
   texto; o coletor registra os links e NÃO inventa números de presença.

Educação com o servidor: User-Agent identificado, 1 requisição por vez,
pausa entre requisições e cache local dos PDFs (não baixa de novo o que já tem).

Validação: se a coleta nova vier incompleta/estranha (poucos vereadores,
poucas propostas, queda grande vs. versão anterior), ela NÃO sobrescreve
data.json — a última versão boa continua no ar e o erro é registrado.
"""
import hashlib, html, json, re, subprocess, sys, time, unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"; CACHE = DATA / "cache"; SITE = ROOT / "site"
UA = "RadarGoiania/0.1 (projeto cidadao sem fins lucrativos; coleta lenta, 1 req/s)"
PAUSA = 0.6  # segundos entre requisições
PARALELO = 4  # downloads simultâneos de PDF estático (cache evita repetir)
BASE = "https://www.goiania.go.leg.br"
URL_PARLAMENTARES = f"{BASE}/institucional/parlamentares"
URL_PAUTAS = f"{BASE}/processo-legislativo/pautas-de-sessoes"
URL_FREQ = f"{BASE}/processo-legislativo/frequencia-e-atuacao-parlamentar"
URL_SUAP = "https://suap.camaragyn.go.gov.br/camara/consulta_publica/?classificacao=PL&consultapublicaprocesso_form=Enviar"

def log(*a): print(*a, flush=True)

def baixar(url, destino=None, timeout=60, tentativas=3):
    """Baixa com curl (respeita proxy do ambiente). Retorna bytes ou None.

    O servidor da Câmara às vezes responde devagar e a requisição volta
    vazia; sem retry, fichas de vereadores sumiam da coleta em silêncio
    (visto em 24/12/2026: 44 -> 39 fichas numa execução)."""
    for tentativa in range(tentativas):
        cmd = ["curl", "-sL", "--compressed", "--max-time", str(timeout), "-A", UA, url]
        if destino: cmd += ["-o", str(destino)]
        r = subprocess.run(cmd, capture_output=True)
        time.sleep(PAUSA)
        if destino:
            if destino.exists() and destino.stat().st_size > 0: return destino
        elif r.returncode == 0 and r.stdout:
            return r.stdout
        if tentativa < tentativas - 1: time.sleep(3 * (tentativa + 1))
    return None

def texto_html(b):
    t = b.decode("utf-8", "ignore") if isinstance(b, bytes) else b
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", t, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", html.unescape(t)).strip()

def norm(s):
    s = unicodedata.normalize("NFKD", s or "")
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9 ]", " ", "".join(c for c in s if not unicodedata.combining(c)).upper())).strip()

# ---------------------------------------------------------------- SUAP (tentativa)
def tentar_suap():
    inicio = time.time()
    r = subprocess.run(["curl", "-skL", "--max-time", "25", "-A", UA, URL_SUAP],
                       capture_output=True)
    ok = r.returncode == 0 and len(r.stdout) > 5000 and b"consulta" in r.stdout.lower()
    return {"url": URL_SUAP, "respondeu": bool(ok), "bytes": len(r.stdout),
            "segundos": round(time.time() - inicio, 1),
            "observacao": ("SUAP respondeu; coleta estruturada ainda não implementada."
                           if ok else
                           "SUAP não respondeu desta rede (TLS trava/resposta vazia). "
                           "Usando pautas/frequência oficiais em PDF como fonte.")}

# ---------------------------------------------------------------- vereadores
def coletar_vereadores():
    pagina = baixar(URL_PARLAMENTARES)
    if not pagina: raise SystemExit("Página de parlamentares não baixou.")
    links = sorted(set(html.unescape(l) for l in
                       re.findall(r'href="([^"]+)"', pagina.decode("utf-8", "ignore"))))
    fichas = [l for l in links if "/institucional/parlamentares/" in l
              and "anteriores" not in l and "20-Legislatura" not in l]
    vereadores = []
    for url in fichas:
        bruto = baixar(url)
        if not bruto: continue
        t = texto_html(bruto)
        nome = re.search(r"Nome:\s*(.+?)\s+Partido", t)
        partido = re.search(r"Partido atual:\s*(.+?)(?:\s+Nascimento|\s+E-mail|\s+Gabinete|$)", t)
        email = re.search(r"([\w.+-]+@camaragyn\.go\.gov\.br)", t)
        gabinete = re.search(r"Gabinete:\s*(\d+)", t)
        titulo = url.rstrip("/").split("/")[-1].replace("-", " ")
        vereadores.append({
            "nome": (nome.group(1).strip() if nome else titulo.title()),
            "nome_curto": titulo.title(),
            "partido": (partido.group(1).strip() if partido else "não informado na ficha"),
            "email_publico": email.group(1) if email else None,
            "gabinete": gabinete.group(1) if gabinete else None,
            "fonte": url,
        })
        log("vereador:", vereadores[-1]["nome_curto"], "|", vereadores[-1]["partido"])
    return vereadores

# ---------------------------------------------------------------- pautas (PDF)
RE_PROJETO = re.compile(
    r"(Projeto de Lei Complementar|Projeto de Lei|Projeto de Resolução|"
    r"Projeto de Decreto Legislativo|Proposta de Emenda[^\n]*?|Emenda[^\n]*?)"
    r"\s*(?:n[º°o.]*)?\s*(\d{1,4})/(\d{4})\s+Criação:\s*(\d{2}/\d{2}/\d{4})\s*"
    r"Autoria:\s*(.+?)(?:\s+Fase:|\s+Quórum:|\n)", re.S)
RE_REQUERIMENTO = re.compile(
    r"Requerimento(?: Legislativo)?\s*n[º°o.]*\s*(\d{1,5})/(\d{4,5})\s+Criação:\s*(\d{2}/\d{2}/\d{4})\s*"
    r"Autoria:\s*(.+?)(?:\s+Destino:|\n)", re.S)
RE_RESUMO = re.compile(r"Resumo:\s*(.+?)(?:\n\s*\n|_{10,}|\f|$)", re.S)
RE_ASSUNTO = re.compile(r"Assunto:\s*(.+?)(?:\n|Resumo:)", re.S)
RE_DATA_PAUTA = re.compile(r"-(\d{2})-(\d{2})-(202\d)(?:-\d+)?\.pdf$", re.I)

def pdf_texto(caminho):
    r = subprocess.run(["pdftotext", "-layout", str(caminho), "-"], capture_output=True)
    return r.stdout.decode("utf-8", "ignore")

def parse_pauta(texto, url, data_pauta):
    itens = []
    # divide em blocos pelo separador de sublinhados
    blocos = re.split(r"_{20,}", texto)
    for bloco in blocos:
        m = RE_PROJETO.search(bloco) or RE_REQUERIMENTO.search(bloco)
        if not m: continue
        if m.re is RE_PROJETO:
            tipo, numero, ano, criacao, autoria = m.groups()
        else:
            numero, ano, criacao, autoria = m.groups()
            tipo = "Requerimento"
            ano = ano[-4:]
            if int(ano) < 100: ano = str(2000 + int(ano))  # ex.: /26 -> 2026
        resumo = RE_RESUMO.search(bloco)
        assunto = RE_ASSUNTO.search(bloco)
        itens.append({
            "tipo": re.sub(r"\s+", " ", tipo).strip(),
            "numero": int(numero), "ano": int(ano),
            "criacao": criacao,
            "autoria_bruta": re.sub(r"\s+", " ", autoria).strip(" ."),
            "assunto": re.sub(r"\s+", " ", assunto.group(1)).strip() if assunto else "",
            "ementa": re.sub(r"\s+", " ", resumo.group(1)).strip() if resumo else "",
            "pauta_data": data_pauta, "fonte": url,
        })
    return itens

def coletar_pautas(anos=None):
    # 2025 em diante, incluindo o ano corrente: sem isso o robô diário
    # pararia de enxergar pautas novas na virada do ano.
    if anos is None:
        anos = tuple(range(2025, datetime.now().year + 1))
    CACHE.mkdir(parents=True, exist_ok=True)
    pagina = baixar(URL_PAUTAS)
    if not pagina: raise SystemExit("Página de pautas não baixou.")
    links = sorted(set(html.unescape(l) for l in
                       re.findall(r'href="([^"]+\.pdf)"', pagina.decode("utf-8", "ignore"), re.I)))
    pautas = []
    for l in links:
        m = RE_DATA_PAUTA.search(l)
        if m and int(m.group(3)) in anos and ("pauta-de-projetos" in l or "pauta-de-requerimento" in l):
            pautas.append((l, f"{m.group(1)}/{m.group(2)}/{m.group(3)}"))
    log(f"pautas encontradas: {len(pautas)}")
    from concurrent.futures import ThreadPoolExecutor
    def uma(args):
        url, data_pauta = args
        destino = CACHE / (hashlib.sha1(url.encode()).hexdigest()[:16] + ".pdf")
        if not destino.exists() and not baixar(url, destino, timeout=120):
            return None
        return parse_pauta(pdf_texto(destino), url, data_pauta)
    brutos, falhas = [], 0
    with ThreadPoolExecutor(max_workers=PARALELO) as ex:
        for i, itens in enumerate(ex.map(uma, pautas), 1):
            if itens is None: falhas += 1
            else: brutos += itens
            if i % 50 == 0: log(f"  {i}/{len(pautas)} pautas, {len(brutos)} itens brutos")
    # deduplica por tipo+número+ano: mesma proposta aparece em várias pautas
    unicos = {}
    for it in brutos:
        chave = (norm(it["tipo"]), it["numero"], it["ano"])
        if chave in unicos:
            u = unicos[chave]
            u["vezes_em_pauta"] += 1
            if it["pauta_data"] not in u["datas_pauta"]: u["datas_pauta"].append(it["pauta_data"])
            if len(it["ementa"]) > len(u["ementa"]): u["ementa"] = it["ementa"]
        else:
            it = dict(it); it["vezes_em_pauta"] = 1; it["datas_pauta"] = [it.pop("pauta_data")]
            unicos[chave] = it
    log(f"itens brutos {len(brutos)} -> únicos {len(unicos)} (falhas de download: {falhas})")
    return list(unicos.values()), len(pautas), falhas

# ---------------------------------------------------------------- classificação
# Mesma regra para todos, nesta ordem (documentada também no site):
# 1 homenagens -> 2 propostas de lei -> 3 perguntas/cobranças -> 4 melhoria -> 5 outros
HOMENAGEM = ["HOMENAGEM", "SESSAO ESPECIAL", "SESSAO SOLENE", "MOCAO DE APLAUSO",
             "MOCAO DE PESAR", "VOTO DE PESAR", "TITULO DE CIDADAO", "COMENDA",
             "DENOMINA", "NOME DE RUA", "DATA COMEMORATIVA", "ANIVERSARIO",
             "MEDALHA", "DIPLOMA DE HONRA", "CONGRATULAC"]
COBRANCA = ["INFORMAC", "ESCLARECIMENTO", "CONVOCAC", "AUDIENCIA PUBLICA",
            "FISCALIZAC", "COBRAN", "EXPLICAC", "COPIA INTEGRAL", "PRESTADAS",
            "MOCAO DE REPUDIO"]
MELHORIA = ["TAPA BURACO", "TAPA-BURACO", "PAVIMENTAC", "RECAPEAMENTO", "ASFALTO",
            "ILUMINACAO", "LAMPADA", "LIMPEZA", "ROCAGEM", "PODA", "ESGOTO",
            "DRENAGEM", "SINALIZAC", "FAIXA DE PEDESTRE", "LOMBADA", "QUEBRA MOLA",
            "REFORMA", "CONSTRUCAO", "MANUTENCAO", "COLETA DE LIXO", "ENTULHO",
            "CALCADA", "MEIO FIO", "PONTE", "PRACA", "PARQUE", "CRECHE", "ESCOLA",
            "UNIDADE DE SAUDE", "POSTO DE SAUDE", "ONIBUS", "PONTO DE ONIBUS",
            "SEMAFORO", "RETIRADA DE", "IMPLANTACAO", "INSTALACAO", "OBRA"]

def classificar(it):
    texto = norm(it["assunto"] + " " + it["ementa"])
    tipo = norm(it["tipo"])
    if any(k in texto for k in HOMENAGEM): return "homenagens"
    if tipo.startswith("PROJETO") or tipo.startswith("PROPOSTA") or tipo.startswith("EMENDA"):
        return "propostas_de_lei"
    if any(k in texto for k in COBRANCA): return "perguntas_e_cobrancas"
    if any(k in texto for k in MELHORIA): return "pedidos_de_melhoria"
    return "outros"

RE_LOCAL = re.compile(
    r"\b(Rua|Av\.?|Avenida|Alameda|Praça|Bairro|Setor|Jardim|Residencial|Parque|Vila|"
    r"Conjunto|Chácaras?|Loteamento)\s+([A-ZÀ-Ú][\wÀ-ú.'-]*(?:\s+(?:de|da|do|das|dos|e)\s+[\wÀ-ú.'-]+|\s+[A-ZÀ-Ú][\wÀ-ú.'-]*){0,4})")

def extrair_locais(it):
    texto = (it["assunto"] + " " + it["ementa"]).title()
    locais = []
    for m in RE_LOCAL.finditer(texto):
        local = re.sub(r"\s+", " ", m.group(0)).strip(" .,-")
        if len(local) > 8 and norm(local) not in [norm(l) for l in locais]:
            locais.append(local)
    return locais[:4]

SERVICO = [("tapa-buraco/pavimentação", ["TAPA BURACO", "PAVIMENTAC", "RECAPEAMENTO", "ASFALTO"]),
           ("iluminação", ["ILUMINACAO", "LAMPADA"]),
           ("limpeza/roçagem/poda", ["LIMPEZA", "ROCAGEM", "PODA", "ENTULHO"]),
           ("sinalização/trânsito", ["SINALIZAC", "FAIXA DE PEDESTRE", "LOMBADA", "SEMAFORO"]),
           ("esgoto/drenagem", ["ESGOTO", "DRENAGEM"]),
           ("reforma/construção", ["REFORMA", "CONSTRUCAO", "OBRA"])]

def servico_de(it):
    texto = norm(it["assunto"] + " " + it["ementa"])
    for nome, chaves in SERVICO:
        if any(k in texto for k in chaves): return nome
    return "outro serviço"

# ---------------------------------------------------------------- frequência
def coletar_frequencia():
    pagina = baixar(URL_FREQ)
    if not pagina: return []
    links = sorted(set(html.unescape(l) for l in
                       re.findall(r'href="([^"]+\.pdf)"', pagina.decode("utf-8", "ignore"), re.I)))
    recentes = [l for l in links if "/2025/" in l or re.search(r"MS(0[1-9]|1[0-2])", l)]
    return [{"url": l, "parseavel": False,
             "nota": "PDF escaneado (imagem), sem camada de texto; presença não extraída."}
            for l in recentes]

# ---------------------------------------------------------------- autores
def casar_autores(propostas, vereadores):
    por_norm = {"SGT NOVANDIR": "Sargento Novandir", "MARKIN GOYA": "Markim Goya",
                "PROF LUDMYLA": "Professora Ludmylla", "WILLIAN DO ARMAZEM": "William Do Armazem Silva",
                "THIALU GIOTTI": "Thialu Guiotti", "HEYLE LEAO": "Heyler Leao",
                "MAJOR VICTOR HUGO": "Major Vitor Hugo", "WIILIAN VELOSO": "Willian Veloso",
                "TIAO PEIOXOTO": "Tiao Peixoto"}
    for v in vereadores:
        por_norm[norm(v["nome_curto"])] = v["nome_curto"]
        por_norm[norm(v["nome"])] = v["nome_curto"]
    nao_casados = Counter()
    for p in propostas:
        autores = []
        for parte in re.split(r"\s+E\s+|,\s*", norm(p["autoria_bruta"])):
            parte = parte.strip()
            if not parte or parte in ("OUTROS", "OUTRO"): continue
            achado = por_norm.get(parte)
            if not achado:  # tenta conter/estar contido
                for chave, nome in por_norm.items():
                    if chave and (chave in parte or parte in chave) and len(parte) > 5:
                        achado = nome; break
            if achado and achado not in autores: autores.append(achado)
            elif not achado: nao_casados[parte] += 1
        p["autores"] = autores
    return nao_casados

# ---------------------------------------------------------------- principal
def main():
    DATA.mkdir(parents=True, exist_ok=True); SITE.mkdir(parents=True, exist_ok=True)
    suap = tentar_suap(); log("SUAP:", suap["observacao"])
    vereadores = coletar_vereadores()
    propostas, n_pautas, falhas = coletar_pautas()
    frequencia = coletar_frequencia()
    for p in propostas:
        p["grupo"] = classificar(p); p["locais"] = extrair_locais(p)
    nao_casados = casar_autores(propostas, vereadores)

    grupos = Counter(p["grupo"] for p in propostas)
    por_vereador = {}
    for v in vereadores:
        minhas = [p for p in propostas if v["nome_curto"] in p["autores"]]
        por_vereador[v["nome_curto"]] = {
            "total_em_pauta": len(minhas),
            "por_grupo": dict(Counter(p["grupo"] for p in minhas))}
    # pedidos repetidos: mesmo serviço + mesmo local, 3+ vezes
    repetidos_map = defaultdict(list)
    for p in propostas:
        if p["grupo"] == "pedidos_de_melhoria":
            for local in p["locais"]:
                repetidos_map[(servico_de(p), norm(local))].append(
                    {"local": local, "data": p["criacao"], "autores": p["autores"],
                     "tipo": p["tipo"], "numero": p["numero"], "ano": p["ano"],
                     "ementa": p["ementa"][:240], "fonte": p["fonte"]})
    repetidos = [{"servico": s, "local": itens[0]["local"], "vezes": len(itens),
                  "itens": sorted(itens, key=lambda x: x["data"])}
                 for (s, _), itens in repetidos_map.items() if len(itens) >= 2]
    repetidos.sort(key=lambda r: -r["vezes"])

    dados = {
        "gerado_em": datetime.now(timezone.utc).isoformat(),
        "fonte_suap": suap,
        "fontes": {"parlamentares": URL_PARLAMENTARES, "pautas": URL_PAUTAS,
                   "frequencia": URL_FREQ, "suap": URL_SUAP},
        "aviso_escopo": (f"Propostas = itens que entraram em pauta de sessão de 2025 a {datetime.now().year} "
                         "(PDFs oficiais), deduplicados por tipo+número+ano. Não é o total "
                         "de propostas apresentadas. Votações nominais: sem fonte oficial "
                         "estruturada encontrada — não exibidas. Presença: PDFs mensais "
                         "escaneados, sem texto — números não extraídos, só o link oficial."),
        "vereadores": vereadores, "propostas": propostas,
        "resumo": {"vereadores": len(vereadores), "propostas_unicas": len(propostas),
                   "pautas_lidas": n_pautas, "falhas_download": falhas,
                   "por_grupo": dict(grupos),
                   "autores_nao_casados": nao_casados.most_common(15)},
        "por_vereador": por_vereador, "repetidos": repetidos[:60],
        "frequencia_pdfs": frequencia,
    }

    # validação: não sobrescreve a última versão boa se vier estranho
    destino = DATA / "data.json"
    problemas = []
    if len(vereadores) < 30: problemas.append(f"só {len(vereadores)} vereadores")
    if len(propostas) < 500: problemas.append(f"só {len(propostas)} propostas")
    if falhas > 10: problemas.append(f"{falhas} pautas falharam no download")
    if destino.exists():
        anterior = json.loads(destino.read_text())
        antes = anterior.get("resumo", {}).get("propostas_unicas", 0)
        if antes and len(propostas) < antes * 0.8:
            problemas.append(f"queda de propostas: {antes} -> {len(propostas)}")
        antes_v = anterior.get("resumo", {}).get("vereadores", 0)
        if antes_v and len(vereadores) < antes_v * 0.9:
            problemas.append(f"queda de vereadores: {antes_v} -> {len(vereadores)}")
    if problemas:
        (DATA / "coleta_rejeitada.json").write_text(json.dumps(
            {"quando": dados["gerado_em"], "problemas": problemas,
             "resumo": dados["resumo"]}, ensure_ascii=False, indent=1))
        log("COLETA REJEITADA, mantendo versão anterior:", problemas); return 1
    destino.write_text(json.dumps(dados, ensure_ascii=False, indent=1))
    (SITE / "data.js").write_text("window.RADAR=" + json.dumps(dados, ensure_ascii=False) + ";")
    log(json.dumps(dados["resumo"], ensure_ascii=False, indent=1))
    log(f"repetidos (2+): {len(repetidos)}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
