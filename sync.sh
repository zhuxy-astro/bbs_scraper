#!/bin/bash

# 手动运行：
#   ~/bbs_scraper/sync.sh 1090
#
# crontab 示例（每天 03:00 运行，覆盖当天以前的日志，并合并 stderr）：
#   0 3 * * * /path/to/bbs_scraper/sync.sh 1090 > /path/to/bbs_scraper/output/sync_1090.log 2>&1
#
# 如果项目不在 ~/bbs_scraper，请同时修改下面的 LOCAL_PATH 和 crontab 路径。

LOCAL_PATH="$HOME/bbs_scraper"
BOARD_ID="$1"
MODE="update"

cd "$LOCAL_PATH" || exit 1
date

./venv/bin/python3 -m scraper.step_1_index --board_id "$BOARD_ID" --mode $MODE || exit 1
./venv/bin/python3 -m scraper.step_2_thread --board_id "$BOARD_ID" --mode $MODE || exit 1
./venv/bin/python3 -m scraper.step_3_download_attachments --board_id "$BOARD_ID" --mode $MODE || exit 1
./venv/bin/python3 -m scraper.step_4_render --board_id "$BOARD_ID" || exit 1

# rsync -az --rsh=ssh --stats --checksum --delete --exclude='venv/' --exclude='.env' --exclude='.bbs_cookies' --exclude='**/.DS_Store' ./ ali:~/bbs_scraper/

date
