import hashlib
import logging
import os
import secrets

from fastapi import FastAPI, HTTPException, BackgroundTasks, Header, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from typing import List, Optional
from passlib.context import CryptContext

from app.dao.usuario_dao import UsuarioDAO
from app.dao.interesse_dao import InteresseDAO
from app.dao.edital_dao import EditalDAO
from app.dao.sessao_dao import SessaoDAO
from app.dao.recuperacao_dao import RecuperacaoSenhaDAO
from app.utils.db import get_connection
from app.services.email_service import enviar_recuperacao_senha
from app.services.scraper import executar_scraper, casa_palavra

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

app = FastAPI(title="PósEmFoco")

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def gerar_hash(senha: str):
    return pwd_context.hash(senha)

def verificar_senha(senha_pura: str, senha_hash: str):
    return pwd_context.verify(senha_pura, senha_hash)


SENHA_MINIMO = 8  # NIST SP 800-63B: comprimento mínimo, sem exigir símbolo/maiúscula


def validar_senha(senha: str):
    if len(senha) < SENHA_MINIMO:
        raise HTTPException(status_code=400, detail=f"A senha precisa ter pelo menos {SENHA_MINIMO} caracteres.")
    if len(senha.encode("utf-8")) > 72:  # limite do bcrypt; além disso o resto seria ignorado
        raise HTTPException(status_code=400, detail="A senha pode ter no máximo 72 caracteres.")


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# Endereço público do front, usado no link do e-mail de recuperação. Nunca derivado da
# requisição: com o cabeçalho Host forjado, um atacante pediria a recuperação da vítima e o
# e-mail legítimo levaria o token para o domínio dele (password reset poisoning).
APP_URL = os.getenv("APP_URL", "").rstrip("/") or "http://localhost:8000"
if not os.getenv("APP_URL"):
    logging.getLogger(__name__).warning("APP_URL não definido: links de recuperação apontam para %s.", APP_URL)
VALIDADE_RECUPERACAO_MIN = 30


# Em produção defina ALLOWED_ORIGINS com a(s) URL(s) reais do frontend, separadas por
# vírgula (ex.: "https://posemfoco.vercel.app"). Sem essa variável, libera geral — ok
# para desenvolvimento local, não para produção.
_origens = os.getenv("ALLOWED_ORIGINS", "*")
ALLOWED_ORIGINS = ["*"] if _origens.strip() == "*" else [o.strip() for o in _origens.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/frontend", StaticFiles(directory="frontend", html=True), name="frontend")

usuario_dao = UsuarioDAO()
interesse_dao = InteresseDAO()
edital_dao = EditalDAO()
sessao_dao = SessaoDAO()
recuperacao_dao = RecuperacaoSenhaDAO()

# Lock do scraper via advisory lock do Postgres: funciona mesmo com mais de um
# container/worker rodando a API, porque a exclusão é garantida pelo banco, não pelo processo.
_SCRAPER_LOCK_ID = 875321


def usuario_logado(authorization: str = Header(None)) -> int:
    token = (authorization or "").removeprefix("Bearer ").strip()
    usuario_id = token and sessao_dao.usuario_id_por_token(token)
    if not usuario_id:
        raise HTTPException(status_code=401, detail="Sessão expirada. Faça login novamente.")
    return usuario_id


def rodar_scraper_uma_vez():
    conn = get_connection()
    if not conn:
        print("Não foi possível conectar ao banco para obter o lock do scraper.")
        return
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT pg_try_advisory_lock(%s)", (_SCRAPER_LOCK_ID,))
        linha = cursor.fetchone()
        obtido = linha['pg_try_advisory_lock'] if isinstance(linha, dict) else linha[0]
        cursor.close()

        if not obtido:
            print("Scraper já está rodando em outra instância, ignorando novo disparo.")
            return

        try:
            executar_scraper()
        finally:
            cursor = conn.cursor()
            cursor.execute("SELECT pg_advisory_unlock(%s)", (_SCRAPER_LOCK_ID,))
            cursor.close()
    finally:
        conn.close()


class UsuarioInput(BaseModel):
    nome: str
    email: str
    senha: str
    nivel_graduacao: str
    interesses: List[str] = []

class LoginInput(BaseModel):
    email: str
    senha: str

class InteressesInput(BaseModel):
    interesses: List[str]

class EsqueciSenhaInput(BaseModel):
    email: str

class TokenInput(BaseModel):
    token: str

class RedefinirSenhaInput(BaseModel):
    token: str
    senha: str

class EditalInput(BaseModel):
    titulo: str
    link: str
    resumo: Optional[str] = None
    data_publicacao: Optional[str] = None


@app.get("/")
def home():
    return RedirectResponse("/frontend/login.html")

@app.get("/health")
def health():
    return {"mensagem": "API PósEmFoco rodando com PostgreSQL"}

@app.post("/cadastro")
def cadastrar(dados: UsuarioInput):
    dados.email = dados.email.strip().lower()
    dados.nome = dados.nome.strip()
    if not dados.nome:
        raise HTTPException(status_code=400, detail="Informe seu nome.")
    if "@" not in dados.email or "." not in dados.email.split("@")[-1]:
        raise HTTPException(status_code=400, detail="Informe um e-mail válido, como nome@exemplo.com.")
    validar_senha(dados.senha)

    if usuario_dao.buscar_por_email(dados.email):
        raise HTTPException(status_code=400, detail="Já existe uma conta com este e-mail. Entre ou crie uma nova senha.")

    class UsuarioParaSalvar:
        def __init__(self, d):
            self.nome = d.nome
            self.email = d.email
            self.senha_hash = gerar_hash(d.senha)
            self.nivel_graduacao = d.nivel_graduacao

    novo_usuario = UsuarioParaSalvar(dados)

    usuario_id = usuario_dao.salvar(novo_usuario)

    if not usuario_id:
        raise HTTPException(status_code=500, detail="Erro interno ao cadastrar usuário.")

    if dados.interesses:
        interesse_dao.substituir(usuario_id, dados.interesses)

    return {"mensagem": "Usuário cadastrado com sucesso!", "id": usuario_id}

@app.post("/login")
def login(dados: LoginInput):
    usuario_encontrado = usuario_dao.buscar_por_email(dados.email.strip())

    if not usuario_encontrado:
        raise HTTPException(status_code=401, detail="Email ou senha incorretos")

    senha_valida = verificar_senha(dados.senha, usuario_encontrado['senha_hash'])

    if not senha_valida:
        raise HTTPException(status_code=401, detail="Email ou senha incorretos")

    token = secrets.token_urlsafe(32)
    if not sessao_dao.criar(token, usuario_encontrado['id']):
        raise HTTPException(status_code=500, detail="Erro interno ao criar sessão.")

    return {
        "mensagem": "Login realizado com sucesso.",
        "token": token,
        "usuario": {
            "id": usuario_encontrado['id'],
            "nome": usuario_encontrado['nome'],
            "email": usuario_encontrado['email'],
            "nivel_graduacao": usuario_encontrado['nivel_graduacao']
        }
    }

@app.post("/logout")
def logout(authorization: str = Header(None)):
    token = (authorization or "").removeprefix("Bearer ").strip()
    if token:
        sessao_dao.remover(token)
    return {"mensagem": "Sessão encerrada."}

MSG_ESQUECI = (f"Se existir uma conta com esse e-mail, enviamos um link para criar uma nova senha. "
               f"Ele vale por {VALIDADE_RECUPERACAO_MIN} minutos.")


@app.post("/senha/esqueci")
def esqueci_senha(dados: EsqueciSenhaInput, background_tasks: BackgroundTasks):
    # A resposta é a mesma exista ou não a conta: a tela não revela quem está cadastrado.
    usuario = usuario_dao.buscar_por_email(dados.email.strip())
    if usuario and not recuperacao_dao.pedido_recente(usuario['id']):
        token = secrets.token_urlsafe(32)
        if recuperacao_dao.criar(usuario['id'], hash_token(token), VALIDADE_RECUPERACAO_MIN):
            # Token no fragmento (#): o navegador não o manda ao servidor, então ele não
            # aparece em log de acesso nem no cabeçalho Referer.
            link = f"{APP_URL}/frontend/redefinir-senha.html#token={token}"
            background_tasks.add_task(enviar_recuperacao_senha, usuario['email'], usuario['nome'],
                                      link, VALIDADE_RECUPERACAO_MIN)
    return {"mensagem": MSG_ESQUECI}


@app.post("/senha/validar")
def validar_token_senha(dados: TokenInput):
    """Permite à tela avisar de cara que o link venceu, antes de a pessoa digitar a senha."""
    return {"valido": bool(dados.token) and recuperacao_dao.valido(hash_token(dados.token))}


@app.post("/senha/redefinir")
def redefinir_senha(dados: RedefinirSenhaInput):
    validar_senha(dados.senha)
    if not dados.token or not recuperacao_dao.consumir(hash_token(dados.token), gerar_hash(dados.senha)):
        raise HTTPException(status_code=400, detail="Este link não vale mais. Peça um novo para criar sua senha.")
    return {"mensagem": "Senha alterada. Entre com a nova senha."}


@app.get("/editais")
def listar_editais(limite: Optional[int] = None):
    editais = edital_dao.listar_todos()
    return editais[:limite] if limite and limite > 0 else editais

@app.get("/me/editais")
def listar_meus_editais(usuario_id: int = Depends(usuario_logado)):
    palavras = interesse_dao.listar_por_usuario(usuario_id)
    if not palavras:
        return []
    # O ILIKE do DAO pré-filtra no banco; aqui fica só a palavra inteira, o mesmo
    # critério do e-mail (senão "ia" traz todo edital com "Amazônia" no título).
    palavras = [p.lower() for p in palavras]
    return [e for e in edital_dao.listar_por_palavras(palavras)
            if any(casa_palavra(p, e['titulo'].lower()) for p in palavras)]

@app.get("/me/interesses")
def listar_meus_interesses(usuario_id: int = Depends(usuario_logado)):
    return interesse_dao.listar_por_usuario(usuario_id)

@app.put("/me/interesses")
def atualizar_meus_interesses(dados: InteressesInput, usuario_id: int = Depends(usuario_logado)):
    palavras = [p.strip() for p in dados.interesses if p.strip()]
    if not interesse_dao.substituir(usuario_id, palavras):
        raise HTTPException(status_code=500, detail="Erro ao salvar interesses.")
    return palavras

@app.post("/scraper/rodar")
def disparar_scraper(background_tasks: BackgroundTasks, usuario_id: int = Depends(usuario_logado)):
    background_tasks.add_task(rodar_scraper_uma_vez)
    return {"mensagem": "Busca iniciada. Os novos editais aparecem aqui em alguns minutos."}

@app.post("/editais")
def salvar_edital(edital: EditalInput):
    if edital_dao.salvar(edital.dict()):
        return {"mensagem": "Edital salvo com sucesso"}
    return {"mensagem": "Edital não salvo (provavelmente duplicado)"}
