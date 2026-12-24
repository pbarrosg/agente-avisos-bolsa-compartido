"""Envío de alertas: ntfy (push al móvil), Telegram y correo (SMTP)."""
import os
import smtplib
from email.message import EmailMessage

import requests


def _split(body: str, limit: int = 3800) -> list[str]:
    """Trozos por líneas: ntfy convierte en archivo adjunto los mensajes de más de 4096 bytes."""
    parts, cur = [], ""
    for line in body.split("\n"):
        if cur and len((cur + "\n" + line).encode()) > limit:
            parts.append(cur)
            cur = line
        else:
            cur = cur + "\n" + line if cur else line
    return parts + [cur]


def _ntfy(title, body, urgent):
    topic = os.getenv("NTFY_TOPIC")
    if not topic:
        return False
    server = (os.getenv("NTFY_SERVER") or "https://ntfy.sh").rstrip("/")
    headers = {"Title": title.encode("utf-8"), "Tags": "chart_with_upwards_trend",
               "Priority": "high" if urgent else "default"}
    if os.getenv("NTFY_TOKEN"):
        headers["Authorization"] = f"Bearer {os.getenv('NTFY_TOKEN')}"
    parts = _split(body)
    for i, part in enumerate(parts, 1):
        if len(parts) > 1:
            headers["Title"] = f"{title} ({i}/{len(parts)})".encode("utf-8")
        requests.post(f"{server}/{topic}", data=part.encode("utf-8"), headers=headers, timeout=20).raise_for_status()
    return True


def _telegram(title, body, urgent):
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not (token and chat):
        return False
    requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                  json={"chat_id": chat, "text": f"{title}\n\n{body}"}, timeout=20).raise_for_status()
    return True


def _email(title, body, urgent):
    host, to = os.getenv("SMTP_HOST"), os.getenv("EMAIL_TO")
    if not (host and to):
        return False
    msg = EmailMessage()
    msg["Subject"] = title
    msg["From"] = os.getenv("EMAIL_FROM") or os.getenv("SMTP_USER")
    msg["To"] = to
    msg.set_content(body)
    with smtplib.SMTP(host, int(os.getenv("SMTP_PORT") or "587"), timeout=30) as s:
        s.starttls()
        if os.getenv("SMTP_USER"):
            s.login(os.getenv("SMTP_USER"), os.getenv("SMTP_PASSWORD", ""))
        s.send_message(msg)
    return True


def send(title: str, body: str, urgent: bool = False) -> list[str]:
    """Envía por todos los canales configurados. Devuelve los usados."""
    sent, errors = [], []
    for name, fn in (("ntfy", _ntfy), ("telegram", _telegram), ("email", _email)):
        try:
            if fn(title, body, urgent):
                sent.append(name)
        except Exception as e:  # un canal caído no debe tumbar los demás
            errors.append(f"{name}: {e}")
    for e in errors:
        print(f"[notify] error {e}")
    if not sent and not errors:
        print("[notify] ningún canal configurado; mensaje solo en el log")
    if errors and not sent:
        raise RuntimeError("no se pudo enviar la alerta por ningún canal")
    return sent
