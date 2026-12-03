# Що показати після `terraform apply` (і будь-коли через `terraform output`)

output "public_ip" {
  value = oci_core_instance.bot.public_ip
}

output "private_ip" {
  value = oci_core_instance.bot.private_ip
}

output "ssh" {
  value = "ssh ubuntu@${oci_core_instance.bot.public_ip}"
}

output "image" {
  value = data.oci_core_images.ubuntu.images[0].display_name
}
