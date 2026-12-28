#!/bin/bash
set -e

git pull
chmod -R o+rX /home/paulmcder/pico_desk_hub
pip install -r requirements.txt --break-system-packages -q

sudo systemctl stop pico-bridge
~/.local/bin/mpremote cp pico/*.py :
~/.local/bin/mpremote reset
sleep 2
sudo systemctl start pico-bridge

echo "Pico updated, rebooted, and pico-bridge restarted!"
