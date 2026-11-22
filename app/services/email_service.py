import html
import logging
import os
import smtplib
import ssl
from email.message import EmailMessage

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

EMAIL_REMETENTE = os.getenv("EMAIL_ADDRESS")
SENHA_APP = os.getenv("EMAIL_PASSWORD")

# Mesma identidade do front: papel, tinta e urucum. E-mail não carrega fonte externa com
# segurança, então fica na serifa e na sem serifa do próprio sistema do leitor.
_LAYOUT = """<!DOCTYPE html>
<html lang="pt-BR">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>{titulo}</title></head>
<body style="margin:0;padding:0;background:#f4efe4;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f4efe4;">
<tr><td align="center" style="padding:32px 16px;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;background:#fbf8f1;border:1px solid #d8d0bf;">
    <tr><td style="padding:28px 32px 18px;border-bottom:3px double #1c1a15;">
      <p style="margin:0 0 4px;font:600 12px/1.4 Arial,Helvetica,sans-serif;letter-spacing:.12em;text-transform:uppercase;color:#4a463d;">Boletim de editais &middot; Região Norte</p>
      <p style="margin:0;font:700 26px/1.2 Georgia,'Times New Roman',serif;color:#1c1a15;">PósEmFoco</p>
    </td></tr>
    <tr><td style="padding:26px 32px 30px;font:17px/1.6 Arial,Helvetica,sans-serif;color:#1c1a15;">
      {corpo}
    </td></tr>
    <tr><td style="padding:16px 32px;border-top:1px solid #d8d0bf;font:13px/1.5 Arial,Helvetica,sans-serif;color:#4a463d;">
      {rodape}
    </td></tr>
  </table>
</td></tr>
</table>
</body>
</html>"""

_BOTAO = ('<a href="{link}" style="display:inline-block;padding:13px 22px;background:#a8361a;color:#ffffff;'
          'font:700 16px/1 Arial,Helvetica,sans-serif;text-decoration:none;border-radius:4px;">{texto}</a>')


def _montar(assunto, destinatario, texto, titulo_html, corpo_html, rodape_html):
    msg = EmailMessage()
    msg['Subject'] = assunto
    msg['From'] = EMAIL_REMETENTE
    msg['To'] = destinatario
    msg.set_content(texto)
    msg.add_alternative(_LAYOUT.format(titulo=titulo_html, corpo=corpo_html, rodape=rodape_html), subtype='html')
    return msg


def _enviar(msg) -> bool:
    if not (EMAIL_REMETENTE and SENHA_APP):
        logger.warning("EMAIL_ADDRESS/EMAIL_PASSWORD não configurados: e-mail para %s não enviado.", msg['To'])
        return False
    try:
        with smtplib.SMTP_SSL('smtp.gmail.com', 465, context=ssl.create_default_context()) as smtp:
            smtp.login(EMAIL_REMETENTE, SENHA_APP)
            smtp.send_message(msg)
        print(f"   -> E-mail enviado para {msg['To']}")
        return True
    except Exception as e:
        print(f"   -> Erro ao enviar e-mail: {e}")
        return False


def enviar_notificacao(email_destinatario, titulo_edital, link_edital, palavra_chave, universidade="instituição"):
    # Título e link vêm de páginas de terceiros: escapados antes de entrar no HTML.
    t, l, p, u = (html.escape(str(x)) for x in (titulo_edital, link_edital, palavra_chave, universidade))

    texto = (f"Olá!\n\nSaiu um edital que combina com o seu interesse \"{palavra_chave}\".\n\n"
             f"{universidade}\n{titulo_edital}\n\nLeia o edital completo: {link_edital}\n\n"
             "Para mudar as palavras-chave, entre no PósEmFoco.\n")
    corpo = (
        f'<p style="margin:0 0 18px;">Saiu um edital que combina com o seu interesse '
        f'<strong>“{p}”</strong>.</p>'
        f'<p style="margin:0 0 4px;font:700 12px/1.4 Arial,Helvetica,sans-serif;letter-spacing:.1em;'
        f'text-transform:uppercase;color:#a8361a;">{u}</p>'
        f'<p style="margin:0 0 24px;font:700 21px/1.35 Georgia,\'Times New Roman\',serif;">{t}</p>'
        f'<p style="margin:0;">{_BOTAO.format(link=l, texto="Ler o edital")}</p>'
    )
    rodape = "Você recebe este aviso porque cadastrou essa palavra-chave no PósEmFoco. Para mudar, entre no painel."
    _enviar(_montar(f"Novo edital: {titulo_edital[:70]}", email_destinatario, texto, t, corpo, rodape))


def enviar_recuperacao_senha(email_destinatario, nome, link, minutos_validade):
    primeiro_nome = html.escape((nome or "").split(" ")[0]) or "Olá"
    texto = (f"{primeiro_nome}, recebemos um pedido para criar uma nova senha no PósEmFoco.\n\n"
             f"Abra este link para escolher a nova senha (vale por {minutos_validade} minutos e só uma vez):\n"
             f"{link}\n\nNão foi você? Ignore este e-mail: sua senha atual continua valendo.\n")
    corpo = (
        f'<p style="margin:0 0 14px;">{primeiro_nome}, recebemos um pedido para criar uma nova senha '
        f'na sua conta.</p>'
        f'<p style="margin:0 0 24px;">{_BOTAO.format(link=html.escape(link), texto="Criar nova senha")}</p>'
        f'<p style="margin:0 0 14px;color:#4a463d;font-size:15px;">O link vale por {minutos_validade} minutos '
        f'e funciona uma única vez. Se o botão não abrir, copie este endereço no navegador:<br>'
        f'<span style="word-break:break-all;">{html.escape(link)}</span></p>'
    )
    rodape = "Não foi você? Ignore este e-mail. Sua senha atual continua valendo."
    if not (EMAIL_REMETENTE and SENHA_APP):
        # Só sem SMTP configurado (ambiente local): o link sai no log para dar para testar o
        # fluxo inteiro. Com SMTP, o link nunca vai para o log, nem quando o envio falha.
        logger.warning("[DEV] Link de recuperação para %s: %s", email_destinatario, link)
        return
    _enviar(_montar("Crie uma nova senha no PósEmFoco", email_destinatario, texto, "Nova senha", corpo, rodape))
