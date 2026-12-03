# Яка версія Terraform і які провайдери потрібні.
# Провайдер — це плагін, що вміє говорити з API конкретної хмари. `terraform init` завантажує його
# з registry.terraform.io у папку .terraform/ і записує точну версію в .terraform.lock.hcl.
terraform {
  required_version = ">= 1.5"

  required_providers {
    oci = {
      source  = "oracle/oci"
      version = ">= 6.0"
    }
  }
}

# Як провайдер входить в Oracle Cloud: бере ключ API з профілю у файлі ~/.oci/config
# (на Windows це C:\Users\<ви>\.oci\config). Як цей файл отримати — README.md, крок «Terraform».
provider "oci" {
  region              = var.region
  config_file_profile = var.oci_profile
}
