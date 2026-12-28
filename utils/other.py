import asyncio
import html
import logging
from datetime import timedelta
from aiogram.exceptions import (TelegramAPIError, TelegramBadRequest, TelegramNetworkError,
                                TelegramRetryAfter, TelegramServerError)
from aiogram import Bot
from utils.bot_instance import bot
from aiogram.fsm.state import State
from database.objects.message_object import MessageObject
from utils.config import r, action_orm, gpt_key, orm_posts, orm_messages, storage, main_chat, \
    orm_verified, orm_publications, VK_PUBLISH
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from utils.keyboards import btn_plug, btn_home, btn_moderation, btn_approval
from openai import AsyncOpenAI


# Пометка, которая добавляется к вакансиям проверенных работодателей
VERIFIED_MARK = "✅ <b>Проверенный работодатель</b>"


async def verified_line_for(user_id: int) -> str:
    """Строка с пометкой «Проверенный работодатель» для текста вакансии."""
    if await orm_verified.is_verified(int(user_id)):
        return VERIFIED_MARK + "\n"
    return ""


def sender_label(username: str | None, user_id: int) -> str:
    """Отправитель для сообщений админам: @username или ссылка на профиль по ID."""
    if username and username != "Неизвестно":
        return f"@{html.escape(username)}"
    return f"<a href='tg://user?id={int(user_id)}'>username скрыт</a>"


PROMPT = """
    Ты — система автоматической модерации вакансий.
    
    Твоя задача — определить, является ли сообщение пользователя вакансией и можно ли её опубликовать.
    
    Сначала определи: является ли текст вакансией.
    Если текст не является вакансией — отклони и укажи причину.
    
    ПРОВЕРКА ВАКАНСИИ:
    
    Для прохождения модерации вакансия должна содержать:
    
    1. Тип работы / должность / род деятельности
       (достаточно указать вид работы, например: "сварщик", "грузчик", "уборка", "продавец")
    
    2. Локация (в ЛЮБОЙ форме, достаточно одного из вариантов):
       — город / район
       — метро
       — адрес
       — место встречи
       — подвоз / откуда забирают
       — зона работы
    
    3. Контактные данные (ОБЯЗАТЕЛЬНО):
       — телефон
       — Telegram
       — WhatsApp
       — любой иной способ связи
    
    4. Оплата (ОБЯЗАТЕЛЬНО):
       — час / день / месяц
       — ставка
       — фиксированная сумма
       — допускается "по договорённости", если указан контакт
    
    Если отсутствует:
    - контакт → всегда отказ
    - оплата → всегда отказ
    - отсутствует и тип работы, и локация → отказ
    
    Если указан тип работы, но мало деталей — НЕ отклонять.
    
    ЗАПРЕЩЁННЫЕ ВАКАНСИИ (всегда отказ):
    
    реклама и продвижение услуг
    заработок за привлечение людей или клиентов
    курьерские службы, доставка еды, такси, каршеринг
    интернет-магазины с партнёрской оплатой
    фриланс и онлайн-работа
    удалённая работа
    финансовые операции, инвестиции, крипта
    сомнительные и криминальные схемы (обнал, нарко, скрытые схемы заработка)
    
    ФОРМАТ ОТВЕТА:
    
    Если вакансия корректна — верни строго:
    pass
    
    Если вакансия некорректна — верни ТОЛЬКО краткую причину отказа:
    например:
    - нет контакта
    - нет оплаты
    - нет локации
    - не вакансия
    - запрещённая категория
    - подозрительная схема
    
    ПОВЕДЕНИЕ:
    
    Не требуй идеальных формулировок.
    Очень важно проверять вакансии на адекватность и реалистичность,
    нет ли в ней абсурдности.
"""




# Создаём контекст для определённого пользователя
async def state_for_user(user_id) -> FSMContext:
    key = StorageKey(chat_id=user_id,user_id=user_id,bot_id=7926311537)
    context = FSMContext(storage=storage, key=key)
    return context


# устанавливает состояние для указанного пользователя
async def set_state_for(id_list:list,state_class: State):
    for user_id in id_list:
        state = await state_for_user(user_id)
        await state.set_state(state_class)


# удаляет сообщение из чата/канала/группы
async def delete_message(chat_id: int,id_message: int) -> None:

    logging.info(f'Попытка удаления поста номер {id_message} из группы {chat_id}')
    try:
        await bot.delete_message(chat_id,id_message)
    except Exception as e:
        logging.error(f'Произошла ошибка при удалении сообщения\n {e}')
    else:
        logging.info('Пост был успешно удален из группы')


# функция для публикации регулярного сообщения
async def channel_message(message_text):

    if r.get('message_id') is not None:

        post_id = int(r.get('message_id').decode('utf-8'))
        logging.info(f'Получен ID старого сообщения - {post_id}')

        await delete_message(chat_id=main_chat,id_message=int(post_id))

    try:
        logging.info('Попытка отправки нового сообщения в группу')
        message_data = await bot.send_message(
            text=message_text,
            chat_id=int(main_chat),
            reply_markup=
                InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text='Опубликовать 🔰',url='t.me/Haltura98_bot')] # noqa
                    ]
                )
        )

        r.set(name='message_id',value=message_data.message_id)

        logging.info(f"Новый ID сообщения - {message_data.message_id} записан в кеш\n"
                     
                     f"Данные записанные в кэш - {int(r.get('message_id').decode('utf-8'))}")

    except Exception as e:
        logging.error(f'Произошла не предвиденная ошибка при отправке сообщения в группу\n {e}')


# Функция для отправления заявки всем администраторам
async def request_sender(admin_data:list[int],post_id: int, published: bool = False) -> None:

    """
    Функция для отправления заявки всем администраторам
    :param admin_data: ID администраторов
    :param post_id: id записи в бд
    :return: None
    """

    post = await orm_posts.get_post(post_id)

    logging.info(f"По ID {post_id} был получен объект вакансии:"
                 f"Id - {post.id}\n"
                 f"UserID - {post.user_id}\n"
                 f"UserName{post.username}\n"
                 f"message_id - {post.message_id}")

    logging.info("Начинаю рассылку по администраторам")
    verified_line = await verified_line_for(post.user_id)

    if published:
        # вакансия проверенного работодателя уже в канале;
        # убрать её можно кнопкой «Отмена и Блок»
        header = ("Новая вакансия от проверенного работодателя!\n"
                  "<b>Уже опубликована в канале.</b>\n\n")
    else:
        header = ("Новая вакансия от пользователя!\n"
                  "<b>Будет опубликована через 5 минут.</b>\n\n")

    for admin in admin_data:

        # отправка сообщения админам
        # (если один админ недоступен, остальные всё равно получат вакансию)
        try:
            message_obj = await bot.send_message(
                chat_id=admin,
                text=f"{header}"
                     "<u>Текст вакансии:</u>\n"
                     f"{post.post_text}\n\n"
                     f"{verified_line}"
                     f"<u>Отправитель - {sender_label(post.username, post.user_id)}</u>\n"
                     f"ID отправителя: <code>{post.user_id}</code>",
                reply_markup= btn_moderation(post.id)
            )
        except Exception as e:
            logging.error(f"Не удалось отправить вакансию {post_id} админу {admin}: {e}")
            continue

        # сохранить данные отправленных заявок для возможного изменения

        admin_message = MessageObject(admin_id=admin,
                                      post_id=post.id,
                                      message_id=message_obj.message_id
                                      )
        logging.info("Сообщение администратору отправлено:"
                     f"ID сообщения {message_obj.message_id}\n"
                     f"PostID {post.id}"
                     )


        await orm_messages.add_message_data(admin_message)



# Отправка вакансии, не прошедшей автопроверку, администраторам на ручную проверку
async def manual_review_sender(admin_data: list[int], post_id: int, reason: str) -> None:
    """
    Отправляет вакансию всем администраторам с кнопками одобрения/отклонения.
    :param admin_data: ID администраторов
    :param post_id: id записи в бд
    :param reason: причина, по которой автопроверка не пропустила вакансию
    :return: None
    """

    post = await orm_posts.get_post(post_id)

    for admin in admin_data:
        try:
            message_obj = await bot.send_message(
                chat_id=admin,
                text="<b>[Вакансия требует ручной проверки!]</b>\n\n"
                     f"<b>Почему на ручной проверке:</b>\n{html.escape(reason[:200])}\n\n"
                     "<u>Текст вакансии:</u>\n"
                     f"{post.post_text}\n\n"
                     f"<u>Отправитель - {sender_label(post.username, post.user_id)}</u>\n"
                     f"ID отправителя: <code>{post.user_id}</code>",
                reply_markup=btn_approval(post.id)
            )
        except Exception as e:
            logging.error(f"Не удалось отправить вакансию {post_id} на ручную проверку админу {admin}\n{e}")
            continue

        await orm_messages.add_message_data(MessageObject(admin_id=admin,
                                                          post_id=post.id,
                                                          message_id=message_obj.message_id
                                                          ))


# Функция рассылки сообщения администраторам
async def admin_broadcast(admin_data:list[int],text:str,keyboard=btn_home) -> None:
    """
    Рассылка сообщения администраторам

    :param admin_data: список ID администраторов
    :param text: текст сообщения
    :param keyboard: клавиатура
    :return: None
    """
    admin_count = 0

    for admin_id in admin_data:
        try:
            await bot.send_message(chat_id=admin_id,text=text,reply_markup=keyboard() if keyboard else None)
        except Exception as e:
            logging.error(f"Не удалось отправить сообщение админу {admin_id}: {e}")
            continue
        admin_count +=1
    logging.info("Сообщение с текстом:\n"
                 f"{text} отправлено {admin_count} админам")


# Сколько раз пробуем опубликовать вакансию при временных сбоях Telegram
MAX_PUBLISH_ATTEMPTS = 10

# Чем закончилась попытка публикации
PUBLISHED = "published"    # вышла в канале
RETRY_LATER = "retry"      # временный сбой, вакансия осталась в очереди
FAILED = "failed"          # опубликовать нельзя, публикация возвращена
SKIPPED = "skipped"        # вакансию уже взяли, опубликовали или отменили


async def notify_user(user_id: int, text: str) -> None:
    """Сообщение пользователю. Он мог заблокировать бота, это не должно ничего ломать."""
    try:
        await bot.send_message(chat_id=int(user_id), text=text, reply_markup=btn_home())
    except Exception as e:
        logging.error(f"Не удалось отправить сообщение пользователю {user_id}: {e}")


async def channel_text(post) -> str:
    """Вакансия в том виде, в каком она выходит в канале"""
    user_data = await action_orm.get_user(int(post.user_id))
    since = f"📆 В системе с: {user_data.created_at.strftime('%d.%m.%Y')}" if user_data else ""
    return f"{post.post_text}\n\n{await verified_line_for(post.user_id)}{since}"


async def send_post_to_channel(post) -> int:
    """Отправляет вакансию в канал и возвращает номер сообщения."""
    message_obj = await bot.send_message(chat_id=int(main_chat), text=await channel_text(post))
    return message_obj.message_id


async def remember_published(post_id: int, message_id: int) -> None:
    """Записывает номер публикации. Вакансия уже в канале, поэтому сбой базы — не повод слать её снова."""
    for attempt in range(5):
        try:
            await orm_publications.mark_published(post_id, message_id, to_vk=VK_PUBLISH)
            return
        except Exception as e:
            logging.error(f"Вакансия {post_id} вышла ({message_id}), но не записана в базу: {e}")
            await asyncio.sleep(attempt)
    await admin_broadcast(await action_orm.get_admins_id(),
                          f"Вакансия {post_id} вышла в канале (сообщение {message_id}), "
                          "но записать это в базу не удалось.",
                          keyboard=None)


async def publish_queued_post(post_id: int) -> str:
    """
    Публикует вакансию из очереди и сообщает работодателю результат.
    Вызывать можно сколько угодно раз: в канал вакансия выйдет только один раз.
    """
    item = await orm_publications.claim(post_id)
    if item is None:
        return SKIPPED

    delay = None
    try:
        post = await orm_posts.get_post(post_id)
        message_id = await send_post_to_channel(post)
    except TelegramRetryAfter as e:
        error, delay = e, timedelta(seconds=e.retry_after + 1)
    except (TelegramNetworkError, TelegramServerError) as e:
        error, delay = e, timedelta(minutes=1)
    except TelegramAPIError as e:
        error = e
    except Exception as e:
        # сбой не на стороне Telegram, например база занята
        error, delay = e, timedelta(minutes=1)
    else:
        await remember_published(post_id, message_id)
        await notify_user(post.user_id,
                          '<b>Пост успешно выложен в группу.</b>\n'
                          f'Номер публикации - <code><i>{message_id}</i></code> он пригодится для закрытия вакансии.\n\n'
                          '<b>Благодарим за использование нашего сервиса!</b>')
        return PUBLISHED

    logging.error(f"Вакансия {post_id} не опубликована, попытка {item.attempts}: {error}")

    if delay is not None and item.attempts < MAX_PUBLISH_ATTEMPTS:
        await orm_publications.postpone(post_id, delay)
        return RETRY_LATER

    returned = await orm_publications.fail(post_id, "Не удалось опубликовать в канале")
    post = await orm_posts.get_post(post_id)
    await notify_user(post.user_id,
                      "<b>Не удалось опубликовать вашу вакансию.</b>\n"
                      + ("Публикация возвращена на ваш баланс. " if returned else "")
                      + "Попробуйте отправить вакансию ещё раз или напишите администратору: /help")
    await admin_broadcast(await action_orm.get_admins_id(),
                          f"Вакансия {post_id} не вышла в канале.\n"
                          f"Ошибка: {html.escape(str(error))[:500]}",
                          keyboard=None)
    return FAILED


async def publish_due_posts() -> None:
    """Публикует все вакансии, время которых подошло. Запускается планировщиком."""
    for post_id in await orm_publications.due_posts():
        try:
            await publish_queued_post(post_id)
        except Exception as e:
            logging.exception(f"Сбой при публикации вакансии {post_id}: {e}")


async def restore_publications() -> None:
    """При запуске бота: разобраться с вакансиями, которые не успели выйти до остановки."""
    interrupted = await orm_publications.take_interrupted()
    for post_id in interrupted:
        await manual_review_sender(
            admin_data=await action_orm.get_admins_id(),
            post_id=post_id,
            reason="Бот остановился во время публикации. Проверьте, нет ли этой вакансии в канале")
    adopted = await orm_publications.adopt_old_posts()
    logging.info(f"После запуска: возвращено в очередь {adopted}, на ручную проверку {len(interrupted)}")


# Функция изменяет сообщение у администраторов
# на конкретный пост в зависимости от вердикта администратора.
async def change_admin_message(admins_data:list,post_id: int,verdict: str) -> None:
    """
    Функция изменяет сообщение у администраторов
     на конкретный пост в зависимости от вердикта администратора.

    :param admins_data: Список id администраторов
    :param post_id: id записи в бд
    :param verdict: вердикт администратора
    :return: bool
    """
    verdicts = {"adminConfirm":"Опубликовано",
                "adminDelete":"Удалено",
                "postCancel":"Отменено",
                "cancelAndBlock":"Отменён и Блокирован",
                "delAndBlock": "Удален и Блокирован",
                "publishFailed": "Не удалось опубликовать"
                }

    for admin in admins_data:

        ms_obj = await orm_messages.get_message(admin,int(post_id))

        # у админа может не быть сообщения по этой вакансии (например, добавлен позже)
        if ms_obj is None:
            continue

        verdict_text = verdicts[verdict]

        try:
            await bot.edit_message_reply_markup(
                chat_id=admin,
                message_id=ms_obj.message_id,
                reply_markup=btn_plug(f"{verdict_text}!")
            )
        except TelegramAPIError as e:
            logging.error(f"Не удалось изменить сообщение админа {admin} по вакансии {post_id}\n{e}")


# проверка статуса пользователя в группе/канале
async def check_member_status(bot_obj: Bot,user_id: int, group_id: int) -> bool:
    try:

        member = await bot_obj.get_chat_member(group_id,user_id)
        print(member.status)
        return member.status in ['member', 'administrator', 'creator']
    except TelegramBadRequest as e:
        logging.error('При проверке пользователя на подписку произошла ошибка,'
                      ' неверный ID группы или пользователь не подписан'
                      f'{e.__dict__}')
        return False


# AI модерация вакансий
async def post_moderation(post_text):

    gpt_client = AsyncOpenAI(api_key=gpt_key, timeout=90, max_retries=1)
    try:
        completion = await gpt_client.chat.completions.create(
            model="gpt-5.1-2025-11-13",
            messages=[
                {"role":"system",
                 "content":PROMPT},
                {"role":"user",
                 "content":post_text}
            ]
        )
        logging.info(f'Вакансия - {post_text}\n'
                     f'Вердикт модели - {completion.choices[0].message.content}')

        return completion.choices[0].message.content

    except Exception as e:
        await admin_broadcast(await action_orm.get_admins_id(),
                              "Бот получил ошибку из за которой не смог проверить вакансию.\n"
                                    f"Текст ошибки:\n {html.escape(str(e))[:1000]}"
                              )
        return "Произошла ошибка обработки. код model-error"

# проверка лимитов
def check_limit_publication(post_count: int,limit=2):
    if post_count >= limit:
        return False
    return True

# async def limit_calculation(deposit,price):
#     result : float = deposit / price
#     return int(result)



