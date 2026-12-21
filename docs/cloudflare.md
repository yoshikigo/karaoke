# Cloudflare 設定：karaoke.yoshikigo.top

網站對外經過兩層保護：**Cloudflare Access（Email 一次性密碼）** → **App 密碼**。
App 本身只聽 `127.0.0.1:8120`，不開任何對外 port。

## 1. Tunnel 公開主機名稱（沿用 arch-hermes）

1. Cloudflare 後台 → **Zero Trust → Networks → Tunnels** → 點 `arch-hermes` → **Public Hostname** → **Add a public hostname**
2. 填：
   - Subdomain：`karaoke`
   - Domain：`yoshikigo.top`
   - Service：Type `HTTP`，URL `localhost:8120`
3. 儲存。DNS 的 CNAME 會自動建立。

> install.sh 會檢查 `hermes-tunnel.container` 有沒有 `Network=host`。
> 沒有的話，tunnel 容器裡的 `localhost` 不是主機，請擇一：
> - 在 `~/.config/containers/systemd/hermes-tunnel.container` 的 `[Container]` 加 `Network=host`，
>   `systemctl --user daemon-reload && systemctl --user restart hermes-tunnel`（LINE webhook 的 service 也要是 `localhost:8646`）
> - 或改用獨立 tunnel：Zero Trust 新增 tunnel `arch-karaoke` → 複製 token → `./scripts/install.sh --own-tunnel`

## 2. Access 應用程式（Email OTP）

1. **Zero Trust → Access → Applications → Add an application → Self-hosted**
2. Application name：`Karaoke`；Session duration：`24 hours`（派對時可設 1 week）
3. Public hostname：`karaoke.yoshikigo.top`
4. Policy：名稱 `allow-me`，Action **Allow**，Include → **Emails** → `henri@yoshikigo.top`（朋友來可以臨時加他們的信箱）
5. Login methods：勾 **One-time PIN**
6. 儲存後，在應用程式的 **Overview** 複製 **Application Audience (AUD) Tag**
7. Team domain 是登入頁網址裡的 `<team>.cloudflareaccess.com`（Zero Trust → Settings 也看得到）

## 3. 讓 App 也驗證 Access JWT（第二道保險）

編輯 `~/.config/karaoke/karaoke.env`：

```
CF_ACCESS_TEAM_DOMAIN=<team>.cloudflareaccess.com
CF_ACCESS_AUD=<貼上 AUD>
```

```
systemctl --user restart karaoke
```

設定後，沒有經過 Access 的請求會直接拿到 403。本機健康檢查 `/api/health` 不受影響。

## 4. 驗證

```bash
curl -sI https://karaoke.yoshikigo.top | head -3      # 應該 302 到 <team>.cloudflareaccess.com
```

手機打開 https://karaoke.yoshikigo.top → 收 Email 驗證碼 → 輸入 App 密碼 → 進入歌庫。
麥克風（自動停止）需要 HTTPS，所以要從這個網址用。

## 5. 選配

- **WAF Rate limiting**：Security → WAF → Rate limiting rules：`URI Path equals /api/songs` 且 `Method POST`，每 IP 每分鐘 10 次。
- 這個主機名稱**不要**開 Bot Fight Mode，部分電視瀏覽器的 fetch 會被擋。
- 不建議把 Access 改成 Bypass 給朋友用；真的要就只開幾小時，App 密碼仍然擋著。
