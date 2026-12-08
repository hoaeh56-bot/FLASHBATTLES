// Самотест: поднимает поддельный Bot API, запускает бота и проигрывает сценарий.
const http = require('http'), { spawn } = require('child_process'), fs = require('fs'), path = require('path'), os = require('os');
const PORT = 3999, TOKEN = '1:TEST', calls = [], queue = [], dice = [];
let uid = 1;
const srv = http.createServer((req, res) => {
  let b = ''; req.on('data', c => b += c); req.on('end', async () => {
    const m = req.url.split('/').pop(); let p = {}; try { p = b && !/multipart/.test(req.headers['content-type'] || '') ? JSON.parse(b) : {}; if (/multipart/.test(req.headers['content-type'] || '')) { const cid = b.match(/name="chat_id"\r\n\r\n([^\r]*)/); p = { chat_id: cid ? +cid[1] : 0, caption: (b.match(/name="caption"\r\n\r\n([\s\S]*?)\r\n--/) || [])[1] || '', multipart: true }; } } catch {} let result = true;
    if (m !== 'getUpdates') calls.push({ m, p });
    if (m === 'getMe') result = { id: 1, username: 'testbot' };
    if (m === 'getUpdates') { const off = p.offset || 0; for (let i = 0; i < 20 && !queue.some(u => u.update_id >= off); i++) await new Promise(r => setTimeout(r, 25)); result = queue.filter(u => u.update_id >= off); }
    if (m === 'sendDice') result = { message_id: uid++, chat: { id: p.chat_id }, dice: { emoji: p.emoji, value: dice.length ? dice.shift() : 1 } };
    if (m === 'sendDocument' || m === 'sendVideo') result = { message_id: uid++, chat: { id: p.chat_id }, video: { file_id: 'FILEID1' } };
    if (m === 'getStickerSet') result = { name: p.name, stickers: [{ emoji: '🌟', custom_emoji_id: '111' }, { emoji: '✅', custom_emoji_id: '222' }, { emoji: '❌', custom_emoji_id: '333' }, { emoji: '🎰', custom_emoji_id: '444' }] };
    if (m === 'sendMessage') result = { message_id: uid++, chat: { id: p.chat_id } };
    res.end(JSON.stringify({ ok: true, result }));
  });
}).listen(PORT);
const data = path.join(os.tmpdir(), 'fbot-test-' + Date.now() + '.json');
const bot = spawn('node', [path.join(__dirname, '..', 'bot.js')], { env: { ...process.env, BOT_TOKEN: TOKEN, BOT_API_BASE: 'http://127.0.0.1:' + PORT, CHANNEL: '@Jettondeposit', ADMIN_IDS: '777,42', TEST_MODE: '1', DICE_DELAY_MS: '0', WITHDRAW_MODE: 'refund', WELCOME_VIDEO: '1', DATA_FILE: data }, stdio: 'inherit' });
let id = 1;
const from = { id: 42, first_name: 'Тест' }, chat = { id: 42, type: 'private' };
const msg = text => queue.push({ update_id: id++, message: { message_id: id, from, chat, text } });
const cb = d => queue.push({ update_id: id++, callback_query: { id: 'c' + id, from, data: d, message: { message_id: 5, chat } } });
const wait = ms => new Promise(r => setTimeout(r, ms));
const last = (m, f) => [...calls].reverse().find(c => c.m === m && (!f || f(c.p)));
let fails = 0; const ok = (c, name) => { console.log((c ? 'OK   ' : 'FAIL ') + name); if (!c) fails++; };
const db = () => JSON.parse(fs.readFileSync(data, 'utf8'));
(async () => {
  await wait(800);
  msg('/start'); await wait(300);
  ok(last('sendVideo', p => p.chat_id === 42 && /Flash Deposit/.test(p.caption)), '/start: mp4 прикреплён файлом к приветствию');
  cb('tdep'); await wait(400); await wait(300);
  ok(db().users[42].balance === 1000, 'тест-пополнение +1000');
  dice.push(64); cb('b:slot:777:100'); await wait(600);
  ok(calls.filter(c => c.m === 'sendDice').length === 1 && last('sendDice').p.chat_id === '@Jettondeposit' && last('sendDice').p.emoji === '🎰', 'кубик брошен в канал, а не в чат игрока');
  ok(db().users[42].balance === 1300, '777 → x4: 1000-100+400=1300 (баланс ' + db().users[42].balance + ')');
  ok(!calls.some(c => c.m === 'sendDice' && c.p.chat_id === 42), 'игроку кубик не присылается');
  dice.push(5); cb('b:slot:777:100'); await wait(500);
  ok(db().users[42].balance === 1200, 'проигрыш списывает ставку');
  dice.push(6); cb('b:dart:bull:100'); await wait(500); ok(db().users[42].balance === 1200 - 100 + 450, 'дартс яблочко x4.5');
  dice.push(3); cb('b:foot:goal:100'); await wait(500); ok(db().users[42].balance === 1550 - 100 + 140, 'футбол гол x1.4 (' + db().users[42].balance + ')');
  dice.push(1); cb('b:bask:hit:100'); await wait(500); ok(db().users[42].balance === 1590 - 100, 'баскетбол промах');
  cb('b:slot:777:99999'); await wait(300); ok(db().users[42].balance === 1490, 'ставка выше лимита отклонена');
  // платёж Stars
  queue.push({ update_id: id++, pre_checkout_query: { id: 'pq', from, currency: 'XTR', total_amount: 500, invoice_payload: 'x' } }); await wait(300);
  ok(last('answerPreCheckoutQuery').p.ok === true, 'pre_checkout одобрен');
  for (const [i, n] of [[1, 500], [2, 600]]) queue.push({ update_id: id++, message: { message_id: id, from, chat, successful_payment: { currency: 'XTR', total_amount: n, telegram_payment_charge_id: 'ch' + i, invoice_payload: 'x' } } });
  await wait(400); ok(db().users[42].balance === 1490 + 1100, 'Stars-платежи зачислены');
  queue.push({ update_id: id++, message: { message_id: id, from, chat, successful_payment: { currency: 'XTR', total_amount: 500, telegram_payment_charge_id: 'ch1', invoice_payload: 'x' } } }); await wait(300);
  ok(db().users[42].balance === 1490 + 1100, 'повтор платежа не зачисляется');
  cb('wd:1000'); await wait(700);
  const refunds = calls.filter(c => c.m === 'refundStarPayment');
  ok(refunds.length === 1 && refunds[0].p.telegram_payment_charge_id === 'ch1', 'автовывод: вернул платёж 500 ⭐ (' + refunds.length + ')');
  ok(db().pending.length === 1 && db().pending[0].amount === 500, 'остаток 500 ⭐ ушёл админу в очередь');
  ok(last('sendMessage', p => p.chat_id === 777 && /Заявка на вывод/.test(p.text)), 'админ получил заявку');
  cb('wd:100'); await wait(300); ok(db().users[42].balance === 2590 - 1000, 'вывод меньше минимума отклонён');
  { const b0 = db().users[42].balance;
    dice.push(4); cb('b:dice:even:100'); await wait(500); ok(db().users[42].balance === b0 - 100 + 180, 'кубик: чётное x1.8');
    dice.push(3); cb('b:dice:even:100'); await wait(500); ok(db().users[42].balance === b0 - 200 + 180, 'кубик: 3 — чётное проиграло');
    dice.push(5); cb('b:dice:n5:100'); await wait(500); ok(db().users[42].balance === b0 - 300 + 180 + 450, 'кубик: точное число x4.5');
    dice.push(6); cb('b:bowl:strike:100'); await wait(500); ok(db().users[42].balance === b0 - 400 + 180 + 450 + 450, 'боулинг: страйк x4.5');
    ok(last('sendDice', p => p.emoji === '🎳') && last('sendDice', p => p.emoji === '🎲'), 'кубики 🎲 и 🎳 брошены'); }
  console.log(fails ? '\nПРОВАЛЕНО: ' + fails : '\nВсе проверки пройдены'); bot.kill(); srv.close(); process.exit(fails ? 1 : 0);
})();
