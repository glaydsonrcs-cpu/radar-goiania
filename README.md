# Radar Goiânia

O que cada vereador de Goiânia faz, só com dados oficiais da Câmara Municipal:
propostas que entraram em pauta, separadas em pedidos de melhoria, perguntas e
cobranças, homenagens, propostas de lei e outros — com busca por bairro/rua e
link para a fonte oficial em cada item.

Sem nota, sem opinião, mesma régua para todos os vereadores. Projeto cidadão,
sem vínculo com a Câmara.

**Site:** https://glaydsonrcs-cpu.github.io/radar-goiania/
**Achou um erro?** Abra uma [issue](https://github.com/glaydsonrcs-cpu/radar-goiania/issues) — corrigimos rápido.

## Fonte dos dados

Tudo vem do site oficial da Câmara Municipal de Goiânia
([goiania.go.leg.br](https://www.goiania.go.leg.br)):

- **Parlamentares**: página oficial e ficha individual de cada vereador
  (nome, partido, e-mail e gabinete públicos — só contato público, nunca pessoal).
- **Propostas**: pautas de sessões em PDF (2025 em diante), deduplicadas por
  tipo + número + ano. Atenção: pauta mostra o que entrou em sessão, **não** é
  o total de propostas apresentadas — o site chama o número de
  "propostas em pauta".
- **Frequência/presença**: relatórios mensais oficiais em PDF.

A classificação nos cinco grupos é automática, por palavra-chave no
assunto/resumo oficial, com a mesma regra para todos (documentada no site, em
"Como conferimos"). Pode errar em casos limítrofes; por isso cada item mostra
o texto oficial e o link da pauta.

## Como o robô funciona

Um workflow do GitHub Actions
([`.github/workflows/atualizar.yml`](.github/workflows/atualizar.yml)) roda
todo dia às 03:00 (horário de Brasília) e também pode ser disparado à mão:

1. restaura o cache dos PDFs já baixados;
2. roda [`scripts/coletar.py`](scripts/coletar.py), que coleta de novo na
   Câmara (User-Agent identificado, ritmo lento, cache local);
3. **valida antes de publicar**: se a coleta vier incompleta ou estranha
   (poucos vereadores, poucas propostas, queda grande vs. a versão anterior),
   o coletor sai com erro, o workflow falha e **nada é publicado** — o site
   fica na última versão boa;
4. se passar, commita `data/data.json` e `site/data.js` atualizados e publica
   a pasta `site/` no GitHub Pages.

## Rodar localmente

Ver o site:

```bash
cd site
python3 -m http.server 8000
# abra http://localhost:8000
```

(Também abre clicando em `site/index.html`, porque os dados vão embutidos em
`site/data.js`.)

Coletar de novo (requer `curl` e `pdftotext`, do pacote `poppler-utils`;
o coletor usa só a biblioteca padrão do Python 3):

```bash
python3 scripts/coletar.py
```

## Limites conhecidos

- **SUAP**: a Câmara de Goiânia usa o SUAP
  (`suap.camaragyn.go.gov.br`) para consulta de processos, não o SAPL. Na
  coleta de 24/12/2026 o SUAP não respondeu (handshake TLS trava / resposta
  vazia), então a fonte de propostas são as pautas oficiais em PDF. O coletor
  tenta o SUAP a cada execução e registra o resultado em `data/data.json`;
  se ele voltar a responder, dá para migrar para a consulta estruturada.
- **Presença**: os relatórios mensais de frequência são PDF escaneado, sem
  camada de texto. Não extraímos números; o site linka o relatório oficial.
  Dado ausente não é falta.
- **Votações nominais**: sem fonte oficial estruturada encontrada — não são
  exibidas.
- **Pedidos de melhoria**: requerimento que entra em pauta em Goiânia é
  majoritariamente sessão especial/homenagem; pedido de obra de bairro
  provavelmente tramita por indicação/ofício e não aparece na pauta. Por isso
  a busca por bairro e os "pedidos que voltam" cobrem só o que a pauta traz —
  e pedido repetido não prova que a Prefeitura ignorou.

A conferência dos números (comparação com os PDFs oficiais) está em
[`VALIDACAO.md`](VALIDACAO.md).

## Inspiração

Este projeto segue o guia ["Como criar o Radar da sua
cidade"](https://radarptlandia.org), de Gabriel Damasceno
([@eugabrieldamasceno](https://instagram.com/eugabrieldamasceno)), que montou o
radarptlandia.org para Hortolândia-SP. Obrigado por abrir o caminho.

## Licença

Código sob licença [MIT](LICENSE). Os dados são públicos, da Câmara Municipal
de Goiânia.
