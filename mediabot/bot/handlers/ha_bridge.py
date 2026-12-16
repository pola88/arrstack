"""
Puente con Home Assistant.

El bot es el único que recibe updates de Telegram (long polling); HA usa el
mismo token en modo "broadcast" (solo envía). Los comandos y botones que son
de HA se reenvían a un webhook de HA, donde una automatización los convierte
en los eventos `telegram_command` / `telegram_callback` de siempre, así las
automatizaciones de HA no cambian.

- Comandos: los de HA_COMMANDS (por defecto /armar, /desarmar, /estado).
- Botones: callback_data que empieza con "/" (los del bot usan prefijos
  tipo mv_, sv_, queue_, ...).

No se filtra por usuario acá: HA ya valida user_id (y avisa los intentos no
autorizados), igual que cuando recibía directo de Telegram.
"""
import logging

import httpx
from telegram import Update
from telegram.ext import ContextTypes

from ..config import settings

logger = logging.getLogger(__name__)


def _user_fields(update: Update) -> dict:
    user = update.effective_user
    chat = update.effective_chat
    return {
        "user_id": user.id if user else None,
        "from_first": user.first_name if user else None,
        "from_last": user.last_name if user else None,
        "chat_id": chat.id if chat else None,
    }


async def _send_to_ha(payload: dict) -> bool:
    if not settings.ha_webhook_url:
        logger.error("HA_WEBHOOK_URL no está configurado")
        return False
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(settings.ha_webhook_url, json=payload)
        if resp.status_code >= 400:
            logger.error(f"HA respondió {resp.status_code} al reenviar {payload.get('type')}")
            return False
        return True
    except httpx.HTTPError as e:
        logger.error(f"No pude contactar a HA: {e}")
        return False


async def ha_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if msg is None or not msg.text:
        return
    parts = msg.text.split()
    command = parts[0].split("@")[0]          # "/armar@PHopsBot" -> "/armar"
    payload = {
        "type": "command",
        "command": command,
        "args": parts[1:],
        "text": msg.text,
        **_user_fields(update),
    }
    logger.info(f"Reenviando comando {command} a HA")
    if not await _send_to_ha(payload):
        await msg.reply_text("⚠️ Home Assistant no responde, probá de nuevo en un rato.")


async def ha_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    payload = {
        "type": "callback",
        "id": query.id,                        # HA lo usa en answer_callback_query
        "data": query.data,
        "chat_instance": query.chat_instance,
        "message": {
            "message_id": query.message.message_id if query.message else None,
            "chat": {"id": query.message.chat.id} if query.message else None,
        },
        **_user_fields(update),
    }
    logger.info(f"Reenviando botón {query.data} a HA")
    if not await _send_to_ha(payload):
        await query.answer("⚠️ Home Assistant no responde", show_alert=True)
    # Si llegó bien, HA contesta el callback (answer_callback_query).
