/**
 * Surge 专用：龙湖 App (L0 通道) 青龙 Cookie/Token 一键抓包脚本
 * 配合青龙脚本 scripts/ql_longfor.py 使用，纯本地处理，不向任何第三方发请求。
 *
 * ===== Surge 配置 =====
 * [MITM]
 * hostname = %APPEND% gw2c-hw-open.longfor.com
 *
 * [Script]
 * 龙湖App抓Cookie = type=http-request,pattern=^https:\/\/gw2c-hw-open\.longfor\.com\/(lmarketing-task-api-mvc-prod\/openapi\/task\/v1\/signature\/clock|llt-gateway-prod\/api\/v1\/activity\/auth\/lottery\/(sign|click|chance)),requires-body=true,max-size=131072,script-path=https://raw.githubusercontent.com/jLKmDMQk/dailycheckin/standalone-scripts/scripts/surge_longfor_cookie.js
 *
 * ===== 使用步骤 =====
 * 1. 启用上面的 MITM 和 Script（抓完记得关掉，避免不必要的 MITM）。
 * 2. 打开龙湖 App → 进入「会员 / 日日签」点一次签到（抓到签到鉴权 + sign_activity_no）。
 * 3. （可选）顺手点一次「幸运抽奖」，脚本会自动把最新 lottery_activity_no / lottery_component_no 合并进去。
 * 4. 点击 Surge 通知（自动复制到剪贴板），或打开 Surge 脚本日志复制 JSON，粘贴到青龙环境变量 LONGFOR_COOKIE。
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

  const riskStatus = merged.dxrisk_token ? "✅ dxrisk_token 已获取" : "⚠️ 缺少 dxrisk_token";
  const lotteryStatus =
    merged.lottery_activity_no && merged.lottery_component_no ? " | ✅ 抽奖参数已同步" : "";

  $notification.post(
    `龙湖 App 抓包成功 (${scene})`,
    `${riskStatus}${lotteryStatus}`,
    "点此通知复制到剪贴板，或在 Surge 脚本日志复制完整 JSON 填进青龙 LONGFOR_COOKIE。",
    { action: "clipboard", text: qlEnvValue }
  );

  $done({});
})();
