// Самотест: поднимает поддельный Bot API, запускает бота и проигрывает сценарий.
const http = require('http'), { spawn } = require('child_process'), fs = require('fs'), path = require('path'), os = require('os');
const PORT = 3997, TOKEN = '1:TEST', calls = [], queue = [], dice = [];
let uid = 1;
const srv = http.createServer((req, res) => {
  let b = ''; req.on('data', c => b += c); req.on('end', async () => {
    const m = req.url.split('/').pop(); let p = {}; try { p = b && !/multipart/.test(req.headers['content-type'] || '') ? JSON.parse(b) : {}; if (/multipart/.test(req.headers['content-type'] || '')) { const cid = b.match(/name="chat_id"\r\n\r\n([^\r]*)/); p = { chat_id: cid ? +cid[1] : 0, caption: (b.match(/name="caption"\r\n\r\n([\s\S]*?)\r\n--/) || [])[1] || '', multipart: true }; } } catch {} let result = true;
    if (m !== 'getUpdates') calls.push({ m, p });
    if (m === 'getMe') result = { id: 1, username: 'testbot' };
    if (m === 'getUpdates') { const off = p.offset || 0; for (let i = 0; i < 20 && !queue.some(u => u.update_id >= off); i++) await new Promise(r => setTimeout(r, 25)); result = queue.filter(u => u.update_id >= off); }
    if (m === 'sendDice') result = { message_id: uid++, chat: { id: p.chat_id }, dice: { emoji: p.emoji, value: dice.length ? dice.shift() : 1 } };
    if (m === 'sendDocument') result = { message_id: uid++, chat: { id: p.chat_id }, document: { file_id: 'FILEID1' } };
    if (m === 'getStickerSet') result = { name: p.name, stickers: [{ emoji: '🌟', custom_emoji_id: '111' }, { emoji: '✅', custom_emoji_id: '222' }, { emoji: '❌', custom_emoji_id: '333' }] };
    if (m === 'withdrawStarBalance') result = true;
    if (m === 'sendMessage') result = { message_id: uid++, chat: { id: p.chat_id } };
    res.end(JSON.stringify({ ok: true, result }));
  });
}).listen(PORT);
const data = path.join(os.tmpdir(), 'fbot-test-' + Date.now() + '.json');
const bot = spawn('node', [path.join(__dirname, '..', 'bot.js')], { env: { ...process.env, BOT_TOKEN: TOKEN, BOT_API_BASE: 'http://127.0.0.1:' + PORT, CHANNEL: '@Jettondeposit', ADMIN_IDS: '777,42', TEST_MODE: '1', DICE_DELAY_MS: '0', WITHDRAW_MODE: 'api', MAX_WITHDRAW_DAY: '1500', DATA_FILE: data }, stdio: 'inherit' });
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
  const pay = (n, c) => queue.push({ update_id: id++, message: { message_id: id, from, chat, successful_payment: { currency: 'XTR', total_amount: n, telegram_payment_charge_id: c, invoice_payload: 'x' } } });
  pay(5000, 'p1'); await wait(300);
  msg('/bank'); await wait(300);
  ok(last('sendMessage', p => /Банк/.test(p.text) && /Свободно/.test(p.text)), '/bank показывает банк');
  msg('/adminwd 1000'); await wait(300);
  ok(last('sendMessage', p => /Свободно только 0/.test(p.text)), 'нельзя вывести чужие деньги (свободно 0)');
  cb('b:dice:odd:100'); dice.push(2); await wait(10);
  for (let i = 0; i < 3; i++) { dice.push(2); cb('b:dice:odd:1000'); await wait(450); }
  msg('/today'); await wait(300);
  ok(last('sendMessage', p => /Сегодня/.test(p.text) && /Прибыль по играм/.test(p.text)), '/today показывает статистику дня');
  const m1 = db(); const owed = Object.values(m1.users).reduce((x, u) => x + u.balance, 0); const avail = 5000 - owed;
  console.log('   свободно по расчёту теста:', avail);
  msg('/adminwd all'); await wait(300);
  ok(avail < 1000 ? !!last('sendMessage', p => /Формат|Свободно/.test(p.text)) : !!last('sendMessage', p => /Вывести/.test(p.text) && p.reply_markup), '/adminwd запрашивает подтверждение');
  msg('/broadcast Привет всем'); await wait(300);
  ok(last('sendMessage', p => /Превью рассылки/.test(p.text)), 'рассылка: превью');
  cb('bro:ok'); await wait(600);
  ok(calls.some(c => c.m === 'sendMessage' && c.p.chat_id === 42 && c.p.text === 'Привет всем'), 'рассылка доставлена игрокам');
  console.log(fails ? '\nПРОВАЛЕНО: ' + fails : '\nВсе проверки пройдены'); bot.kill(); srv.close(); process.exit(fails ? 1 : 0);
})();
