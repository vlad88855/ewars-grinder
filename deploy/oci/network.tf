# Мережа: VCN → Internet Gateway → Route Table → Security List → Subnet.
# Terraform сам виводить порядок створення з посилань (subnet посилається на route table,
# route table — на gateway, gateway — на VCN). Подивитись граф: `terraform graph`.
#
# Консоль: ☰ → Networking → Virtual cloud networks.

# VCN (Virtual Cloud Network) — ваша приватна мережа в хмарі, аналог VPC в AWS.
# Сама по собі вона ізольована: ні входу, ні виходу в інтернет.
resource "oci_core_vcn" "this" {
  compartment_id = var.compartment_ocid
  display_name   = "${var.name}-vcn"
  cidr_blocks    = [var.vcn_cidr]
  dns_label      = "ewars" # VM отримають імена виду <host>.<subnet>.ewars.oraclevcn.com
}

# Internet Gateway — «двері» VCN в інтернет (в обидва боки). Але двері нічого не дають,
# поки маршрут у route table не каже трафіку туди йти.
resource "oci_core_internet_gateway" "this" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.this.id
  display_name   = "${var.name}-igw"
  enabled        = true
}

# Route Table — куди слати пакети, адресовані НЕ всередину VCN.
# Трафік усередині VCN (10.0.0.0/16) маршрутизується сам, правило для нього не потрібне.
resource "oci_core_route_table" "public" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.this.id
  display_name   = "${var.name}-public-rt"

  route_rules {
    destination       = "0.0.0.0/0" # «увесь інтернет»
    destination_type  = "CIDR_BLOCK"
    network_entity_id = oci_core_internet_gateway.this.id
  }
}

# Security List — фаєрвол на рівні підмережі (діє на всі VNIC у ній).
# Правила stateful: якщо вихідне з'єднання дозволене, відповіді на нього пускаються назад
# автоматично. Тому для бота досить «вихід — усе», а вхід — лише SSH з вашого IP.
resource "oci_core_security_list" "public" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.this.id
  display_name   = "${var.name}-public-sl"

  # Вихід куди завгодно: Telegram (MTProto), apt, pip
  egress_security_rules {
    destination = "0.0.0.0/0"
    protocol    = "all"
  }

  # SSH лише з вашої адреси. protocol "6" = TCP (номери протоколів IANA: 1 ICMP, 6 TCP, 17 UDP)
  ingress_security_rules {
    source   = var.my_ip_cidr
    protocol = "6"
    tcp_options {
      min = 22
      max = 22
    }
  }

  # ICMP 3/4 «Fragmentation needed» — без нього може ламатися Path MTU Discovery
  # (з'єднання встановлюється, а великі пакети «зависають»). Є в дефолтному security list OCI.
  ingress_security_rules {
    source   = "0.0.0.0/0"
    protocol = "1"
    icmp_options {
      type = 3
      code = 4
    }
  }
}

# Subnet — шматок адрес VCN, у який «вставляються» VM. Сюди прив'язуються route table
# і security list. «Публічна» = VM у ній можуть мати публічні IP; разом із маршрутом на IGW
# це й робить її доступною з інтернету.
resource "oci_core_subnet" "public" {
  compartment_id             = var.compartment_ocid
  vcn_id                     = oci_core_vcn.this.id
  display_name               = "${var.name}-public-subnet"
  cidr_block                 = var.subnet_cidr
  dns_label                  = "public"
  route_table_id             = oci_core_route_table.public.id
  security_list_ids          = [oci_core_security_list.public.id]
  prohibit_public_ip_on_vnic = false # false = публічна підмережа
  # availability_domain не задано → регіональна підмережа (працює в усіх AD регіону)
}
