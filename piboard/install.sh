#!/bin/bash
# PiBoard 安装脚本（在树莓派 Zero 2W 上运行）
set -euo pipefail

echo "=== PiBoard Install ==="

INSTALL_DIR="$(cd "$(dirname "$0")" && pwd -P)"
INSTALL_USER=$(id -un)
SERVICE_FILE="/etc/systemd/system/piboard.service"
if [[ $EUID == 0 || ! $INSTALL_DIR =~ ^/[a-zA-Z0-9._/-]+$ || ! $INSTALL_USER =~ ^[a-zA-Z_][a-zA-Z0-9_-]*$ ]]; then
    echo '请用普通用户在无空格的项目路径中运行。' >&2
    exit 1
fi
if [[ -e $SERVICE_FILE || -L $SERVICE_FILE ]]; then
    echo '已有服务，请按升级说明保留原配置。' >&2
    exit 1
fi
PYTHON=/usr/bin/python3
"$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else "Python 3.10+ required")'

# 系统依赖
sudo apt update
sudo apt install -y python3-pygame python3-venv libsdl2-dev

# 保留系统提供的 SDL/pygame，但不写入系统 Python。环境放在升级目录外。
VENV="$(dirname "$INSTALL_DIR")/.venv"
"$PYTHON" -m venv --system-site-packages "$VENV"
"$VENV/bin/python" -m pip install -r "$INSTALL_DIR/requirements.txt"

# GPU 内存配置（写入 /boot/firmware/config.txt，若不存在则用旧路径）
CONFIG_FILE="/boot/firmware/config.txt"
[ -f "$CONFIG_FILE" ] || CONFIG_FILE="/boot/config.txt"

if ! grep -q "vc4-kms-v3d" "$CONFIG_FILE"; then
    echo "" | sudo tee -a "$CONFIG_FILE"
    echo "# PiBoard" | sudo tee -a "$CONFIG_FILE"
    echo "dtoverlay=vc4-kms-v3d" | sudo tee -a "$CONFIG_FILE"
    echo "gpu_mem=64" | sudo tee -a "$CONFIG_FILE"
    echo "Added vc4-kms-v3d overlay to $CONFIG_FILE"
fi

# 创建 systemd 服务
sudo tee "$SERVICE_FILE" >/dev/null << EOF
[Unit]
Description=PiBoard Display System
After=network.target

[Service]
ExecStart=${VENV}/bin/python ${INSTALL_DIR}/main.py
UMask=0077
WorkingDirectory=${INSTALL_DIR}
Restart=always
RestartSec=5
User=${INSTALL_USER}
Environment=SDL_VIDEODRIVER=kmsdrm
Environment=SDL_AUDIODRIVER=dummy

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable piboard
echo ""
echo "=== Installation complete ==="
echo "Run: sudo systemctl start piboard"
echo "Logs: sudo journalctl -u piboard -f"
echo 'Web:  http://<pi-host>:8080 (trusted LAN only)'
