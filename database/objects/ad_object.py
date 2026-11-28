from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class AdObject(BaseModel):
    """Рекламный пост пользователя"""
    id: Optional[int] = Field(default=None, description="ID рекламного поста")
    user_id: Optional[int] = Field(default=None, description="Telegram ID рекламодателя")
    username: Optional[str] = Field(default=None, description="username рекламодателя")
    ad_text: Optional[str] = Field(default=None, description="Текст рекламы (HTML)")
    price: Optional[float] = Field(default=None, description="Цена размещения")
    status: Optional[str] = Field(default=None, description="moderation/approved/rejected/paid/published/failed")
    admin_messages: Optional[str] = Field(default=None, description="JSON {admin_id: message_id}")
    payment_id: Optional[str] = Field(default=None, description="ID платежа ЮKassa")
    message_id: Optional[int] = Field(default=None, description="ID сообщения в канале")
    created_at: Optional[datetime] = Field(default=None, description="Дата создания")
