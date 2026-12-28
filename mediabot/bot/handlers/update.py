"""
/update: pull + redeploy de stacks de Portainer.

La lista de stacks se pide a Portainer en cada uso (no hay IDs fijos): si se
crea un stack nuevo, aparece solo. Los stacks desde git se redeployan con
/git/redeploy; los creados en el editor web, reenviando su compose y su env.
"""
import logging
import os

import httpx
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes

from ..auth import restricted

logger = logging.getLogger(__name__)

PORTAINER_URL = os.environ.get("PORTAINER_URL", "")
PORTAINER_API_TOKEN = os.environ.get("PORTAINER_API_TOKEN", "")
# Stack donde corre este bot: se actualiza último porque al redeployarlo el bot se reinicia.
SELF_STACK = os.environ.get("SELF_STACK", "arrstack")


def _headers():
    return {"X-API-Key": PORTAINER_API_TOKEN}


async def _list_stacks(client: httpx.AsyncClient) -> list[dict]:
    resp = await client.get(f"{PORTAINER_URL}/api/stacks", headers=_headers())
    resp.raise_for_status()
    stacks = [s for s in resp.json() if s.get("Status") == 1]   # 1 = activo
    return sorted(stacks, key=lambda s: s["Name"])


async def _redeploy(client: httpx.AsyncClient, stack: dict) -> httpx.Response:
    sid, endpoint = stack["Id"], stack["EndpointId"]
    env = stack.get("Env") or []
    git = stack.get("GitConfig")
    if git:
        return await client.put(
            f"{PORTAINER_URL}/api/stacks/{sid}/git/redeploy",
            params={"endpointId": endpoint},
            headers=_headers(),
            json={
                "env": env,
                "prune": False,
                "pullImage": True,
                "repositoryReferenceName": git.get("ReferenceName", ""),
                "repositoryAuthentication": bool(git.get("Authentication")),
            },
        )
    file_resp = await client.get(
        f"{PORTAINER_URL}/api/stacks/{sid}/file",
        params={"endpointId": endpoint},
        headers=_headers(),
    )
    file_resp.raise_for_status()
    return await client.put(
        f"{PORTAINER_URL}/api/stacks/{sid}",
        params={"endpointId": endpoint},
        headers=_headers(),
        json={
            "StackFileContent": file_resp.json()["StackFileContent"],
            "Env": env,
            "PullImage": True,
            "Prune": False,
        },
    )


@restricted
async def update_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not PORTAINER_URL:
        await update.message.reply_text("❌ PORTAINER_URL no está configurado")
        return
    try:
        async with httpx.AsyncClient(timeout=20, verify=False) as client:
            stacks = await _list_stacks(client)
    except httpx.HTTPError as e:
        await update.message.reply_text(f"❌ No pude leer los stacks de Portainer: {e}")
        return

    if context.args:
        wanted = context.args[0].lower()
        names = [s["Name"] for s in stacks]
        if wanted != "todos" and wanted not in names:
            await update.message.reply_text(
                f"No conozco el stack '{wanted}'.\nStacks: {', '.join(names)}"
            )
            return
        stacks_to_ask = [wanted]
    else:
        stacks_to_ask = None

    if stacks_to_ask:
        target = stacks_to_ask[0]
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ Confirmar", callback_data=f"upd_{target}"),
            InlineKeyboardButton("❌ Cancelar", callback_data="upd_cancel"),
        ]])
        await update.message.reply_text(
            f"¿Actualizar *{target}*? Hace pull + redeploy de sus containers.",
            reply_markup=keyboard,
            parse_mode="Markdown",
        )
        return

    rows = []
    row = []
    for s in stacks:
        icon = "🌿" if s.get("GitConfig") else "📝"
        row.append(InlineKeyboardButton(f"{icon} {s['Name']}", callback_data=f"upd_{s['Name']}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([
        InlineKeyboardButton("🔄 Todos", callback_data="upd_todos"),
        InlineKeyboardButton("❌ Cancelar", callback_data="upd_cancel"),
    ])
    await update.message.reply_text(
        "¿Qué stack actualizo? (🌿 desde git, 📝 editor web)",
        reply_markup=InlineKeyboardMarkup(rows),
    )


@restricted
async def update_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if query.data == "upd_cancel":
        await query.edit_message_text("Cancelado.")
        return

    target = query.data.removeprefix("upd_")
    try:
        async with httpx.AsyncClient(timeout=300, verify=False) as client:
            stacks = await _list_stacks(client)
            if target == "todos":
                selected = stacks
            else:
                selected = [s for s in stacks if s["Name"] == target]
            if not selected:
                await query.edit_message_text(f"No conozco el stack '{target}'.")
                return
            # El stack del bot, último: al redeployarlo el bot se reinicia.
            selected.sort(key=lambda s: s["Name"] == SELF_STACK)

            lines = []
            for s in selected:
                name = s["Name"]
                if name == SELF_STACK:
                    lines.append(f"⏳ {name} (el bot se reinicia; si no vuelve el ✅, mirá Portainer)")
                else:
                    lines.append(f"⏳ {name}...")
                await query.edit_message_text("\n".join(lines))
                try:
                    resp = await _redeploy(client, s)
                    ok = resp.status_code == 200
                    detail = "" if ok else f" ({resp.status_code}: {resp.text[:150]})"
                except httpx.HTTPError as e:
                    ok, detail = False, f" ({e})"
                lines[-1] = f"{'✅' if ok else '❌'} {name}{detail}"
                logger.info(f"Redeploy {name}: {'ok' if ok else detail}")
                await query.edit_message_text("\n".join(lines))
    except httpx.HTTPError as e:
        await query.edit_message_text(f"❌ Error al contactar Portainer: {e}")
