#!/bin/bash
git pull
pip install -r requirements.txt --break-system-packages -q
~/.local/bin/mpremote cp pico/*.py :
~/.local/bin/mpremote reset
echo "Pico updated and rebooted!"
