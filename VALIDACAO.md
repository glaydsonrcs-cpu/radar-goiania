# Validação — coleta inicial de 24/12/2026

> **Nota:** este arquivo registra a auditoria manual da coleta inicial (quando
> apenas as pautas em PDF estavam ativas). A partir de 25/12/2026, a coleta
> estruturada do SUAP (`classificacao=PL`) foi ativada em `scripts/coletar.py`
> usando o bundle TLS com a intermediária oficial (`yr1.i.lencr.org`), e passou
> a ser exibida no site como **apresentadas (SUAP)** em paralelo às propostas
> **em pauta**.

## Fonte primária tentada: SUAP
`https://suap.camaragyn.go.gov.br/camara/consulta_publica/?classificacao=PL&consultapublicaprocesso_form=Enviar`
não respondeu desta rede em várias tentativas (curl HTTPS/TLS 1.2: resposta
vazia/timeout; fetch de página: erro de rede). O coletor tenta de novo a cada
execução e registra o resultado em `data/data.json` (`fonte_suap`).
Fonte usada: pautas oficiais de sessões em PDF + página oficial de
parlamentares, ambas em goiania.go.leg.br.

## Números coletados
- 44 fichas oficiais de parlamentares (a página oficial lista titulares e
  suplentes que assumiram; a legislatura tem 37 cadeiras — não filtramos,
  mostramos as fichas que a Câmara publica, com partido da ficha).
- 221 pautas lidas (2025–2026), 2.405 itens brutos → 1.248 propostas únicas
  (deduplicadas por tipo+número+ano), 0 falhas de download.
- Por grupo: homenagens 545, propostas de lei 400, perguntas e cobranças 200,
  pedidos de melhoria 9, outros 94.
- Anos das propostas: 2026: 882, 2025: 299, anteriores: 67 (propostas antigas
  que voltaram à pauta).
- Autores não casados com ficha: "PREFEITO" (24, projetos do Executivo) e
  "MESA DIRETORA" (1) — correto não atribuir a vereador.

## Conferência manual (3 vereadores)
Contagem independente de ocorrências de "Autoria: NOME" nos textos dos PDFs
em cache vs. itens únicos exibidos no site (a diferença é a deduplicação:
a mesma proposta entra em várias pautas):

| Vereador | Ocorrências brutas nas pautas | Únicos no site |
|---|---|---|
| Igor Franco | 261 | 169 |
| Heyler Leão | 276 | 129 |
| Tião Peixoto | 144 | 91 |

Os únicos batem com `por_vereador` do data.json. Amostra conferida à mão:
pauta de requerimentos de 23/12/2026 (113ª Sessão Ordinária) — itens
5430–5436/2026, autoria Léia Klébia, assunto Sessão Especial, classificados
como homenagens, como manda a regra.

## O que não bate / não existe na fonte
- Presença: PDFs mensais de frequência são imagem escaneada (1 página,
  sem camada de texto — verificado com pdftotext: 1 byte). Números de
  presença NÃO foram extraídos; site linka o relatório oficial.
- Votações nominais: nenhuma fonte oficial estruturada encontrada.
- Pedidos de melhoria são raros na pauta (9): requerimento pautado é
  majoritariamente sessão especial/homenagem (434) e solicitação (267).
  Pedido de obra de bairro provavelmente tramita por indicação/ofício,
  fora da pauta — limitação declarada no site.
- 3 fichas sem partido informado na página oficial (Bessa, Bruno Diniz,
  Markim Goya) — exibido como "não informado na ficha".

## Teste do site
`python3 -m http.server` em `site/`: index e data.js respondem 200;
data.js carrega com 44 vereadores e 1.248 propostas.
