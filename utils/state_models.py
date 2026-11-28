from aiogram.fsm.state import State,StatesGroup


class NewPost(StatesGroup):
    company_name = State()
    place = State()
    data_time = State()
    job_title = State()
    work_schedule = State()
    task = State()
    payment = State()
    contacts = State()
    awaiting_finished_post = State()
    pending_confirmation = State()


class AdminState(StatesGroup):
    awaiting_quan_limits = State()
    add_limit_state = State()
    awaiting_action_for_limit = State()
    waiting_for_broadcast_ms = State()
    waiting_action = State()
    post_canceling = State()
    waiting_for_reason = State()
    action_blocked = State()


class DeactivatePostState(StatesGroup):
    waiting_post_id = State()


class PaymentState(StatesGroup):
    payment_state = State()
    awaiting_email = State()



class AdState(StatesGroup):
    awaiting_text = State()
    awaiting_confirm = State()
    awaiting_email = State()
    admin_waiting_reason = State()
