# Гріндер на VM в Oracle Cloud: навчальний маршрут

План: **прочитати Terraform → проклікати те саме в консолі → перевірити себе → підняти Terraform-ом
→ розгорнути бота** (за `DEPLOY.md`, варіант А).

Назви кнопок у консолі Oracle час від часу змінюються. Якщо щось називається трохи інакше,
шукайте за змістом.

---

## 1. Що будуємо

```
            Інтернет (Telegram, apt, pip, ваш SSH)
                         │
                ┌────────┴────────┐
                │ Internet Gateway│   ← «двері» VCN назовні
                └────────┬────────┘
┌────────────────────────┼──────────────────────── VCN 10.0.0.0/16 ─┐
│                        │                                           │
│   Route Table:  0.0.0.0/0 → Internet Gateway                       │
│   Security List: вихід — усе; вхід — TCP 22 лише з вашого IP       │
│  ┌─────────────────────┴──────────── Subnet 10.0.1.0/24 (public) ┐ │
│  │                                                               │ │
│  │   VM «bot»: private IP 10.0.1.x  +  public IP 129.x.x.x       │ │
│  │   Ubuntu 24.04, гріндер під systemd                           │ │
│  └───────────────────────────────────────────────────────────────┘ │
└────────────────────────────────────────────────────────────────────┘
```

Боту вхідні з'єднання не потрібні: він сам ходить до серверів Telegram. Ззовні до VM треба
лише SSH, і тільки з вашого IP.

| Oracle Cloud | AWS | Що це |
|---|---|---|
| Compartment | (немає; найближче — окремий акаунт/теги) | папка для ресурсів і прав доступу |
| VCN | VPC | ваша ізольована мережа |
| Subnet | Subnet | діапазон адрес VCN, куди «вставляються» VM |
| Internet Gateway | Internet Gateway | вихід/вхід VCN в інтернет |
| Route Table | Route Table | куди слати трафік поза VCN |
| Security List | Network ACL (але stateful) | фаєрвол на всю підмережу |
| Network Security Group | Security Group | фаєрвол на окремі VNIC |
| Instance / Shape | EC2 / Instance type | VM і її розмір |
| VNIC | ENI | мережева карта VM |

## 2. Читання Terraform (у такому порядку)

| Файл | Що в ньому |
|---|---|
| `versions.tf` | провайдер `oracle/oci` і як він входить (профіль у `~/.oci/config`) |
| `variables.tf` | усі параметри: регіон, OCID, ваш IP, розмір VM, CIDR-и |
| `network.tf` | VCN → Internet Gateway → Route Table → Security List → Subnet |
| `compute.tf` | data-джерела (AD, образ Ubuntu) і сама VM |
| `cloud-init.yaml` | що VM робить при першому старті |
| `outputs.tf` | що Terraform покаже після створення (IP, команда ssh) |

На що звернути увагу:
- **`resource` створює, `data` лише читає.** Образ Ubuntu і список AD беруться з API, а не вигадуються.
- **Посилання задають порядок.** `oci_core_subnet.public` посилається на `oci_core_route_table.public.id`,
  тож Terraform створить таблицю маршрутів раніше. Явного «спершу це, потім те» ніде немає.
- **`lifecycle.ignore_changes`** у VM: без нього вихід нового образу Ubuntu означав би «знищити VM».
- **Секретів у Terraform немає.** Ключі Telegram і сесію ви копіюєте на VM самі. Усе, що потрапляє
  в Terraform, лежить відкритим текстом у `terraform.tfstate`.

## 3. Проклікати вручну

Робіть усе в окремому компартменті, щоб потім так само зробити Terraform-ом поруч і порівняти.
Звіряйтеся з таблицею «поле консолі → атрибут Terraform» після кожного кроку.

### 3.0 Компартмент
☰ → **Identity & Security → Compartments → Create Compartment**. Назва `ewars-manual`,
батьківський — root. Одразу створіть ще `ewars-tf` для Terraform і скопіюйте його **OCID**.

Далі вгорі ліворуч (або у фільтрі списку) завжди перевіряйте, що вибрано `ewars-manual`. Ресурс,
створений «не в тому компартменті», — найчастіша причина «а де він?».

### 3.1 VCN
☰ → **Networking → Virtual cloud networks → Create VCN**.

Майстер **Start VCN Wizard** створить усе одним кліком. Не беріть його зараз: мета — зробити кожну частину самому.
Потім можна запустити майстер окремо й порівняти, що він створив.

| Поле | Значення | Terraform |
|---|---|---|
| Name | `ewars-manual-vcn` | `display_name` |
| IPv4 CIDR Blocks | `10.0.0.0/16` | `cidr_blocks` |
| DNS label | `ewars` | `dns_label` |

Відкрийте створену VCN: у ній уже є **Default Route Table** і **Default Security List**. OCI створює їх
завжди. Подивіться, що в дефолтному security list (SSH з `0.0.0.0/0`, ICMP), і запам'ятайте.

### 3.2 Internet Gateway
Сторінка VCN → **Gateways / Internet Gateways → Create Internet Gateway**, назва `ewars-manual-igw`.

### 3.3 Route Table
Сторінка VCN → **Routing / Route Tables → Create Route Table**, назва `ewars-manual-public-rt`, правило:

| Поле | Значення | Terraform |
|---|---|---|
| Target Type | Internet Gateway | (з `network_entity_id`) |
| Destination CIDR Block | `0.0.0.0/0` | `destination` |
| Target Internet Gateway | `ewars-manual-igw` | `network_entity_id` |

### 3.4 Security List
Сторінка VCN → **Security / Security Lists → Create Security List**, назва `ewars-manual-public-sl`.

| Напрям | Stateless | Source/Destination | Protocol | Port / Type |
|---|---|---|---|---|
| Ingress | ні | ваш IP `/32` | TCP | Destination Port 22 |
| Ingress | ні | `0.0.0.0/0` | ICMP | Type 3, Code 4 |
| Egress | ні | `0.0.0.0/0` | All Protocols | — |

Свій IP можна дізнатися на будь-якому сайті «what is my ip». Якщо домашній IP змінюється (динамічний),
SSH перестане пускати: тоді оновіть правило.

### 3.5 Subnet
Сторінка VCN → **Subnets → Create Subnet**.

| Поле | Значення | Terraform |
|---|---|---|
| Name | `ewars-manual-public-subnet` | `display_name` |
| Subnet Type | Regional | (немає `availability_domain`) |
| IPv4 CIDR Block | `10.0.1.0/24` | `cidr_block` |
| Route Table | `ewars-manual-public-rt` | `route_table_id` |
| Subnet Access | Public Subnet | `prohibit_public_ip_on_vnic = false` |
| DNS label | `public` | `dns_label` |
| Security Lists | `ewars-manual-public-sl` (замість Default) | `security_list_ids` |

### 3.6 SSH-ключ (на ПК, один раз)
```powershell
ssh-keygen -t ed25519
```
Публічна частина — `C:\Users\<ви>\.ssh\id_ed25519.pub`. Якщо консоль не прийме ed25519, зробіть RSA:
`ssh-keygen -t rsa -b 4096`.

### 3.7 VM
☰ → **Compute → Instances → Create instance**.

| Поле | Значення | Terraform |
|---|---|---|
| Name | `ewars-manual-vm` | `display_name` |
| Placement → Availability domain | AD-1 (якщо «Out of capacity» — інший) | `availability_domain` |
| Image | Change image → Ubuntu → **Canonical Ubuntu 24.04** | `data.oci_core_images` |
| Shape | Change shape → Ampere → **VM.Standard.A1.Flex**, 1 OCPU, 6 GB | `shape`, `shape_config` |
| Networking | existing VCN `ewars-manual-vcn`, subnet `ewars-manual-public-subnet` | `create_vnic_details.subnet_id` |
| Public IPv4 address | Assign | `assign_public_ip = true` |
| SSH keys | Upload/paste `id_ed25519.pub` | `metadata.ssh_authorized_keys` |
| Boot volume | default (≈50 GB) | `boot_volume_size_in_gbs` |
| Advanced → Management → cloud-init script | вміст `cloud-init.yaml` | `metadata.user_data` |

Коли статус стане **Running**, скопіюйте Public IP і зайдіть:
```powershell
ssh ubuntu@PUBLIC_IP
```
Користувач на образах Ubuntu — `ubuntu` (на Oracle Linux — `opc`), не `root`. Він має `sudo`.

## 4. Перевір себе

Спершу відповідайте самі, потім розгортайте відповідь.

<details><summary>1. VCN, Internet Gateway і публічна підмережа є, а VM не виходить в інтернет. Що забули?</summary>

Маршрут `0.0.0.0/0 → IGW` у route table **саме цієї підмережі** (або підмережа прив'язана до іншої
таблиці). Шлюз без маршруту на нього не використовується.
</details>

<details><summary>2. Чому в security list немає вхідного правила для відповідей від Telegram?</summary>

Правила stateful: на відповідь на дозволене вихідне з'єднання окреме вхідне правило не потрібне.
Зі stateless-правилами довелося б відкривати вхід на ефемерні порти (32768–65535) вручну.
</details>

<details><summary>3. Чим Security List відрізняється від Network Security Group?</summary>

Security List прив'язаний до **підмережі** і діє на всі VM у ній. NSG прив'язується до **окремих VNIC**
(як Security Group в AWS), тож у одній підмережі різні VM можуть мати різні правила. Якщо діють обидва,
трафік дозволено, коли його дозволяє хоч одне з них (об'єднання правил).
</details>

<details><summary>4. Скільки адрес у /16 і /24 і скільки VM влізе в 10.0.1.0/24?</summary>

/16 — 65 536, /24 — 256. OCI резервує 3 адреси в кожній підмережі (перша — мережа, друга — шлюз
за замовчуванням, остання — broadcast), тож для VM лишається 253.
</details>

<details><summary>5. VM має 10.0.1.x і 129.x.x.x. Яка адреса «на машині»?</summary>

Лише приватна 10.0.1.x (`ip a` на VM показує тільки її). Публічна живе на боці OCI: Internet Gateway
робить 1:1 NAT між нею і приватною. Тому на самій VM публічної адреси не видно.
</details>

<details><summary>6. Що буде з публічним IP, якщо VM зупинити й запустити? А якщо видалити й створити знову?</summary>

Ефемерний IP переживає stop/start, але зникає разом із VM (або VNIC). Щоб адреса не змінювалась при
перестворенні — **Reserved Public IP**, який потім прив'язують до VNIC.
</details>

<details><summary>7. Хочу VM без публічного IP, але з виходом в інтернет. Що міняти?</summary>

Приватна підмережа (`prohibit_public_ip_on_vnic = true`) + **NAT Gateway** + маршрут `0.0.0.0/0 → NAT`.
Тоді вхід ззовні неможливий взагалі, а SSH — через **Bastion** (сервіс OCI) або VPN.
Для служб самого Oracle (Object Storage тощо) без інтернету є **Service Gateway**.
</details>

<details><summary>8. `ssh` висить і падає з timeout, а не «Connection refused». Про що це говорить?</summary>

Timeout = пакети мовчки відкидаються: немає правила на вхід 22 (або змінився ваш IP), немає маршруту
на IGW, немає публічного IP. «Connection refused» = пакет дійшов до VM, але порт ніхто не слухає
(sshd не запущений). Це два різні шари.
</details>

<details><summary>9. Regional чи AD-specific subnet — що обрали і чому?</summary>

Regional: одна підмережа покриває всі AD регіону, і VM можна створити в будь-якому AD (корисно,
коли в AD-1 немає місця для A1). AD-specific — застарілий варіант, прив'язаний до одного AD.
</details>

<details><summary>10. У якому порядку видаляти вручну і чому саме так?</summary>

VM → Subnet → (Route Table, Security List) → Internet Gateway → VCN. Не можна видалити те, на що
щось посилається: підмережу, поки в ній VM; таблицю маршрутів, поки до неї прив'язана підмережа;
шлюз, поки на нього вказує маршрут. Terraform під час `destroy` іде тим самим графом у зворотному порядку.
</details>

### Експерименти (зламати й полагодити)
1. Видаліть правило `0.0.0.0/0` з route table → на VM `sudo apt update` зависає. Поверніть.
2. Видаліть вхідне правило на 22 → нове `ssh` дає timeout, а вже відкрита SSH-сесія живе
   (stateful: з'єднання вже відстежується). Поверніть.
3. Позначте правило на 22 як **Stateless** — SSH досі працює. Чому? (Відповіді пропускає egress «усе».)
   Тепер тимчасово звузьте egress до TCP 443 — і нове SSH-з'єднання зламається. Поверніть обидва.
4. `ip a` і `curl -s ifconfig.me` на VM — порівняйте адреси (питання 5).

## 5. Те саме Terraform-ом

### 5.1 Ключ API для Terraform (один раз)
Консоль → іконка профілю → **My profile → API keys → Add API key → Generate API key pair** →
**Download private key** → **Add**. Консоль покаже **Configuration file preview**. Збережіть його в
`C:\Users\<ви>\.oci\config` і виправте `key_file` на шлях до завантаженого ключа, наприклад:

```ini
[DEFAULT]
user=ocid1.user.oc1..aaaa...
fingerprint=12:34:...
tenancy=ocid1.tenancy.oc1..aaaa...
region=eu-frankfurt-1
key_file=C:\Users\<ви>\.oci\oci_api_key.pem
```

Це ключ із правами вашого акаунта: не кладіть його в проєкт, не комітьте, не показуйте нікому.

### 5.2 Запуск
```powershell
cd deploy\oci
copy terraform.tfvars.example terraform.tfvars
notepad terraform.tfvars
```
Впишіть регіон, OCID тенансі (є в тому ж config), OCID компартменту `ewars-tf` і свій IP.

```powershell
terraform init
```
```powershell
terraform plan
```
Прочитайте план: 6 ресурсів «to add» (VCN, IGW, route table, security list, subnet, instance). Порівняйте
кожен з тим, що клікали вручну. Якщо все збігається:

```powershell
terraform apply
```
```powershell
terraform output ssh
```

Корисне далі:
- `terraform state list` — що Terraform вважає «своїм»;
- `terraform show` — усі атрибути, включно з тими, що OCI підставив сам;
- змініть щось у консолі руками (напр. назву security list) і зробіть `terraform plan`: побачите
  **drift** — різницю між кодом і реальністю;
- `terraform graph` — граф залежностей (текст у форматі DOT).

`terraform.tfstate` і `terraform.tfvars` лежать лише у вас: вони в `.gitignore` і в реліз не йдуть.
Не видаляйте tfstate, поки ресурси існують, бо Terraform «забуде», що створив.

## 6. Розгорнути бота

Далі все як у `DEPLOY.md`, **варіант А (systemd)**, з двома відмінностями:
- користувач `ubuntu` замість `root`: `scp ... ubuntu@IP:/tmp/`, команди через `sudo`;
- пакети вже поставив cloud-init (перевірте `cloud-init status --wait`).

Перед стартом на VM **зупиніть гріндер на ПК**: одна сесія Telegram — один гріндер.

Нюанси:
- **ARM (A1).** Telethon і PyYAML ставляться на aarch64 без проблем. Ubuntu 24.04 має Python 3.12,
  удома — 3.13. Перший запуск робіть `./run.sh --once --dry-run -v` і дивіться, чи немає помилок.
- **Out of host capacity** при створенні A1: спробуйте інший AD (`ad_number`) або пізніше. Можна взяти
  `VM.Standard.E2.1.Micro` (1 ГБ пам'яті, гріндеру вистачить).
- **Простоювальні Always Free VM Oracle може забрати.** Для акаунтів без Pay As You Go це VM, що
  тиждень майже не навантажує CPU, мережу й пам'ять. Гріндер навантажує мало. Актуальні правила
  дивіться в документації Oracle («Always Free idle compute instances»). Перехід на Pay As You Go
  це знімає, а в межах Always Free все одно безкоштовно.

## 7. Прибирання
- Terraform: `terraform destroy` у `deploy\oci`.
- Вручну: у порядку з питання 10, потім компартмент (видалення компартменту триває довго, це нормально).
