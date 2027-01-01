'use strict';
{
const tg = window.Telegram && window.Telegram.WebApp;
const root = document.getElementById('app');
const since = version => Boolean(tg && tg.isVersionAtLeast(version));

/* ---------- построение страницы: весь текст вставляется только как текст ---------- */
const h = (tag, props = {}, ...children) => {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith('on')) el.addEventListener(key.slice(2), value);
    else if (key === 'class') el.className = value;
    else if (key in el) el[key] = value;
    else el.setAttribute(key, value);
  }
  el.append(...children.flat().filter(child => child !== null && child !== undefined && child !== false));
  return el;
};
const SVG = 'http://www.w3.org/2000/svg';
const svg = (size, viewBox, ...shapes) => {
  const el = document.createElementNS(SVG, 'svg');
  for (const [key, value] of Object.entries({ width: size, height: size, viewBox, 'aria-hidden': 'true' })) el.setAttribute(key, value);
  for (const [name, attrs] of shapes) {
    const shape = document.createElementNS(SVG, name);
    for (const [key, value] of Object.entries(attrs)) shape.setAttribute(key, value);
    el.append(shape);
  }
  return el;
};
const ICONS = { plus: 'M12 5v14M5 12h14', chevron: 'm9 5 7 7-7 7', check: 'm5 12.5 4.5 4.5L19 7.5', clock: 'M12 7v5l3 2M12 3.5a8.5 8.5 0 1 0 0 17 8.5 8.5 0 0 0 0-17', close: 'M6 6l12 12M18 6 6 18' };
const icon = (name, size = 22) => svg(size, '0 0 24 24', ['path', { d: ICONS[name] }]);
const button = (text, onclick, kind = '') => h('button', { type: 'button', class: `btn ${kind}`, onclick }, text);
const page = (...children) => h('div', { class: 'page' }, ...children);
const foot = (...children) => h('div', { class: 'foot' }, ...children);

/* ---------- хранилище: может быть недоступно, приложение работает и без него ---------- */
const store = {
  get(key) { try { return JSON.parse(localStorage.getItem(key)); } catch { return null; } },
  set(key, value) { try { value === null ? localStorage.removeItem(key) : localStorage.setItem(key, JSON.stringify(value)); } catch { /* память недоступна */ } },
};

/* ---------- запросы ---------- */
class ApiError extends Error {
  constructor(code, extra = {}) { super(code); this.code = code; this.extra = extra; }
}
const api = async (path, body, timeout = 20000) => {
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), timeout);
  let response;
  let data;
  try {
    response = await fetch(`api/${path}`, {
      method: body === undefined ? 'GET' : 'POST',
      headers: { Authorization: `tma ${tg.initData}`, ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: abort.signal,
    });
    data = await response.json();
  } catch {
    throw new ApiError('network');
  } finally {
    clearTimeout(timer);
  }
  if (response.ok) return data;
  const detail = data && data.detail;
  if (detail && detail.code) throw new ApiError(detail.code, detail);
  throw new ApiError(response.status === 422 ? 'invalid' : 'server');
};

const MESSAGES = {
  network: 'Нет связи. Проверьте интернет и попробуйте ещё раз.',
  server: 'Что-то пошло не так. Попробуйте ещё раз через минуту.',
  telegram: 'Telegram сейчас отвечает с перебоями. Попробуйте ещё раз через минуту.',
  invalid: 'Проверьте поля: какое-то из них пустое или слишком длинное.',
  too_long: 'Вакансия слишком длинная. Сократите описание.',
  too_often: 'Слишком много отправок подряд. Подождите 10 минут.',
  not_published: 'Закрыть можно только вакансию, которая вышла в канале.',
  not_found: 'Вакансия не найдена.',
  no_package: 'Этот пакет больше не продаётся. Откройте пополнение заново.',
  already_verified: 'У вас уже есть пометка «Проверенный работодатель».',
  payment: 'Не удалось открыть оплату. Попробуйте ещё раз через минуту.',
};
const say = (code, text = MESSAGES[code] || MESSAGES.server) => {
  if (since('6.2')) tg.showAlert(text); else alert(text);
};
const ask = text => new Promise(resolve => {
  if (since('6.2')) tg.showConfirm(text, resolve); else resolve(confirm(text));
});
const haptic = type => { if (since('6.1')) tg.HapticFeedback.notificationOccurred(type); };

/* ---------- состояние ---------- */
const EMPTY = { job_title: '', place: '', company_name: '', datatime: 'Немедленно', payment: '', unit: 'за смену', work_schedule: '', task: '', contacts: '', text: '', mode: 'steps' };
const MAX_TEXT = 3700;
let me = null;
let form = { ...EMPTY, ...(store.get('draft') || {}) };
let pending = store.get('pending');   // отправка, ответ на которую ещё не получен
let timer = null;
let goBack = null;
let screenId = 0;                     // отвечает на вопрос «человек всё ещё на этом экране?»

const saveForm = () => store.set('draft', form);
const newKey = () => {
  if (crypto.randomUUID) return crypto.randomUUID();
  return [...crypto.getRandomValues(new Uint8Array(16))].map(byte => byte.toString(16).padStart(2, '0')).join('');
};

const show = (content, back = null, header = '') => {
  clearTimeout(timer);
  screenId += 1;
  root.replaceChildren(...[content].flat());
  scrollTo(0, 0);
  goBack = back;
  if (since('6.1')) {
    back ? tg.BackButton.show() : tg.BackButton.hide();
    const background = getComputedStyle(document.documentElement).getPropertyValue('--bg').trim();
    tg.setBackgroundColor(background);
    tg.setHeaderColor(since('6.9') ? header || background : 'bg_color');
  }
  return screenId;
};

/* ---------- числа и даты ---------- */
const plural = (n, one, few, many) => {
  const tens = n % 100;
  const units = n % 10;
  if (units === 1 && tens !== 11) return one;
  return units >= 2 && units <= 4 && (tens < 12 || tens > 14) ? few : many;
};
const MONTHS = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'];
const dayText = iso => {
  const days = Math.round((Date.parse(me.today) - Date.parse(iso)) / 864e5);
  if (days === 0) return 'сегодня';
  if (days === 1) return 'вчера';
  const [year, month, day] = iso.split('-').map(Number);
  return `${day} ${MONTHS[month - 1]}${iso.slice(0, 4) === me.today.slice(0, 4) ? '' : ` ${year}`}`;
};
const clock = seconds => `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;

const stateText = post => {
  const day = dayText(post.date);
  const minutes = Math.ceil(post.seconds_left / 60);
  return {
    published: `Опубликована ${day}`,
    waiting: post.seconds_left > 0 ? `Выйдет через ${minutes} ${plural(minutes, 'минуту', 'минуты', 'минут')}` : 'Публикуется',
    review: 'На проверке у администратора',
    rejected: post.reason ? `Отклонена: ${post.reason}` : 'Отклонена',
    cancelled: 'Отменена администратором',
    closed: `Закрыта, создана ${day}`,
    not_published: `Не опубликована, создана ${day}`,
  }[post.state];
};

/* ---------- главная ---------- */
const postRow = post => h('button', { type: 'button', class: 'row', onclick: () => showPost(post) },
  h('span', {}, h('b', {}, post.title), h('small', { class: post.state }, stateText(post))), icon('chevron', 18));

const showHome = () => {
  const list = h('div', { class: 'card' }, me.posts.length ? me.posts.map(postRow)
    : h('p', { class: 'empty' }, 'Здесь появятся ваши вакансии'));
  const more = button('Показать ещё', async () => {
    more.disabled = true;
    try {
      const next = await api(`posts?offset=${me.posts.length}`);
      const known = new Set(me.posts.map(post => post.id));
      const fresh = next.posts.filter(post => !known.has(post.id));
      me.posts.push(...fresh);
      me.has_more = next.has_more;
      list.append(...fresh.map(postRow));
      if (!me.has_more) more.remove();
    } catch (error) { say(error.code); }
    more.disabled = false;
  }, 'soft');
  more.style.marginTop = '14px';

  show([
    h('header', { class: 'hero' }, h('div', { class: 'in' },
      h('div', {}, h('div', { class: 'count' }, String(me.balance)),
        h('p', {}, `${plural(me.balance, 'публикация', 'публикации', 'публикаций')} на балансе`)),
      h('button', { type: 'button', class: 'go', onclick: openShop }, 'Пополнить'))),
    h('div', { class: 'page home' },
      h('button', { type: 'button', class: 'btn', onclick: () => (me.balance > 0 ? startVacancy() : showNoBalance()) }, icon('plus'), 'Новая вакансия'),
      h('h2', {}, 'Мои вакансии'), list, me.has_more && more),
  ], null, '#f96003');
};

const loadHome = async () => {
  const id = show(waiting('Загружаем…'));
  try {
    const data = await api('me');
    if (id !== screenId) return;
    me = data;
    if (!form.contacts && me.username) form.contacts = `@${me.username}`;
    showHome();
  } catch (error) { if (id === screenId) showProblem(error); }
};

const waiting = (title, text = '') => page(h('div', { class: 'mid', role: 'status' }, h('div', { class: 'spin' }), h('h1', {}, title), text && h('p', { class: 'sub' }, text)));
const message = (name, title, text) => h('div', { class: 'mid' }, h('div', { class: 'badge' }, icon(name, 44)), h('h1', {}, title), h('p', { class: 'sub' }, text));

const showProblem = error => {
  const retry = foot(button('Попробовать ещё раз', loadHome));
  const screens = {
    subscribe: () => [message('plus', 'Подпишитесь на канал', 'Публиковать вакансии могут только подписчики канала «Вакансии | СПБ».'),
      foot(button('Открыть канал', () => tg.openTelegramLink(error.extra.link)), button('Я подписался', loadHome, 'soft'))],
    blocked: () => [message('close', 'Доступ закрыт', 'Вы в чёрном списке. Если это ошибка, напишите администратору канала.')],
    closed: () => [message('clock', 'Скоро откроемся', 'Приложение ещё проверяется. Пока публикуйте вакансии через бота.')],
    auth: () => [message('close', 'Откройте приложение в боте', 'Войти можно только из Telegram: зайдите в чат с ботом и нажмите кнопку «Опубликовать».')],
    expired: () => [message('clock', 'Приложение открыто давно', 'Закройте его и откройте снова из чата с ботом.')],
  };
  show(page(...(screens[error.code] || (() => [message('close', 'Не получилось загрузить', MESSAGES[error.code] || MESSAGES.server), retry]))()));
};

/* ---------- пополнение ---------- */
const canWrite = () => new Promise(resolve => {
  const user = tg.initDataUnsafe && tg.initDataUnsafe.user;
  if (!since('6.9') || (user && user.allows_write_to_pm)) resolve(true);
  else tg.requestWriteAccess(resolve);
});
const rubles = price => `${price.toFixed(Number.isInteger(price) ? 0 : 2).replace('.', ',').replace(/\B(?=(\d{3})+(?!\d))/g, '\u00a0')}\u00a0₽`;
const posts = n => `${n} ${plural(n, 'публикация', 'публикации', 'публикаций')}`;

const openShop = async () => {
  const id = show(waiting('Загружаем…'), loadHome);
  try {
    const shop = await api('shop');
    if (id === screenId) showShop(shop);
  } catch (error) { if (id === screenId) showProblem(error); }
};
const showShop = shop => {
  const items = shop.packages.map(item => ({
    ...item, title: posts(item.quantity),
    hint: item.quantity > 1 ? `${rubles(Math.round(item.price / item.quantity * 100) / 100)} за одну` : '',
  }));
  if (shop.verified && !shop.verified.owned) items.push({ ...shop.verified, title: 'Проверенный работодатель', hint: 'Пометка во всех вакансиях и выход без 5 минут ожидания' });
  if (!items.length) {
    show(page(message('clock', 'Пакетов пока нет', 'Загляните позже или напишите администратору.'), foot(button('На главную', loadHome, 'soft'))), loadHome);
    return;
  }
  let chosen = items[0];
  const pay = button('', async () => {
    const email = input.value.trim();
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) { mark(input, 'Проверьте email, например name@mail.ru'); input.focus(); return; }
    const id = screenId;
    pay.disabled = true;
    try {
      const payment = await api('payments', { service_id: chosen.id, email });
      if (id === screenId) { tg.openLink(payment.url); showPaying(payment, chosen); }
    } catch (error) { say(error.code); }
    pay.disabled = false;
  });
  const list = h('div', { role: 'radiogroup', 'aria-label': 'Что купить' });
  const draw = () => {
    list.replaceChildren(...items.map(item => h('button', {
      type: 'button', class: `card pack ${item === chosen ? 'on' : ''}`, role: 'radio', 'aria-checked': String(item === chosen),
      onclick: () => { chosen = item; draw(); },
    }, h('i'), h('span', {}, h('b', {}, item.title), item.hint && h('small', {}, item.hint)),
    h('span', { class: 'price' }, h('b', {}, rubles(item.price)), item.saving > 0 && h('small', { class: 'ok' }, `выгода ${item.saving}%`)))));
    pay.textContent = `Оплатить ${rubles(chosen.price)}`;
  };
  draw();
  const input = h('input', { id: 'email', type: 'email', inputMode: 'email', autocomplete: 'email', placeholder: 'name@mail.ru', maxLength: 254, value: shop.email || '' });
  input.addEventListener('input', () => unmark(input));
  const label = h('label', { htmlFor: 'email' }, 'Email для чека');
  // email уже известен: показываем его строкой, поле открывается по «Изменить»
  const receipt = h('div', {}, shop.email ? h('button', {
    type: 'button', class: 'card pack receipt', onclick: () => { receipt.replaceChildren(label, input); input.focus(); },
  }, h('span', {}, h('small', {}, 'Чек придёт на'), h('b', {}, shop.email)), h('span', { class: 'change' }, 'Изменить')) : [label, input]);
  show(page(h('h1', {}, 'Сколько публикаций добавить?'), h('p', { class: 'sub' }, '1 публикация = 1 вакансия. Не сгорают.'), list,
    receipt,
    foot(h('p', { class: 'note' }, 'Оплата через ЮKassa'), pay)), loadHome);
};

/* Зачисление приходит на сервер от ЮKassa, приложение только ждёт его */
const showPaying = (payment, item) => {
  const started = Date.now();
  const late = h('p', { class: 'sub', hidden: true }, 'Оплатили, а публикации не пришли? Напишите администратору: кнопка «Помощь» в чате с ботом.');
  const id = show(page(h('div', { class: 'mid', role: 'status' }, h('div', { class: 'spin' }), h('h1', {}, 'Ждём оплату'),
    h('p', { class: 'sub' }, `${item.title}, ${rubles(item.price)}. Страница оплаты открылась в браузере. После оплаты вернитесь сюда, зачисление обычно занимает до минуты.`), late),
  foot(button('Открыть оплату ещё раз', () => tg.openLink(payment.url)), button('К моим вакансиям', loadHome, 'soft'))), openShop);
  const check = async () => {
    try {
      const status = await api(`payments/${payment.id}`);
      if (id !== screenId) return;
      if (status.paid) { showPaid(item, status.balance); return; }
    } catch { /* проверим ещё раз */ }
    if (id !== screenId) return;
    late.hidden = Date.now() - started < 180000;
    timer = setTimeout(check, late.hidden ? 4000 : 15000);
  };
  timer = setTimeout(check, 4000);
};
const showPaid = (item, balance) => {
  if (me) me.balance = balance;
  haptic('success');
  show(page(message('check', 'Оплата прошла', item.quantity ? `На балансе ${posts(balance)}. Чек придёт на email.` : 'Пометка «Проверенный работодатель» появится в ваших новых вакансиях. Чек придёт на email.'),
    foot(me && balance > 0 && button('Новая вакансия', startVacancy), button('К моим вакансиям', loadHome, 'soft'))), loadHome);
};
const showNoBalance = () => show(page(message('plus', 'Публикации закончились', 'Пополните баланс, и можно будет отправить вакансию. Черновик сохранится.'),
  foot(button('Пополнить', openShop), button('На главную', loadHome, 'soft'))), loadHome);

/* ---------- форма ---------- */
const bar = step => h('div', { class: 'bar', role: 'img', 'aria-label': `Шаг ${step} из 3` }, [1, 2, 3].map(i => h('i', { class: i <= step ? 'on' : '' })));
const mark = (input, text) => {
  input.classList.add('wrong');
  if (!document.getElementById(`${input.id}-error`)) input.after(h('p', { class: 'err', id: `${input.id}-error` }, text));
};
const unmark = input => {
  input.classList.remove('wrong');
  const error = document.getElementById(`${input.id}-error`);
  if (error) error.remove();
};
const field = (name, label, placeholder, max, rows = 0) => {
  const multiline = rows > 0;
  const input = h(multiline ? 'textarea' : 'input', { id: name, name, value: form[name], placeholder, ...(max ? { maxLength: max } : {}), autocomplete: 'off', ...(multiline ? { rows } : { type: 'text' }) });
  const grow = () => { if (multiline) { input.style.height = 'auto'; input.style.height = `${input.scrollHeight + 3}px`; } };
  input.addEventListener('input', () => {
    form[name] = input.value;
    saveForm();
    grow();
    unmark(input);
  });
  requestAnimationFrame(grow);
  return [h('label', { htmlFor: name }, label), input];
};
const chips = (name, options, extra = '') => {
  const box = h('div', { class: `chips ${extra}`, role: 'group' });
  const draw = () => box.replaceChildren(...options.map(([text, value]) => h('button', {
    type: 'button', class: form[name] === value ? 'on' : '', 'aria-pressed': String(form[name] === value),
    onclick: () => { form[name] = value; saveForm(); draw(); },
  }, text)));
  draw();
  return box;
};
const filled = names => {
  let first = null;
  for (const name of names) {
    const input = document.getElementById(name);
    if (form[name].trim()) continue;
    mark(input, 'Заполните это поле');
    first = first || input;
  }
  if (first) first.focus();
  return !first;
};

const setMode = mode => { form.mode = mode; saveForm(); startVacancy(); };
const startVacancy = () => (form.mode === 'text' ? showText() : showWork());   // открывается способ, выбранный в прошлый раз
const noUsernameHint = () => !me.username && h('p', { class: 'hint' }, 'В вашем профиле Telegram нет username, поэтому вакансию проверит администратор.');

const showText = () => {
  const [label, input] = field('text', 'Текст вакансии', 'Вставьте или напишите вакансию целиком', 0, 9);
  show(page(h('h1', {}, 'Ваш текст'), h('p', { class: 'sub' }, 'Опубликуем как есть. Не забудьте оплату и контакты.'),
    label, input, noUsernameHint(),
    foot(button('Посмотреть вакансию', () => {
      const extra = form.text.trim().length - MAX_TEXT;
      if (extra > 0) say('too_long', `Текст длиннее, чем можно, на ${extra} ${plural(extra, 'символ', 'символа', 'символов')}. Сократите его.`);
      else if (filled(['text'])) showPreview();
    }), button('Заполнить по шагам', () => setMode('steps'), 'soft'))), loadHome);
};

const showWork = () => show(page(bar(1), h('h1', {}, 'Кто вам нужен?'),
  field('job_title', 'Должность или вид работы', 'Например, грузчик на склад', 100),
  field('place', 'Город и район', 'Санкт-Петербург, Парнас', 150),
  field('company_name', 'Компания или место работы', 'Название или адрес', 150),
  h('label', {}, 'Когда приступать'),
  chips('datatime', [['Сразу', 'Немедленно'], ['На неделе', 'В течение недели'], ['Обсудим', 'В удобное время']]),
  foot(button('Дальше', () => filled(['job_title', 'place', 'company_name']) && showTerms()),
    button('У меня готовый текст', () => setMode('text'), 'soft'))), loadHome);

const showTerms = () => show(page(bar(2), h('h1', {}, 'Какие условия?'),
  field('payment', 'Оплата', '3 500 ₽ или «по договорённости»', 100),
  chips('unit', [['За час', 'за час'], ['За смену', 'за смену'], ['За всё', 'за весь заказ']], 'gap'),
  field('work_schedule', 'График', '27 декабря, с 9:00 до 18:00', 300, 2),
  field('task', 'Что нужно делать', 'Коротко опишите задачи', 2500, 2),
  field('contacts', 'Как с вами связаться', 'Телефон или @username', 200),
  noUsernameHint(),
  foot(button('Посмотреть вакансию', () => filled(['payment', 'work_schedule', 'task', 'contacts']) && showPreview()))), showWork);

/* «3500» → «3 500 ₽ за смену»; оплату, написанную словами, не меняем */
const paymentText = () => {
  const text = form.payment.trim();
  const match = text.match(/^(?:от\s*)?(\d[\d\s]*)(?:\s*[-–—]\s*(\d[\d\s]*))?\s*(?:₽|р\.?|руб\.?|рублей)?$/i);
  if (!match) return text;
  const money = part => part.replace(/\s/g, '').replace(/\B(?=(\d{3})+$)/g, ' ');
  return `${/^от/i.test(text) ? 'от ' : ''}${money(match[1])}${match[2] ? `–${money(match[2])}` : ''} ₽ ${form.unit}`;
};
const ready = () => {
  if (form.mode === 'text') return { text: form.text.trim() };
  const { unit, text, mode, ...fields } = form;
  return { form: Object.fromEntries(Object.entries({ ...fields, payment: paymentText() }).map(([key, value]) => [key, value.trim()])) };
};
const previewText = data => [['📍 Локация:', data.place], ['🏢 Компания / Работодатель:', data.company_name], ['⏳ Срочность:', data.datatime],
  ['💼 Должность / Вид работы', data.job_title], ['🕒 График работы:', data.work_schedule], ['📋 Обязанности:', data.task],
  ['💸 Зарплата:', data.payment], ['📱 Контакты для связи:', data.contacts]];

const showPreview = () => {
  const vacancy = ready();
  const content = vacancy.form
    ? previewText(vacancy.form).flatMap(([label, value], i) => [i ? '\n\n' : '', h('b', {}, label), `\n${value}`])
    : vacancy.text;
  const publish = button('Опубликовать', async () => {
    publish.disabled = true;
    await canWrite();               // без разрешения бот не сможет прислать уведомление, но вакансия выйдет
    send(vacancy);
  });
  show(page(vacancy.form && bar(3), h('h1', {}, 'Всё верно?'), h('p', { class: 'sub' }, 'Так вакансию увидят в канале'),
    h('div', { class: 'card text' }, content),
    foot(h('p', { class: 'note' }, `Спишется 1 публикация из ${me.balance}`), publish)), vacancy.form ? showTerms : showText);
};

/* ---------- отправка ----------
   Ключ отправки сохраняется до ответа сервера. При обрыве связи запрос повторяется
   с тем же ключом, поэтому вторая вакансия не появится и баланс не спишется дважды. */
const send = (vacancy, manual = false) => {
  pending = { key: newKey(), vacancy, manual_review: manual, at: Date.now() };
  store.set('pending', pending);
  deliver();
};
const finishSending = () => { pending = null; store.set('pending', null); };

const deliver = async () => {
  const id = show(waiting('Проверяем вакансию', 'Обычно это занимает до минуты. Не закрывайте приложение.'));
  for (;;) {
    let result;
    try {
      const { key, vacancy, manual_review } = pending;
      result = await api('posts', { key, ...vacancy, manual_review }, 200000);
    } catch (error) {
      if (['network', 'server', 'telegram'].includes(error.code)) {
        if (id === screenId) showLostConnection();
        return;
      }
      finishSending();
      if (id !== screenId) return;
      if (error.code === 'no_balance') { me = { ...(me || {}), balance: 0 }; showNoBalance(); }
      else if (['invalid', 'too_long', 'too_often'].includes(error.code)) { say(error.code); me ? showPreview() : loadHome(); }
      else showProblem(error);
      return;
    }
    if (result.status === 'processing') {
      await new Promise(resolve => setTimeout(resolve, 2000));
      if (id !== screenId) return;
      continue;
    }
    const sent = pending;
    finishSending();
    if (result.status === 'needs_contact') { if (id === screenId) showNeedsContact(sent.vacancy); return; }

    form = { ...EMPTY, contacts: form.contacts, place: form.place, company_name: form.company_name, mode: form.mode };
    saveForm();
    if (me) me.balance = result.balance;
    haptic('success');
    if (id === screenId) showPost(result.post);
    return;
  }
};
const showLostConnection = () => show(page(
  message('clock', 'Связь прервалась', 'Вакансия могла уже отправиться. Проверим: второй раз она не создастся и публикация не спишется.'),
  foot(button('Проверить', deliver), button('К моим вакансиям', loadHome, 'soft'))));

const showNeedsContact = vacancy => {
  const source = vacancy.form ? vacancy.form.contacts : vacancy.text;
  const own = me && me.username && !source.includes(`@${me.username}`);
  const edit = me ? (vacancy.form ? showTerms : showText) : loadHome;
  const addUsername = () => {
    if (vacancy.form) form.contacts = `${source}, @${me.username}`.slice(0, 200);
    else form.text = `${source}\n\n📱 Связь в Telegram: @${me.username}`;
    saveForm();
    send(vacancy.form ? { form: { ...vacancy.form, contacts: form.contacts } } : { text: form.text });
  };
  show(page(message('close', 'Не нашли контакты', 'Соискатели не поймут, как с вами связаться. Публикация не списана.'),
    foot(own && button(`Добавить @${me.username}`, addUsername),
      button(vacancy.form ? 'Исправить контакты' : 'Исправить текст', edit, own ? 'soft' : ''),
      button('Контакты верные, отправить на проверку', () => send(vacancy, true), 'soft'))), edit);
};

/* ---------- одна вакансия ---------- */
const RING = 2 * Math.PI * 78;
const showPost = post => {
  const views = {
    waiting: showWaiting,
    review: () => showDetails(post, 'Администратор проверит вакансию, бот пришлёт ответ. Если её отклонят, публикация вернётся на баланс.'),
    rejected: () => showDetails(post, 'Публикация вернулась на баланс. Исправьте вакансию и отправьте ещё раз.'),
  };
  (views[post.state] || (() => showDetails(post)))(post);
};
const showDetails = (post, note = '') => {
  const close = button('Закрыть вакансию', async () => {
    if (!await ask('Закрыть вакансию? В канале она будет зачёркнута, вернуть её нельзя.')) return;
    close.disabled = true;
    try {
      const closed = await api(`posts/${post.id}/close`, {});
      haptic('success');
      showPost(closed);
    } catch (error) { say(error.code); close.disabled = false; }
  }, 'plain');
  show(page(h('h1', {}, post.title), h('p', { class: 'sub' }, h('small', { class: post.state, style: 'font-size:15px' }, stateText(post))),
    note && h('div', { class: 'card box' }, note),
    h('div', { class: 'card text' }, post.text),
    foot(post.link && button('Открыть в канале', () => tg.openTelegramLink(post.link), 'soft'),
      post.state === 'published' ? close : null, post.state !== 'published' && button('К моим вакансиям', loadHome, 'soft'))), loadHome);
};
const showWaiting = post => {
  const until = Date.now() + post.seconds_left * 1000;
  const total = Math.max(300, post.seconds_left);
  const digits = h('div', {});
  const ring = svg(168, '0 0 168 168', ['circle', { cx: 84, cy: 84, r: 78 }], ['circle', { cx: 84, cy: 84, r: 78, 'stroke-dasharray': RING }]);
  const id = show(page(h('div', { class: 'mid' }, h('div', { class: 'ring', role: 'timer' }, ring, digits),
    h('h1', {}, 'Скоро выйдет в канале'), h('p', { class: 'sub' }, 'Приложение можно закрыть. Бот напишет, когда вакансия появится.')),
    h('div', { class: 'card box' }, h('b', {}, post.title), h('span', { class: 'sub' }, 'Проверка пройдена')),
    foot(button('К моим вакансиям', loadHome, 'soft'))), loadHome);
  const tick = async () => {
    if (id !== screenId) return;
    const left = Math.max(0, Math.round((until - Date.now()) / 1000));
    digits.textContent = clock(left);
    ring.lastChild.setAttribute('stroke-dashoffset', RING * (1 - left / total));
    if (left > 0) { timer = setTimeout(tick, 1000); return; }
    try {
      const fresh = await api(`posts/${post.id}`);
      if (id !== screenId) return;
      if (fresh.state !== 'waiting') { showPost(fresh); return; }
    } catch { /* проверим ещё раз */ }
    if (id === screenId) timer = setTimeout(tick, 5000);
  };
  tick();
};

/* ---------- запуск ---------- */
const applyTheme = () => { document.documentElement.dataset.theme = tg && tg.initData ? tg.colorScheme : (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'); };
const start = async () => {
  applyTheme();
  if (!tg || !tg.initData) { showProblem(new ApiError('auth')); return; }
  tg.ready();
  tg.expand();
  if (since('7.7')) tg.disableVerticalSwipes();   // иначе прокрутка формы случайно закрывает приложение
  tg.onEvent('themeChanged', applyTheme);
  if (since('6.1')) tg.BackButton.onClick(() => goBack && goBack());

  // ответ на недавнюю отправку не дошёл: узнаём, чем она закончилась. Старую не повторяем, человек её уже не ждёт
  if (pending && pending.vacancy && Date.now() - pending.at < 6e5) {
    try { me = await api('me'); } catch (error) { showProblem(error); return; }
    deliver();
    return;
  }
  finishSending();
  loadHome();
};
start();
}
