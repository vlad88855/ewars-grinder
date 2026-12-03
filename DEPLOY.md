# Розгортання на сервері (VPS у хмарі)

Логіка гріндера на сервері та сама, що й удома: той самий код, той самий `config.yaml`.
Різниця лише в тому, як його запускати у фоні. Нижче два варіанти: **systemd** (простіше)
і **Docker**.

Підійде будь-який Linux-VPS (Ubuntu 22.04/24.04, Debian 12): 1 vCPU і 512 МБ пам'яті достатньо.

Створити таку VM в Oracle Cloud (Always Free) вручну або Terraform-ом — `deploy/oci/README.md`.

> ⚠️ **Один гріндер на одну сесію Telegram.** Перед запуском на сервері зупиніть його на ПК.
> Два гріндери з однією сесією клацатимуть одночасно й заважатимуть один одному, а Telegram
> може скинути сесію.

## 0. Підготовка даних на ПК

Зупиніть гріндер на ПК і запакуйте свої дані (конфіг, ключі, сесію, стан):

```powershell
.\run.bat --backup
```

У папці з'явиться `grinder-backup-ДАТА.zip`. **У ньому сесія Telegram і ключі API**, тому
передавайте його лише на свій сервер.

Скопіюйте на сервер обидва архіви, програму й бекап (у Windows 10/11 `scp` вже є):

```powershell
scp ewars-grinder.zip grinder-backup-*.zip root@IP_СЕРВЕРА:/tmp/
```

## Варіант А: systemd (без Docker)

```bash
sudo apt update && sudo apt install -y python3 python3-venv unzip
sudo unzip -o /tmp/ewars-grinder.zip -d /opt/
sudo useradd --system --home-dir /opt/ewars-grinder --shell /usr/sbin/nologin grinder
sudo chown -R grinder:grinder /opt/ewars-grinder
cd /opt/ewars-grinder
sudo -u grinder ./install.sh
sudo -u grinder ./run.sh --restore /tmp/grinder-backup-*.zip
```

Якщо бекапу немає, впишіть ключі в `.env` і увійдіть заново (Telegram надішле код у застосунок):

```bash
sudo -u grinder nano .env
sudo -u grinder ./run.sh --login
```

Пробний прохід:

```bash
sudo -u grinder ./run.sh --once --dry-run -v
```

Увімкнути як сервіс: він сам стартує після перезавантаження сервера і перезапускається після падіння:

```bash
sudo cp deploy/ewars-grinder.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ewars-grinder
```

Керування:

| Що | Команда |
|---|---|
| лог наживо | `journalctl -u ewars-grinder -f` (або `tail -f grinder.log`) |
| зупинити | `sudo systemctl stop ewars-grinder` (м'яко: доробить крок, збереже стан) |
| запустити | `sudo systemctl start ewars-grinder` |
| статус | `systemctl status ewars-grinder` |

Час у логах — це час сервера. Щоб був ваш: `sudo timedatectl set-timezone Europe/Kyiv`.

## Варіант Б: Docker

```bash
sudo apt update && sudo apt install -y docker.io docker-compose-v2 unzip
unzip /tmp/ewars-grinder.zip -d ~ && cd ~/ewars-grinder
mkdir -p data && unzip -o /tmp/grinder-backup-*.zip -d data/
docker compose build
docker compose run --rm grinder python -m grinder --once --dry-run -v
docker compose up -d
docker compose logs -f
```

Без бекапу скопіюйте шаблони і впишіть ключі в `data/.env`:

```bash
cp config.example.yaml data/config.yaml && cp .env.example data/.env && nano data/.env
docker compose run --rm grinder python -m grinder --login
```

Зупинка: `docker compose stop`. Усі ваші файли лежать у `~/ewars-grinder/data`.

## Керування з телефона (на сервері особливо зручно)

У «Збережених повідомленнях» Telegram пишіть `!status`, `!pause`, `!resume`, `!stop`.

Після `!stop` (а також файлу `STOP` чи зупинки через ліміт помилок) гріндер завершується
з кодом 0, і systemd/Docker **не** перезапускають його: так задумано, ви ж просили зупинитись.
Щоб запустити знову: `sudo systemctl start ewars-grinder` або `docker compose up -d`.

Якщо гріндер упав або зник інтернет, перезапуск відбудеться сам через хвилину.

## Оновлення коду на сервері

Розпакуйте новий архів поверх старого. Дані (`config.yaml`, `.env`, сесія, стан) в архіві
немає, тож вони не перезапишуться.

```bash
sudo systemctl stop ewars-grinder
sudo unzip -o /tmp/ewars-grinder.zip -d /opt/ && sudo chown -R grinder:grinder /opt/ewars-grinder
sudo -u grinder /opt/ewars-grinder/install.sh
sudo systemctl start ewars-grinder
```

Для Docker: `unzip -o … && docker compose up -d --build`.
