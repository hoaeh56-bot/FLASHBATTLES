# Залить проект на GitHub (из Termux)

    pkg install -y git
    git config --global user.name "ТВОЁ_ИМЯ"
    git config --global user.email "ты@example.com"
    cd ~/gift_drop
    git init -b main
    git add .
    git status          # проверь: .env, *.db и *.session в списке быть НЕ должно (они в .gitignore)
    git commit -m "Gift Drop v27"
    git remote add origin https://github.com/ТВОЙ_НИК/gift-drop.git
    git push -u origin main

Репозиторий сначала создай на github.com (New repository, лучше Private, без README). При push спросит логин и пароль:
в качестве пароля вставь Personal Access Token (GitHub -> Settings -> Developer settings -> Tokens, право repo).
Следующие обновления: `git add . && git commit -m "что изменил" && git push`.
Если случайно закоммитил секрет, смени токен/ключи: из истории Git он так просто не пропадает.
