# Linux Server Deployment Guide

## 1. Requirements

* Ubuntu 20.04+ / Debian 11+ / any modern Linux with Python 3.10+
* A static public IP whitelisted by the broker (for live trading)
* Optional: Nginx + a domain + TLS for remote dashboard access

## 2. Installation

```bash
# system packages
sudo apt update && sudo apt install -y python3 python3-venv python3-pip

# project
cd /opt
sudo mkdir -p tehran_trading_bot && sudo chown $USER tehran_trading_bot
# copy/upload the project files here
cd tehran_trading_bot
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# configuration
cp .env.example .env
nano .env      # set SECURITY_MASTER_KEY, broker settings, IP, limits
```

## 3. First Run & Smoke Test

```bash
python main.py --init-demo     # seeds 3 demo stocks
python -m pytest tests/ -q     # 126 automated tests must pass
# dashboard on http://SERVER_IP:5000 (bind address comes from APP_HOST)
```

## 4. systemd Service (production)

Create `/etc/systemd/system/tteb.service`:

```ini
[Unit]
Description=Tehran Trading Bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=trader
Group=trader
WorkingDirectory=/opt/tehran_trading_bot
Environment="PATH=/opt/tehran_trading_bot/.venv/bin"
ExecStart=/opt/tehran_trading_bot/.venv/bin/python main.py
Restart=always
RestartSec=10
KillSignal=SIGINT
TimeoutStopSec=30

# hardening
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ReadWritePaths=/opt/tehran_trading_bot

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now tteb
sudo systemctl status tteb
journalctl -u tteb -f        # follow logs
```

## 5. Nginx Reverse Proxy + TLS (recommended)

```nginx
server {
    listen 443 ssl http2;
    server_name bot.example.com;

    ssl_certificate     /etc/letsencrypt/live/bot.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/bot.example.com/privkey.pem;

    location / {
        proxy_pass         http://127.0.0.1:5000;
        proxy_set_header   Host $host;
        proxy_set_header   X-Real-IP $remote_addr;
        proxy_set_header   X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header   X-Forwarded-Proto $scheme;
    }
}
```

Keep `APP_HOST=127.0.0.1` in `.env` so the dashboard is only reachable
through the authenticated proxy. Enable `fail2ban` for SSH protection.

## 6. Firewall

```bash
sudo ufw allow OpenSSH
sudo ufw allow 'Nginx Full'
sudo ufw enable
```

## 7. Static IP Configuration

If the broker requires a fixed whitelisted IP:

1. Provision a static IP from the hosting provider (or a static NAT).
2. Set `FIXED_PUBLIC_IP` in `.env`.
3. The network monitor verifies the actual public IP against it every
   `NETWORK_CHECK_INTERVAL_SEC` and reports mismatches in the dashboard.

## 8. Scheduled Database Backups

```bash
# /etc/cron.d/tteb-backup
30 19 * * 6 trader /opt/tehran_trading_bot/.venv/bin/python -c \
  "from database.db import Database; Database('/opt/tehran_trading_bot/data/trading_bot.db').backup_to('/opt/tehran_trading_bot/backups/weekly.db')"
```

## 9. Upgrading

```bash
sudo systemctl stop tteb
git pull            # or copy new files
source .venv/bin/activate && pip install -r requirements.txt
python -m pytest tests/ -q
sudo systemctl start tteb
```

## 10. Troubleshooting

| Symptom | Check |
|---|---|
| Dashboard unreachable | `systemctl status tteb`, `APP_HOST`, firewall |
| Broker connect fails | endpoint/credentials in `.env`, `FIXED_PUBLIC_IP` match |
| Orders not submitted | stock enabled? execution_time today? capital guards in logs |
| Frequent reconnections | network latency, `NETWORK_TIMEOUT_SEC`, broker health |
