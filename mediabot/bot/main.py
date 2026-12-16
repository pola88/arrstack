import logging
import asyncio
from telegram import BotCommand
from telegram.ext import ApplicationBuilder, CommandHandler, CallbackQueryHandler

from .config import settings
from .db.models import init_db

from .handlers.movie import movie_command, movie_callback
from .handlers.series import series_command, series_pick_callback, series_monitor_callback
from .handlers.status import status_command, wanted_command
from .handlers.subtitles import subtitles_command
from .handlers.search import search_command
from .handlers.monitor import monitor_command
from .handlers.help import help_command
from .handlers.history import history_command
from .handlers.queue import queue_command, queue_callback
from .handlers.quality import quality_command, quality_callback
from .handlers.plex import plex_command
from .handlers.delete import delete_command, delete_callback
from .handlers.update import update_cmd, update_callback
from .handlers.ha_bridge import ha_command, ha_callback

from .notifications.dispatcher import NotificationDispatcher
from .notifications.webhook_server import WebhookServer
from .notifications.poller import poll_loop

logging.basicConfig(
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
)
# httpx logs every request URL at INFO, which leaks secrets embedded in URLs
# (the HA webhook id, the Telegram bot token). Only log its warnings.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


async def post_init(application):
    await init_db()

    dispatcher = NotificationDispatcher(
        bot=application.bot,
        chat_ids=list(settings.allowed_user_ids),
    )
    application.bot_data["dispatcher"] = dispatcher

    webhook_server = WebhookServer(
        dispatcher=dispatcher,
        host=settings.webhook_host,
        port=settings.webhook_port,
    )
    await webhook_server.start()
    logger.info(f"Webhook server started on port {settings.webhook_port}")

    asyncio.create_task(poll_loop(dispatcher, interval=300))
    logger.info("Background poller started")

    await application.bot.set_my_commands([
        BotCommand("movie",     "Buscar y añadir película"),
        BotCommand("series",    "Buscar y añadir serie"),
        BotCommand("search",    "Búsqueda unificada Radarr + Sonarr"),
        BotCommand("status",    "Estado del stack"),
        BotCommand("wanted",    "Pendientes de descarga"),
        BotCommand("queue",     "Ver cola y cancelar descargas"),
        BotCommand("history",   "Historial reciente"),
        BotCommand("quality",   "Cambiar perfil de calidad"),
        BotCommand("monitor",   "Gestionar monitoreo de series"),
        BotCommand("delete",    "Eliminar película o serie"),
        BotCommand("subtitles", "Subtítulos pendientes"),
        BotCommand("plex",      "Buscar en tu biblioteca Plex"),
        BotCommand("update",    "Actualizar stacks de Portainer"),
        BotCommand("estado",    "Alarma: estado"),
        BotCommand("armar",     "Alarma: armar"),
        BotCommand("desarmar",  "Alarma: desarmar"),
        BotCommand("help",      "Lista de comandos"),
    ])
    logger.info("Bot commands registered")


def build_app():
    app = (
        ApplicationBuilder()
        .token(settings.telegram_bot_token)
        .post_init(post_init)
        .build()
    )

    # ── Commands ──────────────────────────────────────────────────────────────
    app.add_handler(CommandHandler("start",     help_command))
    app.add_handler(CommandHandler("help",      help_command))
    app.add_handler(CommandHandler("movie",     movie_command))
    app.add_handler(CommandHandler("series",    series_command))
    app.add_handler(CommandHandler("search",    search_command))
    app.add_handler(CommandHandler("status",    status_command))
    app.add_handler(CommandHandler("wanted",    wanted_command))
    app.add_handler(CommandHandler("queue",     queue_command))
    app.add_handler(CommandHandler("history",   history_command))
    app.add_handler(CommandHandler("quality",   quality_command))
    app.add_handler(CommandHandler("monitor",   monitor_command))
    app.add_handler(CommandHandler("delete",    delete_command))
    app.add_handler(CommandHandler("subtitles", subtitles_command))
    app.add_handler(CommandHandler("plex",      plex_command))
    app.add_handler(CommandHandler("update",    update_cmd))

    # ── Home Assistant: comandos de la alarma → webhook de HA ────────────────
    app.add_handler(CommandHandler(settings.ha_command_list, ha_command))

    # ── Callbacks — patterns cubren todos los prefijos posibles ───────────────
    app.add_handler(CallbackQueryHandler(
        movie_callback,
        pattern="^mv_"           # mv_pick: mv_page: mv_confirm mv_cancel
    ))
    app.add_handler(CallbackQueryHandler(
        series_pick_callback,
        pattern="^sv_pick:|^sv_page:|^sv_cancel$"
    ))
    app.add_handler(CallbackQueryHandler(
        series_monitor_callback,
        pattern="^sv_monitor:"
    ))
    app.add_handler(CallbackQueryHandler(
        queue_callback,
        pattern="^queue_"
    ))
    app.add_handler(CallbackQueryHandler(
        quality_callback,
        pattern="^quality_"
    ))
    app.add_handler(CallbackQueryHandler(
        delete_callback,
        pattern="^delete_"
    ))
    app.add_handler(CallbackQueryHandler(
        update_callback,
        pattern="^upd_"
    ))
    # Botones de HA (alarma): su callback_data empieza con "/"
    app.add_handler(CallbackQueryHandler(
        ha_callback,
        pattern="^/"
    ))

    return app


def main():
    app = build_app()
    logger.info("Starting bot (long polling)...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()