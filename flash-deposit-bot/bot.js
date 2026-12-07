'use strict';
// Flash Deposit Bot — ставки на анимированные эмодзи, пополнение/вывод звёзд.
// Без зависимостей: Node >= 18. Токен и настройки — только из .env / переменных окружения.
const fs = require('fs'), path = require('path');
try { for (const l of fs.readFileSync(path.join(__dirname, '.env'), 'utf8').split(/\r?\n/)) { const m = l.match(/^\s*([A-Z0-9_]+)\s*=\s*(.*?)\s*$/); if (m && !(m[1] in process.env)) process.env[m[1]] = m[2].replace(/^["']|["']$/g, ''); } } catch {}
const E = process.env, num = (k, d) => (E[k] !== undefined && E[k] !== '' && !isNaN(+E[k])) ? +E[k] : d;
const TOKEN = E.BOT_TOKEN;
if (!TOKEN) { console.error('Нужен BOT_TOKEN (скопируй .env.example в .env и впиши токен).'); process.exit(1); }
const API = (E.BOT_API_BASE || 'https://api.telegram.org').replace(/\/$/, '') + '/bot' + TOKEN + '/';
let CHANNEL = E.CHANNEL || '@Jettondeposit';
const CH_NAME = CHANNEL;
const ADMINS = (E.ADMIN_IDS || '').split(',').map(s => s.trim()).filter(Boolean).map(Number);
const TEST_MODE = E.TEST_MODE === '1';
const MIN_DEP = num('MIN_DEPOSIT', 500), MIN_WD = num('MIN_WITHDRAW', 1000);
const MIN_BET = num('MIN_BET', 10), MAX_BET = num('MAX_BET', 2000);
const DICE_DELAY = num('DICE_DELAY_MS', 4200);
const WD_MODE = E.WITHDRAW_MODE || 'api';          // api (withdrawStarBalance Flashgram) | refund | manual
const WD_METHOD = E.WITHDRAW_METHOD || 'withdrawStarBalance', MAX_WD_DAY = num('MAX_WITHDRAW_DAY', 25000);           // refund | manual
const DATA_FILE = E.DATA_FILE ? E.DATA_FILE.replace(/^~(?=\/|$)/, require('os').homedir()) : path.join(__dirname, 'data.json');   // лучше хранить вне папки с кодом
// Коэффициенты считаются от вероятности исхода и целевого возврата игрокам (RTP): mult = RTP / p, округление вниз до 0.05.
// RTP=0.90 → казино в плюсе ~10% с каждой ставки на дистанции. Любой коэффициент можно задать вручную через MULT_* в .env.
const RTP = num('RTP', 0.90), RTP_FOOT = num('RTP_FOOT', 0.85);
const RARE = num('RARE_MULT', 4.5);           // потолок коэффициента для редких исходов (1/6): меньше выплата за ставку
const mk = (p, rtp = RTP) => Math.min(Math.floor(rtp / p * 20) / 20, p < 0.2 ? RARE : 1e9);
const M = { slot: num('MULT_SLOT', 4), dartBull: num('MULT_DART_BULL', mk(1 / 6)), dartRed: num('MULT_DART_RED', mk(1 / 2)), dartMiss: num('MULT_DART_MISS', mk(1 / 6)),
  fbGoal: num('MULT_FB_GOAL', mk(3 / 5, RTP_FOOT)), fbMiss: num('MULT_FB_MISS', mk(2 / 5, RTP_FOOT)), bkHit: num('MULT_BK_HIT', mk(2 / 5)), bkMiss: num('MULT_BK_MISS', mk(3 / 5)) };
M.half = num('MULT_HALF', mk(1 / 2)); M.num = num('MULT_NUM', mk(1 / 6)); M.strike = num('MULT_STRIKE', mk(1 / 6));
const WELCOME_VIDEO = E.WELCOME_VIDEO === '1';
const MAX_PAYOUT = num('MAX_PAYOUT', 10000);
// value кубиков Telegram: слоты 1..64 (64 = 777), дартс 1..6 (6 = яблочко), футбол 1..5 (3-5 гол), баскетбол 1..5 (4-5 попал)
const GAMES = {
  slot: { emoji: '🎰', title: '🎰 Слоты', opts: {
    '777': { label: '7️⃣7️⃣7️⃣', mult: M.slot, win: v => v === 64 },
    bar: { label: 'BAR BAR BAR', mult: M.slot, win: v => v === 1 },
    grape: { label: '🍇🍇🍇', mult: M.slot, win: v => v === 22 },
    lemon: { label: '🍋🍋🍋', mult: M.slot, win: v => v === 43 } } },
  dart: { emoji: '🎯', title: '🎯 Дартс', opts: {
    bull: { label: 'Яблочко', mult: M.dartBull, win: v => v === 6 },
    red: { label: 'Красная зона (4–6)', mult: M.dartRed, win: v => v >= 4 },
    miss: { label: 'Мимо (1)', mult: M.dartMiss, win: v => v === 1 } } },
  dice: { emoji: '🎲', title: '🎲 Кубик', opts: {
    even: { label: 'Чётное', mult: M.half, win: v => v % 2 === 0 }, odd: { label: 'Нечётное', mult: M.half, win: v => v % 2 === 1 },
    high: { label: 'Больше (4–6)', mult: M.half, win: v => v >= 4 }, low: { label: 'Меньше (1–3)', mult: M.half, win: v => v <= 3 },
    ...Object.fromEntries([1, 2, 3, 4, 5, 6].map(n => ['n' + n, { label: 'Число ' + n, mult: M.num, win: v => v === n }])) } },
  bowl: { emoji: '🎳', title: '🎳 Боулинг', opts: {
    strike: { label: 'Страйк (6)', mult: M.strike, win: v => v === 6 },
    high: { label: 'Много кеглей (4–6)', mult: M.half, win: v => v >= 4 }, low: { label: 'Мало кеглей (1–3)', mult: M.half, win: v => v <= 3 } } },
  foot: { emoji: '⚽', title: '⚽ Футбол', opts: {
    goal: { label: 'Гол', mult: M.fbGoal, win: v => v >= 3 },
    miss: { label: 'Не попадёт (мимо / штанга)', mult: M.fbMiss, win: v => v <= 2 } } },
  bask: { emoji: '🏀', title: '🏀 Баскетбол', opts: {
    hit: { label: 'Попадёт', mult: M.bkHit, win: v => v >= 4 },
    miss: { label: 'Не попадёт', mult: M.bkMiss, win: v => v <= 3 } } },
};
// ---------- хранилище ----------
let db = { users: {}, pending: [], bets: [], nextBet: 1, nextPay: 1 };
try { db = Object.assign(db, JSON.parse(fs.readFileSync(DATA_FILE, 'utf8'))); } catch {}
let saveT = null;
const save = () => { if (saveT) return; saveT = setTimeout(() => { saveT = null; try { fs.writeFileSync(DATA_FILE + '.tmp', JSON.stringify(db)); fs.renameSync(DATA_FILE + '.tmp', DATA_FILE); } catch (e) { console.error('save', e.message); } }, 200); };
const flush = () => { try { fs.writeFileSync(DATA_FILE + '.tmp', JSON.stringify(db)); fs.renameSync(DATA_FILE + '.tmp', DATA_FILE); } catch {} };
db.days = db.days || {}; db.adminWd = db.adminWd || 0;
const todayKey = () => new Date().toISOString().slice(0, 10);
const D = () => { const k = todayKey(); let d = db.days[k]; if (!d) { d = db.days[k] = { dep: 0, wd: 0, bets: 0, wag: 0, paid: 0, newu: 0, players: {} }; const ks = Object.keys(db.days).sort(); while (ks.length > 60) delete db.days[ks.shift()]; } return d; };
const user = (from) => { const id = String(from.id); let u = db.users[id]; if (!u) { D().newu++; u = db.users[id] = { id: from.id, balance: 0, deposited: 0, withdrawn: 0, won: 0, wagered: 0, bets: 0, charges: [], ts: Date.now() }; }
  u.name = [from.first_name, from.last_name].filter(Boolean).join(' ') || from.username || String(from.id); u.username = from.username || ''; return u; };
// ---------- Bot API ----------
const EMOJI_PACK = E.EMOJI_PACK || 'upgraderofficial_byuzari';
let EMAP = null, EREG = null, EREG_START = null;
const nz = x => String(x).replace(/\uFE0F/g, '');
function emojify(html) {
  if (!EREG || typeof html !== 'string') return html;
  return html.split(/(<[^>]*>)/).map((p, i) => (i % 2 || p.startsWith('<')) ? p : p.replace(EREG, m => { const id = EMAP[nz(m)]; return id ? '<tg-emoji emoji-id="' + id + '">' + m + '</tg-emoji>' : m; })).join('');
}
let STK = [];
function buildEmap() {
  EMAP = {}; const keys0 = [];
  for (const st of STK) { const id = st.id; if (st.emoji && !EMAP[nz(st.emoji)]) EMAP[nz(st.emoji)] = id; }
  for (const [sym, idx] of Object.entries(db.emap || {})) { const st = STK[+idx]; if (st) EMAP[nz(sym)] = st.id; }
  const keys = Object.keys(EMAP).sort((a, b) => b.length - a.length);
  if (!keys.length) { EMAP = null; EREG = null; EREG_START = null; return 0; }
  const alt = keys.map(k => k.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|');
  EREG = new RegExp('(' + alt + ')\\uFE0F?', 'gu'); EREG_START = new RegExp('^(' + alt + ')\\uFE0F?\\s*', 'u');
  return keys.length;
}
const SYMS = ['🎲', '🎰', '🎯', '⚽', '🏀', '💰', '➕', '➖', '⭐', '🌟', '✅', '❌', '🏆', '💸', '👤', '🔁', '📣', '⬅️', '⏳', '⚠️', '🧪', '🎁', '🎳'];
function autoMap() { db.emap = {}; SYMS.forEach((sy, i) => { if (STK[i]) db.emap[sy] = i; }); save(); return buildEmap(); }
async function loadEmoji() {
  const r = await call('getStickerSet', { name: EMOJI_PACK }, true);
  if (!r.ok || !r.result || !Array.isArray(r.result.stickers)) { console.error('Набор эмодзи ' + EMOJI_PACK + ' не загружен: ' + (r.description || 'нет данных')); return; }
  STK = r.result.stickers.map(st => ({ emoji: st.emoji, id: st.custom_emoji_id || (st.custom_emoji && st.custom_emoji.id) })).filter(x => x.id);
  const n = (db.emap && Object.keys(db.emap).length) ? buildEmap() : autoMap();
  console.log('Набор эмодзи: стикеров ' + STK.length + ', подключено замен: ' + n + (db.emap ? ' (+ ручные: ' + Object.keys(db.emap).join(' ') + ')' : ''));
}
async function call(method, params = {}, quiet) {
  const raw = async p => { try {
    const r = await fetch(API + method, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(p) });
    return await r.json();
  } catch (e) { return { ok: false, description: e.message }; } };
  let p = params;
  if (EREG && (p.parse_mode === 'HTML' && (p.text || p.caption) || (p.reply_markup && p.reply_markup.inline_keyboard))) {
    p = { ...params }; if (p.parse_mode === 'HTML') { if (p.text) p.text = emojify(p.text); if (p.caption) p.caption = emojify(p.caption); }
    if (p.reply_markup && p.reply_markup.inline_keyboard) p.reply_markup = { ...p.reply_markup, inline_keyboard: p.reply_markup.inline_keyboard.map(row => row.map(b => {
      if (!b.text) return b; const m = b.text.match(EREG_START); const id = m && EMAP[nz(m[1])]; return id ? { ...b, text: b.text.slice(m[0].length).trim() || '‌', icon_custom_emoji_id: id } : b; })) };
  }
  let j = await raw(p);
  if (!j.ok && j.error_code === 429) { const w = ((j.parameters && j.parameters.retry_after) || 2) * 1000; await new Promise(r => setTimeout(r, Math.min(w, 20000))); j = await raw(p); }
  if (!j.ok && p !== params) { if (!quiet) console.error('API', method, j.description, '— повтор без кастомных эмодзи'); j = await raw(params); }
  if (!j.ok && !quiet) console.error('API', method, j.description);
  return j;
}
const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
const fmt = n => (Math.round(n * 100) / 100).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
const send = (chat, text, kb) => call('sendMessage', { chat_id: chat, text, parse_mode: 'HTML', disable_web_page_preview: true, ...(kb ? { reply_markup: { inline_keyboard: kb } } : {}) });
const edit = (q, text, kb) => { const m = q.message, media = m.document || m.video || m.animation || m.photo;
  const p = { chat_id: m.chat.id, message_id: m.message_id, parse_mode: 'HTML', ...(media ? { caption: text } : { text }), ...(kb ? { reply_markup: { inline_keyboard: kb } } : {}) };
  return call(media ? 'editMessageCaption' : 'editMessageText', p).then(r => { if (!r.ok && !/not modified/.test(r.description || '')) return send(m.chat.id, text, kb); return r; }); };
const sess = {}; const locks = new Set();
const chunk = (a, n) => { const o = []; for (let i = 0; i < a.length; i += n) o.push(a.slice(i, i + n)); return o; };
let wel = db.welcomeC || null;   // [{m,f,id}] — file_id, полученные от Flashgram при отправке админом
async function sendWelcome(chat, text, kb) {
  if (!WELCOME_VIDEO) return send(chat, text, kb);
  const f = path.join(__dirname, 'welcome.mp4');
  const base = { chat_id: chat, caption: text, parse_mode: 'HTML' };
  const tryJ = async (m, fl, id) => { const r = await call(m, { ...base, reply_markup: { inline_keyboard: kb }, [fl]: id }, true); if (!r.ok) console.error('welcome', m, '(file_id)', r.description); return r; };
  const tryUp = async (m, fl, buf) => {
    try {
      const fd = new FormData(); for (const [k, v] of Object.entries(base)) fd.append(k, v); fd.append('reply_markup', JSON.stringify({ inline_keyboard: kb }));
      if (fl === 'video') { fd.append('supports_streaming', 'true'); fd.append('width', '960'); fd.append('height', '540'); fd.append('duration', '2'); }
      fd.append(fl, new Blob([buf], { type: 'video/mp4' }), 'welcome.mp4');
      const r = await (await fetch(API + m, { method: 'POST', body: fd })).json(); if (!r.ok) console.error('welcome', m, '(upload)', r.description); return r;
    } catch (e) { console.error('welcome', m, e.message); return { ok: false }; }
  };
  for (const c of wel || []) { const r = await tryJ(c.m, c.f, c.id); if (r.ok) return r; }
  if (fs.existsSync(f)) {
    const buf = fs.readFileSync(f);
    for (const [m, fl] of [['sendVideo', 'video'], ['sendAnimation', 'animation'], ['sendDocument', 'document']]) {
      const r = await tryUp(m, fl, buf);
      if (r.ok) { const x = r.result && (r.result.video || r.result.animation || r.result.document); if (x && x.file_id) { wel = [{ m, f: fl, id: x.file_id }]; db.welcomeC = wel; save(); } return r; }
    }
  }
  return send(chat, text, kb);
}
const homeKb = () => [[{ text: '🎰 Слоты', callback_data: 'g:slot' }, { text: '🎲 Кубик', callback_data: 'g:dice' }], [{ text: '🎯 Дартс', callback_data: 'g:dart' }, { text: '🎳 Боулинг', callback_data: 'g:bowl' }], [{ text: '⚽ Футбол', callback_data: 'g:foot' }, { text: '🏀 Баскетбол', callback_data: 'g:bask' }],
  [{ text: '💰 Баланс', callback_data: 'bal' }, { text: '➕ Пополнить', callback_data: 'dep' }], [{ text: '➖ Вывести', callback_data: 'wd' }]];
const back = [[{ text: '⬅️ В меню', callback_data: 'home' }]];
const channelUrl = () => 'https://t.me/' + (/^@/.test(CH_NAME) ? CH_NAME.slice(1) : 'Jettondeposit');
const homeText = u => `🎲 <b>Flash Deposit</b>\n\nСделай свой депозит и играй: ставь на комбинацию — результат бросает бот в канале <a href="${channelUrl()}">${esc(CH_NAME)}</a>.\n\n💰 Баланс: <b>${fmt(u.balance)} ⭐</b>\n➕ Пополнение от ${MIN_DEP} ⭐ · ➖ Вывод от ${MIN_WD} ⭐`;
// ---------- игры ----------
const slotReels = v => ['BAR', '🍇', '🍋', '7️⃣'].map((_, i) => i) && [(v - 1) % 4, Math.floor((v - 1) / 4) % 4, Math.floor((v - 1) / 16) % 4].map(i => ['BAR', '🍇', '🍋', '7️⃣'][i]).join(' ');
async function play(u, game, opt, bet) {
  const G = GAMES[game], O = G && G.opts[opt];
  if (!O) return { err: 'Игра не найдена' };
  bet = Math.floor(bet);
  if (!(bet >= MIN_BET && bet <= MAX_BET)) return { err: `Ставка от ${MIN_BET} до ${MAX_BET} ⭐` };
  if (u.balance < bet) return { err: `Не хватает звёзд. Баланс: ${fmt(u.balance)} ⭐` };
  if (locks.has(u.id)) return { err: 'Подожди — предыдущая ставка ещё играется' };
  locks.add(u.id);
  try {
    u.balance -= bet; u.wagered += bet; u.bets++; const id = db.nextBet++; save();
    const who = `<a href="tg://user?id=${u.id}">${esc(u.name)}</a>`;
    await send(CHANNEL, `${G.emoji} <b>${esc(G.title.replace(/^\S+\s/, ''))}</b> · ставка #${id}\n\n👤 ${who}\n💰 Ставка: <b>${fmt(bet)} 🌟</b>\n🎯 На: <b>${esc(O.label)}</b> (x${O.mult})\n\n🎲 Кидает…`);
    const d = await call('sendDice', { chat_id: CHANNEL, emoji: G.emoji });
    if (!d.ok || !d.result || !d.result.dice) { u.balance += bet; u.wagered -= bet; u.bets--; save(); return { err: 'Не удалось бросить кубик в канале — ставка возвращена.' }; }
    const v = d.result.dice.value;
    if (DICE_DELAY) await new Promise(r => setTimeout(r, DICE_DELAY));
    const win = O.win(v), pay = win ? Math.min(Math.floor(bet * O.mult + 1e-9), MAX_PAYOUT) : 0;
    if (win) { u.balance += pay; u.won += pay; }
    { const d = D(); d.bets++; d.wag += bet; d.paid += pay; d.players[u.id] = 1; }
    db.bets.push({ id, user: u.id, game, opt, bet, v, win, pay, ts: Date.now() }); if (db.bets.length > 500) db.bets.splice(0, db.bets.length - 500); save();
    const extra = game === 'slot' ? ` (${slotReels(v)})` : '';
    const gname = esc(G.title.replace(/^\S+\s/, ''));
    const txt = win ? `✅ <b>Выиграл!</b> · #${id}\n\n👤 ${who}\n${G.emoji} ${gname} — ${esc(O.label)}${extra}\n🏆 <b>+${fmt(pay)} 🌟</b> зачислено на баланс (x${O.mult})`
      : `❌ <b>Проиграл</b> · #${id}\n\n👤 ${who}\n${G.emoji} ${gname} — ${esc(O.label)}${extra}\n💸 Ставка <b>${fmt(bet)} 🌟</b> не зашла`;
    const rp = d.result.message_id; let rr = rp ? await call('sendMessage', { chat_id: CHANNEL, text: txt, parse_mode: 'HTML', reply_to_message_id: rp }) : { ok: false };
    if (!rr.ok) await send(CHANNEL, txt);
    return { ok: true, win, pay, v, id };
  } finally { locks.delete(u.id); }
}
// ---------- вывод ----------
async function withdraw(u, amount) {
  amount = Math.floor(amount);
  if (amount < MIN_WD) return { err: `Минимальный вывод — ${MIN_WD} ⭐` };
  if (u.balance < amount) return { err: `Не хватает звёзд. Баланс: ${fmt(u.balance)} ⭐` };
  const day = new Date().toISOString().slice(0, 10); if (!u.wdDay || u.wdDay.d !== day) u.wdDay = { d: day, sum: 0 };
  if (u.wdDay.sum + amount > MAX_WD_DAY) return { err: `Лимит вывода — ${fmt(MAX_WD_DAY)} ⭐ в сутки. Сегодня уже выведено ${fmt(u.wdDay.sum)} ⭐, доступно ещё ${fmt(Math.max(0, MAX_WD_DAY - u.wdDay.sum))} ⭐` };
  if (locks.has(u.id)) return { err: 'Подожди — идёт игра' };
  locks.add(u.id);
  try {
    if (WD_MODE === 'api') {
      u.balance -= amount; save();
      const r = await call(WD_METHOD, { user_id: u.id, star_count: amount });
      if (!r.ok) { u.balance += amount; save(); console.error('Вывод не прошёл (' + WD_METHOD + '): ' + r.description); for (const a of ADMINS) send(a, `⚠️ Вывод ${fmt(amount)} ⭐ для ${u.id} не прошёл: ${esc(r.description || '?')}`); return { err: 'Вывод сейчас недоступен, звёзды остались на балансе. Попробуй позже.' }; }
      u.withdrawn += amount; u.wdDay.sum += amount; D().wd += amount; save();
      return { ok: true, auto: amount, queued: 0, pid: null };
    }
    u.balance -= amount; u.withdrawn += amount; u.wdDay.sum += amount; D().wd += amount; save();
    let rest = amount, auto = 0;
    if (WD_MODE === 'refund') {
      for (const c of u.charges.filter(c => !c.refunded).sort((a, b) => a.ts - b.ts)) {
        if (c.amount > rest) continue;
        const r = await call('refundStarPayment', { user_id: u.id, telegram_payment_charge_id: c.id });
        if (r.ok) { c.refunded = true; rest -= c.amount; auto += c.amount; }
      }
      save();
    }
    let pid = null;
    if (rest > 0) { pid = db.nextPay++; db.pending.push({ id: pid, user: u.id, amount: rest, ts: Date.now(), status: 'pending' }); save();
      for (const a of ADMINS) send(a, `➖ <b>Заявка на вывод #${pid}</b>\nИгрок: <a href="tg://user?id=${u.id}">${esc(u.name)}</a> (${u.id})\nСумма: <b>${fmt(rest)} ⭐</b>`, [[{ text: '✅ Выплачено', callback_data: `pay:${pid}:ok` }, { text: '❌ Отклонить', callback_data: `pay:${pid}:no` }]]); }
    return { ok: true, auto, queued: rest, pid };
  } finally { locks.delete(u.id); }
}

// ---------- админ-панель ----------
const isAdm = id => ADMINS.includes(id);
const bcPending = {};
const money = () => { const us = Object.values(db.users); const dep = us.reduce((x, y) => x + y.deposited, 0), wd = us.reduce((x, y) => x + y.withdrawn, 0), owed = us.reduce((x, y) => x + y.balance, 0);
  const pend = db.pending.filter(p => p.status === 'pending').reduce((x, y) => x + y.amount, 0); const pool = dep - wd - db.adminWd + pend;
  return { us, dep, wd, owed, pend, pool, avail: Math.max(0, Math.floor(pool - owed)) }; };
const todayText = () => { const d = D(), rows = Object.keys(db.days).sort().slice(-7).reverse().map(k => { const x = db.days[k]; return `${k.slice(5)}: ➕${fmt(x.dep)} ➖${fmt(x.wd)} · прибыль игр ${fmt(x.wag - x.paid)} ⭐`; });
  return `📊 <b>Сегодня (${todayKey()}, UTC)</b>\n\n➕ Пополнено: <b>${fmt(d.dep)} ⭐</b>\n➖ Выплачено: <b>${fmt(d.wd)} ⭐</b>\n🎲 Ставок: <b>${d.bets}</b> на ${fmt(d.wag)} ⭐\n🏆 Выиграно игроками: ${fmt(d.paid)} ⭐\n📈 Прибыль по играм: <b>${fmt(d.wag - d.paid)} ⭐</b>\n👥 Игроков сегодня: ${Object.keys(d.players).length} · новых: ${d.newu}\n\n<b>7 дней</b>\n${rows.join('\n')}`; };
const bankText = () => { const m = money(); return `💰 <b>Банк</b>\n\n⭐ Звёзд в боте (пополнено − выведено): <b>${fmt(m.pool)}</b>\n👥 Положено игрокам (балансы): <b>${fmt(m.owed)}</b>\n⏳ Заявок на вывод в очереди: ${fmt(m.pend)}\n\n✅ Свободно (твоя прибыль): <b>${fmt(m.avail)} ⭐</b>\n💸 Уже выведено тебе: ${fmt(db.adminWd)} ⭐\n\nВывести себе: <code>/adminwd 5000</code> или <code>/adminwd all</code> (от ${MIN_WD} ⭐)\n<i>Тестовые начисления в «положено игрокам» входят, прибыль считается с запасом.</i>`; };
const adminKb = [[{ text: '📊 Сегодня', callback_data: 'adm:today' }, { text: '💰 Банк', callback_data: 'adm:bank' }], [{ text: '📣 Рассылка', callback_data: 'adm:bc' }, { text: '💸 Вывести себе', callback_data: 'adm:wd' }], [{ text: '👥 Игроки', callback_data: 'adm:top' }]];
const topText = () => { const us = Object.values(db.users).sort((a, b) => b.wagered - a.wagered).slice(0, 10); return '👥 <b>Топ игроков по ставкам</b>\n\n' + (us.map((x, i) => `${i + 1}. <a href="tg://user?id=${x.id}">${esc(x.name)}</a> — ставок ${fmt(x.wagered)} ⭐, баланс ${fmt(x.balance)} ⭐`).join('\n') || 'Пока никого'); };
async function adminWdAsk(chat, arg) {
  const m = money(); let n = arg === 'all' ? m.avail : Math.floor(+arg);
  if (!(n >= MIN_WD)) return send(chat, `Формат: /adminwd <сумма от ${MIN_WD}> или /adminwd all\nСвободно сейчас: ${fmt(m.avail)} ⭐`);
  if (n > m.avail) return send(chat, `⚠️ Свободно только ${fmt(m.avail)} ⭐ — остальное принадлежит игрокам.`);
  return send(chat, `💸 Вывести <b>${fmt(n)} ⭐</b> на твой аккаунт?\nСвободно: ${fmt(m.avail)} ⭐`, [[{ text: '✅ Да, вывести', callback_data: 'adw:' + n }, { text: '❌ Отмена', callback_data: 'adw:0' }]]);
}
async function adminCb(q, a, b) {
  const chat = q.message.chat.id;
  if (a === 'adm') { if (b === 'today') return send(chat, todayText()); if (b === 'bank') return send(chat, bankText()); if (b === 'top') return send(chat, topText());
    if (b === 'bc') return send(chat, '📣 Напиши: <code>/broadcast текст</code> — бот покажет превью и спросит подтверждение. Можно HTML (<b>жирный</b>, <i>курсив</i>).');
    if (b === 'wd') return send(chat, bankText()); }
  if (a === 'adw') { const n = +b; if (!n) return edit(q, 'Отменено.'); const m = money(); if (n > m.avail) return edit(q, `⚠️ Свободно только ${fmt(m.avail)} ⭐`);
    const r = await call(WD_METHOD, { user_id: q.from.id, star_count: n }); if (!r.ok) return edit(q, '⚠️ Не вышло: ' + esc(r.description || '?'));
    db.adminWd += n; save(); return edit(q, `✅ Выведено тебе <b>${fmt(n)} ⭐</b>. Осталось свободно: ${fmt(money().avail)} ⭐`); }
  if (a === 'bro') { const text = bcPending[q.from.id]; if (b !== 'ok' || !text) { delete bcPending[q.from.id]; return edit(q, 'Рассылка отменена.'); } delete bcPending[q.from.id];
    const ids = Object.values(db.users).filter(x => !x.blocked).map(x => x.id); await edit(q, `📣 Рассылка запущена: ${ids.length} получателей…`);
    let ok = 0, bad = 0; for (const id of ids) { const r = await call('sendMessage', { chat_id: id, text, parse_mode: 'HTML', disable_web_page_preview: true }, true); if (r.ok) ok++; else { bad++; if (/blocked|deactivated|chat not found|forbidden/i.test(r.description || '')) db.users[id].blocked = true; } await new Promise(r => setTimeout(r, 45)); }
    save(); return send(chat, `📣 Рассылка завершена: доставлено <b>${ok}</b>, не доставлено ${bad}.`); }
}
// ---------- обработка ----------
const betKb = (game, opt) => [...chunk([10, 50, 100, 500, 1000].filter(n => n >= MIN_BET && n <= MAX_BET).map(n => ({ text: `${n} ⭐`, callback_data: `b:${game}:${opt}:${n}` })), 3), [{ text: '✍️ Своя сумма', callback_data: `bc:${game}:${opt}` }], [{ text: '⬅️ Назад', callback_data: `g:${game}` }]];
async function onCallback(q) {
  const u = user(q.from), d = q.data || '', [a, b, c, e] = d.split(':'); call('answerCallbackQuery', { callback_query_id: q.id });
  if (!q.message) return;
  sess[u.id] = null;
  if (a === 'home') return edit(q, homeText(u), homeKb());
  if (a === 'bal') return edit(q, `💰 <b>Баланс: ${fmt(u.balance)} ⭐</b>\n\nПополнено: ${fmt(u.deposited)} ⭐\nСтавок: ${u.bets} на ${fmt(u.wagered)} ⭐\nВыиграно: ${fmt(u.won)} ⭐\nВыведено: ${fmt(u.withdrawn)} ⭐`, back);
  if (a === 'g' && GAMES[b]) { const G = GAMES[b]; return edit(q, `${G.title}\n\nВыбери, на что ставишь. Бросок будет в канале ${esc(CH_NAME)}.`, [...chunk(Object.entries(G.opts).map(([k, o]) => ({ text: `${o.label} · x${o.mult}`, callback_data: `o:${b}:${k}` })), Object.keys(G.opts).length > 6 ? 2 : 1), ...back]); }
  if (a === 'o' && GAMES[b] && GAMES[b].opts[c]) { const O = GAMES[b].opts[c]; return edit(q, `${GAMES[b].title}\nСтавка на: <b>${esc(O.label)}</b> (x${O.mult})\n\nБаланс: ${fmt(u.balance)} ⭐. Выбери сумму:`, betKb(b, c)); }
  if (a === 'bc') { sess[u.id] = { step: 'bet', game: b, opt: c }; return edit(q, `Напиши сумму ставки числом (${MIN_BET}–${MAX_BET} ⭐).`, [[{ text: '⬅️ Назад', callback_data: `o:${b}:${c}` }]]); }
  if (a === 'b') return doBet(q.message.chat.id, u, b, c, +e, q);
  if (a === 'dep') { if (b) return invoice(q.message.chat.id, u, +b); return edit(q, `➕ <b>Пополнение звёздами</b>\nМинимум ${MIN_DEP} ⭐. Выбери сумму или напиши свою:`, [...chunk([500, 1000, 2500, 5000].filter(n => n >= MIN_DEP).map(n => ({ text: `${n} ⭐`, callback_data: `dep:${n}` })), 2), ...(TEST_MODE && ADMINS.includes(u.id) ? [[{ text: '🧪 Тест: +1000 ⭐', callback_data: 'tdep' }]] : []), ...back]).then(() => { sess[u.id] = { step: 'dep' }; }); }
  if (a === 'tdep' && TEST_MODE && ADMINS.includes(u.id)) { u.balance += 1000; u.tcredit = (u.tcredit || 0) + 1000; save(); return edit(q, `🧪 Тестовое пополнение: +1000 ⭐\nБаланс: ${fmt(u.balance)} ⭐`, back); }
  if (a === 'wd') { if (b) return doWithdraw(q.message.chat.id, u, b === 'all' ? u.balance : +b, q); sess[u.id] = { step: 'wd' };
    return edit(q, `➖ <b>Вывод звёзд</b>\nМинимум ${MIN_WD} ⭐. Баланс: ${fmt(u.balance)} ⭐\n\nВыбери сумму или напиши свою. Лимит вывода — ${fmt(MAX_WD_DAY)} ⭐ в сутки.`, [...chunk([1000, 2500, 5000].filter(n => n >= MIN_WD).map(n => ({ text: `${n} ⭐`, callback_data: `wd:${n}` })), 3), [{ text: 'Всё', callback_data: 'wd:all' }], ...back]); }
  if (isAdm(q.from.id) && (a === 'adm' || a === 'adw' || a === 'bro')) return adminCb(q, a, b);
  if (a === 'pay' && ADMINS.includes(q.from.id)) {
    const p = db.pending.find(x => x.id === +b); if (!p || p.status !== 'pending') return edit(q, 'Заявка уже обработана.');
    const pu = db.users[p.user];
    if (c === 'ok') { p.status = 'paid'; send(p.user, `✅ Вывод ${fmt(p.amount)} ⭐ выплачен.`); } else { p.status = 'rejected'; if (pu) { pu.balance += p.amount; pu.withdrawn -= p.amount; } send(p.user, `❌ Вывод ${fmt(p.amount)} ⭐ отклонён, звёзды возвращены на баланс.`); }
    save(); return edit(q, `Заявка #${p.id}: ${p.status === 'paid' ? '✅ выплачено' : '❌ отклонено'}`);
  }
}
async function doBet(chat, u, game, opt, bet, q) {
  const r = await play(u, game, opt, bet);
  if (r.err) return q ? edit(q, `⚠️ ${r.err}`, [[{ text: '⬅️ Назад', callback_data: `o:${game}:${opt}` }], ...back]) : send(chat, `⚠️ ${r.err}`, back);
  const t = E.NOTIFY_RESULT === '1' ? (r.win ? `✅ Выигрыш ${fmt(r.pay)} ⭐` : '❌ Не повезло') + `\nБаланс: ${fmt(u.balance)} ⭐` : `🎲 Ставка сыграна — результат в канале.\nБаланс: ${fmt(u.balance)} ⭐`;
  const kb = [[{ text: '🔁 Ещё раз', callback_data: `b:${game}:${opt}:${Math.floor(bet)}` }, { text: '📣 Канал', url: channelUrl() }], ...back];
  return q ? edit(q, t, kb) : send(chat, t, kb);
}
async function invoice(chat, u, amount) {
  amount = Math.floor(amount);
  if (!(amount >= MIN_DEP) || amount > 100000) return send(chat, `⚠️ Пополнение от ${MIN_DEP} ⭐`, back);
  return call('sendInvoice', { chat_id: chat, title: `Депозит ${amount} ⭐`, description: 'Пополнение игрового баланса Flash Deposit', payload: `dep:${u.id}:${Date.now()}`, currency: 'XTR', prices: [{ label: 'Депозит', amount }] });
}
async function doWithdraw(chat, u, amount, q) {
  const r = await withdraw(u, amount);
  const t = r.err ? `⚠️ ${r.err}` : `➖ Вывод ${fmt(amount)} ⭐\n${r.auto ? `✅ Выведено: ${fmt(r.auto)} ⭐\n` : ''}${r.queued ? `⏳ Передано админу на выплату: ${fmt(r.queued)} ⭐ (заявка #${r.pid})\n` : ''}Баланс: ${fmt(u.balance)} ⭐`;
  return q ? edit(q, t, back) : send(chat, t, back);
}
async function onMessage(m) {
  if (!m.from || m.chat.type !== 'private') return;
  const u = user(m.from);
  if (m.successful_payment) {
    const p = m.successful_payment; if (p.currency !== 'XTR') return;
    if (u.charges.some(c => c.id === p.telegram_payment_charge_id)) return;      // защита от повторов
    u.balance += p.total_amount; u.deposited += p.total_amount; D().dep += p.total_amount; u.charges.push({ id: p.telegram_payment_charge_id, amount: p.total_amount, ts: Date.now(), refunded: false }); save();
    return send(m.chat.id, `✅ Пополнено: <b>+${fmt(p.total_amount)} ⭐</b>\nБаланс: ${fmt(u.balance)} ⭐`, homeKb());
  }
  const t = (m.text || '').trim();
  if (/^\/start/.test(t)) { sess[u.id] = null; return sendWelcome(m.chat.id, homeText(u), homeKb()); }
  if (/^\/menu/.test(t)) { sess[u.id] = null; return send(m.chat.id, homeText(u), homeKb()); }
  if (ADMINS.includes(m.from.id) && /^\/videotest/.test(t)) {
    const out = [], buf = fs.readFileSync(path.join(__dirname, 'welcome.mp4'));
    const up = async (meth, fld, extra = {}) => { const fd = new FormData(); fd.append('chat_id', String(m.chat.id)); for (const [k, v] of Object.entries(extra)) fd.append(k, v); fd.append(fld, new Blob([buf], { type: 'video/mp4' }), 'welcome.mp4'); try { return await (await fetch(API + meth, { method: 'POST', body: fd })).json(); } catch (e) { return { ok: false, description: e.message }; } };
    const d = await up('sendDocument', 'document'); out.push('sendDocument(upload): ' + (d.ok ? 'ok' : d.description));
    const fid = d.ok && d.result && d.result.document && d.result.document.file_id;
    for (const [meth, fld] of [['sendVideo', 'video'], ['sendAnimation', 'animation']]) {
      const r1 = await up(meth, fld); out.push(meth + '(upload): ' + (r1.ok ? 'ok' : r1.description));
      const r2 = await up(meth, fld, { supports_streaming: 'true', width: '960', height: '540', duration: '2' }); out.push(meth + '(upload+meta): ' + (r2.ok ? 'ok' : r2.description));
      if (fid) { const r3 = await call(meth, { chat_id: m.chat.id, [fld]: fid }, true); out.push(meth + '(file_id документа): ' + (r3.ok ? 'ok' : r3.description)); }
    }
    return send(m.chat.id, '<b>Тест отправки видео</b>\n' + out.map(esc).join('\n'));
  }
  if (ADMINS.includes(m.from.id) && /^\/emojilist/.test(t)) {
    if (!STK.length) return send(m.chat.id, 'Набор не загружен.');
    for (let i = 0; i < STK.length; i += 20) await call('sendMessage', { chat_id: m.chat.id, parse_mode: 'HTML', text: STK.slice(i, i + 20).map((x, j) => (i + j) + ' <tg-emoji emoji-id="' + x.id + '">' + (x.emoji || '▫️') + '</tg-emoji>').join('   ') }, true);
    return send(m.chat.id, 'Выше номера эмодзи набора. Назначить: <code>/emojimap 🌟=3 ✅=5 ❌=7 🎲=1</code> (символ=номер). Сброс: /emojimap reset');
  }
  if (ADMINS.includes(m.from.id) && /^\/emojiauto/.test(t)) {
    const n = autoMap();
    return send(m.chat.id, 'Авто-назначение по порядку набора: ' + Object.keys(db.emap).length + ' символов (замен ' + n + '). Нажми /menu и посмотри. Поменять: /emojimap 🎰=12 …, номера — в /emojilist.');
  }
  if (ADMINS.includes(m.from.id) && /^\/emojimap/.test(t)) {
    const arg = t.replace(/^\/emojimap\S*\s*/, '');
    if (arg === 'reset') { db.emap = {}; } else { db.emap = db.emap || {}; for (const part of arg.split(/\s+/).filter(Boolean)) { const i = part.lastIndexOf('='); if (i > 0 && /^\d+$/.test(part.slice(i + 1))) db.emap[part.slice(0, i)] = +part.slice(i + 1); } }
    save(); const n = buildEmap(); return send(m.chat.id, 'Замен подключено: ' + n + '\nНазначено: ' + (Object.entries(db.emap || {}).map(([k, v]) => k + '=' + v).join(' ') || 'нет'));
  }
  if (ADMINS.includes(m.from.id) && /^\/emojidebug/.test(t)) { const r = await call('getStickerSet', { name: EMOJI_PACK }, true); return send(m.chat.id, '<code>' + esc(JSON.stringify(r).slice(0, 1500)) + '</code>\nПодключено: ' + (EMAP ? Object.keys(EMAP).length : 0)); }
  if (/^\/chatid/.test(t)) return send(m.chat.id, 'Твой id: <code>' + m.from.id + '</code>');
  if (/^\/balance/.test(t)) return send(m.chat.id, `💰 Баланс: <b>${fmt(u.balance)} ⭐</b>`, back);
  if (TEST_MODE && ADMINS.includes(m.from.id) && /^\/testdeposit/.test(t)) { const n = Math.floor(+t.split(/\s+/)[1] || 1000); u.balance += n; u.tcredit = (u.tcredit || 0) + n; save(); return send(m.chat.id, `🧪 +${n} ⭐. Баланс: ${fmt(u.balance)} ⭐`, back); }
  if (ADMINS.includes(m.from.id) && (m.video || m.animation || m.document || m.video_note)) {
    const c = []; if (m.video) c.push({ m: 'sendVideo', f: 'video', id: m.video.file_id }); if (m.animation) c.push({ m: 'sendAnimation', f: 'animation', id: m.animation.file_id }); if (m.document) c.push({ m: 'sendDocument', f: 'document', id: m.document.file_id });
    console.log('Получено медиа от админа, поля:', Object.keys(m).filter(k => /video|animation|document/.test(k)).join(', '));
    wel = c; db.welcomeC = c; save();
    return send(m.chat.id, '✅ Видео для приветствия сохранено (' + c.map(x => x.f).join(' + ') + '). Нажми /start, чтобы проверить.');
  }
  if (isAdm(m.from.id)) {
    if (/^\/(admin|panel)(@\w+)?\s*$/.test(t)) return send(m.chat.id, bankText() + '\n\n' + todayText().split('\n\n<b>7')[0], adminKb);
    if (/^\/today/.test(t)) return send(m.chat.id, todayText());
    if (/^\/bank/.test(t)) return send(m.chat.id, bankText());
    if (/^\/adminwd/.test(t)) return adminWdAsk(m.chat.id, (t.split(/\s+/)[1] || '').toLowerCase());
    if (/^\/broadcast/.test(t)) { const text = t.replace(/^\/broadcast\S*\s*/, '').trim(); const n = Object.values(db.users).filter(x => !x.blocked).length;
      if (!text) return send(m.chat.id, 'Формат: <code>/broadcast текст сообщения</code>'); bcPending[m.from.id] = text;
      return send(m.chat.id, `📣 <b>Превью рассылки</b> (получателей: ${n}):\n\n${text}`, [[{ text: '✅ Отправить всем', callback_data: 'bro:ok' }, { text: '❌ Отмена', callback_data: 'bro:no' }]]); }
  }
  if (ADMINS.includes(m.from.id)) {
    if (/^\/setchannel/.test(t)) { const v = t.split(/\s+/)[1]; if (!v) return send(m.chat.id, 'Формат: /setchannel <id или @username>. Сейчас: <code>' + esc(CHANNEL) + '</code>'); CHANNEL = /^-?\d+$/.test(v) ? +v : v; db.channel = CHANNEL; save(); return send(m.chat.id, 'Канал: <code>' + esc(CHANNEL) + '</code>\nПроверка…').then(() => send(CHANNEL, '✅ Бот подключён к каналу')).then(r => r.ok ? send(m.chat.id, 'Работает, сообщение отправлено в канал.') : send(m.chat.id, 'Не вышло: ' + esc(r.description || ''))); }
    if (/^\/stats/.test(t)) { const us = Object.values(db.users); return send(m.chat.id, `👥 Игроков: ${us.length}\n💰 На балансах: ${fmt(us.reduce((s, x) => s + x.balance, 0))} ⭐\n➕ Пополнено: ${fmt(us.reduce((s, x) => s + x.deposited, 0))} ⭐\n➖ Выведено: ${fmt(us.reduce((s, x) => s + x.withdrawn, 0))} ⭐\n🎲 Ставок: ${db.bets.length}\n⏳ Заявок: ${db.pending.filter(p => p.status === 'pending').length}`); }
    if (/^\/addbal/.test(t)) { const [, id, n] = t.split(/\s+/); const x = db.users[id]; if (!x || isNaN(+n)) return send(m.chat.id, 'Формат: /addbal <id> <сумма>'); x.balance += +n; save(); return send(m.chat.id, `Готово: баланс ${x.id} = ${fmt(x.balance)} ⭐`); }
    if (/^\/payouts/.test(t)) { const l = db.pending.filter(p => p.status === 'pending'); return send(m.chat.id, l.length ? l.map(p => `#${p.id} · ${p.user} · ${fmt(p.amount)} ⭐`).join('\n') : 'Заявок нет'); }
  }
  const s = sess[u.id];
  if (s && /^\d+([.,]\d+)?$/.test(t)) {
    const n = Math.floor(+t.replace(',', '.')); sess[u.id] = null;
    if (s.step === 'bet') return doBet(m.chat.id, u, s.game, s.opt, n);
    if (s.step === 'dep') return invoice(m.chat.id, u, n);
    if (s.step === 'wd') return doWithdraw(m.chat.id, u, n);
  }
  return send(m.chat.id, homeText(u), homeKb());
}
async function onUpdate(up) {
  try {
    const cp = up.channel_post || up.edited_channel_post;
    if (cp) { console.log('Сообщение из канала/чата: id =', cp.chat.id, cp.chat.username ? '@' + cp.chat.username : ''); if (/^\/chatid/.test(cp.text || '')) send(cp.chat.id, 'id этого чата: <code>' + cp.chat.id + '</code>'); return; }
    if (up.my_chat_member) console.log('Бот добавлен/изменён в чате: id =', up.my_chat_member.chat.id, up.my_chat_member.chat.title || '');
    if (up.pre_checkout_query) { const q = up.pre_checkout_query; return call('answerPreCheckoutQuery', { pre_checkout_query_id: q.id, ok: q.currency === 'XTR' && q.total_amount >= MIN_DEP, error_message: `Минимум ${MIN_DEP} ⭐` }); }
    if (up.callback_query) return onCallback(up.callback_query);
    if (up.message) return onMessage(up.message);
  } catch (e) { console.error('update', e); }
}
async function main() {
  if (db.channel) CHANNEL = db.channel;
  else if (/^@/.test(CHANNEL)) { const g = await call('getChat', { chat_id: CHANNEL }); if (g.ok && g.result && g.result.id) { CHANNEL = g.result.id; console.log('Канал найден, id =', CHANNEL); } else console.error('Не удалось найти канал ' + CHANNEL + ': ' + (g.description || '') + '\nДобавь бота админом канала, напиши в канале /chatid — бот покажет id, затем в боте (личка) команда /setchannel <id>'); }
  let me = await call('getMe'); for (let i = 0; !me.ok && i < 12; i++) { console.error('Нет связи с API, повтор через 5 с…'); await new Promise(r => setTimeout(r, 5000)); me = await call('getMe'); }
  if (me.ok) await loadEmoji(); if (!me.ok) { console.error('Не удалось подключиться: проверь BOT_TOKEN / BOT_API_BASE'); process.exit(1); }
  console.log('Бот @' + me.result.username + ' запущен. Канал: ' + CHANNEL + (TEST_MODE ? ' [ТЕСТОВЫЙ РЕЖИМ]' : ''));
  if (!ADMINS.length) console.warn('ADMIN_IDS не задан — заявки на вывод никому не придут!');
  let offset = 0;
  for (;;) {
    const r = await call('getUpdates', { offset, timeout: 25, allowed_updates: ['message', 'callback_query', 'pre_checkout_query', 'channel_post', 'my_chat_member'] });
    if (!r.ok) { await new Promise(x => setTimeout(x, 3000)); continue; }
    for (const up of r.result) { offset = up.update_id + 1; onUpdate(up); }
  }
}
process.on('uncaughtException', e => console.error('uncaught', e)); process.on('unhandledRejection', e => console.error('unhandled', e));
process.on('SIGINT', () => { flush(); process.exit(0); }); process.on('SIGTERM', () => { flush(); process.exit(0); });
main();
