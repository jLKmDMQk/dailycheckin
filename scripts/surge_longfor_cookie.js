/**
 * Surge 专用：龙湖天街微信小程序 (C2) 抓包并自动写入青龙面板
 * 配合青龙脚本 scripts/ql_longfor.py 使用，仅抓取微信小程序 C2 通道并写入 LONGFOR_COOKIE。
 * 不配置青龙参数时仅本地通知/复制；配置后仅向你自己的青龙地址发起 Open API 请求。
 *
 * ===== 青龙面板前置准备 =====
 * 青龙后台 → 系统设置 → 应用设置 → 创建应用 → 权限只需勾选「环境变量」→ 复制 Client ID 和 Client Secret
 *
 * ===== 使用步骤 =====
 * 1. 打开微信小程序「龙湖天街」→「会员 / 日日签」（进入页面或点一次签到均可触发抓取）。
 * 2. 收到写入青龙成功通知后，关闭抓包模块即可。
 */

(function () {
  if (typeof $request === "undefined" || !$request || !$request.url) {
    $done({});
    return;
  }

  const STORE_KEY = "ql_longfor_c2_cookie_v2";
  const DEDUP_WINDOW_MS = 60 * 1000;
  const headers = $request.headers || {};
  const url = $request.url;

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
    const envName = String(cfg.env_name || "LONGFOR_COOKIE").trim() || "LONGFOR_COOKIE";
    const remarks = String(cfg.remarks || "龙湖小程序自动抓取").trim();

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

  const channel = (pickHeader("x-lf-channel") || pickHeader("channel") || "").toUpperCase();
  const usertoken = pickHeader("x-lf-usertoken") || pickHeader("authtoken") || pickHeader("token");

  if (!usertoken || channel !== "C2") {
    $done({});
    return;
  }

  if (!url.includes("/signature/clock") && !url.includes("/signature/page-info")) {
    $done({});
    return;
  }

  const prevState = parseJsonSafe($persistentStore.read(STORE_KEY)) || {};
  const prev = prevState.data && typeof prevState.data === "object" ? prevState.data : {};
  const bodyObj = parseJsonSafe($request.body) || {};

  const dxriskToken = pickHeader("x-lf-dxrisk-token");
  const dxriskSource = pickHeader("x-lf-dxrisk-source");
  const dxriskCaptcha = pickHeader("x-lf-dxrisk-captcha-token");
  const ua = pickHeader("user-agent");
  const cookie = pickHeader("cookie");

  const entry = {
    usertoken: usertoken || prev.usertoken || "",
    token: pickHeader("token") || usertoken || prev.token || "",
    gaia_api_key: pickHeader("x-gaia-api-key") || prev.gaia_api_key || "c06753f1-3e68-437d-b592-b94656ea5517",
    bu_code: pickHeader("x-lf-bu-code") || prev.bu_code || "C20400",
    channel: "C2",
    dxrisk_token: dxriskToken || prev.dxrisk_token || "",
    dxrisk_source: dxriskSource || prev.dxrisk_source || "5",
    user_agent: ua || prev.user_agent || "",
    cookie: cookie || prev.cookie || "",
    referer: pickHeader("referer") || prev.referer || "https://longzhu.longfor.com/",
    origin: pickHeader("origin") || prev.origin || "https://longzhu.longfor.com",
  };
  if (dxriskCaptcha && dxriskCaptcha.toLowerCase() !== "undefined") {
    entry.dxrisk_captcha_token = dxriskCaptcha;
  }
  if (bodyObj.activity_no) {
    entry.sign_activity_no = String(bodyObj.activity_no);
  } else if (prev.sign_activity_no) {
    entry.sign_activity_no = prev.sign_activity_no;
  }

  const now = Date.now();
  const sameCore =
    prev.usertoken === entry.usertoken &&
    prev.dxrisk_token === entry.dxrisk_token &&
    prev.sign_activity_no === entry.sign_activity_no;
  if (sameCore && now - (prevState.ts || 0) < DEDUP_WINDOW_MS) {
    $done({});
    return;
  }

  $persistentStore.write(JSON.stringify({ data: entry, ts: now }), STORE_KEY);
  const qlEnvValue = JSON.stringify([entry]);
  const scene = url.includes("/signature/clock") ? "小程序(C2) 签到" : "小程序(C2) 日历页";

  console.log("========== 龙湖小程序 青龙 LONGFOR_COOKIE ==========");
  console.log(qlEnvValue);
  console.log("====================================================");

  const args = parseArgs();
  const statusSummary = `token: ✅ | bu_code: ${entry.bu_code} | dxrisk: ${entry.dxrisk_token ? "✅" : "⚠️缺"}`;

  (async () => {
    try {
      const syncRes = await syncToQinglong(args, qlEnvValue);
      if (syncRes.synced) {
        $notification.post(
          `龙湖小程序抓包并写入青龙成功 (${scene})`,
          `${syncRes.msg} | ${statusSummary}`,
          "青龙 LONGFOR_COOKIE 已更新（支持自动续期，可关闭抓包模块；点此通知仍可复制备份）。",
          { action: "clipboard", text: qlEnvValue }
        );
      } else if (syncRes.skipped) {
        $notification.post(
          `龙湖小程序抓包成功 (${scene})`,
          statusSummary,
          "点此通知复制到剪贴板，或在 Surge 模块参数配置青龙地址/密钥开启自动写入。",
          { action: "clipboard", text: qlEnvValue }
        );
      } else {
        $notification.post(
          `龙湖小程序抓包成功，青龙写入失败 (${scene})`,
          `${syncRes.msg} | ${statusSummary}`,
          "点此通知可复制 JSON 手动粘贴到青龙 LONGFOR_COOKIE。",
          { action: "clipboard", text: qlEnvValue }
        );
      }
    } catch (err) {
      $notification.post(
        `龙湖小程序抓包成功，青龙写入异常 (${scene})`,
        String(err && err.message ? err.message : err),
        "请确认 Surge 能访问青龙地址；点此通知可复制 JSON 手动粘贴到青龙。",
        { action: "clipboard", text: qlEnvValue }
      );
    } finally {
      $done({});
    }
  })();
})();
