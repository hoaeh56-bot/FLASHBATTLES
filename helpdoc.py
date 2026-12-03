"""Тексты справки: /help (для всех), /help admin [раздел] (подробно для админа), /help admin подписчик (для купивших подписку)."""
import settings as st

SECTIONS = ("выдача", "настройки", "пресеты", "эвенты", "подписки", "эмодзи", "чат", "склад")


def user_help(botname):
    return ("<b>🎁 Gift Drop</b>\nДобавь меня в чат — я буду дарить подарки и NFT за активность.\n\n"
            "/top — топ счастливчиков чата за неделю\n/me — твои призы\n/buy — подписка: бот в твоём чате\n/sub — мои подписки\n/here — id чата")


def admin_index():
    return ("<b>🛠 Справка админа</b>\nНапиши /help admin и раздел:\n"
            "• <code>/help admin выдача</code> — как бот решает, давать ли приз\n"
            "• <code>/help admin настройки</code> — все настройки, диапазоны, примеры\n"
            "• <code>/help admin пресеты</code> — готовые наборы значений (перед дропом)\n"
            "• <code>/help admin эвенты</code> — лотерея, гонка, слово, счастливый час, небопад, перебив\n"
            "• <code>/help admin подписки</code> — продажа бота чужим чатам\n"
            "• <code>/help admin эмодзи</code> — премиум-эмодзи из набора\n"
            "• <code>/help admin чат</code> — белый список, настройки отдельного чата\n"
            "• <code>/help admin склад</code> — звёзды, NFT, статистика, тест\n\n"
            "Панель с кнопками: /admin")


def admin_page(name, vals=None, price=200):
    vals = vals or {}
    n = (name or "").strip().lower()
    if n.startswith("вид") or n.startswith("выд"):
        return ("<b>Как работает выдача</b>\nНа каждое сообщение в разрешённом чате бот проверяет по порядку:\n"
                "1. раздача включена (/on, /off);\n2. сообщение не короче «Мин. длина» (min_len);\n3. у человека прошла пауза (cooldown);\n"
                "4. лимит выдач в час не исчерпан (max_hour);\n5. бросает шанс (chance, у чатов подписчиков свой sub_chance).\n"
                "Если всё прошло — выбирается приз: NFT с вероятностью nft_share, иначе подарок за звёзды.\n"
                "• Подарок: цена выбирается среди tiers, дешёвые чаще (tier_exp), дневной лимит звёзд — day_stars.\n"
                "• NFT: чем дороже, тем реже (price_exp). Цена NFT = самый дешёвый лот коллекции на рынке.\n"
                "Приз всегда сопровождается картинкой assets/win.jpg. Аккаунт выдачи должен «знать» человека (нужен @username).")
    if n.startswith("нас"):
        lines = ["<b>Настройки</b> — меняются командой <code>/set ключ значение</code>, смотреть: <code>/set</code>\n"]
        for k in st.ORDER:
            env, dflt, kind, lo, hi, title, info = st.REG[k]
            cur = vals.get(k, dflt)
            lines.append(f"<b>{k}</b> = {st.show(k, cur)} (по умолч. {st.show(k, dflt)})\n   {title}: {info}.")
        lines.append("\nПримеры: <code>/set chance 8%</code> · <code>/set tiers 15,25,50</code> · <code>/set cooldown 90</code> · <code>/set sub_price 250</code>\n"
                     "Шанс можно писать как 0.08, 8 или 8%.")
        return "\n".join(lines)
    if n.startswith("пре"):
        lines = ["<b>Пресеты</b> — <code>/preset имя</code> выставляет сразу набор значений (список: <code>/preset</code>)\n"]
        for k, (title, d) in st.PRESETS.items():
            lines.append(f"<b>{k}</b> — {title}\n   " + ", ".join(f"{a}={st.show(a, b)}" for a, b in d.items()))
        lines.append("\n<b>Перед дропом:</b> <code>/preset drop</code>, потом <code>/status</code> (проверь звёзды и склад), <code>/test</code> (приз себе), "
                     "<code>/addchat</code> в нужных чатах. Во время дропа: <code>/preset party</code> или <code>/rain 10</code>.")
        return "\n".join(lines)
    if n.startswith("эв") or n.startswith("ив"):
        return ("<b>Эвенты</b> (в чате: <code>/event …</code>; из лички: <code>/event @чат …</code>; кнопками: /admin → Эвенты)\n"
                "Приз: <code>nft</code>, <code>gift</code> или число со звездой <code>50⭐</code> (подарок за 50). Без приза — случайный подарок.\n\n"
                "🎟 <b>Лотерея</b> — <code>/event lottery [минуты=5] [приз]</code>. Кнопка «Участвовать», по таймеру случайный победитель.\n"
                "🚀 <b>Гонка сообщений</b> — <code>/event race [минуты=10] [приз]</code>. Больше всех сообщений за время — побеждает.\n"
                "⚡ <b>Первое слово</b> — <code>/event word [минуты=10] [слово] [приз]</code>. Кто первым напишет слово. Слово не указано — случайное.\n"
                "🧮 <b>Математика</b> — <code>/event math [минуты=3] [приз]</code>. Бот даёт пример, выигрывает первый верный ответ (3 попытки на человека).\n"
                "🔢 <b>Угадай число</b> — <code>/event guess [минуты=5] [приз]</code>. Число от 1 до 100: точное попадание выигрывает сразу, иначе побеждает тот, кто ближе; бот подсказывает «больше/меньше».\n"
                "🎟 Лотерея на несколько победителей: <code>/event lottery 5 x3</code> (до 10, у подписчиков до 3).\n"
                "🍀 <b>Счастливый час</b> — <code>/event happy [минуты=30] [множитель=2]</code>. Шанс выдачи в чате ×N (до ×5, у подписчиков до ×2.5).\n"
                "⛔ <code>/event stop</code> — остановить эвент в чате, <code>/event</code> — статус.\n\n"
                "🌧 <b>Небопад</b> — <code>/rain [минуты=5] [×шанс=1.3]</code>, во все чаты сразу, +10% NFT. <code>/rain 0</code> — стоп.\n"
                "🔥 <b>Перебив</b> — <code>/pereviv ссылка_на_NFT [время: 10 = минут, 90с = секунд] [старт⭐=150]</code> в нужном чате. Каждое сообщение платное и дорожает на 1⭐, "
                "последний лидер получает NFT. Табло с обратным отсчётом обновляется каждые 10 сек (старое удаляется, новое отправляется), любая ставка сбрасывает таймер. <code>/pereviv stop</code>.\n"
                "Старт эвента и победа всегда показываются с картинкой.\n\n"
                "🎁 <b>Очередь призов</b>: если приз выдать не вышло (NFT на кулдауне, аккаунт выдачи не знает человека, сбой сети), он не пропадает: бот пробует запасной NFT, потом подарок за звёзды, "
                "а если и это не вышло, держит приз в очереди и повторяет сам (сразу, как только победитель снова напишет в чат). Админ получает уведомление с причиной. "
                "<code>/prizes</code> — список, <code>/prizes retry [id]</code> — выдать сейчас, <code>/prizes drop id</code> — убрать.\n"
                "📡 <b>Анонс «бот в строю»</b>: раз в час (<code>/beacon 30</code> — период, <code>/beacon off</code> — выключить, <code>/beacon now</code> — отправить сейчас). "
                "Показывает, сколько призов выдано за час и сутки и кто выиграл последним. Старый анонс удаляется.")
    if n.startswith("под"):
        return (f"<b>Подписки</b>\nЛюбой человек может купить бота в свой чат: <code>/buy</code> в личке → @чат → дни → оплата звёздами. Цена: <b>{price}⭐ в день</b> (<code>/set sub_price N</code>).\n"
                "Покупатель должен быть админом или создателем чата. После оплаты:\n"
                "• бот раздаёт призы в этом чате по более строгим правилам (sub_chance, sub_max_hour, sub_day_stars, подарки не дороже sub_tier_max, NFT только если sub_nft=1);\n"
                "• покупатель получает права админа бота только на этот чат: /admin в личке, /chat, /chatset, /event в чате.\n"
                "Срок кончился — раздача и права снимаются, приходят уведомления; за 2 часа до конца придёт предупреждение.\n\n"
                "<b>Команды владельца:</b>\n<code>/subs</code> — список подписок и доход\n<code>/sub give ID_чата дни</code> — выдать дни бесплатно\n"
                "<code>/sub revoke ID_чата</code> — отключить подписку\n<code>/sub price 250</code> — цена за день\n"
                "⚠️ Призы в чатах подписчиков выдаются с вашего аккаунта выдачи: следите за лимитами sub_*.")
    if n.startswith("эм"):
        return ("<b>Эмодзи</b>\nБот заменяет обычные эмодзи на премиум из набора <code>upgraderofficial_byuzari</code> (t.me/addemoji/upgraderofficial_byuzari).\n"
                "• <code>/emoji</code> — что загружено\n• <code>/emoji pack [имя_набора]</code> — скачать набор через аккаунт выдачи (при запуске бот делает это сам)\n"
                "• <code>/emoji set 🎁 ID</code> — вручную назначить; <code>/emoji del 🎁</code> — убрать\n"
                "• В .env: <code>EMOJI_PACK=имя</code>, <code>EMOJI_FULL=0</code> — не подставлять эмодзи набора, которых нет по смыслу.\n"
                "Если сервер не принимает разметку, бот сам шлёт обычные эмодзи.")
    if n.startswith("чат"):
        return ("<b>Чаты</b>\n<code>/addchat</code> — в нужном чате: включить раздачу; из лички: <code>/addchat @чат</code>. <code>/delchat</code> — выключить. <code>/chats</code> — список.\n"
                "<b>Настройки отдельного чата</b> (владелец и подписчик в своём чате):\n"
                "<code>/chat on</code> / <code>/chat off</code> — включить или выключить раздачу в этом чате\n"
                "<code>/chatset chance 5%</code> — свой шанс (у подписчика не выше sub_max_chance)\n<code>/chatset cooldown 120</code>, <code>/chatset min_len 5</code>\n"
                "<code>/chatset reset</code> — вернуть общие значения. <code>/chat</code> — показать настройки чата.\n<code>/here</code> — id чата.")
    if n.startswith("скл") or n.startswith("ста"):
        return ("<b>Склад и статистика</b>\n<code>/status</code> — аккаунт выдачи, звёзды, NFT, режим, лимиты, подписки, платежи\n"
                "<code>/stock</code> — NFT на складе · <code>/nft</code> — цены и шансы NFT\n<code>/stats [today|7d|all]</code> — выдачи, топ получателей\n"
                "<code>/test</code> — выдать приз себе · <code>/on</code> <code>/off</code> — общий выключатель\n"
                "<code>/chance 8</code> — быстро поменять шанс (то же, что /set chance)")
    return admin_index()


def sub_help(price, caps):
    return ("<b>🛠 Справка подписчика</b> (все команды работают только в твоём чате)\n"
            "<code>/chat</code> — настройки чата · <code>/chat on</code> / <code>/chat off</code> — включить/выключить раздачу\n"
            f"<code>/chatset chance 4%</code> — шанс (не выше {caps['chance'] * 100:g}%), <code>/chatset cooldown 120</code>, <code>/chatset min_len 5</code>\n"
            "<code>/event lottery [мин] [приз]</code> — лотерея · <code>/event race [мин]</code> — гонка сообщений · "
            "<code>/event word [мин] [слово]</code> — первое слово · <code>/event math</code> — математика · <code>/event guess</code> — угадай число · "
            "<code>/event happy [мин] [×]</code> — счастливый час · <code>/event stop</code>\n"
            "Лотерея на нескольких: <code>/event lottery 5 x3</code> (до 3). Кнопка «📡 Анонс» в панели чата включает часовое «бот в строю».\n"
            f"Призы — подарки до {caps['tier']}⭐ (NFT: {'да' if caps['nft'] else 'нет'}). Дневной лимит на чат: {caps['day']}⭐, выдач в час: {caps['hour']}.\n"
            f"/admin в личке — панель с кнопками. Продлить подписку: /buy ({price}⭐/день).")
