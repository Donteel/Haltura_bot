'use strict';
{
const root = document.getElementById('app');
const BOT_LINK = 'https://t.me/Haltura98_bot?start=admin';

/* ---------- построение страницы: весь текст вставляется только как текст ---------- */
const fill = (el, children) => {
  el.append(...children.flat(3).filter(child => child !== null && child !== undefined && child !== false));
  return el;
};
const h = (tag, props = {}, ...children) => {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith('on')) el.addEventListener(key.slice(2), value);
    else if (key === 'class') el.className = value;
    else if (key in el) el[key] = value;
    else el.setAttribute(key, value);
  }
  return fill(el, children);
};
const s = (tag, attrs = {}, ...children) => {
  const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
  return fill(el, children);
};

/* ---------- запросы ---------- */
class ApiError extends Error {}
const MESSAGES = {
  network: 'Нет связи с сервером. Попробуйте ещё раз.',
  server: 'Что-то пошло не так. Попробуйте ещё раз через минуту.',
  invalid: 'Проверьте введённые значения.',
  not_found: 'Такого пользователя нет в базе. Он должен хотя бы раз написать боту.',
  low_balance: 'У пользователя меньше публикаций, чем вы хотите убавить.',
  is_admin: 'Администратора нельзя добавить в чёрный список.',
  bad_text: 'Telegram не принял разметку. Проверьте, что все теги закрыты, а вместо знака «<» стоит &lt;',
  telegram: 'Telegram не отвечает или вы заблокировали бота. Попробуйте ещё раз.',
  already_running: 'Сейчас идёт другая рассылка. Дождитесь её конца или остановите.',
};
const api = async (path, body) => {
  let response;
  let data;
  try {
    response = await fetch(`api/${path}`, body === undefined ? {} : {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    });
    data = await response.json();
  } catch {
    throw new ApiError(response ? 'server' : 'network');
  }
  if (response.ok) return data;
  if (response.status === 401 && path !== 'login') showLogin();
  throw new ApiError((data.detail && data.detail.code) || (response.status === 422 ? 'invalid' : 'server'));
};

let toastTimer;
const say = text => {
  const toast = document.getElementById('toast');
  toast.textContent = text;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toast.textContent = ''; }, 5000);
};
const fail = error => {
  if (!(error instanceof ApiError)) { console.error(error); say(MESSAGES.server); return; }
  if (error.message !== 'auth') say(MESSAGES[error.message] || MESSAGES.server);
};
/* кнопка недоступна, пока действие не закончилось: двойное нажатие ничего не повторит */
const button = (text, action, kind = '') => h('button', {
  type: 'button', class: `btn ${kind}`,
  async onclick(event) {
    const el = event.currentTarget;
    el.disabled = true;
    try { await action(); } catch (error) { fail(error); } finally { el.disabled = false; }
  },
}, text);

/* ---------- числа и даты ---------- */
const number = value => value.toLocaleString('ru-RU');
const money = value => `${number(value)} ₽`;
const plural = (n, one, few, many) => ({ one, few }[new Intl.PluralRules('ru').select(n)] || many);
const count = (n, ...forms) => `${number(n)} ${plural(n, ...forms)}`;
const posts = n => count(n, 'публикация', 'публикации', 'публикаций');
const MONTHS = ['янв', 'фев', 'мар', 'апр', 'мая', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];
const FULL_MONTHS = ['январь', 'февраль', 'март', 'апрель', 'май', 'июнь', 'июль', 'август', 'сентябрь', 'октябрь', 'ноябрь', 'декабрь'];
const parts = iso => iso.split('-').map(Number);
const shortDate = iso => { const [, month, day] = parts(iso); return `${day} ${MONTHS[month - 1]}`; };
const fullDate = iso => `${shortDate(iso)} ${iso.slice(0, 4)}`;
const nameOf = user => (user.username ? `@${user.username}` : 'Без username');

/* ---------- каркас ---------- */
const TABS = [['stats', 'Статистика'], ['users', 'Пользователи'], ['broadcast', 'Рассылка']];
let main;
let visit = 0;          // отвечает на вопрос «человек всё ещё на этой странице?»
let pollTimer;
let observer;

const showLogin = (text = 'Напишите боту команду /admin. Он пришлёт ссылку, по которой откроется админка.') => {
  visit += 1;
  clearTimeout(pollTimer);
  main = null;
  root.replaceChildren(h('div', { class: 'login' }, h('div', { class: 'card' },
    h('h1', {}, 'Вход в админку'), h('p', {}, text),
    h('a', { class: 'btn', href: BOT_LINK, rel: 'noreferrer' }, 'Получить ссылку в боте'))));
};

const frame = tab => {
  if (!main) {
    main = h('main');
    root.replaceChildren(h('header', { class: 'top' }, h('div', {},
      h('span', { class: 'brand' }, 'Вакансии | СПБ'),
      TABS.map(([id, title]) => h('a', { href: `#${id}`, id: `tab-${id}` }, title)),
      h('button', { type: 'button', class: 'exit', onclick: () => api('logout', {}).then(() => showLogin(), fail) }, 'Выйти'))), main);
  }
  for (const [id] of TABS) {
    const link = document.getElementById(`tab-${id}`);
    id === tab ? link.setAttribute('aria-current', 'page') : link.removeAttribute('aria-current');
  }
};
const show = (...content) => { main.replaceChildren(); fill(main, content); };
const segment = (items, active, onpick) => h('div', { class: 'seg', role: 'group' }, items.map(([id, title]) =>
  h('button', { type: 'button', 'aria-pressed': String(id === active), onclick: () => onpick(id) }, title)));

/* ---------- графики ---------- */
const niceMax = value => {
  if (value <= 4) return 4;
  const power = 10 ** Math.floor(Math.log10(value));
  return [1, 2, 4, 6, 8, 10].map(k => k * power).find(top => top >= value);
};
const column = (x, y, width, height, round) => {
  const r = round ? Math.min(4, width / 2, height) : 0;
  return `M${x} ${y + height}V${y + r}Q${x} ${y} ${x + r} ${y}H${x + width - r}Q${x + width} ${y} ${x + width} ${y + r}V${y + height}Z`;
};

/* Столбцы по датам. series: [{ name, values, kind }], снизу вверх. Без библиотек, чтобы сайт не зависел от чужих серверов. */
const columns = (stats, title, series, format = number) => {
  const plot = h('div', { class: 'plot' });
  const card = h('section', { class: 'card' }, h('h2', {}, title),
    series.length > 1 && h('div', { class: 'legend' }, series.map(({ name, kind }) => h('span', {}, h('i', { class: kind }), name))), plot);
  const sums = stats.steps.map((_, i) => series.reduce((sum, { values }) => sum + values[i], 0));
  if (!sums.some(Boolean)) {
    plot.append(h('div', { class: 'none' }, 'За это время ничего не было'));
    return card;
  }

  const label = iso => (stats.step === 'month' ? MONTHS[parts(iso)[1] - 1].replace('мая', 'май') : shortDate(iso));
  const heading = i => {
    const iso = stats.steps[i];
    if (stats.step === 'day') return fullDate(iso);
    if (stats.step === 'month') return `${FULL_MONTHS[parts(iso)[1] - 1]} ${iso.slice(0, 4)}`;
    const end = new Date(Date.parse(iso) + 6 * 864e5).toISOString().slice(0, 10);
    return `${shortDate(iso)} – ${shortDate(end)}`;
  };
  const top = niceMax(Math.max(...sums));
  const tip = h('div', { class: 'tip', hidden: true });
  let bands = [];
  let active = -1;
  let geometry;

  const point = index => {
    if (bands[active]) bands[active].classList.remove('on');
    active = index;
    tip.hidden = index < 0;
    if (index < 0) return;
    bands[index].classList.add('on');
    tip.replaceChildren(h('div', {}, heading(index)), ...series.map(({ name, values }) =>
      h('div', {}, h('b', {}, format(values[index])), series.length > 1 ? ` ${name.toLowerCase()}` : '')));
    const centre = geometry.left + geometry.slot * (index + 0.5);
    tip.style.left = `${Math.max(0, Math.min(geometry.width - tip.offsetWidth, centre - tip.offsetWidth / 2))}px`;
  };

  const draw = () => {
    const width = plot.clientWidth;
    if (!width) return;
    const height = 200;
    const ticks = [0, top / 2, top];
    const left = Math.max(...ticks.map(tick => number(tick).length)) * 7 + 10;
    const base = height - 24;
    const slot = (width - left) / stats.steps.length;
    const bar = Math.min(24, Math.max(2, slot - 2));
    const y = value => base - (base - 8) * value / top;
    geometry = { left, slot, width };
    const every = Math.ceil(52 / slot);
    bands = stats.steps.map((iso, i) => {
      const x = left + slot * i + (slot - bar) / 2;
      let sum = 0;
      const last = series.reduce((found, { values }, n) => (values[i] ? n : found), -1);
      const marks = series.map(({ values, kind }, n) => {
        if (!values[i]) return null;
        const bottom = y(sum) - (sum ? 2 : 0);      // просвет между частями столбца
        sum += values[i];
        return s('path', { class: kind, d: column(x, Math.min(y(sum), bottom - 1), bar, Math.max(1, bottom - y(sum)), n === last) });
      });
      return s('g', {}, s('rect', { class: 'band', x: left + slot * i, y: 0, width: slot, height: base }), marks,
        (stats.steps.length - 1 - i) % every === 0 && s('text', { x: Math.min(width - 18, left + slot * (i + 0.5)), y: height - 5, 'text-anchor': 'middle' }, label(iso)));
    });
    plot.replaceChildren(s('svg', { viewBox: `0 0 ${width} ${height}`, role: 'img', tabindex: 0, 'aria-label': `${title}. Стрелками можно пройти по датам, все числа есть в таблице внизу страницы.` },
      ticks.map(tick => [s('line', { class: tick ? '' : 'base', x1: left, x2: width, y1: y(tick), y2: y(tick) }),
        s('text', { x: left - 8, y: y(tick) + 4, 'text-anchor': 'end' }, number(tick))]), bands), tip);
    active = -1;
    tip.hidden = true;
  };

  plot.addEventListener('pointermove', event => {
    if (!geometry) return;
    const index = Math.floor((event.clientX - plot.getBoundingClientRect().left - geometry.left) / geometry.slot);
    const inside = index >= 0 && index < stats.steps.length;
    if (!inside) point(-1); else if (index !== active) point(index);
  });
  plot.addEventListener('pointerdown', event => plot.dispatchEvent(new PointerEvent('pointermove', event)));
  plot.addEventListener('pointerleave', event => { if (event.pointerType === 'mouse') point(-1); });
  plot.addEventListener('focusout', () => point(-1));
  plot.addEventListener('keydown', event => {
    const move = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (!move) return;
    event.preventDefault();
    const from = active < 0 ? (move > 0 ? -1 : stats.steps.length) : active;
    point(Math.max(0, Math.min(stats.steps.length - 1, from + move)));
  });
  plot.redraw = draw;
  observer.observe(plot);
  return card;
};

/* Доли: название, число и полоска */
const shares = rows => {
  const largest = Math.max(...rows.map(row => row.value));
  return h('div', { class: 'bars' }, rows.map(({ name, value, text, kind = 'main' }) => h('div', {},
    h('span', {}, name), h('b', {}, text || number(value)),
    s('svg', { 'aria-hidden': 'true' }, s('rect', { width: '100%', height: 8, rx: 4 }),
      s('rect', { class: kind, width: `${value / largest * 100}%`, height: 8, rx: 4 })))));
};

/* ---------- статистика ---------- */
const PERIODS = [['7', '7 дней'], ['30', '30 дней'], ['90', '90 дней'], ['365', 'Год']];
const OUTCOMES = [['published', 'Вышли в канале', 'main'], ['waiting', 'Скоро выйдут', 'rest'], ['review', 'Ждут проверки', 'rest'],
  ['rejected', 'Отклонены', 'rest'], ['cancelled', 'Отменены до выхода', 'rest'], ['not_published', 'Не вышли по другой причине', 'rest']];
let period = '30';

const tile = (title, value, before, details, format = number) => {
  const difference = before === null ? null : Math.round((value - before) * 100) / 100;
  let change = '';
  if (difference === null) change = h('small', {}, 'сравнить не с чем');
  else if (difference === 0) change = h('small', {}, 'столько же, сколько раньше');
  else {
    const percent = before > 0 ? ` (${Math.round(Math.abs(difference) / before * 100)}%)` : '';
    change = h('small', { class: difference > 0 ? 'up' : 'down' }, `${difference > 0 ? '↑' : '↓'} ${format(Math.abs(difference))}${percent}`);
  }
  return h('section', { class: 'card kpi' }, h('span', { class: 'mut' }, title), h('b', {}, format(value)), change, h('small', {}, details));
};

const showStats = async () => {
  const at = visit;
  main.classList.add('busy');
  let stats;
  try { stats = await api(`stats?days=${period}`); } finally { if (main) main.classList.remove('busy'); }
  if (at !== visit) return;

  if (observer) observer.disconnect();
  observer = new ResizeObserver(entries => entries.forEach(({ target }) => target.redraw()));
  const { totals, before } = stats;
  const wide = card => { card.classList.add('full'); return card; };
  const outcomes = OUTCOMES.filter(([id]) => stats.outcomes[id]).map(([id, name, kind]) => ({ name, value: stats.outcomes[id], kind }));
  const stepTitle = { day: 'День', week: 'Неделя с', month: 'Месяц с' }[stats.step];

  show(
    h('div', { class: 'head' },
      h('div', {}, h('h1', {}, 'Статистика бота'), h('p', { class: 'mut' }, `${fullDate(stats.from)} – ${fullDate(stats.to)}, стрелки показывают изменение к таким же дням до этого`)),
      segment(PERIODS, period, id => { period = id; visit += 1; showStats().catch(fail); })),
    stats.exact_since && h('p', { class: 'note' }, `До ${fullDate(stats.exact_since)} бот записывал даты с ошибкой, поэтому более ранние вакансии и пользователи могут стоять не на своих днях. На оплаты это не влияет.`),
    h('div', { class: 'grid' },
      tile('Новые пользователи', totals.users, before.users, `всего в боте ${number(stats.total_users)}`),
      tile('Вышло вакансий', totals.published, before.published, `на балансах ещё ${posts(stats.balance_posts)}`),
      tile('Работодатели с вакансиями', totals.employers, before.employers, `впервые опубликовали ${number(stats.new_employers)}`),
      tile('Выручка', totals.revenue, before.revenue, `${count(stats.payments, 'оплата', 'оплаты', 'оплат')} от ${count(stats.payers, 'человека', 'человек', 'человек')}`, money),
      wide(columns(stats, 'Вакансии', [{ name: 'Вышли в канале', values: stats.published, kind: 'main' }, { name: 'Не вышли', values: stats.not_published, kind: 'rest' }])),
      columns(stats, 'Новые пользователи', [{ name: 'Новые пользователи', values: stats.users, kind: 'main' }]),
      columns(stats, 'Выручка, ₽', [{ name: 'Выручка', values: stats.revenue, kind: 'main' }], money),
      h('section', { class: 'card' }, h('h2', {}, 'Что стало с вакансиями'),
        outcomes.length ? shares(outcomes) : h('p', { class: 'empty' }, 'Вакансий не было')),
      h('section', { class: 'card' }, h('h2', {}, 'Что покупали'),
        stats.services.length ? shares(stats.services.map(({ name, count: n, amount }) => ({ name: `${name} × ${n}`, value: amount, text: money(amount) })))
          : h('p', { class: 'empty' }, 'Оплат не было')),
      stats.top.length > 0 && h('section', { class: 'card list full' }, h('div', { class: 'row' }, h('h2', {}, 'Кто публикует чаще всех')),
        stats.top.map(user => userRow(user, `ID ${user.id}`, h('b', {}, count(user.published, 'вакансия', 'вакансии', 'вакансий')))))),
    h('details', {}, h('summary', {}, 'Все числа таблицей'), h('div', { class: 'card scroll' }, h('table', {},
      h('thead', {}, h('tr', {}, [stepTitle, 'Новые пользователи', 'Вышло вакансий', 'Не вышло', 'Выручка'].map(title => h('th', {}, title)))),
      h('tbody', {}, stats.steps.map((iso, i) => h('tr', {}, h('td', {}, fullDate(iso)), h('td', {}, number(stats.users[i])),
        h('td', {}, number(stats.published[i])), h('td', {}, number(stats.not_published[i])), h('td', {}, money(stats.revenue[i])))).reverse())))));
};

/* ---------- пользователи ---------- */
const userRow = (user, details, ...actions) => h('div', { class: 'row' },
  h('a', { class: 'who', href: `#users/${user.id}` }, h('b', {}, nameOf(user)), h('small', {}, details)), actions);
const list = (rows, empty) => h('div', { class: 'card list' }, rows.length ? rows : h('p', { class: 'empty' }, empty));

let section = 'verified';
let criteria = { days: 180, recent: 30, posts: 3 };

/* результат действия: дошло ли сообщение до пользователя */
const told = (text, notified) => say(notified === false ? `${text}. Сообщение пользователю не дошло: возможно, он заблокировал бота` : text);
const act = (user, action, text, question) => async () => {
  if (question && !confirm(question)) return null;
  const result = await api(`users/${user.id}/${action}`, {});
  told(text, result.notified);
  return result.user;
};

const SECTIONS = {
  async verified(refresh) {
    const { users } = await api('verified');
    return [users.length > 0 && h('p', { class: 'mut tools' }, `Всего ${number(users.length)}. Чтобы выдать пометку, найдите человека по ID или username.`),
      list(users.map(user => userRow(user, `ID ${user.id}, ${user.bought ? 'куплена' : 'выдана'} ${fullDate(user.date)}`,
        button('Снять', async () => { if (await act(user, 'unverify', 'Пометка снята', `Снять пометку с ${nameOf(user)} (ID ${user.id})?${user.bought ? ' Она куплена за деньги.' : ''}`)()) refresh(); }, 'danger small'))),
      'Проверенных работодателей пока нет')];
  },
  async regulars(refresh) {
    const { users } = await api(`regulars?${new URLSearchParams(criteria)}`);
    const field = (key, title) => h('label', {}, title, h('input', { type: 'number', min: 1, max: 3650, value: criteria[key], onchange(event) { criteria = { ...criteria, [key]: Number(event.target.value) }; } }));
    const boxes = new Map(users.map(user => [user.id, h('input', { type: 'checkbox', checked: true, 'aria-label': nameOf(user) })]));
    return [h('form', { class: 'card criteria tools', onsubmit(event) { event.preventDefault(); refresh(); } },
      field('days', 'В боте не меньше, дней'), field('recent', 'Последняя вакансия, дней назад'), field('posts', 'Опубликовал вакансий от'),
      h('button', { class: 'btn soft' }, 'Подобрать')),
    list(users.map(user => {
      const row = userRow(user, `ID ${user.id}, вакансий ${number(user.published)}, в боте с ${fullDate(user.since)}, последняя ${fullDate(user.last)}`);
      row.prepend(boxes.get(user.id));
      return row;
    }), 'Постоянников без пометки по этим условиям нет'),
    users.length > 0 && h('div', { class: 'actions' }, button('Выдать пометку отмеченным', async () => {
      const ids = [...boxes].filter(([, box]) => box.checked).map(([id]) => id);
      if (!ids.length) { say('Никто не отмечен'); return; }
      if (!confirm(`Выдать пометку «Проверенный работодатель»? Человек в списке: ${ids.length}. Каждый получит сообщение.`)) return;
      say(`Пометок выдано: ${(await api('regulars/verify', { ids })).granted}`);
      refresh();
    }))];
  },
  async blacklist(refresh) {
    const rows = h('div', { class: 'card list' });
    let loaded = 0;
    const more = h('button', { type: 'button', class: 'btn soft more', onclick: () => load().catch(fail) }, 'Показать ещё');
    const load = async () => {
      const { users, total } = await api(`blacklist?offset=${loaded}`);
      loaded += users.length;
      fill(rows, users.map(user => userRow(user, `ID ${user.id}, с ${fullDate(user.date)}`,
        button('Убрать', async () => { if (await act(user, 'unban', 'Убран из чёрного списка', `Убрать ${nameOf(user)} (ID ${user.id}) из чёрного списка?`)()) refresh(); }, 'danger small'))));
      if (!total) rows.append(h('p', { class: 'empty' }, 'Чёрный список пуст'));
      more.hidden = loaded >= total;
    };
    await load();
    return [rows, more];
  },
};

const showUsers = async () => {
  const body = h('div');
  const found = h('div', { class: 'found', hidden: true });
  const picker = h('div', { class: 'tools' });
  const refresh = async () => {
    const at = visit;
    const wanted = section;
    picker.replaceChildren(segment([['verified', 'Проверенные'], ['regulars', 'Постоянники'], ['blacklist', 'Чёрный список']], section, id => { section = id; refresh(); }));
    try {
      const content = await SECTIONS[wanted](refresh);
      if (at === visit && wanted === section) { body.replaceChildren(); fill(body, content); }
    } catch (error) { fail(error); }
  };
  let searchTimer;
  const search = async query => {
    if (!query.trim()) { found.hidden = true; return; }
    try {
      const { users } = await api(`users?q=${encodeURIComponent(query)}`);
      if (input.value !== query) return;      // пока ждали ответ, запрос изменили
      found.replaceChildren(list(users.map(user => userRow(user, `ID ${user.id}`)), 'Никого не нашли. Человек должен хотя бы раз написать боту.'));
      found.hidden = false;
    } catch (error) { fail(error); }
  };
  const input = h('input', { type: 'search', maxLength: 100, placeholder: 'ID или username', 'aria-label': 'Найти пользователя по ID или username', autocomplete: 'off',
    oninput() { clearTimeout(searchTimer); searchTimer = setTimeout(() => search(input.value), 300); } });
  show(h('div', { class: 'head' }, h('h1', {}, 'Пользователи')), h('div', { class: 'search' }, input), found, picker, body);
  await refresh();
};

const STATES = { published: 'вышла', waiting: 'скоро выйдет', review: 'ждёт проверки', rejected: 'отклонена', cancelled: 'отменена', closed: 'закрыта', not_published: 'не вышла' };
const showUser = async id => {
  const at = visit;
  const user = await api(`users/${id}`);
  if (at === visit) drawUser(user);
};
const drawUser = user => {
  const at = visit;
  const update = action => async () => { const changed = await action(); if (changed && at === visit) drawUser(changed); };
  const amount = h('input', { type: 'number', value: 1, min: 1, max: 1000, 'aria-label': 'Сколько публикаций' });
  const change = sign => async () => {
    const quantity = Number(amount.value);
    if (!Number.isInteger(quantity) || quantity < 1 || quantity > 1000) { say('Введите целое число от 1 до 1000'); return null; }
    if (!confirm(`${sign > 0 ? 'Добавить' : 'Убавить'} ${posts(quantity).replace('публикация', 'публикацию')} пользователю ${nameOf(user)}? Он получит сообщение.`)) return null;
    const result = await api(`users/${user.id}/balance`, { change: sign * quantity });
    told('Баланс изменён', result.notified);
    return result.user;
  };
  const fact = (title, value) => h('div', {}, h('span', { class: 'mut' }, title), h('b', {}, value));
  show(
    h('a', { class: 'back', href: '#users' }, '← Все пользователи'),
    h('div', { class: 'grid' },
      h('section', { class: 'card full' },
        h('h1', {}, user.username ? h('a', { href: `https://t.me/${user.username}`, target: '_blank', rel: 'noreferrer' }, nameOf(user)) : nameOf(user)),
        h('p', { class: 'mut' }, `ID ${user.id}`),
        h('div', { class: 'tags' }, user.is_admin && h('span', { class: 'tag' }, 'Администратор'),
          user.verified_since && h('span', { class: 'tag' }, `✓ Проверенный с ${fullDate(user.verified_since)}${user.verified_bought ? ', пометка куплена' : ''}`),
          user.blocked && h('span', { class: 'tag bad' }, 'В чёрном списке')),
        h('div', { class: 'facts' }, fact('Публикаций на балансе', number(user.balance)), fact('Вышло вакансий', number(user.published)), fact('В боте с', fullDate(user.since))),
        h('div', { class: 'actions' },
          user.verified_since
            ? button('Снять пометку', update(act(user, 'unverify', 'Пометка снята', `Снять пометку «Проверенный работодатель»?${user.verified_bought ? ' Она куплена за деньги.' : ''}`)), 'soft')
            : button('Выдать пометку «Проверенный»', update(act(user, 'verify', 'Пометка выдана')), 'soft'),
          user.blocked
            ? button('Убрать из чёрного списка', update(act(user, 'unban', 'Убран из чёрного списка')), 'danger')
            : !user.is_admin && button('В чёрный список', update(act(user, 'ban', 'Добавлен в чёрный список', 'Добавить в чёрный список? Человек больше не сможет публиковать и покупать.')), 'danger'))),
      h('section', { class: 'card short' }, h('h2', {}, 'Изменить баланс'),
        h('div', { class: 'stepper' }, amount, button('Добавить', update(change(1))), user.removable > 0 && button('Убавить', update(change(-1)), 'danger'))),
      h('section', { class: 'card list' }, h('div', { class: 'row' }, h('h2', {}, 'Последние вакансии')),
        user.posts.length ? user.posts.map(post => h('div', { class: 'row' }, h('span', {}, h('b', {}, post.title), h('small', {}, `${fullDate(post.date)}, ${STATES[post.state]}`)),
          post.link && h('a', { href: post.link, target: '_blank', rel: 'noreferrer' }, 'Открыть'))) : h('p', { class: 'empty' }, 'Вакансий пока нет'))));
};

/* ---------- рассылка ---------- */
let draft = '';
const BROADCAST = { running: 'Идёт', done: 'Закончена', stopped: 'Остановлена', failed: 'Прервана из-за сбоя' };
const showBroadcast = async () => {
  const at = visit;
  let checked = null;      // текст, который админ уже увидел у себя в Telegram
  let recipients = 0;
  const history = h('div');
  const send = button('Отправить всем', async () => {
    const text = area.value.trim();
    if (!confirm(`Отправить сообщение всем? Получателей: ${number(recipients)}.`)) return;
    update(await api('broadcasts', { text }));
    area.value = draft = '';
    sync();
    say('Рассылка началась. Страницу можно закрыть, она продолжится.');
  });
  // отдельная обёртка: сама кнопка блокируется ещё и на время отправки
  const gate = h('span', { hidden: true }, send);
  const sync = () => { gate.hidden = !checked || area.value.trim() !== checked; };
  const area = h('textarea', { maxLength: 4096, value: draft, placeholder: 'Текст сообщения', 'aria-label': 'Текст рассылки', oninput() { draft = area.value; sync(); } });

  const update = data => {
    if (at !== visit) return;
    recipients = data.recipients;
    history.replaceChildren(data.broadcasts.length ? h('div', { class: 'card list' }, h('div', { class: 'row' }, h('h2', {}, 'Последние рассылки')), data.broadcasts.map(job => {
      const handled = job.sent + job.blocked;
      return h('div', { class: 'job' }, h('p', {}, job.text),
        job.status === 'running' && h('progress', { max: job.total || 1, value: handled }),
        h('small', { class: 'mut' }, `${BROADCAST[job.status]}, ${fullDate(job.date)}. Доставлено ${number(job.sent)} из ${number(job.total)}${job.blocked ? `, не дошло ${number(job.blocked)}` : ''}`),
        job.status === 'running' && h('div', { class: 'actions' }, button('Остановить', async () => update(await api(`broadcasts/${job.id}/stop`, {})), 'danger small')),
        ['stopped', 'failed'].includes(job.status) && h('div', { class: 'actions' }, button('Продолжить с того же места', async () => {
          if (confirm('Продолжить рассылку? Сообщение получат те, до кого она ещё не дошла.')) update(await api(`broadcasts/${job.id}/continue`, {}));
        }, 'soft small')));
    })) : '');
    clearTimeout(pollTimer);
    if (data.broadcasts.some(job => job.status === 'running')) pollTimer = setTimeout(poll, 3000);
  };
  const poll = async () => {
    try { update(await api('broadcasts')); } catch { if (at === visit) pollTimer = setTimeout(poll, 10000); }
  };

  const data = await api('broadcasts');
  if (at !== visit) return;
  show(h('div', { class: 'head' }, h('h1', {}, 'Рассылка')),
    h('section', { class: 'card tools' }, h('h2', {}, 'Сообщение всем пользователям бота'),
      h('p', { class: 'mut' }, `Получателей: ${number(data.recipients)}. Можно выделять текст тегами <b>, <i> и <a href="…">.`), area,
      h('div', { class: 'actions' }, button('Прислать мне на проверку', async () => {
        const text = area.value.trim();
        if (!text) { say('Напишите текст сообщения'); return; }
        await api('broadcasts/preview', { text });
        checked = text;
        sync();
        say('Сообщение пришло вам от бота. Если всё в порядке, отправляйте всем.');
      }, 'soft'), gate)), history);
  update(data);
};

/* ---------- адреса страниц ---------- */
const route = async () => {
  visit += 1;
  clearTimeout(pollTimer);
  if (observer) observer.disconnect();
  const [tab, id] = location.hash.slice(1).split('/');
  const known = TABS.some(([name]) => name === tab) ? tab : 'stats';
  frame(known);
  show(h('p', { class: 'empty' }, 'Загружаем…'));
  scrollTo(0, 0);
  try {
    if (known === 'users') await (/^\d+$/.test(id || '') ? showUser(id) : showUsers());
    else if (known === 'broadcast') await showBroadcast();
    else await showStats();
  } catch (error) {
    fail(error);
    if (main && error.message !== 'auth') show(h('div', { class: 'empty' }, h('p', {}, MESSAGES[error.message] || MESSAGES.server), h('div', { class: 'actions more' }, button('Повторить', route, 'soft'))));
  }
};

const start = async () => {
  const link = /^#login=(.+)$/.exec(location.hash);
  if (link) {
    // убираем ключ из адреса до запроса, чтобы он не остался в истории браузера
    history.replaceState(null, '', location.pathname);
    try {
      await api('login', { token: link[1] });
    } catch (error) {
      showLogin(error.message === 'network' ? MESSAGES.network : 'Ссылка уже использована или устарела. Отправьте боту /admin, чтобы получить новую.');
      return;
    }
  }
  await route();
};
addEventListener('hashchange', () => { /^#login=/.test(location.hash) ? start() : route(); });
start();
}
