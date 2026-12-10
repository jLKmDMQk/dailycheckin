/**
 * Surge 通用脚本：自动抓取多站点 Cookie 并写入青龙面板环境变量
 * 配合 scripts/surge_ql_cookie.sgmodule 与 scripts/ql_*.py 使用。
 * 支持站点 (通过 argument 的 site 参数指定):
 *   - v2ex     -> V2EX_COOKIE   (V2EX)
 *   - iqiyi    -> IQIYI_COOKIE  (爱奇艺)
 *   - smzdm    -> SMZDM_COOKIE  (什么值得买)
 *   - enshan   -> ENSHAN_COOKIE (恩山无线论坛)
 *   - nga      -> NGA_COOKIE    (NGA 玩家社区，支持 Cookie 与 App POST 表单双提取)
 *   - bilibili -> BILI_COOKIE   (哔哩哔哩)
 *   - wps      -> WPS_COOKIE    (WPS)
 *
 * 安全说明：
 *   - 不配置青龙参数时仅本地通知/复制；
 *   - 配置后仅向你自己填写的 ql_url 发起青龙 Open API 请求，不向任何第三方发送数据。
 *
 * ===== 参数说明 (argument) =====
 * - site             : 站点标识 (v2ex/iqiyi/smzdm/enshan/nga/bilibili/wps)
 * - ql_url           : 青龙面板地址，例如 http://192.168.1.10:5700 (留空则仅本地复制)
 * - ql_client_id     : 青龙应用 Client ID (权限只需勾选「环境变量」)
 * - ql_client_secret : 青龙应用 Client Secret
 * - env_name         : 可选，覆盖默认写入的青龙环境变量名
 * - remarks          : 可选，覆盖默认变量备注 (多账号可用不同备注区分)
 */

(function () {
  if (typeof $request === "undefined" || !$request || !$request.url) {
    $done({});
    return;
  }

  const DEDUP_WINDOW_MS = 60 * 1000;
  const headers = $request.headers || {};
  const url = $request.url;
  const body = typeof $request.body === "string" ? $request.body : "";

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

  function parseCookies(cookieStr) {
    const map = {};
    if (!cookieStr) return map;
    for (const chunk of cookieStr.split(";")) {
      const idx = chunk.indexOf("=");
      if (idx <= 0) continue;
      const k = chunk.slice(0, idx).trim();
      const v = chunk.slice(idx + 1).trim();
      if (k) map[k] = v;
    }
    return map;
  }

  function getCookieCI(cookieMap, targetKey) {
    if (cookieMap[targetKey]) return cookieMap[targetKey];
    const lower = targetKey.toLowerCase();
    for (const k of Object.keys(cookieMap)) {
      if (k.toLowerCase() === lower) return cookieMap[k];
    }
    return "";
  }

  function parseBodyField(rawBody, fieldName) {
    if (!rawBody) return "";
    // 1. multipart/form-data: Content-Disposition: form-data; name="fieldName"\r\n\r\nVALUE\r\n--
    const mpRe = new RegExp(
      `name=["']${fieldName}["']\\s*(?:;[^\\r\\n]*)?\\r?\\n\\r?\\n([^\\r\\n]+)`,
      "i"
    );
    const mpMatch = rawBody.match(mpRe);
    if (mpMatch && mpMatch[1]) {
      return mpMatch[1].trim();
    }
    // 2. application/x-www-form-urlencoded: fieldName=VALUE
    const urlRe = new RegExp(`(?:^|&)${fieldName}=([^&]+)`, "i");
    const urlMatch = rawBody.match(urlRe);
    if (urlMatch && urlMatch[1]) {
      try {
        return decodeURIComponent(urlMatch[1].trim());
      } catch (_) {
        return urlMatch[1].trim();
      }
    }
    return "";
  }

  function httpRequest(method, options) {
    return new Promise((resolve, reject) => {
      const fn = $httpClient[method.toLowerCase()];
      if (typeof fn !== "function") {
        reject(new Error(`Surge 不支持 $httpClient.${method}`));
        return;
      }
      fn(options, (err, resp, respBody) => {
        if (err) {
          reject(new Error(String(err)));
          return;
        }
        resolve({
          status: resp ? resp.status : 0,
          body: respBody || "",
          json: parseJsonSafe(respBody),
        });
      });
    });
  }

  async function syncToQinglong(cfg, defaultEnvName, defaultRemarks, envValue) {
    const baseUrl = String(cfg.ql_url || "").trim().replace(/\/+$/, "");
    const clientId = String(cfg.ql_client_id || "").trim();
    const clientSecret = String(cfg.ql_client_secret || "").trim();
    const envName = String(cfg.env_name || defaultEnvName).trim() || defaultEnvName;
    const remarks = String(cfg.remarks || defaultRemarks).trim();

    if (!baseUrl || !clientId || !clientSecret) {
      return { synced: false, skipped: true, envName, msg: "未配置青龙 API 参数" };
    }
    if (!/^https?:\/\//i.test(baseUrl)) {
      return { synced: false, skipped: false, envName, msg: "ql_url 必须以 http:// 或 https:// 开头" };
    }

    const tokenUrl =
      `${baseUrl}/open/auth/token?client_id=${encodeURIComponent(clientId)}` +
      `&client_secret=${encodeURIComponent(clientSecret)}`;
    const tokenRes = await httpRequest("get", { url: tokenUrl, timeout: 10 });
    const token = tokenRes.json && tokenRes.json.data && tokenRes.json.data.token;
    if (!token) {
      const errMsg = (tokenRes.json && tokenRes.json.message) || `HTTP ${tokenRes.status}`;
      return { synced: false, skipped: false, envName, msg: `青龙鉴权失败 (${errMsg})` };
    }

    const authHeaders = {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    };

    const listUrl = `${baseUrl}/open/envs?searchValue=${encodeURIComponent(envName)}`;
    const listRes = await httpRequest("get", { url: listUrl, headers: authHeaders, timeout: 10 });
    if (!listRes.json || listRes.json.code !== 200 || !Array.isArray(listRes.json.data)) {
      const errMsg = (listRes.json && listRes.json.message) || `HTTP ${listRes.status}`;
      return { synced: false, skipped: false, envName, msg: `查询青龙变量失败 (${errMsg})` };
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
        return { synced: false, skipped: false, envName, msg: `更新青龙变量失败 (${errMsg})` };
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
      return { synced: true, skipped: false, envName, msg: `已更新青龙变量 ${envName}` };
    }

    const postRes = await httpRequest("post", {
      url: `${baseUrl}/open/envs`,
      headers: authHeaders,
      body: JSON.stringify([{ name: envName, value: envValue, remarks }]),
      timeout: 10,
    });
    if (!postRes.json || postRes.json.code !== 200) {
      const errMsg = (postRes.json && postRes.json.message) || `HTTP ${postRes.status}`;
      return { synced: false, skipped: false, envName, msg: `新增青龙变量失败 (${errMsg})` };
    }
    return { synced: true, skipped: false, envName, msg: `已新增青龙变量 ${envName}` };
  }

  const SITES = {
    v2ex: {
      title: "V2EX",
      envName: "V2EX_COOKIE",
      remarks: "V2EX自动抓取",
      extract(cookie, cMap) {
        const a2 = getCookieCI(cMap, "A2");
        if (!a2) return null;
        const hasPb3 = Boolean(getCookieCI(cMap, "PB3_SESSION"));
        return {
          value: cookie,
          coreKey: a2,
          richness: hasPb3 ? 2 : 1,
          status: `A2: ✅ | PB3_SESSION: ${hasPb3 ? "✅" : "⚠️"}`,
        };
      },
    },
    iqiyi: {
      title: "爱奇艺",
      envName: "IQIYI_COOKIE",
      remarks: "爱奇艺自动抓取",
      extract(cookie, cMap) {
        const q = parseQuery(url);
        let p00001 = getCookieCI(cMap, "P00001") || q.P00001 || q.authcookie || "";
        if (!p00001) return null;

        let finalCookie = cookie;
        if (!getCookieCI(cMap, "P00001")) {
          const extras = [`P00001=${p00001}`];
          if (q.P00003) extras.push(`P00003=${q.P00003}`);
          if (q.dfp) extras.push(`__dfp=${q.dfp}`);
          if (q.qyid) extras.push(`QC005=${q.qyid}`);
          finalCookie = cookie ? `${cookie}; ${extras.join("; ")}` : extras.join("; ");
        }

        const mergedMap = parseCookies(finalCookie);
        const hasP3 = Boolean(getCookieCI(mergedMap, "P00003") || getCookieCI(mergedMap, "P00010"));
        const hasDfp = Boolean(getCookieCI(mergedMap, "__dfp") || getCookieCI(mergedMap, "dfp"));
        const hasQyid = Boolean(getCookieCI(mergedMap, "QC005") || getCookieCI(mergedMap, "__uuid"));
        const richness = 1 + (hasP3 ? 1 : 0) + (hasDfp ? 1 : 0) + (hasQyid ? 1 : 0);
        return {
          value: finalCookie,
          coreKey: p00001,
          richness,
          status: `P00001: ✅ | P00003: ${hasP3 ? "✅" : "⚠️"} | __dfp: ${hasDfp ? "✅" : "⚠️"}`,
        };
      },
    },
    smzdm: {
      title: "什么值得买",
      envName: "SMZDM_COOKIE",
      remarks: "什么值得买自动抓取",
      extract(cookie, cMap) {
        const sess = getCookieCI(cMap, "sess");
        if (!sess) return null;
        const hasToken = Boolean(getCookieCI(cMap, "token"));
        const hasDeviceId = Boolean(getCookieCI(cMap, "device_id") || getCookieCI(cMap, "smzdm_id"));
        return {
          value: cookie,
          coreKey: sess,
          richness: 1 + (hasToken ? 1 : 0) + (hasDeviceId ? 1 : 0),
          status: `sess: ✅ | token: ${hasToken ? "✅" : "⚠️"}`,
        };
      },
    },
    enshan: {
      title: "恩山无线论坛",
      envName: "ENSHAN_COOKIE",
      remarks: "恩山无线论坛自动抓取",
      extract(cookie, cMap) {
        let authVal = "";
        let hasSaltkey = false;
        for (const k of Object.keys(cMap)) {
          if (/_auth$/i.test(k) && cMap[k]) authVal = cMap[k];
          if (/_saltkey$/i.test(k) && cMap[k]) hasSaltkey = true;
        }
        if (!authVal) return null;
        return {
          value: cookie,
          coreKey: authVal,
          richness: hasSaltkey ? 2 : 1,
          status: `*_auth: ✅ | *_saltkey: ${hasSaltkey ? "✅" : "⚠️"}`,
        };
      },
    },
    nga: {
      title: "NGA",
      envName: "NGA_COOKIE",
      remarks: "NGA自动抓取",
      extract(cookie, cMap) {
        let uid = getCookieCI(cMap, "ngaPassportUid");
        let cid = getCookieCI(cMap, "ngaPassportCid");
        let finalCookie = cookie;
        let richness = 2;

        if (!uid || !cid) {
          const bodyUid = parseBodyField(body, "access_uid");
          const bodyToken = parseBodyField(body, "access_token");
          if (bodyUid && bodyToken) {
            uid = bodyUid;
            cid = bodyToken;
            finalCookie = `ngaPassportUid=${uid}; ngaPassportCid=${cid}`;
            richness = 1;
          }
        }
        if (!uid || !cid) return null;
        return {
          value: finalCookie,
          coreKey: `${uid}:${cid}`,
          richness,
          status: `UID: ${uid} | Cid: ✅`,
        };
      },
    },
    bilibili: {
      title: "哔哩哔哩",
      envName: "BILI_COOKIE",
      remarks: "哔哩哔哩自动抓取",
      extract(cookie, cMap) {
        const sessdata = getCookieCI(cMap, "SESSDATA");
        const jct = getCookieCI(cMap, "bili_jct");
        if (!sessdata || !jct) return null;
        const hasUid = Boolean(getCookieCI(cMap, "DedeUserID"));
        const hasBuvid3 = Boolean(getCookieCI(cMap, "buvid3"));
        return {
          value: cookie,
          coreKey: `${sessdata}:${jct}`,
          richness: 2 + (hasUid ? 1 : 0) + (hasBuvid3 ? 1 : 0),
          status: `SESSDATA: ✅ | bili_jct: ✅ | buvid3: ${hasBuvid3 ? "✅" : "⚠️"}`,
        };
      },
    },
    wps: {
      title: "WPS",
      envName: "WPS_COOKIE",
      remarks: "WPS自动抓取",
      extract(cookie, cMap) {
        const sid = getCookieCI(cMap, "wps_sid");
        if (!sid) return null;
        const hasUid = Boolean(getCookieCI(cMap, "uid"));
        const hasCsrf = Boolean(getCookieCI(cMap, "act_csrf_token") || getCookieCI(cMap, "csrf"));
        return {
          value: cookie,
          coreKey: sid,
          richness: 1 + (hasUid ? 1 : 0) + (hasCsrf ? 1 : 0),
          status: `wps_sid: ✅ | uid: ${hasUid ? "✅" : "⚠️"} | csrf: ${hasCsrf ? "✅" : "⚠️"}`,
        };
      },
    },
  };

  const args = parseArgs();
  const siteKey = String(args.site || "").trim().toLowerCase();
  const siteCfg = SITES[siteKey];
  if (!siteCfg) {
    $done({});
    return;
  }

  const rawCookie = pickHeader("cookie");
  const cookieMap = parseCookies(rawCookie);
  const extracted = siteCfg.extract(rawCookie, cookieMap);
  if (!extracted || !extracted.value) {
    $done({});
    return;
  }

  const storeKey = `ql_site_cookie_v1_${siteKey}`;
  const prev = parseJsonSafe($persistentStore.read(storeKey)) || {};
  const now = Date.now();
  const withinWindow = now - (prev.ts || 0) < DEDUP_WINDOW_MS;
  if (
    withinWindow &&
    prev.coreKey === extracted.coreKey &&
    (prev.richness || 0) >= extracted.richness
  ) {
    $done({});
    return;
  }

  $persistentStore.write(
    JSON.stringify({
      coreKey: extracted.coreKey,
      richness: extracted.richness,
      ts: now,
    }),
    storeKey
  );

  const qlEnvValue = extracted.value;
  const targetEnvName = String(args.env_name || siteCfg.envName).trim() || siteCfg.envName;

  console.log(`========== ${siteCfg.title} 青龙 ${targetEnvName} ==========`);
  console.log(qlEnvValue);
  console.log("================================================");

  (async () => {
    try {
      const syncRes = await syncToQinglong(args, siteCfg.envName, siteCfg.remarks, qlEnvValue);
      if (syncRes.synced) {
        $notification.post(
          `${siteCfg.title}抓包并写入青龙成功`,
          `${syncRes.msg} | ${extracted.status}`,
          "青龙环境变量已自动更新，抓完后可关闭抓包模块（点此通知仍可复制备份）。",
          { action: "clipboard", text: qlEnvValue }
        );
      } else if (syncRes.skipped) {
        $notification.post(
          `${siteCfg.title}抓包成功`,
          extracted.status,
          "点此通知复制到剪贴板，或在 Surge 模块参数配置青龙地址/密钥开启自动写入。",
          { action: "clipboard", text: qlEnvValue }
        );
      } else {
        $notification.post(
          `${siteCfg.title}抓包成功，青龙写入失败`,
          `${syncRes.msg} | ${extracted.status}`,
          `点此通知可复制 Cookie 手动粘贴到青龙 ${syncRes.envName}。`,
          { action: "clipboard", text: qlEnvValue }
        );
      }
    } catch (err) {
      $notification.post(
        `${siteCfg.title}抓包成功，青龙写入异常`,
        String(err && err.message ? err.message : err),
        `请确认 Surge 能访问青龙地址；点此通知可复制 Cookie 手动粘贴到青龙 ${targetEnvName}。`,
        { action: "clipboard", text: qlEnvValue }
      );
    } finally {
      $done({});
    }
  })();
})();
