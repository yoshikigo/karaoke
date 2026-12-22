# 卡拉 OK（YouTube → 卡拉 OK 機）

貼一個 YouTube 網址，自動變成卡拉 OK：伴奏、逐字跑色的歌詞、升降 Key、非英文歌的羅馬拼音、
點歌清單，還有**沒人唱就自動暫停／換下一首**。

網址：https://karaoke.yoshikigo.top（Cloudflare Access + App 密碼兩層保護）

```
YouTube 網址
  └─ yt-dlp 下載音訊 ──► Demucs（RTX 3090）分離 人聲 / 伴奏
                           ├─ 歌詞：LRCLIB 同步歌詞 → 找不到就用 asr-server（Breeze / large-v3）辨識人聲
                           ├─ OpenCC 簡轉繁、羅馬拼音（拼音 / Hepburn / 韓文 RR）
                           ├─ 人聲段落偵測（給「自動停止」用）
                           └─ rubberband 轉調 ±6（只變音高、不變速度，歌詞時間不動）
瀏覽器：伴奏 + 可調音量的導唱人聲 + 麥克風偵測
```

## 介面（v1.6.0 重新設計）

- 配色是低眩光深色（背景 #15181A、暖白文字 #E3E0D8，不用純黑純白以減少光暈）。深色是刻意的：這是晚上在電視前唱的沉浸式媒體，介面要退到後面。唯一的強調色是「唱過的字幕」那個粉紅；琥珀色只給吉他和弦。
- 手機：底部分頁「歌庫／已點」，已點最上面是「下一首」；每首歌只有「唱」和「⋯」（點歌、歌詞、吉他譜、下載、刪除）。寬螢幕：已點固定在右邊。
- 播放器：寬螢幕（1100px 以上）播放鍵左邊有「🎸 吉他譜／⬇ 吉他譜（TXT、ChordPro）／⬇ 伴唱」，都用目前的 Key；較窄時這些在 ⋯ 裡。下方另外只留 Key、播放、切歌、導唱、⋯；字幕時間、自動校正、拼音、和弦、自動停止、下載都在 ⋯ 裡。右上角的「🎤 自動停止」可以直接點開關。
- 歌庫（電腦版）：每首歌「唱」旁邊有「點歌／🎸 吉他譜／⬇ 吉他譜（TXT、ChordPro）／⬇ 伴唱（m4a、MP4）」，原 Key；吉他譜沿用你在吉他譜頁選的 Capo。手機版這些都在 ⋯ 裡。
- 手勢（v1.7.0）：手機上把歌往左滑出「點歌」，滑到底直接點歌；已點按住 ≡ 拖曳排序（也可以用 ↑ ↓ 鍵）；設定面板和選單可以往下拉、快速一甩就收起，動到一半也能再抓回來。動畫都用彈簧、從目前位置接著動；系統開了「減少動態效果」就直接切換。
- 羅馬拼音只顯示在正在唱的那一行；目前這行的字幕有 KTV 式的黑色描邊。

## 1. 安裝

在 Arch（henri，不要 sudo）：

```bash
tar xzf karaoke.tar.gz && cd karaoke
./scripts/install.sh
```

install.sh 會：檢查 podman / linger / NVIDIA CDI / `/mnt/expansion` 是否真的掛載且可寫 / asr-server / port 8120，
請你設定網站密碼（存成 podman secret），建立 `~/.config/karaoke/karaoke.env`，build 映像，
裝 Quadlet `karaoke.container` 並啟動，最後檢查 `hermes-tunnel` 能不能直接用。

- 第一次 build 會下載 PyTorch CUDA（約 3 GB），5–15 分鐘；映像約 6 GB（在 NVMe）。
- 第一首歌會下載 Demucs 權重（約 80 MB）到 `/mnt/expansion/karaoke/models`。
- GPU 需要 CDI：`sudo nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml`（沒有會自動改 CPU 模式）。

選項：`--rebuild`（重建映像）、`--smoke`（裝完跑測試）、`--own-tunnel`（獨立 cloudflared）、
`DATA_DIR=… PORT=…`。

## 2. Cloudflare

照 [docs/cloudflare.md](docs/cloudflare.md)：
1. `arch-hermes` tunnel 加 Public Hostname：`karaoke.yoshikigo.top → http://localhost:8120`
2. Access 應用程式，Email OTP 只允許你的信箱
3. 把 team domain + AUD 填進 `karaoke.env`，`systemctl --user restart karaoke`

## 3. 使用

1. 打開網站 → 貼 YouTube 網址 →「加入」。卡片會顯示進度：下載 → 分離人聲 → 取得歌詞 → 羅馬拼音。
   一首 4 分鐘的歌，GPU 約 1 分鐘、CPU 約 3–5 分鐘。處理過的歌之後秒開。
2.「▶ 唱」→ 按「🎤 開始唱」（瀏覽器規定要按一下才能出聲）。
3.「＋點歌」→ 填誰要唱 → 右上「點歌清單」→「開始播放」。唱完 5 秒後自動接下一首。

### 播放器

| 控制 | 說明 | 快捷鍵 |
|---|---|---|
| Key ♭ / ♯ | 降 / 升半音，±6。±1、±2 會在背景先轉好，其他第一次要等十幾秒（照常播放，轉好才切換，位置不變） | ↓ / ↑ |
| 導唱 | 原唱人聲音量 0–100（預設 0 = 純伴奏） | M 開關 |
| 歌詞 − / ＋ | 歌詞提早 / 延後 0.1 秒，按「儲存」記到這首歌 | [ / ] |
| 🎤 自動停止 | 沒人唱就警告、倒數、暫停，再久就換下一首 | |
| ⚙ | 秒數、麥克風靈敏度、羅馬拼音開關 | R 拼音 |
| | 播放 / 暫停、快轉 5 秒、下一首、全螢幕 | Space、← →、N、F |

### 下載伴唱

- 歌庫卡片的「⬇ 伴唱」：下載原 Key 的伴奏（無人聲，m4a）。
- 播放器的「⬇ 伴唱」：下載**目前 Key** 的伴奏，例如降 2 個 Key 時檔名是 `歌名（伴唱 Key-2）.m4a`。導唱音量不會混進檔案。
- 「⬇ MP4」（歌庫＝原 Key、播放器＝目前 Key）：1080p 伴唱影片，背景是模糊的影片封面，歌詞逐字跑色、附羅馬拼音、
  間奏後有倒數。第一次要在伺服器上製作，做好自動下載；之後直接下載，改過歌詞才會重做。
  存在 `songs/<影片ID>/video/`，每個 Key 只留最新一份。

### 吉他譜（🎸）

- 歌庫卡片、編輯頁、播放器 ⚙ 裡都有「🎸 吉他譜」：歌詞上方標和弦（像 91 譜），前奏／間奏／尾奏另列，重複段落顯示成「×4」。
- **Key ♭ / ♯**：移調（和播放器的 Key 一樣是實際音高；從播放器點進來會帶入目前的 Key）。
- **Capo**：選了之後和弦改成夾移調夾後的指法；「建議 Capo」會挑開放和弦最多的位置（例如 B♭ 調建議 Capo 3 彈 G 調）。
- **按法圖**、**簡化和弦**（七和弦等改成三和弦）、字級、🖨 列印（白底黑字，可另存為 PDF）。
- **⬇ TXT / ⬇ ChordPro**：照目前的 Key、Capo、簡化設定下載。TXT 用等寬字體看和弦才會對齊；ChordPro（.cho）可匯入 OnSong、SongbookPro 等 App。
- **✏️ 編輯和弦**：點和弦修改或刪除，點歌詞的字可以加和弦；可輸入 Am7、F#m、Bb、G/B、Csus4、N.C.。
  儲存後「重新辨識」不會蓋掉你的修改（除非確認）；「還原自動辨識」回到原本的結果。
- **播放器**：⚙「顯示吉他和弦」或按 **C**，和弦會出現在字的上方，彈到的那個會亮起；間奏時顯示目前的和弦。
- 怎麼辨識：處理完一首歌後在背景自動跑（約 10–40 秒，CPU），從分離出來的**伴奏**抓和聲特徵與拍點，
  比對和弦樣板後平滑化，能辨識大三、小三、7、m7、maj7，並推估調性。沒有用預訓練模型。
  和弦存在 `songs/<影片ID>/chords.json`（手動修改前的版本在 `chords.auto.json`）。
- 準確度：合成的樂團音訊上大小調約 90–98% 正確；真實歌曲會比較低，轉位、sus、dim 等不會自動辨識，需要手動修。

### 自動停止怎麼判斷

- 用瀏覽器麥克風（需要 HTTPS），只看人聲頻段 85–3000 Hz。
- 每首歌開頭 3 秒先「校正」：記下喇叭漏音 + 環境音的音量當基準；之後在間奏時持續更新基準。
- 只有比基準大聲 **8 dB**（靈敏度「中」）且持續 0.3 秒才算有人唱。
- **只在有人聲的段落計時**（伴奏 / 間奏不算），段落來自分離出的人聲音軌 + 歌詞時間。
- 預設：安靜 10 秒 → 倒數 5 秒 → 暫停 → 60 秒沒人按繼續 → 換下一首（清單空就回歌庫）。
- 電視喇叭很大聲誤判「有人唱」→ 靈敏度調「低」；小聲唱被當沒人 → 調「高」。
- 拒絕麥克風權限時，功能自動關閉，其他照常。

### 歌詞

- **LRCLIB 優先**（有同步時間、字正確），長度要和影片相差 4 秒內；找不到才用語音辨識。
- 語音辨識：先切人聲中段 30 秒用 large-v3 判斷語言，中文用 Breeze，其他用 large-v3。
  asr-server 有回傳逐字時間就用，沒有就依字數平均分配。唱歌的辨識一定會有錯字 → 用編輯頁修。
- 中文一律轉台灣繁體（OpenCC s2twp）。羅馬拼音：中文＝漢語拼音（帶聲調）、日文＝Hepburn、韓文＝Revised Romanization、
  俄文等＝轉寫；英文不顯示。
- **編輯頁**（卡片上「歌詞」）：改字、改時間、⏱ 播放中按「此刻開始」打點、合併 / 分割、從 LRCLIB 指定歌名歌手重搜、
  匯入 / 匯出 LRC、重新語音辨識、還原上一版。

### 字幕校正（🎯 自動校正）

字幕跟導唱對不起來時，在播放器按「歌詞」旁的 🎯（或 ⚙ 裡的「自動校正歌詞」），或在編輯頁按「🎯 自動校正」。
約 10 秒～1 分鐘（要跑語音辨識時較久），可以邊唱邊等，好了歌詞會直接換掉。

它用分離出來的**人聲音軌**當標準，分三步：

1. **整體位移**：比對「歌詞每句的時間」和「人聲出現的時間」，找出整首差幾秒（範圍隨歌長，最多 ±60 秒；MV 版前奏常比專輯版多 15–30 秒），
   再把每句開頭對到「換氣後開口」細調到 0.02 秒。
   不同剪輯版（前奏長度不同）最常見就是這種。前後段差距不同時（版本速度略不同）會再修正速度（最多 ±3%）。
2. **逐字對齊**：用 asr-server 辨識人聲（已有結果就重用），拿辨識出來的字和歌詞比對發音
   （中文比拼音、不分聲調，同音錯字也對得上；日文比假名；韓文比音節；英文比單字），把辨識的時間套到歌詞的每個字。
   所以跑色會跟著真正的唱法走，不再是平均分配。漏辨識的句子用前後句推算。
3. **起點吸附**：每句開頭吸到 ±0.4 秒內最近的「換氣後開口」，句尾如果拖進無聲區就縮回來。

會算一個「吻合度」（每句的時間有多少落在有人聲的地方），**校正後比原本差就不套用**（編輯頁可以「強制套用」）。
編輯頁會顯示結果，例如「位移 +2.3 秒、對上 87% 字、3 行低信心、吻合度 41→92」，**橘色列是低信心**，建議聽一下。
不滿意按「還原校正前」。校正後你手動調過的「歌詞 − / ＋」會併進時間裡並歸零。

**匯入時就先校正**：新加的歌在「取得歌詞」之後會直接跑完整校正（1+2+3），字幕和導唱對好才顯示「可以唱」。
處理時間多約 30 秒～1 分鐘（多一次語音辨識；歌詞本來就是語音辨識來的則不用重跑）。
以前加的歌，第一次打開播放器時會在背景自動補做一次，可以先唱，好了字幕會直接換掉。
找不到可靠的位移時不會去動句子（避免把歌詞擠壞）。
`karaoke.env` 的 `ALIGN_ON_IMPORT` 可改成 `quick`（不跑語音辨識）或 `off`。

## 4. 設定檔 `~/.config/karaoke/karaoke.env`

| 變數 | 預設 | 說明 |
|---|---|---|
| `ASR_BASE_URL` | `http://127.0.0.1:8098/v1` | asr-server |
| `ASR_MODEL_ZH` / `ASR_MODEL_OTHER` | 空＝自動 | 從 `/v1/models` 找含 breeze / large-v3 的 id |
| `LRCLIB_ENABLED` | 1 | 先查 LRCLIB |
| `ZH_CONVERT` | s2twp | OpenCC 設定，`none` 不轉 |
| `MAX_DURATION_SEC` | 720 | 影片長度上限 |
| `MAX_JOBS_PER_10MIN` | 3 | 每個 IP 每 10 分鐘新增幾首 |
| `DEMUCS_DEVICE` | auto | auto / cuda / cpu（auto 遇到 CUDA OOM 自動改 CPU） |
| `DEMUCS_SEGMENT` | 7 | 越小越省 VRAM（約 2 GB @7） |
| `ALIGN_ON_IMPORT` | full | 匯入歌詞後先把字幕對齊導唱：full / quick / off |
| `PRERENDER_SEMITONES` | 2 | 處理完先轉好 ±1…±N |
| `CF_ACCESS_TEAM_DOMAIN` / `CF_ACCESS_AUD` | 空 | 填了就驗證 Access JWT |
| `COOKIE_SECURE` | 1 | 只有在 http://127.0.0.1 測試時暫設 0 |
| `YTDLP_AUTOUPDATE` | 1 | 每次啟動更新 yt-dlp（存在 data/pylib） |
| `YTDLP_COOKIES` | `/data/cookies.txt` | YouTube 要求「確認不是機器人」時放 cookies.txt |

改完：`systemctl --user restart karaoke`。改密碼：`podman secret rm karaoke-password && ./scripts/install.sh`。

## 5. 資料（全部在 `/mnt/expansion/karaoke`）

```
karaoke.db                 SQLite（歌曲、工作、點歌清單）
models/                    Demucs 權重
pylib/                     自動更新的 yt-dlp
songs/<影片ID>/
  source.m4a  thumb.jpg  info.json  align.json（上次校正報告）  envelope_fine.json
  stems/no_vocals_0.m4a  vocals_0.m4a    伴奏 / 人聲（_-2、_3… 是轉調快取）
  lyrics.json                            目前歌詞（.prev/.asr/.lrclib 是備份）
  envelope.json  asr/                    人聲段落、辨識原始結果
```

一首歌約 15–25 MB（含 ±2 轉調快取）。備份就是整個資料夾。轉調快取可以隨時刪：`rm songs/*/stems/*_-*.m4a songs/*/stems/*_[1-6].m4a`。

外接硬碟是 exFAT/NTFS 的話要用 `uid=1000,gid=1000` 掛載，建議寫進 `/etc/fstab`：

```
UUID=XXXX  /mnt/expansion  exfat  uid=1000,gid=1000,umask=022,nofail,x-systemd.device-timeout=30  0 0
```

Quadlet 有 `RequiresMountsFor=/mnt/expansion/karaoke`，硬碟沒掛上就不會啟動（不會寫進空的掛載點）。

## 6. 日常

```bash
journalctl --user -u karaoke -f                 # log
systemctl --user restart karaoke
./scripts/update-ytdlp.sh                       # YouTube 下載壞掉時先試這個
PORT=8120 TEST_URL=https://youtu.be/xxxx ./scripts/smoke.sh
curl -s 127.0.0.1:8120/api/health | jq          # asr / gpu / 佇列
```

Prometheus（選配）：`/metrics` 需要登入 cookie，若要 scrape 請另外處理；目前主要指標也在 `/api/health`。

## 7. 疑難排解

| 症狀 | 處理 |
|---|---|
| 下載失敗「Sign in to confirm you're not a bot」 | 先 `./scripts/update-ytdlp.sh`；不行就用瀏覽器擴充「Get cookies.txt LOCALLY」匯出 youtube.com 的 cookies，放到 `/mnt/expansion/karaoke/cookies.txt` |
| 分離很慢 | `podman exec karaoke python -c 'import torch;print(torch.cuda.is_available())'`；False → 檢查 CDI。Ollama 佔滿 VRAM 時會自動改 CPU（log 有 `CUDA OOM`） |
| 取得歌詞失敗「asr-server 無法連線」 | `systemctl --user status asr-server`、`curl 127.0.0.1:8098/v1/models` |
| 歌詞跟導唱對不起來 | 按 🎯 自動校正；還差一點再用「歌詞 − / ＋」微調 |
| 自動校正說「結果比原本差，未套用」 | 通常是歌詞和影片版本差很多（例如 live 版），先「從 LRCLIB 取得」換版本，或「重新語音辨識」 |
| 歌詞整體快 / 慢 | 播放器「歌詞 − / ＋」調好按「儲存」 |
| 歌詞錯字多 | 編輯頁「從 LRCLIB 取得」填正確歌名歌手；或匯入別處找到的 LRC |
| 升 Key 一直轉圈 | 看 `/api/jobs?active=1`，前面可能有別的歌在處理（單一工作佇列） |
| 自動停止一直誤判 | ⚙ 調靈敏度；設定面板下方有即時麥克風 dB / 基準 dB 可參考 |
| iPhone 沒聲音 | 關閉靜音模式；一定要按「開始唱」 |
| Cloudflare 1033 / 502 | tunnel 沒在跑或 service 不是 `localhost:8120`（見 docs/cloudflare.md） |
| 403 access_denied | `CF_ACCESS_AUD` / team domain 填錯，或沒經過 Access |

## 8. 移除

```bash
./scripts/uninstall.sh                     # 只移除服務
./scripts/uninstall.sh --purge-image --purge-secrets
./scripts/uninstall.sh --purge-data        # 會再確認一次，刪掉所有歌
```

## 9. 已驗證 / 未驗證

已在打包環境驗證：
- 後端 152 個 pytest 全過，其中字幕校正 34 個：合成人聲包絡上找回 ±2.3/−4.37/+14 秒位移與 1.5% 速度差、
  含同音錯字 / 漏字 / 幻覺段 / 漏整句的辨識結果逐字對齊（90% 字誤差 < 0.08 秒）、副歌重複不會錯位、
  起點吸附、雜訊不誤判、結果變差不套用、asr-server 斷線時退回只做位移
- 編輯頁「自動校正 → 還原」以 jsdom 對真實後端跑過（位移 2 秒的歌詞校正到誤差 0.01 秒）
- 其餘後端 pytest（URL 白名單 / SSRF、羅馬拼音、逐字時間分配、LRC 解析、人聲段落、asr-server 三種回應格式（mock）、
  Cloudflare Access JWT、API 全流程、轉調（真的跑 ffmpeg rubberband，長度一致）、工作佇列狀態機 / 重啟續跑 / 優先序）
- 自動停止判斷邏輯 11 個 node 測試全過（校正、漏音、短促雜音、只在人聲段計時、倒數取消、暫停→換歌）
- 前端以 jsdom 對真實後端跑過：歌庫、點歌、錯誤提示、播放器開場、逐字跑色歌詞與間奏倒數點
- shellcheck 全部腳本

**未驗證**（打包環境無法連 Docker Hub / PyTorch / YouTube / LRCLIB / Demucs 權重，也沒有 GPU）：
- `podman build`（Containerfile）與容器內 CUDA
- 真實 YouTube 下載、Demucs 實際分離、LRCLIB 實際查詢、你的 asr-server 實際回應格式
- 字幕校正在真實歌曲上的效果（目前用合成人聲驗證；真實歌聲的和聲、殘響會讓「吻合度」數字偏低，但比較前後仍有效）
- 實機瀏覽器（iOS Safari / 電視）的雙音軌同步與麥克風

裝好後請跑一次 `TEST_URL=… ./scripts/smoke.sh`，有錯把 `journalctl --user -u karaoke -n 100` 貼給我。

## 10. 版權

下載 YouTube 音訊並分離人聲僅供個人在家使用；網站務必維持在 Cloudflare Access 後面，不要公開分享。
