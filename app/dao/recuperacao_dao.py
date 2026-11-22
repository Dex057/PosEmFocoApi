from app.utils.db import get_connection


class RecuperacaoSenhaDAO:
    """Tokens de "esqueci minha senha". Recebe sempre o hash do token, nunca o token."""

    def pedido_recente(self, usuario_id, segundos=60):
        """Evita disparar vários e-mails seguidos para a mesma conta."""
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM recuperacao_senha WHERE usuario_id = %s "
                "AND criado_em > now() - make_interval(secs => %s)",
                (usuario_id, segundos),
            )
            achou = cursor.fetchone() is not None
            cursor.close()
            return achou
        except Exception as e:
            print(f"Erro ao consultar pedido de recuperação: {e}")
            return False
        finally:
            if conn:
                conn.close()

    def criar(self, usuario_id, token_hash, minutos_validade):
        """Grava um token novo e invalida os anteriores ainda não usados: só o último link vale."""
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM recuperacao_senha WHERE usuario_id = %s AND usado_em IS NULL",
                (usuario_id,),
            )
            cursor.execute(
                "INSERT INTO recuperacao_senha (token_hash, usuario_id, expira_em) "
                "VALUES (%s, %s, now() + make_interval(mins => %s))",
                (token_hash, usuario_id, minutos_validade),
            )
            conn.commit()
            cursor.close()
            return True
        except Exception as e:
            print(f"Erro ao criar pedido de recuperação: {e}")
            if conn:
                conn.rollback()
            return False
        finally:
            if conn:
                conn.close()

    def valido(self, token_hash):
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM recuperacao_senha WHERE token_hash = %s "
                "AND usado_em IS NULL AND expira_em > now()",
                (token_hash,),
            )
            achou = cursor.fetchone() is not None
            cursor.close()
            return achou
        except Exception as e:
            print(f"Erro ao validar token de recuperação: {e}")
            return False
        finally:
            if conn:
                conn.close()

    def consumir(self, token_hash, novo_senha_hash):
        """Troca a senha, queima o token e derruba as sessões abertas, tudo numa transação.

        Devolve o id do usuário, ou None se o token não existe, expirou ou já foi usado.
        """
        conn = get_connection()
        try:
            cursor = conn.cursor()
            # FOR UPDATE: dois cliques no mesmo link não trocam a senha duas vezes.
            cursor.execute(
                "SELECT usuario_id FROM recuperacao_senha WHERE token_hash = %s "
                "AND usado_em IS NULL AND expira_em > now() FOR UPDATE",
                (token_hash,),
            )
            linha = cursor.fetchone()
            if not linha:
                conn.rollback()
                return None
            usuario_id = linha['usuario_id'] if isinstance(linha, dict) else linha[0]

            cursor.execute("UPDATE usuario SET senha_hash = %s WHERE id = %s", (novo_senha_hash, usuario_id))
            cursor.execute("UPDATE recuperacao_senha SET usado_em = now() WHERE token_hash = %s", (token_hash,))
            cursor.execute("DELETE FROM sessao WHERE usuario_id = %s", (usuario_id,))
            conn.commit()
            cursor.close()
            return usuario_id
        except Exception as e:
            print(f"Erro ao redefinir senha: {e}")
            if conn:
                conn.rollback()
            return None
        finally:
            if conn:
                conn.close()
