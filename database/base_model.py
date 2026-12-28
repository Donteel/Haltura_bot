import datetime
import zoneinfo
from typing import Optional

from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, AsyncAttrs, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column, DeclarativeBase, relationship
from sqlalchemy import BigInteger, ForeignKey, UniqueConstraint

# timeout: бот, админ-бот и веб-сервер пишут в одну базу, поэтому ждём чужую запись,
# а не падаем с «database is locked»
engine = create_async_engine('sqlite+aiosqlite:///haltura_base.db', echo=False, # noqa
                             connect_args={"timeout": 30})
# Настройка движка и фабрики сессий
AsyncSessionLocal = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


class Base(AsyncAttrs, DeclarativeBase):
    pass


class AbstractModel(Base):
    __abstract__ = True
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    created_at: Mapped[datetime.datetime] = mapped_column(
        # передаём саму функцию, а не её результат: иначе у всех записей
        # оказывается время запуска процесса, а не время создания записи
        default=datetime.datetime.now
    )


class UserModel(AbstractModel):
    __tablename__ = 'users' # noqa

    id = mapped_column(BigInteger,nullable=False,unique=True,primary_key=True)
    username: Mapped[str] = mapped_column(nullable=True)

    limit: Mapped["UserLimitsModel"] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
        uselist=False
    )

    extra_limit: Mapped["ExtraLimitsModel"] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
        uselist=False
    )


class UserLimitsModel(AbstractModel):
    __tablename__ = 'user_limits'

    user_id = mapped_column(BigInteger,
                            ForeignKey(UserModel.id,
                                       ondelete='CASCADE'),
                            nullable=False,
                            unique=False
                            )
    daily_limit: Mapped[int] = mapped_column(nullable=False,default=2)

    user: Mapped["UserModel"] = relationship(
        back_populates="limit"
    )


class ExtraLimitsModel(AbstractModel):
    __tablename__ = 'extra_limits'
    user_id = mapped_column(BigInteger,ForeignKey(UserModel.id,ondelete='CASCADE'),unique=True,nullable=False)
    daily_limit: Mapped[int] = mapped_column(nullable=False,default=0)

    user: Mapped["UserModel"] = relationship(
        back_populates="extra_limit"
    )


class StarterGrantModel(AbstractModel):
    """Отметка о том, что пользователю уже выдали стартовые публикации.

    Стартовый пакет выдаётся один раз на пользователя: и новым работодателям,
    и тем, кто был в базе до отключения бесплатных публикаций.
    """
    __tablename__ = 'starter_grants'

    user_id = mapped_column(BigInteger,
                            ForeignKey(UserModel.id, ondelete='CASCADE'),
                            unique=True,
                            nullable=False
                            )
    quantity: Mapped[int] = mapped_column(nullable=False)


class PostModel(AbstractModel):
    __tablename__ = 'post'  # noqa

    user_id: Mapped[int] = mapped_column(ForeignKey(UserModel.id, ondelete='CASCADE'))
    username: Mapped[str] = mapped_column(nullable=True)
    post_text: Mapped[str] = mapped_column(nullable=False)
    message_id:Mapped[int] = mapped_column(nullable=True)
    status: Mapped[str] = mapped_column(nullable=False,default='pending')
    job_id: Mapped[Optional[str]] = mapped_column(nullable=True)


class PublicationQueueModel(AbstractModel):
    """
    Очередь вакансий на публикацию. Хранится в базе, поэтому переживает перезапуск бота,
    и поставить в неё вакансию может любой процесс, а публикует только основной бот.
    Отдельная таблица, чтобы create_all создал её без миграций.
    """
    __tablename__ = 'publication_queue'

    post_id: Mapped[int] = mapped_column(ForeignKey(PostModel.id, ondelete='CASCADE'),
                                         unique=True, nullable=False)
    publish_at: Mapped[datetime.datetime] = mapped_column(nullable=False)  # UTC
    state: Mapped[str] = mapped_column(nullable=False, default='waiting')  # waiting / publishing
    attempts: Mapped[int] = mapped_column(nullable=False, default=0)


class VkPostModel(AbstractModel):
    """Копия вакансии на стене сообщества ВК. Запись появляется, когда вакансия вышла в канале."""
    __tablename__ = 'vk_posts'

    post_id: Mapped[int] = mapped_column(ForeignKey(PostModel.id, ondelete='CASCADE'),
                                         unique=True, nullable=False)
    vk_post_id: Mapped[Optional[int]] = mapped_column(nullable=True)
    state: Mapped[str] = mapped_column(nullable=False, default='waiting')  # waiting / published / closed / failed
    attempts: Mapped[int] = mapped_column(nullable=False, default=0)
    next_try_at: Mapped[datetime.datetime] = mapped_column(nullable=False)  # UTC


class RejectReasonModel(AbstractModel):
    """Почему вакансия не вышла: показывается работодателю в мини-приложении"""
    __tablename__ = 'reject_reasons'

    post_id: Mapped[int] = mapped_column(ForeignKey(PostModel.id, ondelete='CASCADE'),
                                         unique=True, nullable=False)
    reason: Mapped[str] = mapped_column(nullable=False)


class AppRequestModel(AbstractModel):
    """
    Отправки вакансий из мини-приложения. Ключ создаёт приложение, и повтор запроса
    с тем же ключом (обрыв связи, двойное нажатие) не создаёт вторую вакансию.
    """
    __tablename__ = 'app_requests'
    __table_args__ = (UniqueConstraint('user_id', 'key'),)

    user_id = mapped_column(BigInteger, ForeignKey(UserModel.id, ondelete='CASCADE'), nullable=False)
    key: Mapped[str] = mapped_column(nullable=False)
    started_at: Mapped[datetime.datetime] = mapped_column(nullable=False)  # UTC
    post_id: Mapped[Optional[int]] = mapped_column(nullable=True)


class LimitLogsModel(AbstractModel):
    __tablename__ = 'limit_logs'

    type: Mapped[str] = mapped_column(
        nullable=False
    )

    post_id: Mapped[int] = mapped_column(
        ForeignKey(
            PostModel.id,
            ondelete='CASCADE'
        ),
        nullable=False,
        unique=True
    )

    user_id = mapped_column(
        BigInteger,
        ForeignKey(
            UserModel.id,
            ondelete='CASCADE'
        ),
        nullable=False
    )

    status: Mapped[str] = mapped_column(
        nullable=False
    )


class BlackListModel(AbstractModel):
    __tablename__ = 'blacklist' # noqa
    user_id:Mapped[int] = mapped_column(ForeignKey(UserModel.id, ondelete='CASCADE'))


class AdminModel(AbstractModel):

    __tablename__ = 'admin' # noqa
    id = mapped_column(BigInteger,nullable=False,unique=True,primary_key=True)
    user_name:Mapped[str] = mapped_column(nullable=False)
    admin_role: Mapped[str] = mapped_column(nullable=False)

    message_ids = relationship("MessageModel", back_populates="admins")


class MessageModel(AbstractModel):
    __tablename__ = "messages"  # noqa

    admin_id = mapped_column(BigInteger,ForeignKey(AdminModel.id,ondelete='CASCADE'), nullable=False)
    post_id: Mapped[int] = mapped_column(ForeignKey(PostModel.id,ondelete='CASCADE'), nullable=False)
    message_id: Mapped[int] = mapped_column(nullable=False)

    admins = relationship("AdminModel",back_populates="message_ids")

class PaymentMethodsModel(AbstractModel):
    __tablename__ = "payment_methods"
    payment_name: Mapped[str] = mapped_column(nullable=False)

class OrdersModel(AbstractModel):
    __tablename__ = 'orders'
    user_id = mapped_column(BigInteger,ForeignKey(UserModel.id, ondelete='CASCADE'), nullable=False)
    order_uuid: Mapped[int] = mapped_column(nullable=False)
    payment_method:Mapped[int] = mapped_column(ForeignKey(PaymentMethodsModel.id,ondelete='CASCADE'), nullable=False)
    status: Mapped[str] = mapped_column(nullable=False,default='pending')
    order_amount: Mapped[float] = mapped_column(nullable=False)


class ServiceModel(AbstractModel):
    __tablename__ = 'services'
    service_name : Mapped[str] = mapped_column(nullable=False)
    service_price: Mapped[float] = mapped_column(nullable=False)
    quan: Mapped[int] = mapped_column(nullable=False)


class VerifiedEmployerModel(AbstractModel):
    """Работодатели с пометкой «Проверенный работодатель».

    Отдельная таблица (а не колонка в users), чтобы create_all создал её
    в существующей базе без миграций. created_at — дата выдачи пометки.
    """
    __tablename__ = 'verified_employers'

    user_id = mapped_column(BigInteger,
                            ForeignKey(UserModel.id, ondelete='CASCADE'),
                            unique=True,
                            nullable=False)
    granted_by = mapped_column(BigInteger, nullable=True)


class AdminLoginModel(AbstractModel):
    """
    Одноразовая ссылка для входа в админку на сайте. Хранится только хеш ключа.
    Ссылку присылает основной бот по команде /admin.
    """
    __tablename__ = 'admin_logins'

    admin_id = mapped_column(BigInteger, nullable=False)
    token_hash: Mapped[str] = mapped_column(unique=True, nullable=False)
    expires_at: Mapped[datetime.datetime] = mapped_column(nullable=False)  # UTC


class AdminSessionModel(AbstractModel):
    """Открытый вход в админку на сайте. В cookie лежит ключ, здесь — его хеш."""
    __tablename__ = 'admin_sessions'

    admin_id = mapped_column(BigInteger, nullable=False)
    token_hash: Mapped[str] = mapped_column(unique=True, nullable=False)
    expires_at: Mapped[datetime.datetime] = mapped_column(nullable=False)  # UTC


class BroadcastModel(AbstractModel):
    """
    Рассылка из админки. last_user_id — до какого пользователя дошли (по возрастанию ID),
    поэтому после перезапуска сервера рассылка продолжается с того же места.
    """
    __tablename__ = 'broadcasts'

    admin_id = mapped_column(BigInteger, nullable=False)
    text: Mapped[str] = mapped_column(nullable=False)
    status: Mapped[str] = mapped_column(nullable=False, default='running')  # running / done / stopped / failed
    total: Mapped[int] = mapped_column(nullable=False)
    last_user_id = mapped_column(BigInteger, nullable=False, default=0)
    sent: Mapped[int] = mapped_column(nullable=False, default=0)
    blocked: Mapped[int] = mapped_column(nullable=False, default=0)


async def create_tables():
    # Создание всех таблиц на основе моделей
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


