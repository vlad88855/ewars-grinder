# Віртуальна машина. Консоль: ☰ → Compute → Instances → Create instance.

# data — не створює нічого, лише ЧИТАЄ з API. Тут: список availability domains регіону
# (окремі дата-центри; у деяких регіонах лише один).
data "oci_identity_availability_domains" "ads" {
  compartment_id = var.tenancy_ocid
}

# Найсвіжіший образ Ubuntu 24.04, сумісний із вибраним shape (для A1 це збірка aarch64/ARM)
data "oci_core_images" "ubuntu" {
  compartment_id           = var.compartment_ocid
  operating_system         = "Canonical Ubuntu"
  operating_system_version = "24.04"
  shape                    = var.shape
  sort_by                  = "TIMECREATED"
  sort_order               = "DESC"
}

resource "oci_core_instance" "bot" {
  compartment_id      = var.compartment_ocid
  availability_domain = data.oci_identity_availability_domains.ads.availability_domains[var.ad_number - 1].name
  display_name        = "${var.name}-vm"
  shape               = var.shape

  # Ядра й пам'ять задаються лише для Flex-шейпів; у E2.1.Micro вони фіксовані.
  # dynamic-блок створює shape_config 0 або 1 раз залежно від умови.
  dynamic "shape_config" {
    for_each = endswith(var.shape, ".Flex") ? [1] : []
    content {
      ocpus         = var.ocpus
      memory_in_gbs = var.memory_gb
    }
  }

  # VNIC — мережева карта VM: у якій підмережі, чи давати публічний IP
  create_vnic_details {
    subnet_id        = oci_core_subnet.public.id
    assign_public_ip = true # ефемерний публічний IP: живе, поки живе VM
    hostname_label   = "bot"
  }

  source_details {
    source_type             = "image"
    source_id               = data.oci_core_images.ubuntu.images[0].id
    boot_volume_size_in_gbs = 50 # мінімум; Always Free дає 200 ГБ на всі диски
  }

  metadata = {
    # потрапить у /home/ubuntu/.ssh/authorized_keys
    ssh_authorized_keys = file(pathexpand(var.ssh_public_key_path))
    # cloud-init виконується один раз при першому старті. НЕ кладіть сюди секрети:
    # user_data видно в консолі й у terraform.tfstate.
    user_data = base64encode(file("${path.module}/cloud-init.yaml"))
  }

  lifecycle {
    # Oracle регулярно випускає нові образи. Без цього кожен `plan` після релізу образу
    # пропонував би знищити й перестворити VM.
    ignore_changes = [source_details[0].source_id, metadata["user_data"]]
  }
}
