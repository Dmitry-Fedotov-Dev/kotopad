# Деплой Котопада через cd — инструкция для агента

Цель: веб-версия игры доступна по `https://kotopad.openline.one`, а каждый пуш в `main` деплоит её на VPS через [cd](https://github.com/Dmitry-Fedotov-Dev/cd). В CI нет SSH-ключей и токенов: GitHub Actions подтверждает себя OIDC-токеном, сервер (`cdd`) сам собирает и запускает релиз.

## Исходные данные (уточни у владельца, если чего-то нет)

| Что | Значение |
|---|---|
| Репозиторий | `Dmitry-Fedotov-Dev/kotopad`, ветка `main` |
| Имя проекта в cd | `kotopad` |
| Тип проекта | `static` — Caddy раздаёт файлы как есть; `package.json` в репозитории нет и не нужен |
| Домен | `kotopad.openline.one` (зона `openline.one`, DNS у Porkbun) |
| Адрес сервера cd (`CD_SERVER`) | публичный URL `cdd` на VPS. Возьми из `/etc/cdd/cdd.json` на сервере или спроси владельца |
| Workflow | уже в репозитории: `.github/workflows/deploy.yml` (`project: kotopad`, `paths: index.html fonts`, `environment: production`) |

Ничего в `deploy.yml` не меняй. Бандл — это только `index.html` и `fonts/`, у статики проверка здоровья идёт в `/`.

## Шаги

### 1. На сервере: убедиться, что cd установлен

```bash
systemctl is-active cdd && cdctl version
```

Если cd не установлен — **остановись и спроси владельца**: установка меняет сервер. Если владелец разрешит, установи по README cd (`install.sh --public-url https://<адрес-cdd>`).

### 2. На сервере: разрешить проект

```bash
sudo cdctl project add kotopad \
  --repo Dmitry-Fedotov-Dev/kotopad --branch main --environment production \
  --type static --domain kotopad.openline.one \
  --memory 64m --cpus 0.25
sudo cdctl project show kotopad
```

- `--environment production` обязателен: workflow запускается в окружении `production`, и правило сервера должно с ним совпадать.
- Если `cdctl domain setup` на этом сервере уже делался, `--domain` спросит `Create the DNS record kotopad.openline.one → <IP>? [y/N]` — ответь `y`. Затем cdctl сам запишет Caddy-сайт, перезагрузит Caddy и дождётся HTTPS.
- Если `domain setup` ещё не делался — **не настраивай его сам, спроси владельца**: нужны ключи Porkbun API. Можно сначала добавить проект без `--domain` и привязать домен позже: `sudo cdctl domain kotopad`.
- Если проект `kotopad` уже существует, ничего не удаляй: команда `add` с теми же флагами обновит правила.

### 3. В репозитории: подключить к серверу

В папке клона, где залогинен GitHub CLI (`gh auth status`):

```bash
curl -fsSLO https://raw.githubusercontent.com/Dmitry-Fedotov-Dev/cd/v1/init.sh
bash init.sh kotopad https://<адрес-cdd>
rm init.sh
```

`init.sh` проверит, что сервер отвечает, и увидит готовый `deploy.yml` (он не тронет его). Затем поставит переменную репозитория `CD_SERVER` и запустит первый деплой.

Вручную то же самое:

```bash
gh variable set CD_SERVER --body "https://<адрес-cdd>"
gh workflow run Deploy
```

### 4. Проверить

```bash
gh run watch "$(gh run list --workflow Deploy -L1 --json databaseId -q '.[0].databaseId')" --exit-status
curl -fsSI https://kotopad.openline.one | head -1        # HTTP/2 200
curl -fsS https://kotopad.openline.one | grep -c КОТОПАД  # ≥ 1
```

В логе джоба должна быть строка `CD-RESULT: 0 deployed <sha>`. Коды выхода cd: `1` — релиз не поднялся, сервер оставил старый; `2` — бандл отклонён; `3` — сервер занят, повтори позже; `4` — неверный запрос; `5` — не разрешено (проверь `--repo`, `--branch` и `--environment` в шаге 2).

Статус, логи и откат без сервера: Actions → Deploy → Run workflow → `status` / `logs` / `rollback`.

### 5. (Необязательно) APK в релизах

Секреты репозитория для workflow `APK`. Сами значения у владельца, в репозиторий их **не коммить**:

```bash
base64 -w0 kotopad.keystore | gh secret set ANDROID_KEYSTORE_BASE64
gh secret set ANDROID_KEYSTORE_PASS
gh secret set ANDROID_KEY_ALIAS --body kotopad
git tag v1.2.0 && git push origin v1.2.0      # → Releases: Kotopad.apk
```

## Чего не делать

- Не коммить `*.keystore`, пароли и адреса с токенами. `.gitignore` уже исключает ключи и `android/dist/`.
- Не менять тип проекта на `dockerfile` и не добавлять `package.json`: статике сборка не нужна.
- Не трогать чужие проекты на сервере, остальную часть Caddyfile и DNS-зону.
- Не делать `cdctl project rm` и `--purge` без прямой просьбы владельца.
