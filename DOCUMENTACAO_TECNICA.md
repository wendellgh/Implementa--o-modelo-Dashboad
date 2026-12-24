# Documentação técnica

Como o dashboard funciona por dentro. Para instalar, configurar e carregar dados, veja o `README`.

Os arquivos `OTIMIZACOES_RECOMENDADAS.md`, `IMPLEMENTACAO_COMPLETA.md` e `EXEMPLOS_REFATORACAO.md` são registros de junho de 2026 e não descrevem o código atual.

## Fluxo dos dados

```text
Oracle (DESTBOAD) ─► saida_oracle_destboad.csv ─┬─► servicos_executados.csv ─► servicos_executados ─┐
                                                └─► OS e Análise de Falhas ─────────────────────────┤
CSV externo (bsa_serv_exce.csv) ───────────────────────────────────────────► servicos_executados ───┤
Basehistorica.csv e página Entrada de Dados ───────────────────────────────► base_historica_manutencao ─► Dashboard
Página Serviços Executados – Manutenção Filial ────────────► servicos_executados_manutencao_filial ─┘
```

O gráfico de serviços vem do banco. As OS por cliente e a Análise de Falhas são lidas direto do CSV bruto do Oracle.

## Módulos

| Arquivo | Responsabilidade |
|---|---|
| `Python/app.py` | Páginas e telas de carga |
| `dashboard/filters.py` | Barra lateral, navegação, permissões por página e filtros |
| `dashboard/data.py` | Leitura do banco e do CSV do Oracle, e os resumos usados pelos gráficos |
| `dashboard/visualizations.py`, `tables.py`, `metrics.py`, `styles.py` | Gráficos, tabelas, indicadores e temas |
| `dashboard/analise_falhas.py` | Página Análise de Falhas |
| `dashboard/data_entry.py` | Página Entrada de Dados |
| `dashboard/manutencao_filial_teste.py`, `servicos_manutencao_filial.py` | OS digitadas na filial: tela e banco |
| `dashboard/carga.py` | Regras comuns às cargas: chave de cada registro, gravação e leitura dos CSVs |
| `dashboard/servicos_executados_schema.py` | Colunas, nomes alternativos e datas de `servicos_executados` |
| `dashboard/pracas.py` | Praça e coordenação de cada contrato |
| `dashboard/database.py`, `ambiente.py` | Escolha do banco e leitura dos `.env` |
| `dashboard/auth.py`, `senhas.py`, `config.py` | Login, hash das senhas e usuários |
| `Oracle/` | Consulta ao Oracle, CSV bruto e transformação em serviços executados |
| `Importacoes/`, `scripts/` | Cargas e cópias pela linha de comando |

Uma página nova entra em três lugares: `NAVIGATION_GROUPS` em `filters.py` e, em `app.py`, uma função `_render_pagina_*` registrada em `PAGINAS_COM_BASE_HISTORICA` ou `PAGINAS_SEM_BASE_HISTORICA`. As do segundo grupo abrem mesmo com a base histórica vazia ou fora do ar.

## Regras das cargas

### O que identifica um registro

| Tabela | Chave |
|---|---|
| `base_historica_manutencao` | mês, contrato, operadora e equipamento |
| `servicos_executados` | mês, data, contrato, equipamento, operadora e serviço |

A comparação usa os códigos. O nome só entra quando o código está vazio, porque a grafia muda de uma carga para outra. Quantidade, frota e percentual ficam fora da chave: incluí-los faz uma quantidade corrigida entrar como linha nova e contar em dobro.

### Origem dos serviços

`servicos_executados` guarda duas origens, reconhecidas pelo formato de `ID_CONTRATO`: só números (`000059`) vieram do Oracle; letras e números (`COT1`), do CSV externo. Substituir os meses de uma nunca apaga a outra.

### Data do serviço

A competência é o mês de `FECHAMENTO_OS`. Se ele estiver vazio, inválido ou no futuro, vale `ABERTURA_OS`, e depois `MES` e `ANO`. Uma data de fechamento futura é erro de digitação na origem e jogaria o serviço em um mês fora de todos os totais.

### Transação

Cada carga roda em uma transação e bloqueia outras gravações na tabela enquanto isso. As leituras do dashboard continuam. Se algo falhar, o banco fica como estava.

## CSV bruto do Oracle

- `Oracle/arquivo_destboad.py` grava em um arquivo temporário e só troca o definitivo no fim.
- Uma consulta com filtro de data substitui no arquivo apenas as OS abertas desde a data escolhida. As mais antigas continuam lá, sem as mudanças feitas no Oracle depois da última consulta completa.
- Um arquivo com trechos zerados, resultado de falha no disco, é recusado. Sem essa verificação, as linhas perdidas sumiriam dos totais sem nenhum aviso.

## Escolha do banco

Com `DB_TARGET=local` ou `neon`, só são aceitos endereços daquele destino. Se não houver nenhum para o Neon, o app mostra um erro em vez de usar outro banco. Sem `DB_TARGET`, caso do Streamlit Cloud, vale a primeira URL configurada.

Para o banco local, vale `DATABASE_URL` se apontar para este computador, depois `LOCAL_DATABASE_URL` e, por último, `DB_HOST`, `DB_USER` e as outras `DB_*`. No Docker, `DB_HOST=postgres` vem antes de `LOCAL_DATABASE_URL`, porque ali `localhost` é o próprio container do app.

Cada variável é procurada nesta ordem: `secrets.toml`, variáveis do processo, `.env` da raiz e `Python/.env`.

## Login

- As senhas são guardadas como hash scrypt, em `config.py` ou em `DASHBOARD_SENHA_HASH_<USUARIO>`.
- O login fica em um cookie assinado com `DASHBOARD_AUTH_SECRET`, válido por 12 horas (`DASHBOARD_AUTH_TTL_HOURS`).
- Trocar a senha ou o segredo invalida os logins anteriores.

## Cache

| Dado | Validade |
|---|---|
| Tabelas do banco | 30 minutos, ou até a próxima carga feita pela tela |
| CSV bruto e Análise de Falhas | Até o arquivo mudar |

`carregar_destboad_bruto` e `carregar_analise_falhas_por_os` devolvem o mesmo objeto para todas as sessões, para não copiar centenas de megabytes a cada clique. Quem os usa não pode alterá-los: copie antes.

## Testes

Ficam em `Python/tests`. Os que começam com `test_integracao_` usam bancos temporários no servidor de `TEST_DATABASE_URL` e são pulados sem ela. `test_integracao_paginas.py` abre todas as páginas nos dois temas e serve de conferência rápida depois de qualquer mudança.
