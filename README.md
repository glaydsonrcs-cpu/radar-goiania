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

Tudo vem das fontes oficiais da Câmara Municipal de Goiânia
([goiania.go.leg.br](https://www.goiania.go.leg.br) e
[suap.camaragyn.go.gov.br](https://suap.camaragyn.go.gov.br/camara/consulta_publica/)):

- **Parlamentares**: página oficial e ficha individual de cada vereador
  (nome, partido, e-mail e gabinete públicos — só contato público, nunca pessoal).
- **Apresentadas (SUAP)**: processos legislativos públicos (`classificacao=PL`,
  2025 em diante) coletados da consulta pública do SUAP. Como o servidor do
  SUAP envia apenas o certificado folha (sem a cadeia intermediária), o coletor
  monta o bundle TLS com a intermediária oficial indicada no próprio certificado
  (`yr1.i.lencr.org`), mantendo validação TLS completa.
- **Em pauta (PDFs)**: pautas de sessões em PDF (2025 em diante), deduplicadas
  por tipo + número + ano. Atenção: pauta mostra o que entrou em sessão, **não**
  é o total de propostas apresentadas — por isso o site exibe os dois números
  separadamente ("apresentadas (SUAP)" e "em pauta").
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

- **SUAP (processos restritos e instabilidade)**: processos marcados como
  restritos no SUAP não têm assunto público e ficam fora da conta. Além disso,
  o SUAP pode ficar temporariamente indisponível; nesses casos a validação
  rejeita a rodada incompleta e mantém a última versão boa no ar.
- **Presença**: os relatórios mensais de frequência são PDF escaneado, sem
  camada de texto. Não extraímos números; o site linka o relatório oficial.
  Dado ausente não é falta.
- **Votações nominais**: sem fonte oficial estruturada encontrada — não são
  exibidas.
- **Pedidos de melhoria**: pedidos de obra de bairro frequentemente tramitam
  por indicação/ofício e podem não virar processo legislativo no SUAP nem
  entrar na pauta de sessões. Por isso a busca por bairro e os "pedidos que
  voltam" cobrem só o que consta nessas fontes — e pedido repetido não prova
  que a Prefeitura ignorou.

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
