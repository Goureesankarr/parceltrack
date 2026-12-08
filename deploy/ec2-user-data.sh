#!/bin/bash
# EC2 "user data": runs once, as root, the first time the instance boots.
# Installs Docker, fetches the code, and runs deploy.sh setup.
# Progress log on the server: /var/log/parceltrack-setup.log
set -euxo pipefail
exec > /var/log/parceltrack-setup.log 2>&1

# t4g.micro has 1 GB of RAM; 1 GB of swap gives the Docker build some headroom.
fallocate -l 1G /swapfile
chmod 600 /swapfile
mkswap /swapfile
swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab

dnf install -y docker git
systemctl enable --now docker

git clone https://github.com/Goureesankarr/parceltrack.git /opt/parceltrack
bash /opt/parceltrack/deploy/deploy.sh setup
