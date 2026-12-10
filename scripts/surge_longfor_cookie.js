/**
 * Surge 专用：龙湖 App (L0) + 龙湖天街微信小程序 (C2) 双通道抓包并自动写入青龙面板
 * 配合青龙脚本 scripts/ql_longfor.py 使用，自动按 L0 / C2 合并写入同一个 LONGFOR_COOKIE 变量，互不覆盖。
 * 不配置青龙参数时仅本地通知/复制；配置后仅向你自己的青龙地址发起 Open API 请求。
 *
 * ===== 青龙面板前置准备 =====
 * 青龙后台 → 系统设置 → 应用设置 → 创建应用 → 权限只需勾选「环境变量」→ 复制 Client ID 和 Client Secret
 *
 * ===== 使用步骤 =====
 * 1. 打开「龙湖 App」→「会员 / 日日签」点一次签到（抓 L0 通道；顺手点一次幸运抽奖可同步最新抽奖活动号）。
 * 2. 打开微信小程序「龙湖天街」→「会员 / 日日签」点一次签到（抓 C2 通道，自动合并进同一条 JSON）。
 * 3. 收到写入青龙成功通知后，关闭抓包模块即可。
 */

(function () {
  if (typeof $request === "undefined" || !$request || !$request.url) {
    $done({});
    return;
  }

  const STORE_KEY = "ql_longfor_cookie_v1";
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

  function parseQuery(u) {
    const out = {};
    const qIdx = u.indexOf("?");
    if (qIdx < 0) return out;
    const qs = u.slice(qIdx + 1).split("#")[0];
    for (const part of qs.split("&")) {
      if (!part) continue;
      const eq = part.indexOf("=");
      const k = eq >= 0 ? decodeURIComponent(part.slice(0, eq)) : decodeURIComponent(part);
      const v = eq >= 0 ? decodeURIComponent(part.slice(eq + 1)) : "";
      if (k) out[k] = v;
    }
    return out;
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
    const remarks = String(cfg.remarks || "龙湖双通道自动抓取").trim();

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

  if (!usertoken || (channel !== "L0" && channel !== "C2")) {
    $done({});
    return;
  }

  const prev = parseJsonSafe($persistentStore.read(STORE_KEY)) || {};
  const bodyObj = parseJsonSafe($request.body) || {};
  const queryObj = parseQuery(url);

  const dxriskToken = pickHeader("x-lf-dxrisk-token");
  const dxriskSource = pickHeader("x-lf-dxrisk-source");
  const dxriskCaptcha = pickHeader("x-lf-dxrisk-captcha-token");
  const ua = pickHeader("user-agent");
  const cookie = pickHeader("cookie");

  const merged = Object.assign({}, prev);
  let scene = "";

  if (channel === "L0") {
    merged.usertoken = usertoken || prev.usertoken || "";
    merged.dxrisk_token = dxriskToken || prev.dxrisk_token || "";
    merged.dxrisk_source = dxriskSource || prev.dxrisk_source || "2";
    merged.dxrisk_captcha_token = dxriskCaptcha || prev.dxrisk_captcha_token || "undefined";
    merged.user_agent = ua || prev.user_agent || "";
    merged.cookie = cookie || prev.cookie || "";

    if (url.includes("/signature/clock")) {
      scene = "App(L0) 每日签到";
      if (bodyObj.activity_no) {
        merged.sign_activity_no = String(bodyObj.activity_no);
      }
    } else if (url.includes("/auth/lottery/")) {
      scene = "App(L0) 幸运抽奖";
      const actNo = bodyObj.activity_no || queryObj.activity_no || prev.lottery_activity_no;
      const compNo = bodyObj.component_no || queryObj.component_no || prev.lottery_component_no;
      if (actNo) merged.lottery_activity_no = String(actNo);
      if (compNo) merged.lottery_component_no = String(compNo);
    } else {
      scene = "App(L0)";
    }
  } else if (channel === "C2") {
    // 小程序通道只抓取签到请求，避免覆盖 App 抽奖参数
    if (!url.includes("/signature/clock")) {
      $done({});
      return;
    }
    scene = "小程序(C2) 每日签到";
    const prevMini = prev.mini && typeof prev.mini === "object" ? prev.mini : {};
    merged.mini = {
      usertoken: usertoken || prevMini.usertoken || "",
      token: pickHeader("token") || usertoken || prevMini.token || "",
      gaia_api_key: pickHeader("x-gaia-api-key") || prevMini.gaia_api_key || "",
      bu_code: pickHeader("x-lf-bu-code") || prevMini.bu_code || "",
      channel: "C2",
      dxrisk_token: dxriskToken || prevMini.dxrisk_token || "",
      dxrisk_source: dxriskSource || prevMini.dxrisk_source || "5",
      dxrisk_captcha_token: dxriskCaptcha || prevMini.dxrisk_captcha_token || "undefined",
      user_agent: ua || prevMini.user_agent || "",
      cookie: cookie || prevMini.cookie || "",
      referer: pickHeader("referer") || prevMini.referer || "https://longzhu.longfor.com/",
      origin: pickHeader("origin") || prevMini.origin || "https://longzhu.longfor.com",
    };
    if (bodyObj.activity_no) {
      merged.mini.sign_activity_no = String(bodyObj.activity_no);
    } else if (prevMini.sign_activity_no) {
      merged.mini.sign_activity_no = prevMini.sign_activity_no;
    }
  }

  $persistentStore.write(JSON.stringify(merged), STORE_KEY);
  const qlEnvValue = JSON.stringify([merged]);

  console.log("========== 龙湖双通道 青龙 LONGFOR_COOKIE ==========");
  console.log(qlEnvValue);
  console.log("====================================================");

  const args = parseArgs();
  const appOk = merged.usertoken ? (merged.dxrisk_token ? "✅" : "⚠️缺dxrisk") : "未抓";
  const miniOk =
    merged.mini && merged.mini.usertoken ? (merged.mini.dxrisk_token ? "✅" : "⚠️缺dxrisk") : "未抓";
  const channelSummary = `App(L0): ${appOk} | 小程序(C2): ${miniOk}`;

  (async () => {
    try {
      const syncRes = await syncToQinglong(args, qlEnvValue);
      if (syncRes.synced) {
        $notification.post(
          `龙湖抓包并写入青龙成功 (${scene})`,
          `${syncRes.msg} | ${channelSummary}`,
          "青龙 LONGFOR_COOKIE 已自动合并更新（点此通知仍可复制 JSON 备份）。",
          { action: "clipboard", text: qlEnvValue }
        );
      } else if (syncRes.skipped) {
        $notification.post(
          `龙湖抓包成功 (${scene})`,
          channelSummary,
          "点此通知复制到剪贴板，或在 Surge 模块参数配置青龙地址/密钥开启自动写入。",
          { action: "clipboard", text: qlEnvValue }
        );
      } else {
        $notification.post(
          `龙湖抓包成功，青龙写入失败 (${scene})`,
          `${syncRes.msg} | ${channelSummary}`,
          "已保留本地合并数据，点此通知可复制 JSON 手动粘贴到青龙 LONGFOR_COOKIE。",
          { action: "clipboard", text: qlEnvValue }
        );
      }
    } catch (err) {
      $notification.post(
        `龙湖抓包成功，青龙写入异常 (${scene})`,
        String(err && err.message ? err.message : err),
        "请确认 Surge 能访问青龙地址；点此通知可复制 JSON 手动粘贴到青龙。",
        { action: "clipboard", text: qlEnvValue }
      );
    } finally {
      $done({});
    }
  })();
})();
