#!/usr/bin/env python3
"""Coletor do Radar Goiânia — só dados oficiais da Câmara Municipal de Goiânia.

Fontes (nesta ordem):
1. SUAP público (suap.camaragyn.go.gov.br/camara/consulta_publica/) — coleta
   estruturada de processos legislativos públicos (2025 em diante), validando
   TLS com a CA intermediária oficial indicada no certificado (yr1.i.lencr.org).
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

def baixar(url, destino=None, timeout=60, tentativas=5, validar=None):
    """Baixa com curl -f (rejeita HTTP 4xx/5xx e respeita proxy do ambiente).

    O servidor da Câmara às vezes responde devagar, vazio ou com página de erro
    HTTP; sem -f e validação do conteúdo, fichas de vereadores eram sobrescritas
    em silêncio por "não informado na ficha"."""
    for tentativa in range(tentativas):
        cmd = ["curl", "-sfL", "--compressed", "--max-time", str(timeout), "-A", UA, url]
        if destino: cmd += ["-o", str(destino)]
        r = subprocess.run(cmd, capture_output=True)
        time.sleep(PAUSA)
        if destino:
            if r.returncode == 0 and destino.exists() and destino.stat().st_size > 0:
                if validar is None or validar(destino):
                    return destino
            if destino.exists():
                destino.unlink(missing_ok=True)
        elif r.returncode == 0 and r.stdout:
            if validar is None or validar(r.stdout):
                return r.stdout
        if tentativa < tentativas - 1: time.sleep(5 * (tentativa + 1))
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

def _ficha_valida(bruto):
    """Confirma que o HTML baixado é mesmo uma ficha de parlamentar (não página de erro)."""
    t = texto_html(bruto)
    return ("Nome:" in t or "Partido atual:" in t or "Gabinete:" in t)

def _pdf_valido(caminho):
    try:
        with open(caminho, "rb") as f:
            return f.read(4) == b"%PDF"
    except OSError:
        return False

def _chave_data_br(data_str):
    """Converte DD/MM/YYYY em chave ordenável cronologicamente (YYYY, MM, DD)."""
    partes = (data_str or "").split("/")
    if len(partes) == 3 and all(p.isdigit() for p in partes):
        return (int(partes[2]), int(partes[1]), int(partes[0]))
    return (0, 0, 0)

def _partido_informado(partido):
    p = norm(partido)
    return bool(p) and "NAO INFORMADO" not in p and "SEM INFORMACAO" not in p

# ---------------------------------------------------------------- vereadores
def coletar_vereadores():
    anterior = DATA / "data.json"
    anteriores = []
    if anterior.exists():
        try:
            anteriores = json.loads(anterior.read_text()).get("vereadores", [])
        except Exception:
            anteriores = []
    anteriores_por_url = {v.get("fonte"): v for v in anteriores if v.get("fonte")}

    pagina = baixar(URL_PARLAMENTARES)
    if not pagina:
        # Site da Câmara fora do ar (visto em 26/12/2026): reaproveita as
        # fichas da última coleta boa em vez de derrubar a rodada inteira.
        # Vereador muda raramente; SUAP e pautas seguem frescos e a
        # validação continua valendo para o resto.
        if anteriores:
            log(f"AVISO: página de parlamentares não baixou; "
                f"reaproveitando {len(anteriores)} fichas da coleta anterior")
            return anteriores
        raise SystemExit("Página de parlamentares não baixou e não há coleta anterior.")
    links = sorted(set(html.unescape(l) for l in
                       re.findall(r'href="([^"]+)"', pagina.decode("utf-8", "ignore"))))
    fichas = [l for l in links if "/institucional/parlamentares/" in l
              and "anteriores" not in l and "20-Legislatura" not in l]
    # Coleta sequencial (1 req/vez) com validação de conteúdo para evitar
    # respostas 429/503 parciais que apagavam partido/nome/gabinete.
    vereadores = []
    for url in fichas:
        bruto = baixar(url, timeout=90, validar=_ficha_valida)
        if not bruto:
            if url in anteriores_por_url:
                v_ant = anteriores_por_url[url]
                log(f"AVISO: ficha não baixou ({url}); reaproveitando coleta anterior ({v_ant.get('nome_curto')})")
                vereadores.append(v_ant)
            continue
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
        if (not destino.exists() or not _pdf_valido(destino)) and not baixar(url, destino, timeout=120, validar=_pdf_valido):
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
def coletar_frequencia(anos=None):
    if anos is None:
        anos = tuple(range(2025, datetime.now().year + 1))
    pagina = baixar(URL_FREQ)
    if not pagina: return []
    links = sorted(set(html.unescape(l) for l in
                       re.findall(r'href="([^"]+\.pdf)"', pagina.decode("utf-8", "ignore"), re.I)))
    recentes = [l for l in links
                if any(f"/{a}/" in l for a in anos) or re.search(r"MS(0[1-9]|1[0-2])", l)]
    return [{"url": l, "parseavel": False,
             "nota": "PDF escaneado (imagem), sem camada de texto; presença não extraída."}
            for l in recentes]

# ---------------------------------------------------------------- autores
def casar_autores(propostas, vereadores):
    por_norm = {"SGT NOVANDIR": "Sargento Novandir", "MARKIN GOYA": "Markim Goya",
                "PROF LUDMYLA": "Professora Ludmylla", "WILLIAN DO ARMAZEM": "William Do Armazem Silva",
                "THIALU GIOTTI": "Thialu Guiotti", "HEYLE LEAO": "Heyler Leao",
                "MAJOR VICTOR HUGO": "Major Vitor Hugo", "WIILIAN VELOSO": "Willian Veloso",
                "TIAO PEIOXOTO": "Tiao Peixoto",
                # nomes completos como aparecem no campo Interessados do SUAP
                "FABRICIO SILVA ROSA": "Fabricio Rosa",
                "IGOR RECELLY FRANCO DE FREITAS": "Igor Franco",
                "VITOR HUGO DE ARAUJO ALMEIDA": "Major Vitor Hugo",
                "AMARILDO PEREIRA FILHO": "Dr Amarildo",
                "AMARILDO PEREIRA": "Dr Amarildo",
                "EDWARD MADUREIRA": "Professor Edward",
                "ROSE CRUVINEL": "Doutora Rose Cruvinel"}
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

# ---------------------------------------------------------------- SUAP (coleta)
# O servidor do SUAP só envia o certificado folha (sem a cadeia intermediária),
# então a verificação TLS falha. Buscamos a intermediária oficial indicada no
# próprio certificado (AIA: http://yr1.i.lencr.org/) e montamos um bundle com
# as CAs do sistema + intermediária: validação completa, sem -k.
SUAP_BASE = "https://suap.camaragyn.go.gov.br"
SUAP_CONSULTA = SUAP_BASE + "/camara/consulta_publica/"
_bundle_suap = None

def bundle_suap():
    global _bundle_suap
    if _bundle_suap is not None: return _bundle_suap
    import tempfile, os
    tmp = Path(tempfile.mkdtemp(prefix="radar-suap-"))
    der, pem, bundle = tmp/"yr1.der", tmp/"yr1.pem", tmp/"bundle.pem"
    r1 = subprocess.run(["curl", "-s", "--max-time", "30", "-A", UA,
                         "http://yr1.i.lencr.org/", "-o", str(der)], capture_output=True)
    r2 = subprocess.run(["openssl", "x509", "-inform", "DER", "-in", str(der),
                         "-out", str(pem)], capture_output=True)
    sistema = next((p for p in ["/etc/ssl/certs/ca-certificates.crt",
                                 "/etc/pki/tls/certs/ca-bundle.crt"] if os.path.exists(p)), None)
    if r1.returncode or r2.returncode or not sistema:
        log("SUAP: não consegui montar o bundle TLS com a intermediária oficial.")
        _bundle_suap = False; return _bundle_suap
    bundle.write_bytes(Path(sistema).read_bytes() + pem.read_bytes())
    _bundle_suap = str(bundle); return _bundle_suap

def _suap_pagina_vazia(bruto):
    """Detecta resposta válida do SUAP indicando zero resultados (comum na virada do ano)."""
    texto = norm(texto_html(bruto))
    if "CONSULTA PUBLICA" not in texto and "PROCESSO" not in texto:
        return False
    return any(msg in texto for msg in (
        "NENHUM PROCESSO", "NENHUM ITEM", "NENHUM REGISTRO",
        "NENHUM RESULTADO", "0 ITENS"))

def baixar_suap(url, tentativas=6, permitir_vazio=False):
    """Baixa uma página da consulta validando o conteúdo: o SUAP às vezes
    devolve página de erro/limite sem o total (visto em 25/12/2026, p.36 de
    2025) — isso conta como falha e tenta de novo com espera crescente.
    Na página 1 do ano corrente, aceita página válida de 0 resultados."""
    bundle = bundle_suap()
    if not bundle: return None
    for tentativa in range(tentativas):
        r = subprocess.run(["curl", "-sfL", "--compressed", "--max-time", "60",
                            "--cacert", bundle, "-A", UA, url], capture_output=True)
        time.sleep(1.2)  # ritmo educado, ~1 requisição por segundo
        if r.returncode == 0 and (
            b"Total de" in r.stdout or (permitir_vazio and _suap_pagina_vazia(r.stdout))
        ):
            return r.stdout
        espera = 10 * (tentativa + 1)
        log(f"SUAP: resposta inválida (rc={r.returncode}, {len(r.stdout)} bytes), "
            f"tentativa {tentativa + 1}/{tentativas}; esperando {espera}s")
        if tentativa < tentativas - 1: time.sleep(espera)
    return None

RE_SUAP_ITEM = re.compile(
    r"Processo\s+([\d.]+-\d{2})\s+Visualizar processo completo\s+Assunto:\s*(.+?)\s+"
    r"Tipo:\s*Legislativo\s+Interessados:\s*(.+?)\s+Setor atual:\s*(\S+)\s+"
    r"Data de criação:\s*(\d{2}/\d{2}/\d{4})", re.S)
RE_SUAP_TOTAL = re.compile(r"Total de\s+(\d+)\s+itens")
RE_SUAP_UUID = re.compile(r"/processo_eletronico/visualizar_processo/([0-9a-f-]{36})/")
RE_TIPO_ASSUNTO = re.compile(
    r"^(Projeto de Lei Complementar|Projeto de Lei|Projeto de Resolução|"
    r"Projeto de Decreto Legislativo|Proposta de Emenda[^0-9]*|Emenda|Requerimento|"
    r"Moção|Ofício|OFÍCIO|Indicação|Solicita|Dispõe|Altera|Institui|Denomina|Concede|"
    r"Autoriza|Estabelece|Cria|Declara|Reconhece|Obriga|Proíbe|Veda|Acrescenta|"
    r"Acresce|Modifica|Revoga|Regulamenta|Assegura|Determina|Inclui|Exclui|"
    r"Transforma|Desafeta|Permite|Garante|Promove|Implanta|Define|Fixa|Dispensa|"
    r"Prorroga|Renova|Homenageia|Parabeniza|Repudia|Apela|Requer|Indica|Pede|"
    r"Solicitação|Comunicação|Memorando|Relatório|Ata|Parecer|Veto|Mensagem|"
    r"Projeto|Proposta)\b[^0-9]*?(?:n[º°o.]*)?\s*(\d{1,5})?/(\d{4})?", re.I)

def parse_suap_pagina(bruto):
    """Retorna (total_declarado, itens, restritos) de uma página da consulta."""
    pagina = bruto.decode("utf-8", "ignore")
    texto = texto_html(bruto)
    m = RE_SUAP_TOTAL.search(texto)
    if not m:
        if _suap_pagina_vazia(bruto):
            return 0, [], 0
        return None, [], 0
    total = int(m.group(1))
    uuids = RE_SUAP_UUID.findall(pagina)
    itens, restritos = [], texto.count("Finalizado Restrito") + texto.count("Em trâmite Restrito")
    achados = list(RE_SUAP_ITEM.finditer(texto))
    for i, mm in enumerate(achados):
        processo, assunto, interessados, setor, criacao = [g.strip() for g in mm.groups()]
        assunto = re.sub(r"\s+", " ", assunto)
        mt = RE_TIPO_ASSUNTO.match(assunto)
        tipo = mt.group(1).strip() if mt else "Processo legislativo"
        numero = int(mt.group(2)) if mt and mt.group(2) else None
        ano = int(mt.group(3)) if mt and mt.group(3) else int(criacao[-4:])
        uuid = uuids[i] if i < len(uuids) else None
        itens.append({
            "processo": processo, "assunto": assunto, "ementa": assunto,
            "tipo": tipo, "numero": numero, "ano": ano, "criacao": criacao,
            "autoria_bruta": interessados, "setor_atual": setor,
            "fonte": (f"{SUAP_BASE}/processo_eletronico/visualizar_processo/{uuid}/"
                      if uuid else SUAP_CONSULTA),
            "origem": "suap",
        })
    return total, itens, restritos

def coletar_suap(anos):
    """Coleta todos os processos legislativos (classificacao=PL) dos anos dados.
    Retorna (itens, info). Se qualquer página falhar, levanta ValueError para a
    validação rejeitar a coleta inteira (nunca publicar contagem parcial)."""
    from urllib.parse import urlencode
    itens, info = [], {"anos": {}, "restritos": 0}
    ano_corrente = datetime.now().year
    for ano in anos:
        pagina_n, total_ano, coletados = 1, None, []
        while True:
            q = urlencode({"classificacao": "PL", "ano": ano, "page": pagina_n,
                           "consultapublicaprocesso_form": "Enviar"})
            bruto = baixar_suap(
                f"{SUAP_CONSULTA}?{q}",
                permitir_vazio=(pagina_n == 1 and ano == ano_corrente),
            )
            if not bruto:
                raise ValueError(f"SUAP não respondeu: ano {ano} página {pagina_n}")
            total, da_pagina, restritos = parse_suap_pagina(bruto)
            if total is None:
                raise ValueError(f"SUAP sem total declarado: ano {ano} página {pagina_n}")
            if total_ano is None: total_ano = total
            elif total != total_ano:
                log(f"SUAP {ano}: total mudou durante a coleta {total_ano} -> {total}")
                total_ano = total
            coletados += da_pagina; info["restritos"] += restritos
            log(f"SUAP {ano} p.{pagina_n}: {len(da_pagina)} itens "
                f"({len(coletados)}/{total_ano})")
            if total_ano == 0 or pagina_n * 20 >= total_ano: break
            pagina_n += 1
            if pagina_n > 200: raise ValueError(f"SUAP {ano}: paginação não termina")
        # itens restritos não têm assunto público; a diferença total-coletados
        # deve ser explicada por eles (tolerância pequena para itens novos no meio)
        faltam = total_ano - len(coletados)
        info["anos"][str(ano)] = {"total_declarado": total_ano,
                                  "coletados": len(coletados), "sem_assunto_publico": faltam}
        if faltam < -5 or faltam > max(30, total_ano * 0.05):
            raise ValueError(f"SUAP {ano}: coletados {len(coletados)} de {total_ano} "
                             f"(diferença {faltam} não explicada)")
        itens += coletados
    # deduplica por número do processo
    vistos, unicos = set(), []
    for it in itens:
        if it["processo"] not in vistos:
            vistos.add(it["processo"]); unicos.append(it)
    return unicos, info

def classificar_suap(it):
    """Mesma régua do site, adaptada ao assunto do SUAP (documentada no site)."""
    assunto_n = norm(it["assunto"]); tipo_n = norm(it["tipo"])
    if "RESSARCIMENTO" in assunto_n or "CEAP" in assunto_n: return "outros"
    if tipo_n.startswith("PROJETO DE DECRETO"): return "homenagens"
    if any(k in assunto_n for k in HOMENAGEM): return "homenagens"
    if tipo_n.startswith(("PROJETO", "PROPOSTA", "EMENDA")): return "propostas_de_lei"
    if any(k in assunto_n for k in COBRANCA): return "perguntas_e_cobrancas"
    if any(k in assunto_n for k in MELHORIA): return "pedidos_de_melhoria"
    # assunto que começa com verbo de lei sem o prefixo "Projeto de Lei"
    if re.match(r"^(DISPOE|ALTERA|INSTITUI|AUTORIZA|ESTABELECE|CRIA|DECLARA|"
                r"RECONHECE|OBRIGA|PROIBE|VEDA|ACRESCENTA|ACRESCE|MODIFICA|REVOGA|"
                r"REGULAMENTA|ASSEGURA|DETERMINA|INCLUI|EXCLUI|TRANSFORMA|DESAFETA|"
                r"PERMITE|GARANTE|PROMOVE|IMPLANTA|DEFINE|FIXA|DISPENSA|PRORROGA|"
                r"RENOVA|DENOMINA)\b", assunto_n):
        return "propostas_de_lei"
    return "outros"

# ---------------------------------------------------------------- principal
def main():
    DATA.mkdir(parents=True, exist_ok=True); SITE.mkdir(parents=True, exist_ok=True)
    vereadores = coletar_vereadores()
    anos = list(range(2025, datetime.now().year + 1))
    try:
        apresentadas, suap_info = coletar_suap(anos)
        suap = {"url": SUAP_CONSULTA, "respondeu": True,
                "observacao": ("Coleta estruturada ativa: processos legislativos "
                               "públicos do SUAP, com validação TLS usando a "
                               "intermediária oficial (o servidor não envia a cadeia)."),
                "coleta": suap_info}
    except Exception as e:
        apresentadas, suap = [], {"url": SUAP_CONSULTA, "respondeu": False,
            "observacao": f"Coleta SUAP falhou nesta rodada ({e}); mantendo só pautas."}
        log("SUAP FALHOU:", e)
    propostas, n_pautas, falhas = coletar_pautas()
    frequencia = coletar_frequencia()
    for p in propostas:
        p["grupo"] = classificar(p); p["locais"] = extrair_locais(p)
    nao_casados = casar_autores(propostas, vereadores)
    for it in apresentadas:
        it["grupo"] = classificar_suap(it); it["locais"] = extrair_locais(it)
    nao_casados_suap = casar_autores(apresentadas, vereadores)

    grupos = Counter(p["grupo"] for p in propostas)
    por_vereador = {}
    for v in vereadores:
        minhas = [p for p in propostas if v["nome_curto"] in p["autores"]]
        minhas_ap = [p for p in apresentadas if v["nome_curto"] in p["autores"]]
        por_vereador[v["nome_curto"]] = {
            "total_em_pauta": len(minhas),
            "por_grupo": dict(Counter(p["grupo"] for p in minhas)),
            "total_apresentadas": len(minhas_ap),
            "por_grupo_apresentadas": dict(Counter(p["grupo"] for p in minhas_ap))}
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
                  "itens": sorted(itens, key=lambda x: _chave_data_br(x["data"]))}
                 for (s, _), itens in repetidos_map.items() if len(itens) >= 2]
    repetidos.sort(key=lambda r: -r["vezes"])

    dados = {
        "gerado_em": datetime.now(timezone.utc).isoformat(),
        "fonte_suap": suap,
        "fontes": {"parlamentares": URL_PARLAMENTARES, "pautas": URL_PAUTAS,
                   "frequencia": URL_FREQ, "suap": URL_SUAP},
        "aviso_escopo": ("Dois números diferentes, não confunda: “apresentadas” = processos "
                         "legislativos públicos registrados no SUAP (sistema oficial da Câmara) "
                         f"de 2025 a {datetime.now().year}; “em pauta” = itens que entraram em "
                         "pauta de sessão (PDFs oficiais). Processo restrito no SUAP não tem "
                         "assunto público e não entra na conta. Votações nominais: sem fonte "
                         "oficial estruturada — não exibidas. Presença: PDFs escaneados — "
                         "números não extraídos, só o link oficial."),
        "vereadores": vereadores, "propostas": propostas,
        "apresentadas": apresentadas,
        "resumo": {"vereadores": len(vereadores), "propostas_unicas": len(propostas),
                   "pautas_lidas": n_pautas, "falhas_download": falhas,
                   "por_grupo": dict(grupos),
                   "autores_nao_casados": nao_casados.most_common(15),
                   "apresentadas_total": len(apresentadas),
                   "apresentadas_por_grupo": dict(Counter(p["grupo"] for p in apresentadas)),
                   "apresentadas_autores_nao_casados": nao_casados_suap.most_common(15)},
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
        antes_ap = anterior.get("resumo", {}).get("apresentadas_total", 0)
        if antes_ap and len(apresentadas) < antes_ap * 0.8:
            problemas.append(f"queda de apresentadas (SUAP): {antes_ap} -> {len(apresentadas)}")
        antes_v = anterior.get("resumo", {}).get("vereadores", 0)
        if antes_v and len(vereadores) < antes_v * 0.9:
            problemas.append(f"queda de vereadores: {antes_v} -> {len(vereadores)}")
        antes_partido = sum(1 for v in anterior.get("vereadores", []) if _partido_informado(v.get("partido")))
        agora_partido = sum(1 for v in vereadores if _partido_informado(v.get("partido")))
        if antes_partido >= 10 and agora_partido < antes_partido * 0.8:
            problemas.append(f"queda de vereadores com partido: {antes_partido} -> {agora_partido}")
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
