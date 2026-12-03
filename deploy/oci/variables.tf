# Вхідні параметри. Значення без default треба задати у terraform.tfvars
# (скопіюйте terraform.tfvars.example).

variable "region" {
  description = "Регіон Oracle Cloud, де у вас Always Free (домашній регіон), напр. eu-frankfurt-1"
  type        = string
}

variable "oci_profile" {
  description = "Назва профілю в ~/.oci/config"
  type        = string
  default     = "DEFAULT"
}

variable "tenancy_ocid" {
  description = "OCID тенансі (облікового запису). Потрібен, щоб отримати список availability domains"
  type        = string
}

variable "compartment_ocid" {
  description = "OCID компартменту (папки для ресурсів), куди все створюється"
  type        = string
}

variable "name" {
  description = "Префікс назв ресурсів у консолі"
  type        = string
  default     = "ewars-tf"
}

variable "my_ip_cidr" {
  description = "З якої адреси пускати SSH: ваш домашній IP з /32 на кінці, напр. 203.0.113.10/32"
  type        = string
}

variable "ssh_public_key_path" {
  description = "Публічний SSH-ключ, який потрапить на VM (приватний лишається у вас)"
  type        = string
  default     = "~/.ssh/id_ed25519.pub"
}

# --- мережа -----------------------------------------------------------------------------------

variable "vcn_cidr" {
  description = "Діапазон адрес усієї VCN (/16 = 65 536 адрес)"
  type        = string
  default     = "10.0.0.0/16"
}

variable "subnet_cidr" {
  description = "Діапазон публічної підмережі всередині VCN (/24 = 256 адрес, 3 з них резервує OCI)"
  type        = string
  default     = "10.0.1.0/24"
}

# --- віртуальна машина -----------------------------------------------------------------------

variable "shape" {
  description = "Тип VM. Always Free: VM.Standard.A1.Flex (ARM) або VM.Standard.E2.1.Micro (x86, 1 ГБ)"
  type        = string
  default     = "VM.Standard.A1.Flex"
}

variable "ocpus" {
  description = "Ядер для Flex-шейпу (Always Free A1: до 4 сумарно на всі VM)"
  type        = number
  default     = 1
}

variable "memory_gb" {
  description = "Пам'яті для Flex-шейпу (Always Free A1: до 24 ГБ сумарно)"
  type        = number
  default     = 6
}

variable "ad_number" {
  description = "Який availability domain узяти (1, 2 або 3). Змініть, якщо «Out of host capacity»"
  type        = number
  default     = 1
}
