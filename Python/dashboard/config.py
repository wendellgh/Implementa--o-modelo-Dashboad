PAGE_CONFIG = {
    "page_title": "Dashboard de Manutenção Geral",
    "page_icon": ":bar_chart:",
    "layout": "wide",
    "initial_sidebar_state": "auto",
}

APP_TITLE = "Relatório de Manutenção das Filiais"
SERVICOS_MANUTENCAO_FILIAL_LABEL = "Serviços Executados – Manutenção Filial"

ENTRADA_DADOS_MENU_ITEM = " Importação de Dados"
MANUTENCAO_FILIAL_MENU_ITEM = SERVICOS_MANUTENCAO_FILIAL_LABEL
ORACLE_DESTBOAD_MENU_ITEM = "Consulta Dados da Manutenção - SIGA"
CONSULTA_FILIAL_MG_MENU_ITEM = "Consulta Filial MG"
ANALISE_FALHAS_MENU_ITEM = "Análise de Falhas"
DASHBOARD_2_MENU_ITEM = "Dashboard 2"
CONTANDO_FROTA_MENU_ITEM = "Contando Frota - Teste"
SERVICOS_EXECUTADOS_MENU_ITEM = "Serviços Executados - Teste"

STATUS_ENCERRADO = "ENCERRADO"
STATUS_ORCAMENTO = "ORCAMENTO"
STATUS_VAZIO = "SEM STATUS"
ROTULOS_STATUS_OS = {
    STATUS_ENCERRADO: "Encerrado",
    STATUS_ORCAMENTO: "Orçamento",
    "ANALISE": "Em análise",
    "EM ABERTO": "Em aberto",
    STATUS_VAZIO: "Sem status",
}

PERFIL_ADMIN = "admin"
PERFIL_USUARIO = "usuario"

# Hashes das senhas iniciais. Para trocar uma senha sem alterar o codigo, defina
# DASHBOARD_SENHA_HASH_<USUARIO> no .env (gere com scripts/gerar_senha.py).
USUARIOS_APP = {
    "admin": {
        "senha_hash": (
            "scrypt:16384:8:5:TqP-mSfg2JYxi1UbpUNiaw==:"
            "20MP8vvpsFZ2HpDADL3zWhNmkDNbkiAHXRrdp60qvrg="
        ),
        "nome": "Administrador",
        "perfil": PERFIL_ADMIN,
        "prioridade": 100,
    },
    "usuario": {
        "senha_hash": (
            "scrypt:16384:8:5:hf1L8Z_0T-YT_Ofy2sqqOA==:"
            "Tpb0OYdaYQM-bRLo-JNPiNEtEo9D2M6MsFcvb8d8mPA="
        ),
        "nome": "Usuário Padrão",
        "perfil": PERFIL_USUARIO,
        "prioridade": 10,
    },
    "wendell": {
        "senha_hash": (
            "scrypt:16384:8:5:j9CRgpovsKH8YJSCyvg21g==:"
            "5ZH1KLDzNQjJhfT3QbJVCscwESVCVhUdZ9tMu_wu9OI="
        ),
        "nome": "Wendell Mendes - Master",
        "perfil": PERFIL_ADMIN,
        "prioridade": 100,
    },
    "ednei": {
        "senha_hash": (
            "scrypt:16384:8:5:78Rzb9FTpTQzntYDdid3tg==:"
            "r3H38Xj4q4z6n6F3qtj8KpUf1KGIvnoPBFaAt9nqyTQ="
        ),
        "nome": "Ednei",
        "perfil": PERFIL_ADMIN,
        "prioridade": 100,
    },
}

DB_SETTINGS = {
    "usuario": "app_user",
    "senha": "app123",
    "host": "localhost",
    "porta": "5432",
    "banco": "app_db",
}

BASE_QUERY = """
select
    data_ref,
    id_contrato,
    contrato,
    id_operadora,
    operadora,
    cod_equipamento,
    equipamento,
    frota,
    qtd,
    percentual
from base_historica_manutencao
"""

BASE_QUERY_2 = """
select
    "DATA" as data_ref,
    "ID_CONTRATO" as id_contrato,
    "CONTRATO" as contrato,
    "ID_EQUIPAMENTO" as id_equipamento,
    "EQUIPAMENTO" as equipamento,
    "ID_OPERADORA" as id_operadora,
    "OPERADORA" as operadora,
    "ID_SERVICO_EXECUTADO" as id_servico_executado,
    "SERVIC_EXECUTADO" as servico_executado,
    "QTD_SERVICO" as qtd_servico,
    "PRACA" as praca,
    "NOME_PRACA" as nome_praca,
    "COORDENACAO" as coordenacao
from servicos_executados
"""
