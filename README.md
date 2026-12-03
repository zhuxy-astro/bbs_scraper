# 北大未名BBS爬虫

本项目旨在抓取并归档北京大学未名BBS论坛上某一版面下的所有帖子内容和元数据，保存在SQLite数据库中，以及可下载所有附件，并生成单文件HTML，方便非技术用户离线浏览和保存。项目代码基本通过拷打Gemini完成。

支持使用北大未名 BBS 账号自动登录后抓取。由于一些版面仍可能要求校园网或 VPN 访问，建议在可正常访问 BBS 的网络环境下使用该爬虫。

## 设置

1.  **创建虚拟环境**
    建议使用虚拟环境来管理依赖项。
    ```bash
    python -m venv venv
    source venv/bin/activate
    ```

2.  **安装依赖**
    使用 pip 安装所需的 Python 库：
    ```bash
    pip install -r requirements.txt
    ```

## 配置

在运行爬虫之前，可以编辑 `config.py` 文件来设置所需的参数。主要用到的参数有：

-   `BOARD_ID`：希望抓取的版面数字ID（例如，“MANYATTA 蒙养山人类学学社”版面的网址为`https://bbs.pku.edu.cn/v2/thread.php?bid=1090`，则其版面ID为 `1090`。此版面帖子数量较少，可以用于测试）。
-   `RUN_MODE`：操作模式。
    -   `'overwrite'`：从头开始抓取整个版面。
    -   `'update'`：仅抓取自上次运行以来新增或更新的帖子。
-   `THREAD_PAGE_TIMEOUT`：单个帖子页面请求的超时时间（秒）。
-   `PAGE_RETRY_DELAYS`：索引、主题和精华区页面重试前的等待时间（秒）。
-   `ATTACHMENT_RETRY_DELAYS`：普通附件及精华区附件重试前的等待时间（秒）。
-   `THREAD_PAGE_RETRY_DELAYS`：主题页面的重试间隔；默认复用 `PAGE_RETRY_DELAYS`。

如需登录，在项目根目录创建 `.env` 文件，写入：

```bash
BBS_USERNAME=你的未名用户名
BBS_PASSWORD=你的未名密码
BBS_KEEPALIVE=1
```

登录成功后，程序会把 cookie 缓存在 `.bbs_cookies`。这两个文件已被 `.gitignore` 忽略。

## 存储、迁移与浏览

每个版面及精华区根目录使用一个 `archive.sqlite3` 保存索引、正文、目录树、附件元数据和运行状态。附件继续保存在原来的 `attachments/`。数据库中的记录保留原抓取字段，使用 SQLite 事务更新。

已有归档先执行一次迁移。命令自动发现普通版面和精华区，核对导入值和数据库完整性，保留全部旧文件。已有数据库会校验并跳过，保护迁移后抓取的新内容。

```bash
python -m scraper.migrate --output-dir output > output/sqlite-migration-report.jsonl
```

迁移报告列出结果及已导入的旧文件。验收数据、浏览和增量更新后，先检查清理计划，再执行清理。清理器逐项核对数据库与旧文件，保留当前数据库、单文件 HTML、附件和抓取成功时间。每日重复索引的 CSV 及数据库历史副本可一并清理，当前完整索引继续保存在数据库。

```bash
python -m scraper.cleanup --output-dir output --purge-index-history
python -m scraper.cleanup --output-dir output --purge-index-history --apply
```

清理针对已迁移的 CSV、主题/精华文章 JSON、manifest/failures JSON 和旧分页 HTML。迁移及清理时暂停抓取定时任务，损坏或内容冲突须先核对处理。

日常浏览直接启动服务，默认只监听本机。在终端停止进程即可关闭服务。

```bash
python -m scraper.browser --port 8093
```

打开 `http://127.0.0.1:8093/` 选择归档。各归档沿用 `/<版面ID>/html/index.html`、年份、旧帖子 URL 及 `collections/<目录名>/html/` 路径。可自行配置长期运行的服务和反向代理。

分享时导出单文件 HTML。`html/index.html` 内含该归档的全部目录和文字，通过片段地址在原有页面间导航。附件保持外置，分享时将 `html/` 和同级 `attachments/` 一起打包，读者解压后双击首页。运行时无需数据库、网络或服务。离线导出依赖浏览器启用 JavaScript。

## 建立分享包

分享包可由指定普通版面的 SQLite 一致快照、附件和单文件 HTML 生成。以下命令建立1090 版面的固定分享快照，目标目录应为尚未存在的新目录。

```bash
python -m scraper.share --output-dir output --destination ~/bbs-share --boards 1090
```

每个版面包含 `archive.sqlite3`、`attachments/`、`html/index.html`，包根目录附 README。数据库通过 SQLite Backup API 复制，HTML 从该快照重新导出。同一文件系统上的附件使用普通硬链接节省空间，跨文件系统时复制文件；Copyparty 看到的是普通目录和普通文件，可直接动态打包下载。源附件后续通过原子替换更新，已导出的固定分享快照保持原内容。

分享包使用命令指定的版面范围。此前固定研究包的 CSV、主题 JSON 和 JSONL 导出改为 SQLite，新的 README 解释字段、读取方法和旧包迁移。新版同时增加离线 HTML。现成下载包已经完成迁移，读者可直接下载并使用。

## 使用方法

普通版面仍按四个步骤运行，前三步支持 `--mode update` 或 `--mode overwrite`，并支持 `--board_id` 覆盖配置。

```bash
python -m scraper.step_1_index --board_id 1090 --mode update
python -m scraper.step_2_thread --board_id 1090 --mode update
python -m scraper.step_3_download_attachments --board_id 1090 --mode update
python -m scraper.step_4_render --board_id 1090
```

步骤 1 完整抓取索引后提交数据库。步骤 2 根据 URL、回复数量和最后回复日期决定是否更新主题，抓取失败保留原正文供下次补抓。步骤 3 跳过已有附件并补抓缺失文件。步骤 4 将数据库导出为单文件 HTML，每次重建全部文字。

`sync.sh BOARD_ID` 仍顺序运行这四步，可用于每日定时更新和离线导出。登录、网络重试、内嵌图片提取及附件重试规则沿用原实现。

## 抓取精华区

精华区爬虫与上面的版面主题帖爬虫完全独立。它不使用 `BOARD_ID`，入口是
精华区 URL 中的 `path` 参数。例如：

```text
https://bbs.pku.edu.cn/v2/collection.php?path=groups/EXAMPLE_GROUP/MANYATTA
```

这里的 `groups/EXAMPLE_GROUP/MANYATTA` 仅用于演示路径结构，并非已验证的真实精华区路径。
使用时请从目标精华区 URL 复制实际的 `path` 参数；不能通过版面 ID 推断精华区路径。

一次完成递归抓取、附件下载和 HTML 渲染：

```bash
python -m scraper.collection all --path groups/EXAMPLE_GROUP/MANYATTA --mode overwrite
```

也可以独立运行三个阶段：

```bash
# 递归抓取所有子文件夹和贴文
python -m scraper.collection crawl --path groups/EXAMPLE_GROUP/MANYATTA --mode update

# 下载附件（可跳过）
python -m scraper.collection attachments --path groups/EXAMPLE_GROUP/MANYATTA --mode update

# 生成可离线浏览的树形 HTML
python -m scraper.collection render --path groups/EXAMPLE_GROUP/MANYATTA
```

结果默认保存在 `output/collections/groups_EXAMPLE_GROUP_MANYATTA/`：

- `archive.sqlite3`：完整目录树、父子关系、空目录、抓取错误、正文和附件信息；
- `attachments/`：下载后的附件；
- `html/index.html`：离线浏览入口。

`update` 模式仍会重新读取目录树以发现新增、删除或移动的条目；列表时间没有
变化的已有贴文会复用数据库正文。若列表时间发生变化，则重新抓取贴文。

更新时可加 `--fast`，先读取根目录，并根据第一层子目录的时间决定是否复用
整个本地子树；有变化或没有时间的目录仍会递归，根目录直属贴文仍会检查。
目录时间主要能反映其下内容的最近
更新，但存在父目录时间早于深层目录或贴文的情况，因此快速模式可能漏掉深层
变化，建议定期运行一次不带 `--fast` 的完整更新。`sync_collection.sh` 的
`update` 默认使用快速模式，第三个参数传 `full` 可改为完整递归检查。

目录页和贴文页遇到临时网络错误时会自动尝试 3 次，附件会尝试 4 次。DNS、
超时、HTTP 408/429 和服务器 5xx 错误会重试；其他 4xx 错误直接记录。单个
条目最终失败不会中止整个任务，附件失败详情会保存在
数据库的附件失败记录，供下次 `update` 定向补抓。

历史附件失败主要来自已停用的旧域名和源站文件缺失；程序会将已知旧地址改写
到当前站点并清理异常换行，但仍存在改写后返回 404、无法恢复的情况。这些
失败会被记录，且不会阻止正文 HTML 的生成。

可以通过 `--output_dir` 修改精华区归档的根输出目录，通过 `--delay` 调整两次
请求之间的间隔秒数。

## 维修与清理

如果历史输出中存在旧格式的base64内嵌图片，或者想检查并修复索引与正文的 URL 不一致问题，可以使用：

```bash
python -m scraper.repair_outputs --dry_run
python -m scraper.repair_outputs
python -m scraper.repair_outputs --board_ids 1090
```

说明：
-   `--dry_run`：只检查，不写入文件。
-   `--board_ids`：只处理指定版面，多个版面可用逗号分隔。

该脚本会：
-   离线清理数据库正文中正文内嵌的base64图片，并把它们统一转换为当前的附件分离格式。
-   检查当前索引与正文 的 URL 是否一致；只有在缺失或 URL 不一致时，才会定向重抓对应帖子。
-   在有变更时，重建对应版面的 HTML。

## 可能存在的问题

- 在`update`模式下，如果一个此前存在的帖子内部的正文或评论被编辑过，可能无法被检测到，因为目前的实现仅通过帖子列表中的回复数量和最后回复（的发表）时间来判断帖子是否有更新。

- 如果在程序运行步骤1抓取索引的过程中，恰好有人发新帖，或挖旧坟，导致每页的内容有错位，可能导致帖子遗漏或重复。

- 少量指向BBS内部的链接，可能没法直接在HTML中点击打开，需要复制链接内容到浏览器地址栏中访问。
