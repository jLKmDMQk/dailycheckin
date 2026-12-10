/**
 * Surge 专用：吾爱破解 (52pojie.cn) 抓包并自动写入青龙面板环境变量
 * 配合青龙脚本 scripts/ql_52pojie.py 使用。
 * 一次抓取完整请求头 Cookie (含 HttpOnly 的 *_auth / *_saltkey / wzws_cid) 与匹配 User-Agent，
 * 打包为 [{"cookie":"...","ua":"..."}] 直接写入青龙 POJIE_COOKIE。
 * 不配置青龙参数时仅本地通知/复制；配置后仅向你自己的青龙地址发起 Open API 请求。
 *
 * ===== 青龙面板前置准备 =====
 * 青龙后台 → 系统设置 → 应用设置 → 创建应用 → 权限只需勾选「环境变量」→ 复制 Client ID 和 Client Secret
 *
 * ===== Surge 配置 =====
 * [MITM]
 * hostname = %APPEND% www.52pojie.cn
 *
 * [Script]
 * 吾爱破解抓Cookie = type=http-request,pattern=^https:\/\/www\.52pojie\.cn\/home\.php\?,requires-body=false,max-size=0,script-path=https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/surge_52pojie_cookie.js,argument="ql_url=http://你的青龙IP:5700&ql_client_id=你的ClientID&ql_client_secret=你的ClientSecret&env_name=POJIE_COOKIE"
 *
 * ===== 使用步骤 =====
 * 1. 启用上面的 MITM 和脚本。
 * 2. 在 iOS Safari 登录 https://www.52pojie.cn/ 后，打开 https://www.52pojie.cn/home.php?mod=task （触发网宿校验并携带完整 Cookie）。
 * 3. 收到「吾爱破解抓包并写入青龙成功」通知即可关闭该脚本和 MITM。
 *
 * ===== 参数说明 (argument) =====
 * - ql_url           : 青龙面板地址，例如 http://192.168.1.10:5700 (留空则只本地复制)
 * - ql_client_id     : 青龙应用 Client ID
 * - ql_client_secret : 青龙应用 Client Secret
 * - env_name         : 写入的变量名，默认 POJIE_COOKIE (ql_52pojie.py 同时兼容 WUAI_COOKIE)
 * - remarks          : 变量备注，默认「吾爱破解自动抓取」(多账号可用不同备注区分)
 */

(function () {
  if (typeof $request === "undefined" || !$request || !$request.url) {
    $done({});
    return;
  }

  const STORE_KEY = "ql_52pojie_cookie_v1";
  const DEDUP_WINDOW_MS = 60 * 1000;
  const headers = $request.headers || {};

  function pickHeader(name) {
    const target = name.toLowerCase();
    for (const k of Object.keys(headers)) {
      if (k.toLowerCase() === target) {
        return String(headers[k] || "").trim();
      }
    }
    return "";
  }

  function parseJsonSafe(str) {
    if (!str) return null;
    try {
      return JSON.parse(str);
    } catch (_) {
      return null;
    }
  }

  function parseArgs() {
    if (typeof $argument === "undefined" || !$argument) return {};
    if (typeof $argument === "object") return $argument;
    const raw = String($argument).trim().replace(/^["']|["']$/g, "");
    const out = {};
    for (const part of raw.split("&")) {
      if (!part) continue;
      const eq = part.indexOf("=");
      if (eq < 0) continue;
      const k = decodeURIComponent(part.slice(0, eq).trim());
      const v = decodeURIComponent(part.slice(eq + 1).trim());
      if (k) out[k] = v;
    }
    return out;
  }

  function httpRequest(method, options) {
    return new Promise((resolve, reject) => {
      const fn = $httpClient[method.toLowerCase()];
      if (typeof fn !== "function") {
        reject(new Error(`Surge 不支持 $httpClient.${method}`));
        return;
      }
      fn(options, (err, resp, body) => {
        if (err) {
          reject(new Error(String(err)));
          return;
        }
        resolve({ status: resp ? resp.status : 0, body: body || "", json: parseJsonSafe(body) });
      });
    });
  }

  async function syncToQinglong(cfg, envValue) {
    const baseUrl = String(cfg.ql_url || "").trim().replace(/\/+$/, "");
    const clientId = String(cfg.ql_client_id || "").trim();
    const clientSecret = String(cfg.ql_client_secret || "").trim();
    const envName = String(cfg.env_name || "POJIE_COOKIE").trim() || "POJIE_COOKIE";
    const remarks = String(cfg.remarks || "吾爱破解自动抓取").trim();

    if (!baseUrl || !clientId || !clientSecret) {
      return { synced: false, skipped: true, msg: "未配置青龙 API 参数" };
    }
    if (!/^https?:\/\//i.test(baseUrl)) {
      return { synced: false, skipped: false, msg: "ql_url 必须以 http:// 或 https:// 开头" };
    }

    const tokenUrl =
      `${baseUrl}/open/auth/token?client_id=${encodeURIComponent(clientId)}` +
      `&client_secret=${encodeURIComponent(clientSecret)}`;
    const tokenRes = await httpRequest("get", { url: tokenUrl, timeout: 10 });
    const token = tokenRes.json && tokenRes.json.data && tokenRes.json.data.token;
    if (!token) {
      const errMsg = (tokenRes.json && tokenRes.json.message) || `HTTP ${tokenRes.status}`;
      return { synced: false, skipped: false, msg: `青龙鉴权失败 (${errMsg})` };
    }

    const authHeaders = {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    };

    const listUrl = `${baseUrl}/open/envs?searchValue=${encodeURIComponent(envName)}`;
    const listRes = await httpRequest("get", { url: listUrl, headers: authHeaders, timeout: 10 });
    if (!listRes.json || listRes.json.code !== 200 || !Array.isArray(listRes.json.data)) {
      const errMsg = (listRes.json && listRes.json.message) || `HTTP ${listRes.status}`;
      return { synced: false, skipped: false, msg: `查询青龙变量失败 (${errMsg})` };
    }

    const sameName = listRes.json.data.filter((item) => item && item.name === envName);
    let target = null;
    if (cfg.remarks) {
      target = sameName.find((item) => String(item.remarks || "").trim() === remarks) || null;
    } else if (sameName.length > 0) {
      target = sameName[0];
    }

    if (target) {
      const idKey = target.id !== undefined ? "id" : "_id";
      const targetId = target[idKey];
      const updateBody = {
        [idKey]: targetId,
        name: envName,
        value: envValue,
        remarks: target.remarks || remarks,
      };
      const putRes = await httpRequest("put", {
        url: `${baseUrl}/open/envs`,
        headers: authHeaders,
        body: JSON.stringify(updateBody),
        timeout: 10,
      });
      if (!putRes.json || putRes.json.code !== 200) {
        const errMsg = (putRes.json && putRes.json.message) || `HTTP ${putRes.status}`;
        return { synced: false, skipped: false, msg: `更新青龙变量失败 (${errMsg})` };
      }
      if (target.status === 1 && targetId !== undefined) {
        try {
          await httpRequest("put", {
            url: `${baseUrl}/open/envs/enable`,
            headers: authHeaders,
            body: JSON.stringify([targetId]),
            timeout: 10,
          });
        } catch (_) {
          // 启用失败不影响已更新的变量值
        }
      }
      return { synced: true, skipped: false, msg: `已更新青龙变量 ${envName}` };
    }

    const postRes = await httpRequest("post", {
      url: `${baseUrl}/open/envs`,
      headers: authHeaders,
      body: JSON.stringify([{ name: envName, value: envValue, remarks }]),
      timeout: 10,
    });
    if (!postRes.json || postRes.json.code !== 200) {
      const errMsg = (postRes.json && postRes.json.message) || `HTTP ${postRes.status}`;
      return { synced: false, skipped: false, msg: `新增青龙变量失败 (${errMsg})` };
    }
    return { synced: true, skipped: false, msg: `已新增青龙变量 ${envName}` };
  }

  const cookie = pickHeader("cookie");
  const ua = pickHeader("user-agent");

  // 必须包含登录授权字段 (*_auth=)，避免未登录态覆盖青龙已有有效 Cookie
  if (!cookie || !/_auth=/i.test(cookie)) {
    $done({});
    return;
  }

  const prev = parseJsonSafe($persistentStore.read(STORE_KEY)) || {};
  const now = Date.now();
  if (prev.cookie === cookie && prev.ua === ua && now - (prev.ts || 0) < DEDUP_WINDOW_MS) {
    $done({});
    return;
  }

  const hasSaltkey = /_saltkey=/i.test(cookie);
  const hasWzws = /(?:^|;\s*)wzws_/i.test(cookie);
  $persistentStore.write(JSON.stringify({ cookie, ua, ts: now }), STORE_KEY);

  // ql_52pojie.py 原生支持 [{"cookie": "...", "ua": "..."}] 直接填入 POJIE_COOKIE
  const entry = ua ? { cookie, ua } : { cookie };
  const qlEnvValue = JSON.stringify([entry]);

  console.log("========== 吾爱破解 青龙 POJIE_COOKIE ==========");
  console.log(qlEnvValue);
  console.log("================================================");

  const args = parseArgs();
  const fieldStatus = `*_auth: ✅ | saltkey: ${hasSaltkey ? "✅" : "⚠️"} | wzws: ${hasWzws ? "✅" : "⚠️"}`;

  (async () => {
    try {
      const syncRes = await syncToQinglong(args, qlEnvValue);
      if (syncRes.synced) {
        $notification.post(
          "吾爱破解抓包并写入青龙成功",
          `${syncRes.msg} | ${fieldStatus}`,
          hasWzws
            ? "已同步完整 Cookie 与匹配 UA，可关闭抓包脚本（点此通知仍可复制备份）。"
            : "已同步 Cookie+UA，但未检测到 wzws_*，若签到拦截请刷新一次 home.php?mod=task 重抓。",
          { action: "clipboard", text: qlEnvValue }
        );
      } else if (syncRes.skipped) {
        $notification.post(
          "吾爱破解抓包成功",
          fieldStatus,
          "点此通知复制到剪贴板，或在 Surge argument 配置 ql_url/ql_client_id/ql_client_secret 开启自动写入青龙。",
          { action: "clipboard", text: qlEnvValue }
        );
      } else {
        $notification.post(
          "吾爱破解抓包成功，青龙写入失败",
          syncRes.msg,
          "点此通知可复制 JSON 手动粘贴到青龙 POJIE_COOKIE。",
          { action: "clipboard", text: qlEnvValue }
        );
      }
    } catch (err) {
      $notification.post(
        "吾爱破解抓包成功，青龙写入异常",
        String(err && err.message ? err.message : err),
        "请确认 Surge 能访问青龙地址；点此通知可复制 JSON 手动粘贴到青龙。",
        { action: "clipboard", text: qlEnvValue }
      );
    } finally {
      $done({});
    }
  })();
})();
