/**
 * Surge 专用：龙湖 App (L0 通道) 抓包并自动写入青龙面板环境变量
 * 配合青龙脚本 scripts/ql_longfor.py 使用。
 * 不配置青龙参数时仅本地通知/复制；配置后仅向你自己的青龙地址发起 Open API 请求。
 *
 * ===== 青龙面板前置准备 =====
 * 青龙后台 → 系统设置 → 应用设置 → 创建应用 → 权限只需勾选「环境变量」→ 复制 Client ID 和 Client Secret
 *
 * ===== Surge 配置 =====
 * [MITM]
 * hostname = %APPEND% gw2c-hw-open.longfor.com
 *
 * [Script]
 * 龙湖App抓Cookie = type=http-request,pattern=^https:\/\/gw2c-hw-open\.longfor\.com\/(lmarketing-task-api-mvc-prod\/openapi\/task\/v1\/signature\/clock|llt-gateway-prod\/api\/v1\/activity\/auth\/lottery\/(sign|click|chance)),requires-body=true,max-size=131072,script-path=https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/surge_longfor_cookie.js,argument="ql_url=http://你的青龙IP:5700&ql_client_id=你的ClientID&ql_client_secret=你的ClientSecret&env_name=LONGFOR_COOKIE"
 *
 * ===== 参数说明 (argument) =====
 * - ql_url           : 青龙面板地址，例如 http://192.168.1.10:5700 或 https://ql.example.com (留空则只本地复制)
 * - ql_client_id     : 青龙应用 Client ID
 * - ql_client_secret : 青龙应用 Client Secret
 * - env_name         : 写入的变量名，默认 LONGFOR_COOKIE
 * - remarks          : 变量备注，默认「龙湖App自动抓取」(多账号时可用不同备注区分匹配)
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
    const remarks = String(cfg.remarks || "龙湖App自动抓取").trim();

    if (!baseUrl || !clientId || !clientSecret) {
      return { synced: false, skipped: true, msg: "未配置青龙 API 参数" };
    }
    if (!/^https?:\/\//i.test(baseUrl)) {
      return { synced: false, skipped: false, msg: "ql_url 必须以 http:// 或 https:// 开头" };
    }

    // 1. 获取青龙 Open API Token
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

    // 2. 查询是否已存在同名环境变量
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

    // 3. 更新或新增变量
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

      // 若原有变量被禁用，顺手重新启用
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

  const channel = pickHeader("x-lf-channel") || pickHeader("channel");
  const usertoken = pickHeader("x-lf-usertoken") || pickHeader("authtoken") || pickHeader("token");

  if (channel && channel.toUpperCase() !== "L0") {
    $notification.post(
      "龙湖 App 抓包跳过",
      `当前通道为 ${channel}（非 App L0 通道）`,
      "请在龙湖 App 内点签到/抽奖，不要在微信小程序里触发。"
    );
    $done({});
    return;
  }

  if (!usertoken) {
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

  const merged = {
    usertoken: usertoken || prev.usertoken || "",
    dxrisk_token: dxriskToken || prev.dxrisk_token || "",
    dxrisk_source: dxriskSource || prev.dxrisk_source || "2",
    dxrisk_captcha_token: dxriskCaptcha || prev.dxrisk_captcha_token || "undefined",
    user_agent: ua || prev.user_agent || "",
    cookie: cookie || prev.cookie || "",
  };

  let scene = "鉴权";
  if (url.includes("/signature/clock")) {
    scene = "每日签到";
    if (bodyObj.activity_no) {
      merged.sign_activity_no = String(bodyObj.activity_no);
    } else if (prev.sign_activity_no) {
      merged.sign_activity_no = prev.sign_activity_no;
    }
    if (prev.lottery_activity_no) merged.lottery_activity_no = prev.lottery_activity_no;
    if (prev.lottery_component_no) merged.lottery_component_no = prev.lottery_component_no;
  } else if (url.includes("/auth/lottery/")) {
    scene = "幸运抽奖";
    if (prev.sign_activity_no) merged.sign_activity_no = prev.sign_activity_no;
    const actNo = bodyObj.activity_no || queryObj.activity_no || prev.lottery_activity_no;
    const compNo = bodyObj.component_no || queryObj.component_no || prev.lottery_component_no;
    if (actNo) merged.lottery_activity_no = String(actNo);
    if (compNo) merged.lottery_component_no = String(compNo);
  }

  $persistentStore.write(JSON.stringify(merged), STORE_KEY);
  const qlEnvValue = JSON.stringify([merged]);

  console.log("========== 龙湖 App 青龙 LONGFOR_COOKIE ==========");
  console.log(qlEnvValue);
  console.log("=================================================");

  const args = parseArgs();
  const riskStatus = merged.dxrisk_token ? "✅ dxrisk" : "⚠️ 缺dxrisk";
  const lotteryStatus = merged.lottery_activity_no && merged.lottery_component_no ? " | ✅ 抽奖参数" : "";

  (async () => {
    try {
      const syncRes = await syncToQinglong(args, qlEnvValue);
      if (syncRes.synced) {
        $notification.post(
          `龙湖 App 抓包并写入青龙成功 (${scene})`,
          `${syncRes.msg} | ${riskStatus}${lotteryStatus}`,
          "青龙环境变量已自动更新，可关闭抓包脚本（点此通知仍可复制 JSON 备份）。",
          { action: "clipboard", text: qlEnvValue }
        );
      } else if (syncRes.skipped) {
        $notification.post(
          `龙湖 App 抓包成功 (${scene})`,
          `${riskStatus}${lotteryStatus}`,
          "点此通知复制到剪贴板，或在 Surge argument 配置 ql_url/ql_client_id/ql_client_secret 开启自动写入青龙。",
          { action: "clipboard", text: qlEnvValue }
        );
      } else {
        $notification.post(
          `龙湖 App 抓包成功，青龙写入失败 (${scene})`,
          `${syncRes.msg}`,
          "已保留本地数据，点此通知可复制 JSON 手动粘贴到青龙 LONGFOR_COOKIE。",
          { action: "clipboard", text: qlEnvValue }
        );
      }
    } catch (err) {
      $notification.post(
        `龙湖 App 抓包成功，青龙写入异常 (${scene})`,
        String(err && err.message ? err.message : err),
        "请确认 Surge 能访问青龙地址；点此通知可复制 JSON 手动粘贴到青龙。",
        { action: "clipboard", text: qlEnvValue }
      );
    } finally {
      $done({});
    }
  })();
})();
