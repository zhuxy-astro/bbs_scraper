# 北大未名BBS爬虫

本项目旨在抓取并归档北京大学未名BBS论坛上某一版面下的所有帖子内容和元数据，保存在JSON文件中，以及可下载所有附件，并生成一批HTML，方便非技术用户离线浏览和保存。项目代码基本通过拷打Gemini完成。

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
-   `THREAD_PAGE_RETRIES`：单个帖子页面在可疑或不完整时的局部重试次数。
-   `THREAD_PAGE_RETRY_DELAYS`：单个帖子页面局部重试前的等待时间（秒）。

如需登录，在项目根目录创建 `.env` 文件，写入：

```bash
BBS_USERNAME=你的未名用户名
BBS_PASSWORD=你的未名密码
BBS_KEEPALIVE=1
```

登录成功后，程序会把 cookie 缓存在 `.bbs_cookies`。这两个文件已被 `.gitignore` 忽略。

## 使用方法

该爬虫设计为通过终端按一系列独立的步骤运行，分为四步。

### 步骤 1：抓取版面索引

此步骤逐页读取版面的目录页，以获取版面上所有帖子的列表，并将其元数据保存到 `output/$BOARD_ID` 目录中的 CSV 文件。

```bash
python -m scraper.step_1_index [--board_id BOARD_ID] [--mode MODE]
```
可选参数（下面其他步骤都一样。例外：第4步无`--mode`参数）：
-   `--board_id`：（可选）覆盖 `config.py` 中的 `BOARD_ID`。
-   `--mode`：（可选）覆盖 `config.py` 中的 `RUN_MODE`。

在`update`模式下，此步骤会从最新帖子开始，获取到上次获取的信息中最晚回复日期的同一天为止。

### 步骤 2：抓取单个帖子

此步骤读取步骤 1 中创建的 CSV 文件，然后抓取每个帖子的内容，并将其保存为 JSON 文件。这包含了除附件文件之外的所有文本和元数据，可用于纯文本分析。这些文件保存在 `output/$BOARD_ID/jsons/` 目录中。

```bash
python -m scraper.step_2_thread [--board_id BOARD_ID] [--mode MODE]
```

如果一些帖子中内置的图片是以base64编码嵌入在正文中的（包括主贴和评论），程序会把这些图片从正文中分离出来，放入附件列表，后续由步骤 3 保存为独立文件。这样可以避免 JSON 文件过大，也更利于后续渲染和更新。

此步骤会对抓到的页面做额外校验：如果页面缺少 `threadid`、标题、楼层或正文卡片，或者页面中的 `threadid` 与目标 URL 不一致，会自动进行局部重试，并在必要时重建 session。

在`update`模式下，此步骤只会获取此前没有JSON文件的新帖子，以及那些在步骤 1 中回复数量增加、最后回复时间更新，或者已有 JSON 中 URL 与最新 CSV 不一致的帖子。

### 步骤 3：下载附件（可跳过）

这一步下载所有帖子的所有普通附件（如图片、文档等），并将它们保存在 `output/$BOARD_ID/attachments/` 目录中。附件一般比较大，因此此步骤可选。

```bash
python -m scraper.step_3_download_attachments [--board_id BOARD_ID] [--mode MODE]
```

在`update`模式下，此步骤会跳过所有已经存在的附件。

对于从正文中分离出来的base64内嵌图片，这一步也会负责把它们保存为独立附件文件，并清理 JSON 中残留的base64内容。

### 步骤 4：渲染 HTML

最后，将json内容渲染成 HTML 文件以供查看。这些帖子保存在`output/$BOARD_ID/html/posts/`下。另外，这一步还会创建一个主 `index.html` 文件（在`output/$BOARD_ID/html/index.html`），以及按年份归档的帖子目录（在`output/$BOARD_ID/html/years/`下），用于浏览所有归档帖子。

```bash
python -m scraper.step_4_render [--board_id BOARD_ID]
```

这一步不支持`update`模式，强制渲染所有帖子的HTML。

此步骤完成后，在浏览器中打开 `output/$BOARD_ID/html/index.html` 即可查看所有归档。

## 维修与清理

如果历史输出中存在旧格式的base64内嵌图片，或者想检查并修复 CSV/JSON 的 URL 不一致问题，可以使用：

```bash
python -m scraper.repair_outputs --dry_run
python -m scraper.repair_outputs
python -m scraper.repair_outputs --board_ids 1090
```

说明：
-   `--dry_run`：只检查，不写入文件。
-   `--board_ids`：只处理指定版面，多个版面可用逗号分隔。

该脚本会：
-   离线清理旧 JSON 中正文内嵌的base64图片，并把它们统一转换为当前的附件分离格式。
-   检查最新 CSV 与 JSON 的 URL 是否一致；只有在缺失或 URL 不一致时，才会定向重抓对应帖子。
-   在有变更时，重建对应版面的 HTML。

## 可能存在的问题

- 在`update`模式下，如果一个此前存在的帖子内部的正文或评论被编辑过，可能无法被检测到，因为目前的实现仅通过帖子列表中的回复数量和最后回复（的发表）时间来判断帖子是否有更新。

- 如果在程序运行步骤1生成`csv`索引的过程中，恰好有人发新帖，或挖旧坟，导致每页的内容有错位，可能导致帖子遗漏或重复。

- 少量指向BBS内部的链接，可能没法直接在HTML中点击打开，需要复制链接内容到浏览器地址栏中访问。
