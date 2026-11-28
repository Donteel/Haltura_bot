"""Логика рекламных постов, общая для бота и вебхука оплаты."""
import asyncio
import logging

from utils.bot_instance import bot
from utils.config import orm_ads, action_orm, main_chat
from utils.keyboards import btn_plug, btn_home
from utils.other import admin_broadcast
from web_server.payments import find_payment

AD_HEADER = '📢 <b>Реклама</b>\n\n'


async def mark_admin_messages(ad_id: int, verdict: str) -> None:
    """Заменяет кнопки модерации у всех админов на плашку с вердиктом."""
    ad = await orm_ads.get_ad(ad_id)
    if not ad:
        return
    for admin_id, message_id in orm_ads.admin_messages(ad).items():
        try:
            await bot.edit_message_reply_markup(chat_id=admin_id,
                                                message_id=message_id,
                                                reply_markup=btn_plug(verdict))
        except Exception as e:
            logging.info(f'Не удалось изменить сообщение админа {admin_id}: {e}')


async def publish_ad(ad_id: int) -> bool:
    """Публикует оплаченную рекламу в канал. Ожидает статус paid."""
    ad = await orm_ads.get_ad(ad_id)
    admins = await action_orm.get_admins_id()
    try:
        message = await bot.send_message(chat_id=int(main_chat), text=AD_HEADER + ad.ad_text)
    except Exception as e:
        logging.exception('Не удалось опубликовать рекламу', exc_info=e)
        await orm_ads.change_status(ad_id, 'paid', 'failed')
        await admin_broadcast(admins,
                              f'⚠️ <b>Реклама №{ad_id} оплачена, но не опубликована!</b>\n'
                              f'Ошибка: {e}\nОпубликуйте вручную. Рекламодатель: @{ad.username} ({ad.user_id})',
                              keyboard=None)
        await bot.send_message(chat_id=ad.user_id,
                               text='Оплата получена, но при публикации произошла ошибка. '
                                    'Администратор уже уведомлён и опубликует пост вручную.')
        return False

    await orm_ads.change_status(ad_id, 'paid', 'published', message_id=message.message_id)
    await bot.send_message(chat_id=ad.user_id,
                           text='<b>✅ Ваш рекламный пост опубликован в канале!</b>\n'
                                'Спасибо, что выбрали нас.',
                           reply_markup=btn_home())
    await admin_broadcast(admins, f'📢 Реклама №{ad_id} оплачена и опубликована.', keyboard=None)
    return True


async def handle_ad_payment(payment_id: str) -> str:
    """
    Обработка уведомления об оплате рекламы.
    Платёж перепроверяется через API ЮKassa: вебхуку на слово не верим.
    """
    payment = await asyncio.to_thread(find_payment, payment_id)
    if payment.status != 'succeeded':
        return f'payment status {payment.status}'

    metadata = payment.metadata or {}
    if metadata.get('kind') != 'ad' or not metadata.get('ad_id'):
        return 'not an ad payment'

    ad_id = int(metadata['ad_id'])
    ad = await orm_ads.get_ad(ad_id)
    if ad is None or ad.payment_id != payment.id:
        logging.error(f'Платёж {payment.id} не совпадает с рекламой {ad_id}')
        return 'payment does not match ad'

    if float(payment.amount.value) < float(ad.price):
        logging.error(f'Сумма платежа {payment.amount.value} меньше цены рекламы {ad.price}')
        return 'amount mismatch'

    # переход approved -> paid атомарный, повторный вебхук сюда не пройдёт
    if not await orm_ads.change_status(ad_id, 'approved', 'paid'):
        return 'already processed'

    await publish_ad(ad_id)
    return 'ok'
