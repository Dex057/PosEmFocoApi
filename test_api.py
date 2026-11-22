"""Checagem rápida da API com DAOs falsos (sem banco).

Rodar os testes:  python test_api.py
Ver o front sem Postgres: python test_api.py --servir
"""
import logging
import sys

from fastapi.testclient import TestClient

import server

# Barulho de fora do que está sendo testado: uma linha por requisição (httpx) e o aviso
# do passlib ao ler a versão do bcrypt (cosmético, o hash funciona).
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("passlib").setLevel(logging.ERROR)


class UsuarioDAOFalso:
    def __init__(self):
        self.usuarios = {}

    def salvar(self, usuario):
        usuario_id = len(self.usuarios) + 1
        self.usuarios[usuario.email] = {
            "id": usuario_id,
            "nome": usuario.nome,
            "email": usuario.email,
            "senha_hash": usuario.senha_hash,
            "nivel_graduacao": usuario.nivel_graduacao,
        }
        return usuario_id

    def buscar_por_email(self, email):
        return self.usuarios.get(email.lower())


class SessaoDAOFalso:
    def __init__(self):
        self.sessoes = {}

    def criar(self, token, usuario_id):
        self.sessoes[token] = usuario_id
        return True

    def usuario_id_por_token(self, token):
        return self.sessoes.get(token)

    def remover(self, token):
        self.sessoes.pop(token, None)
        return True


class RecuperacaoDAOFalso:
    """Imita a tabela recuperacao_senha; `agora` deixa o teste avançar o relógio."""

    def __init__(self, usuarios, sessoes):
        self.tokens = {}  # hash -> {usuario_id, expira, usado}
        self.agora = 0
        self.usuarios, self.sessoes = usuarios, sessoes

    def pedido_recente(self, usuario_id, segundos=60):
        return any(t["usuario_id"] == usuario_id and self.agora - t["criado"] < segundos
                   for t in self.tokens.values())

    def criar(self, usuario_id, token_hash, minutos):
        self.tokens = {h: t for h, t in self.tokens.items() if t["usuario_id"] != usuario_id or t["usado"]}
        self.tokens[token_hash] = {"usuario_id": usuario_id, "criado": self.agora,
                                   "expira": self.agora + minutos * 60, "usado": False}
        return True

    def valido(self, token_hash):
        t = self.tokens.get(token_hash)
        return bool(t) and not t["usado"] and self.agora < t["expira"]

    def consumir(self, token_hash, novo_hash):
        if not self.valido(token_hash):
            return None
        t = self.tokens[token_hash]
        t["usado"] = True
        for u in self.usuarios.usuarios.values():
            if u["id"] == t["usuario_id"]:
                u["senha_hash"] = novo_hash
        self.sessoes.sessoes = {k: v for k, v in self.sessoes.sessoes.items() if v != t["usuario_id"]}
        return t["usuario_id"]


class InteresseDAOFalso:
    def __init__(self):
        self.por_usuario = {}

    def substituir(self, usuario_id, lista):
        self.por_usuario[usuario_id] = [p.strip() for p in lista if p.strip()]
        return True

    def listar_por_usuario(self, usuario_id):
        return self.por_usuario.get(usuario_id, [])


class EditalDAOFalso:
    editais = [
        {"id": 1, "titulo": "Mestrado em Computação", "link": "https://u.br/1", "resumo": None},
        {"id": 2, "titulo": "Doutorado em Direito", "link": "https://u.br/2", "resumo": None},
    ]

    def listar_todos(self):
        return self.editais

    def listar_por_palavras(self, palavras):
        return [e for e in self.editais if any(p.lower() in e["titulo"].lower() for p in palavras)]


def usar_daos_falsos():
    server.usuario_dao = UsuarioDAOFalso()
    server.interesse_dao = InteresseDAOFalso()
    server.edital_dao = EditalDAOFalso()
    server.sessao_dao = SessaoDAOFalso()
    server.recuperacao_dao = RecuperacaoDAOFalso(server.usuario_dao, server.sessao_dao)


def demo():
    usar_daos_falsos()

    disparos = []
    # Troca a função inteira (não só executar_scraper): o lock do scraper agora usa
    # advisory lock do Postgres, e este teste roda sem banco.
    server.rodar_scraper_uma_vez = lambda: disparos.append(1)

    cliente = TestClient(server.app)

    novo = {"nome": "Ana", "email": "ana@x.br", "senha": "senha123",
            "nivel_graduacao": "mestrado", "interesses": ["computação"]}

    curta = cliente.post("/cadastro", json={**novo, "senha": "123"})
    assert curta.status_code == 400, f"senha curta devia falhar, veio {curta.status_code}"

    assert cliente.post("/cadastro", json=novo).status_code == 200
    assert cliente.post("/cadastro", json=novo).status_code == 400, "e-mail duplicado devia falhar"

    errada = cliente.post("/login", json={"email": "ana@x.br", "senha": "outra"})
    assert errada.status_code == 401, "senha errada devia dar 401"

    login = cliente.post("/login", json={"email": "ana@x.br", "senha": "senha123"})
    assert login.status_code == 200, login.text
    auth = {"Authorization": f"Bearer {login.json()['token']}"}

    assert cliente.get("/me/interesses").status_code == 401, "sem token devia dar 401"
    assert cliente.get("/me/interesses", headers={"Authorization": "Bearer inventado"}).status_code == 401

    assert cliente.get("/me/interesses", headers=auth).json() == ["computação"]

    salvou = cliente.put("/me/interesses", json={"interesses": ["direito", "  ", " ia "]}, headers=auth)
    assert salvou.json() == ["direito", "ia"], salvou.json()

    meus = cliente.get("/me/editais", headers=auth).json()
    assert [e["id"] for e in meus] == [2], f"devia casar só o de direito, veio {meus}"

    assert len(cliente.get("/editais").json()) == 2

    assert cliente.post("/scraper/rodar", headers=auth).status_code == 200
    assert disparos == [1], "o scraper devia ter sido disparado uma vez"

    assert cliente.get("/", follow_redirects=False).headers["location"] == "/frontend/login.html"

    assert cliente.post("/logout", headers=auth).status_code == 200
    assert cliente.get("/me/interesses", headers=auth).status_code == 401, "token devia morrer após logout"

    assert cliente.post("/login", json={"email": "  ANA@x.br ", "senha": "senha123"}).status_code == 200, \
        "e-mail com maiúscula/espaço devia achar a mesma conta"

    print("OK: cadastro, login, sessão, interesses, filtro de editais, disparo do scraper e logout.")
    recuperacao()


def recuperacao():
    usar_daos_falsos()
    links = []
    server.enviar_recuperacao_senha = lambda email, nome, link, minutos: links.append((email, link))
    cliente = TestClient(server.app)
    cliente.post("/cadastro", json={"nome": "Bia", "email": "bia@x.br", "senha": "antiga123",
                                    "nivel_graduacao": "doutorado", "interesses": []})
    sessao_antiga = {"Authorization": "Bearer " + cliente.post(
        "/login", json={"email": "bia@x.br", "senha": "antiga123"}).json()["token"]}

    # Conta inexistente: mesma resposta, nenhum e-mail.
    fantasma = cliente.post("/senha/esqueci", json={"email": "ninguem@x.br"})
    real = cliente.post("/senha/esqueci", json={"email": "Bia@x.br"})
    assert fantasma.status_code == real.status_code == 200
    assert fantasma.json() == real.json(), "a resposta não pode revelar se a conta existe"
    assert len(links) == 1 and links[0][0] == "bia@x.br", links

    # Host forjado não muda o domínio do link (password reset poisoning).
    server.recuperacao_dao.agora += 120
    cliente.post("/senha/esqueci", json={"email": "bia@x.br"}, headers={"Host": "atacante.example"})
    assert len(links) == 2 and links[1][1].startswith(server.APP_URL + "/"), links[1][1]
    assert "atacante" not in links[1][1]
    links.pop(0)

    # Segundo pedido logo em seguida não dispara outro e-mail.
    cliente.post("/senha/esqueci", json={"email": "bia@x.br"})
    assert len(links) == 1, "pedido repetido em menos de 1 minuto não devia mandar outro e-mail"

    token = links[0][1].split("#token=")[1]
    assert "/frontend/redefinir-senha.html#token=" in links[0][1]
    assert token not in str(server.recuperacao_dao.tokens), "o banco guarda só o hash do token"
    assert cliente.post("/senha/validar", json={"token": token}).json() == {"valido": True}
    assert cliente.post("/senha/validar", json={"token": "inventado"}).json() == {"valido": False}

    curta = cliente.post("/senha/redefinir", json={"token": token, "senha": "123"})
    assert curta.status_code == 400, "senha curta devia falhar"
    assert cliente.post("/senha/validar", json={"token": token}).json() == {"valido": True}, \
        "erro de validação não pode queimar o token"

    assert cliente.post("/senha/redefinir", json={"token": token, "senha": "nova12345"}).status_code == 200
    assert cliente.get("/me/interesses", headers=sessao_antiga).status_code == 401, \
        "trocar a senha devia encerrar as sessões abertas"
    assert cliente.post("/login", json={"email": "bia@x.br", "senha": "antiga123"}).status_code == 401
    assert cliente.post("/login", json={"email": "bia@x.br", "senha": "nova12345"}).status_code == 200

    reuso = cliente.post("/senha/redefinir", json={"token": token, "senha": "outra12345"})
    assert reuso.status_code == 400, "o link vale uma vez só"

    # Link vencido.
    server.recuperacao_dao.agora += 120
    cliente.post("/senha/esqueci", json={"email": "bia@x.br"})
    token2 = links[-1][1].split("#token=")[1]
    server.recuperacao_dao.agora += 31 * 60
    assert cliente.post("/senha/redefinir", json={"token": token2, "senha": "outra12345"}).status_code == 400, \
        "link com mais de 30 minutos devia falhar"

    print("OK: recuperação de senha (resposta neutra, limite de pedidos, hash do token, uso único, "
          "validade e fim das sessões).")


def servir():
    """Sobe a API com dados falsos, só para conferir o front sem Postgres."""
    import uvicorn

    usar_daos_falsos()
    # Amostra no formato que o scraper realmente grava, para o front mostrar as
    # etiquetas de instituição e de prazo como mostraria em produção.
    server.edital_dao.editais = [
        {"id": 1, "titulo": "MESTRADO EM CIÊNCIA DA COMPUTAÇÃO - PPGCC EDITAL 02/2026 (inscrições: 10/09/2026 a 19/09/2026)",
         "link": "https://sigaa.ufpa.br/sigaa/public/programa/portal.jsf?id=1#ps1", "resumo": "[UFPA] Contém: computação"},
        {"id": 2, "titulo": "DOUTORADO EM RECURSOS NATURAIS DA AMAZÔNIA (inscrições: 01/10/2026 a 30/11/2026)",
         "link": "https://sigaa.ufopa.edu.br/sigaa/public/programa/portal.jsf?id=2#ps2", "resumo": "[UFOPA] Contém: amazônia"},
        {"id": 3, "titulo": "PROCESSO SELETIVO PARA O CURSO DE PÓS-GRADUAÇÃO LATO SENSU EM ENFERMAGEM DO TRABALHO",
         "link": "https://sistemas.uepa.br/sgps/selecao/#enfermagem", "resumo": "[UEPA] Contém: enfermagem"},
        {"id": 4, "titulo": "Ufra abre processo seletivo de professor bolsista para especialização",
         "link": "https://novo.ufra.edu.br/noticia-4", "resumo": "[UFRA] Contém: especialização"},
    ]
    server.rodar_scraper_uma_vez = lambda: print("Modo demo: scraper não roda de verdade.")

    TestClient(server.app).post("/cadastro", json={
        "nome": "Usuária Demo", "email": "demo@posemfoco.br", "senha": "demo1234",
        "nivel_graduacao": "mestrado", "interesses": ["computação"],
    })

    print("Front: http://127.0.0.1:8000/frontend/login.html  (demo@posemfoco.br / demo1234)")
    uvicorn.run(server.app, host="127.0.0.1", port=8000, log_level="warning")


if __name__ == "__main__":
    servir() if "--servir" in sys.argv else demo()
