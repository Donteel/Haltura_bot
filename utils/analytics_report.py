"""Текст отчёта по метрикам бота для админки."""
from datetime import timedelta

from database.crud.analytics_management import Report, PeriodStats, RELIABLE_DATES_FROM

MONTHS = ("янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек")


def _date(dt) -> str:
    return f"{dt.day} {MONTHS[dt.month - 1]}"


def period_title(stats: PeriodStats) -> str:
    # конец периода не включается: неделя пн 00:00 — пн 00:00 это «пн – вс»
    last_day = stats.end - timedelta(microseconds=1)
    if stats.start.date() == last_day.date():
        return _date(stats.start)
    return f"{_date(stats.start)} – {_date(last_day)}"


def money(value: float) -> str:
    return f"{value:,.0f}".replace(",", " ") + " ₽"


def delta(cur: float, prev: float, is_money: bool = False) -> str:
    diff = cur - prev
    if abs(diff) < 0.5:
        return " <i>(=)</i>"
    sign = "+" if diff > 0 else "−"
    value = money(abs(diff)) if is_money else f"{abs(diff):.0f}"
    pct = f", {sign}{abs(diff) / prev * 100:.0f}%" if prev >= 1 else ""
    return f" <i>({sign}{value}{pct})</i>"


def percent(part: int, whole: int) -> str:
    return f" ({part / whole * 100:.0f}%)" if whole else ""


def format_report(report: Report, title: str = "📊 Статистика") -> str:
    c, p = report.current, report.previous

    def row(label: str, attr: str, is_money: bool = False) -> str:
        cur, prev = getattr(c, attr), getattr(p, attr)
        value = money(cur) if is_money else str(cur)
        return f"{label}: <b>{value}</b>{delta(cur, prev, is_money)}"

    lines = [f"<b>{title}: {period_title(c)}</b>",
             f"<i>в скобках — изменение к {period_title(p)}</i>", ""]

    lines += ["<b>👥 Пользователи</b>",
              row("Новых", "new_users"),
              f"Всего в боте: <b>{c.total_users}</b>",
              row("Добавлено в ЧС", "blacklisted"), ""]

    lines += ["<b>📝 Вакансии</b>",
              row("Отправлено", "posts_submitted"),
              row("Опубликовано", "posts_published"),
              f"ИИ пропустил сразу: <b>{c.ai_passed}</b>{percent(c.ai_passed, c.posts_submitted)}",
              f"На ручной проверке: <b>{c.manual_total}</b>{percent(c.manual_total, c.posts_submitted)}"]
    if c.manual_total:
        manual = f"  одобрено {c.manual_approved}, отклонено {c.manual_rejected}"
        if c.manual_waiting:
            manual += f", ждут решения {c.manual_waiting}"
        lines.append(manual)
    if c.admin_canceled:
        lines.append(f"Отменено админами до публикации: <b>{c.admin_canceled}</b>")
    lines.append("")

    lines += ["<b>🏢 Работодатели</b>",
              row("Публиковали", "active_employers"),
              f"  новых {c.new_employers}, вернувшихся {c.returning_employers}", ""]

    lines += ["<b>💰 Деньги</b>",
              row("Выручка", "revenue", is_money=True),
              row("Оплат", "payments")]
    if c.payments:
        lines.append(f"  пакеты публикаций: {c.payments_packages} на {money(c.revenue_packages)}")
        lines.append(f"  пометка «Проверенный»: {c.payments_verified} на {money(c.revenue_verified)}")
        lines.append(f"Платили: <b>{c.payers}</b> чел., из них впервые {c.first_time_payers}")
    s = report.snapshot
    lines += [f"Неиспользованных публикаций на балансах сейчас: <b>{s.balance_posts}</b> у {s.balance_users} чел.", ""]

    if c.reminders_sent is not None:
        lines += ["<b>📬 Напоминания работодателям</b>",
                  row("Отправлено", "reminders_sent")]
        if c.reminders_sent:
            lines.append(f"Опубликовали вакансию в течение недели после напоминания: "
                         f"<b>{c.reminders_returned}</b>{percent(c.reminders_returned, c.reminders_sent)}")
            lines.append(f"Нажали «Не напоминать»: <b>{c.reminders_off}</b>")
        lines.append("")

    if report.current_unreliable:
        lines.append(f"⚠️ Даты в базе до {RELIABLE_DATES_FROM:%d.%m.%Y} неточные, "
                     "цифры за этот период и сравнение могут быть неверными.")
    elif report.previous_unreliable:
        lines.append(f"⚠️ Даты в базе до {RELIABLE_DATES_FROM:%d.%m.%Y} неточные, "
                     "поэтому сравнение с прошлым периодом ненадёжное.")

    return "\n".join(lines).rstrip()
