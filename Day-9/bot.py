import asyncio
import logging
import os
import sys
import traceback
from uuid import uuid4

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

from groq import APIError
from langgraph.errors import GraphRecursionError
from langgraph.types import Command
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from app import configure_logging
from team import graph, initial_team_state
from tools import RequestStorageError, send_admin_notification_email


logger = logging.getLogger("campus_buddy")
configure_logging()


def _print_redacted_traceback():
    rendered = traceback.format_exc()
    for variable in (
        "GROQ_API_KEY",
        "TELEGRAM_BOT_TOKEN",
        "OWNER_CHAT_ID",
        "SHEET_ID",
        "GMAIL_ADDRESS",
        "GMAIL_APP_PASSWORD",
        "OWNER_EMAIL",
    ):
        secret = os.getenv(variable)
        if secret:
            rendered = rendered.replace(secret, "[REDACTED]")
    print(rendered, file=sys.stderr, end="")


def _thread_config(thread_id):
    return {
        "recursion_limit": 15,
        "configurable": {"thread_id": thread_id},
    }


def _conversation_thread(context, chat_id, user_id):
    threads = context.application.bot_data.setdefault("conversation_threads", {})
    key = f"{chat_id}:{user_id}"
    if key not in threads:
        threads[key] = str(uuid4())
    return key, threads[key]


async def _safe_reply(message, text):
    try:
        await message.reply_text(text)
    except TelegramError:
        logger.warning("Telegram could not deliver a student message")


async def _safe_answer(query, text, show_alert=False):
    try:
        await query.answer(text, show_alert=show_alert)
    except TelegramError:
        logger.warning("Telegram could not acknowledge an approval action")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    user = update.effective_user
    if chat is None or user is None or update.effective_message is None:
        return
    _conversation_thread(context, chat.id, user.id)
    await _safe_reply(
        update.effective_message,
        "Welcome to Campus Buddy. Send a college question or describe a "
        "student service request.",
    )


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    if chat is None or user is None or message is None or not message.text:
        return

    conversation_key, thread_id = _conversation_thread(
        context,
        chat.id,
        user.id,
    )
    statuses = context.application.bot_data.setdefault("approval_status", {})
    pending = context.application.bot_data.setdefault("pending_approvals", {})
    current_status = statuses.get(thread_id)
    if current_status in {"pending", "processing"}:
        waiting_message = (
            "Campus Buddy is processing your message."
            if current_status == "processing"
            else "Your request is waiting for an administrator's decision. "
            "I'll update you when it is processed."
        )
        await _safe_reply(
            message,
            waiting_message,
        )
        return

    statuses[thread_id] = "processing"
    try:
        result = await asyncio.to_thread(
            graph.invoke,
            initial_team_state(message.text),
            config=_thread_config(thread_id),
        )
    except GraphRecursionError:
        statuses.pop(thread_id, None)
        logger.error("Telegram workflow reached its recursion limit")
        await _safe_reply(
            message,
            "Campus Buddy reached its workflow limit. Please try again later."
        )
        return
    except APIError:
        statuses.pop(thread_id, None)
        logger.error("Telegram workflow could not reach the Groq service")
        await _safe_reply(
            message,
            "Campus Buddy is temporarily unable to answer. Please try again later."
        )
        return
    except RequestStorageError:
        statuses[thread_id] = "failed"
        logger.error("Telegram workflow could not store an approved request")
        await _safe_reply(
            message,
            "Your request was approved, but could not be stored. "
            "Please contact the college helpdesk."
        )
        return

    interruptions = result.get("__interrupt__", ())
    if interruptions:
        interrupt_value = interruptions[0].value
        request = interrupt_value.get("request", {})
        statuses[thread_id] = "pending"
        pending[thread_id] = {
            "student_chat_id": chat.id,
            "conversation_key": conversation_key,
            "request": request,
        }
        await asyncio.to_thread(send_admin_notification_email, request)

        keyboard = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        "Approve",
                        callback_data=f"yes|{thread_id}",
                    ),
                    InlineKeyboardButton(
                        "Reject",
                        callback_data=f"no|{thread_id}",
                    ),
                ]
            ]
        )
        approval_text = (
            "Campus Buddy request awaiting approval\n\n"
            f"Request ID: {request.get('request_id', 'Not available')}\n"
            f"Student: {request.get('student_name', '')}\n"
            f"Service: {request.get('service', '')}\n"
            f"Reason: {request.get('reason', '')}"
        )
        try:
            await context.bot.send_message(
                chat_id=context.application.bot_data["owner_chat_id"],
                text=approval_text,
                reply_markup=keyboard,
            )
        except TelegramError:
            statuses[thread_id] = "notification_failed"
            pending.pop(thread_id, None)
            context.application.bot_data["conversation_threads"].pop(
                conversation_key,
                None,
            )
            logger.error("Telegram could not deliver an approval notification")
            await _safe_reply(
                message,
                "I couldn't notify the administrator. Please contact the "
                "college helpdesk before submitting this request again."
            )
            return

        logger.info("Telegram submitted a request for admin approval")
        await _safe_reply(
            message,
            "Your request was sent to the administrator for approval. "
            "I'll send you the decision here."
        )
        return

    statuses[thread_id] = "completed"
    await _safe_reply(
        message,
        result.get("reply") or "Campus Buddy couldn't prepare a response."
    )


async def handle_approval(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query is None:
        return

    owner_chat_id = context.application.bot_data["owner_chat_id"]
    if str(query.from_user.id) != str(owner_chat_id):
        await _safe_answer(
            query,
            "Only the configured administrator can decide.",
            show_alert=True,
        )
        logger.warning("Rejected an unauthorized Telegram approval action")
        return
    if query.message is None or str(query.message.chat_id) != str(owner_chat_id):
        await _safe_answer(
            query,
            "Use the administrator approval message.",
            show_alert=True,
        )
        return

    try:
        answer, thread_id = query.data.split("|", maxsplit=1)
    except (AttributeError, ValueError):
        await _safe_answer(query, "This approval action is invalid.", show_alert=True)
        return
    if answer not in {"yes", "no"} or not thread_id:
        await _safe_answer(query, "This approval action is invalid.", show_alert=True)
        return

    pending = context.application.bot_data.setdefault("pending_approvals", {})
    statuses = context.application.bot_data.setdefault("approval_status", {})
    locks = context.application.bot_data.setdefault("approval_locks", {})
    lock = locks.setdefault(thread_id, asyncio.Lock())

    async with lock:
        if statuses.get(thread_id) != "pending" or thread_id not in pending:
            await _safe_answer(
                query,
                "This request has already been processed.",
                show_alert=True,
            )
            return

        statuses[thread_id] = "processing"
        request_info = pending[thread_id]
        try:
            result = await asyncio.to_thread(
                graph.invoke,
                Command(resume=answer),
                config=_thread_config(thread_id),
            )
        except GraphRecursionError:
            statuses[thread_id] = "failed"
            pending.pop(thread_id, None)
            logger.error("Approval workflow reached its recursion limit")
            await _safe_answer(
                query,
                "The workflow limit was reached; please try again.",
                show_alert=True,
            )
            return
        except RequestStorageError:
            statuses[thread_id] = "failed"
            pending.pop(thread_id, None)
            logger.error("Approved request could not be stored")
            await _safe_answer(
                query,
                "Approval succeeded, but storage failed. Contact the helpdesk.",
                show_alert=True,
            )
            try:
                await context.bot.send_message(
                    chat_id=request_info["student_chat_id"],
                    text=(
                        "Your request was approved, but Campus Buddy could not "
                        "store it. Please contact the college helpdesk."
                    ),
                )
            except TelegramError:
                logger.warning("Telegram could not deliver a storage failure notice")
            return
        except APIError:
            statuses[thread_id] = "pending"
            logger.error("Approval workflow could not complete")
            await _safe_answer(
                query,
                "Campus Buddy could not complete this decision; please retry.",
                show_alert=True,
            )
            return

        statuses[thread_id] = "completed"
        pending.pop(thread_id, None)
        decision_text = "approved" if answer == "yes" else "rejected"
        await _safe_answer(query, f"Request {decision_text}.")
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except TelegramError:
            logger.warning("Telegram could not update a completed approval message")

        reply = result.get("reply") or f"Your request was {decision_text}."
        try:
            await context.bot.send_message(
                chat_id=request_info["student_chat_id"],
                text=reply,
            )
        except TelegramError:
            logger.warning("Telegram could not deliver a student decision message")

        logger.info("Telegram admin decision completed")


def build_application():
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    owner_chat_id = os.getenv("OWNER_CHAT_ID")
    if not token:
        raise ValueError("TELEGRAM_BOT_TOKEN is not configured in .env.")
    if not owner_chat_id:
        raise ValueError("OWNER_CHAT_ID is not configured in .env.")
    try:
        owner_id = int(owner_chat_id)
    except ValueError as error:
        raise ValueError("OWNER_CHAT_ID must be a Telegram numeric ID.") from error

    application = Application.builder().token(token).build()
    application.bot_data["owner_chat_id"] = owner_id
    application.bot_data["conversation_threads"] = {}
    application.bot_data["pending_approvals"] = {}
    application.bot_data["approval_status"] = {}
    application.bot_data["approval_locks"] = {}
    application.add_handler(CommandHandler("start", start))
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message)
    )
    application.add_handler(
        CallbackQueryHandler(handle_approval, pattern=r"^(yes|no)\|")
    )
    return application


def main():
    logger.info(
        "Startup checkpoint: main() entered (pid=%s, python=%s, cwd=%s)",
        os.getpid(),
        sys.executable,
        os.getcwd(),
    )
    try:
        logger.info("Startup checkpoint: before build_application()")
        application = build_application()
        logger.info("Startup checkpoint: build_application() completed")
        logger.info("Startup checkpoint: before Application.run_polling()")
        application.run_polling()
        logger.warning(
            "Startup checkpoint: Application.run_polling() returned; polling stopped"
        )
    except Exception:
        logger.error(
            "Startup checkpoint: exception raised; redacted traceback follows"
        )
        _print_redacted_traceback()
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
